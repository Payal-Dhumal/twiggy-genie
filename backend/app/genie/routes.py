from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import extract_raw_token, get_current_user
from backend.app.auth.service import issue_token
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.genie.agent import run_genie_turn
from backend.app.genie.mcp_client import MCPToolClient

router = APIRouter(prefix="/api", tags=["genie"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None
    confirm_button: bool = False
    cancel_preview: bool = False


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
    mcp_client = MCPToolClient(mcp_url=mcp_url, bearer_token=mcp_token, transport=transport)

    async def event_gen():
        async for chunk in run_genie_turn(
            db=db,
            user_id=user.id,
            message=payload.message,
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
