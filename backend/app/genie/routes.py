from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import extract_raw_token, get_current_user
from backend.app.auth.service import issue_token
from backend.app.clock import now_utc
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.genie.agent import run_genie_turn
from backend.app.genie.constraints import extract_constraints, redact_payment_numbers
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.genie.memory import get_or_create_memory, memory_to_dict, update_memory_from_dict
from backend.app.genie.models import SavedCard

router = APIRouter(prefix="/api", tags=["genie"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None
    confirm_button: bool = False
    cancel_preview: bool = False


class CheckoutPlaceRequest(BaseModel):
    confirmation_id: str = Field(min_length=1)
    acknowledged_total: int | None = None


class SaveCardRequest(BaseModel):
    nickname: str = Field(min_length=1, max_length=80)
    cardholder_name: str = Field(min_length=1, max_length=120)
    brand: str = Field(default="Card", min_length=1, max_length=32)
    last4: str = Field(pattern=r"^\d{4}$")
    exp_month: int = Field(ge=1, le=12)
    exp_year: int = Field(ge=2024, le=2060)


def _card_to_dict(c: SavedCard) -> dict:
    return {
        "id": c.id,
        "nickname": c.nickname,
        "cardholder_name": c.cardholder_name,
        "brand": c.brand,
        "last4": c.last4,
        "exp_month": c.exp_month,
        "exp_year": c.exp_year,
    }


@router.get("/payments/cards")
def list_saved_cards(user=Depends(get_current_user), db: Session = Depends(get_db)):
    cards = (
        db.execute(select(SavedCard).where(SavedCard.user_id == user.id).order_by(desc(SavedCard.created_at)))
        .scalars()
        .all()
    )
    return [_card_to_dict(c) for c in cards]


@router.post("/payments/cards")
def add_saved_card(
    payload: SaveCardRequest,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    card = SavedCard(
        user_id=user.id,
        nickname=payload.nickname.strip()[:80],
        cardholder_name=payload.cardholder_name.strip()[:120],
        brand=payload.brand.strip()[:32],
        last4=payload.last4,
        exp_month=payload.exp_month,
        exp_year=payload.exp_year,
        created_at=now_utc(),
    )
    db.add(card)
    db.commit()
    db.refresh(card)
    return _card_to_dict(card)


@router.delete("/payments/cards/{card_id}")
def delete_saved_card(
    card_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    card = db.execute(
        select(SavedCard).where(SavedCard.id == card_id, SavedCard.user_id == user.id)
    ).scalar_one_or_none()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found.")
    db.delete(card)
    db.commit()
    return {"ok": True}


@router.get("/memory")
def get_user_memory(user=Depends(get_current_user), db: Session = Depends(get_db)):
    mem = get_or_create_memory(db, user.id)
    return memory_to_dict(mem)


@router.put("/memory")
def save_user_memory(
    payload: dict,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    mem = update_memory_from_dict(db, user.id, payload or {})
    return memory_to_dict(mem)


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
    # Clear matching pending preview state on Genie conversations so voice/chat stay synced
    from backend.app.genie.models import GenieConversation

    stale_convs = (
        db.execute(
            select(GenieConversation).where(
                GenieConversation.user_id == user.id,
                GenieConversation.pending_confirmation_id == payload.confirmation_id,
            )
        )
        .scalars()
        .all()
    )
    for sc in stale_convs:
        sc.pending_confirmation_id = None
        sc.pending_total = None
        sc.pending_needs_high_value_ack = False
        sc.pending_high_value_confirmed_once = False
        sc.payment_stage = None
        sc.payment_method = None
        sc.payment_summary = None
    if stale_convs:
        db.commit()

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
    city = profile.city if profile else "Bengaluru"
    suggestion_context: str | None = None
    try:
        from backend.app.suggestions.context import build_suggestions, fetch_weather_cached

        suggestion_context = build_suggestions(city, weather=fetch_weather_cached(city)).get("context_line")
    except Exception:
        suggestion_context = None

    async def event_gen():
        async for chunk in run_genie_turn(
            db=db,
            user_id=user.id,
            message=safe_message,
            conversation_id=payload.conversation_id,
            mcp_client=mcp_client,
            profile_city=city,
            profile_diet=profile.diet if profile else "nonveg",
            profile_allergens=list(profile.allergens_json or []) if profile else [],
            profile_budget=profile.default_budget if profile else None,
            confirm_button=payload.confirm_button,
            cancel_preview=payload.cancel_preview,
            suggestion_context=suggestion_context,
        ):
            yield chunk

    return StreamingResponse(event_gen(), media_type="text/event-stream")
