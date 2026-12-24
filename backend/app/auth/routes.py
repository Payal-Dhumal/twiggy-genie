from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import SESSION_COOKIE_NAME, extract_raw_token, get_current_user
from backend.app.auth.service import (
    authenticate_user,
    create_eval_user_and_token,
    create_user,
    issue_token,
    revoke_raw_token,
    revoke_token,
)
from backend.app.commerce import errors
from backend.app.commerce.models import ApiToken, User
from backend.app.commerce.schemas import ProfileOut, ProfileUpdateInput
from backend.app.commerce.service import get_profile_out, update_profile
from backend.app.config import get_settings
from backend.app.db import get_db

router = APIRouter(tags=["auth"])

# Simple in-memory rate limiter for /api/eval/token (per IP)
_eval_hits: dict[str, deque[float]] = defaultdict(deque)
EVAL_RATE_LIMIT = 120
EVAL_WINDOW_SEC = 60.0


def _check_eval_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    q = _eval_hits[client_ip]
    while q and now - q[0] > EVAL_WINDOW_SEC:
        q.popleft()
    if len(q) >= EVAL_RATE_LIMIT:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limit exceeded.")
    q.append(now)


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    city: str = "Bengaluru"
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    address: str = ""
    default_budget: int | None = Field(default=None, ge=0)


class LoginRequest(BaseModel):
    email: str
    password: str


class EvalTokenRequest(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int | None = Field(default=None, ge=0)


class EvalTokenResponse(BaseModel):
    token: str


class TokenCreateRequest(BaseModel):
    label: str = Field(default="MCP client", max_length=120)


class TokenInfoOut(BaseModel):
    id: str
    label: str
    created_at: str
    expires_at: str
    revoked_at: str | None = None


class TokenCreatedOut(TokenInfoOut):
    token: str


def _set_session_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=settings.session_ttl_days * 86400,
        path="/",
    )


@router.post("/api/auth/signup", response_model=ProfileOut)
def signup(payload: SignupRequest, response: Response, db: Session = Depends(get_db)):
    try:
        user = create_user(
            db,
            payload.email,
            payload.password,
            city=payload.city,
            diet=payload.diet,
            allergens=payload.allergens,
            address=payload.address,
            default_budget=payload.default_budget,
        )
    except errors.CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_dict()) from exc
    raw_session, _ = issue_token(db, user, label="web-session", is_session=True)
    _set_session_cookie(response, raw_session)
    return get_profile_out(db, user)


@router.post("/api/auth/login", response_model=ProfileOut)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = authenticate_user(db, payload.email, payload.password)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    raw_session, _ = issue_token(db, user, label="web-session", is_session=True)
    _set_session_cookie(response, raw_session)
    return get_profile_out(db, user)


@router.post("/api/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    raw = extract_raw_token(request)
    if raw:
        revoke_raw_token(db, raw)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/api/auth/me", response_model=ProfileOut)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return get_profile_out(db, user)


@router.get("/api/profile", response_model=ProfileOut)
def get_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return get_profile_out(db, user)


@router.put("/api/profile", response_model=ProfileOut)
def put_profile(
    payload: ProfileUpdateInput,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return update_profile(db, user, payload)
    except errors.CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_dict()) from exc


@router.get("/api/tokens", response_model=list[TokenInfoOut])
def list_tokens(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = (
        db.execute(
            select(ApiToken)
            .where(ApiToken.user_id == user.id, ApiToken.is_session.is_(False))
            .order_by(desc(ApiToken.created_at))
        )
        .scalars()
        .all()
    )
    return [
        TokenInfoOut(
            id=r.id,
            label=r.label,
            created_at=r.created_at.isoformat(),
            expires_at=r.expires_at.isoformat(),
            revoked_at=r.revoked_at.isoformat() if r.revoked_at else None,
        )
        for r in rows
    ]


@router.post("/api/tokens", response_model=TokenCreatedOut)
def create_mcp_token(
    payload: TokenCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    raw, row = issue_token(db, user, label=payload.label, is_session=False)
    return TokenCreatedOut(
        id=row.id,
        label=row.label,
        token=raw,
        created_at=row.created_at.isoformat(),
        expires_at=row.expires_at.isoformat(),
        revoked_at=None,
    )


@router.delete("/api/tokens/{token_id}")
def delete_mcp_token(
    token_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ok = revoke_token(db, user, token_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Token not found.")
    return {"ok": True}


def get_client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for") or ""
    if fwd:
        first = fwd.split(",")[0].strip()
        if first:
            return first
    real_ip = request.headers.get("x-real-ip") or ""
    if real_ip.strip():
        return real_ip.strip()
    return request.client.host if request.client else "unknown"


@router.post("/api/eval/token", response_model=EvalTokenResponse)
def eval_token(payload: EvalTokenRequest, request: Request, db: Session = Depends(get_db)):
    client_ip = get_client_ip(request)
    _check_eval_rate_limit(client_ip)
    try:
        _, raw = create_eval_user_and_token(
            db,
            diet=payload.diet,
            allergens=payload.allergens,
            city=payload.city,
            budget=payload.budget,
        )
    except errors.CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_dict()) from exc
    return EvalTokenResponse(token=raw)
