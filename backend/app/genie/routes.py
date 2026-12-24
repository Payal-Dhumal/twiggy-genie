from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import extract_raw_token, get_current_user
from backend.app.auth.service import issue_token
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.genie.agent import run_genie_turn
from backend.app.genie.constraints import extract_constraints, redact_payment_numbers
from backend.app.genie.mcp_client import MCPToolClient

router = APIRouter(prefix="/api", tags=["genie"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None
    confirm_button: bool = False
    cancel_preview: bool = False


class CheckoutPlaceRequest(BaseModel):
    confirmation_id: str = Field(min_length=1)
    acknowledged_total: int | None = None


def _make_mcp_client(request: Request, user, db: Session) -> MCPToolClient:
    import httpx

    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        mcp_token = extract_raw_token(request) or ""
    else:
        mcp_token, _ = issue_token(db, user, label="genie-ephemeral", is_session=True, ttl_hours=1)
    settings = get_settings()
    mcp_url = f"{settings.public_base_url}/mcp"
    transport = httpx.ASGITransport(app=request.app)
    return MCPToolClient(mcp_url=mcp_url, bearer_token=mcp_token, transport=transport)


@router.post("/checkout/preview")
async def checkout_preview(
    request: Request,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Run the existing preview_order MCP tool directly for the authenticated user."""
    mcp_client = _make_mcp_client(request, user, db)
    res = await mcp_client.call_tool("preview_order", {})
    if not res["ok"]:
        err = res.get("error") or {"code": "PREVIEW_ERROR", "message": "Could not preview order."}
        raise HTTPException(status_code=400, detail=err)
    return res["data"]


@router.post("/checkout/place")
async def checkout_place(
    payload: CheckoutPlaceRequest,
    request: Request,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Run the existing place_order + track_order MCP tools directly for the authenticated user."""
    mcp_client = _make_mcp_client(request, user, db)
    args: dict = {"confirmation_id": payload.confirmation_id}
    if payload.acknowledged_total is not None:
        args["acknowledged_total"] = payload.acknowledged_total

    res = await mcp_client.call_tool("place_order", args)
    if not res["ok"]:
        err = res.get("error") or {"code": "ORDER_ERROR", "message": "Could not place order."}
        raise HTTPException(status_code=400, detail=err)

    order_data = res["data"]
    track_res = await mcp_client.call_tool("track_order", {"order_id": order_data["order_id"]})
    if track_res["ok"]:
        return track_res["data"]
    return order_data


@router.post("/chat")
async def chat_endpoint(
    payload: ChatRequest,
    request: Request,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Mint a short-lived MCP bearer token for this turn if the caller only has a cookie,
    # or reuse the bearer token directly when present.
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        mcp_token = extract_raw_token(request) or ""
    else:
        mcp_token, _ = issue_token(db, user, label="genie-ephemeral", is_session=True, ttl_hours=1)

    settings = get_settings()
    profile = user.profile
    mcp_url = f"{settings.public_base_url}/mcp"

    # Use ASGI in-process transport when calling our own app so it works seamlessly
    # on any host/port without self-network deadlocks.
    import httpx

    transport = httpx.ASGITransport(app=request.app)

    # Persist chat constraints onto the cart via commerce REST API (keeps genie->commerce boundary strict)
    safe_message = redact_payment_numbers(payload.message)
    extracted = extract_constraints(safe_message)
    if extracted.allergens or extracted.diet:
        async with httpx.AsyncClient(transport=transport, base_url=settings.public_base_url) as client:
            await client.post(
                "/api/cart/constraints",
                headers={"Authorization": f"Bearer {mcp_token}"},
                json={
                    "exclude_allergens": extracted.allergens,
                    "diet_override": extracted.diet,
                },
            )

    mcp_client = MCPToolClient(mcp_url=mcp_url, bearer_token=mcp_token, transport=transport)

    async def event_gen():
        async for chunk in run_genie_turn(
            db=db,
            user_id=user.id,
            message=safe_message,
            conversation_id=payload.conversation_id,
            mcp_client=mcp_client,
            profile_city=profile.city if profile else "Bengaluru",
            profile_diet=profile.diet if profile else "nonveg",
            profile_allergens=list(profile.allergens_json or []) if profile else [],
            profile_budget=profile.default_budget if profile else None,
            confirm_button=payload.confirm_button,
            cancel_preview=payload.cancel_preview,
        ):
            yield chunk

    return StreamingResponse(event_gen(), media_type="text/event-stream")
