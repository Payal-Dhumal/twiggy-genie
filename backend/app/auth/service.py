from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.security import generate_token, hash_password, hash_token, verify_password
from backend.app.clock import ensure_utc, now_utc
from backend.app.commerce import errors, policy
from backend.app.commerce.models import ApiToken, Profile, User
from backend.app.commerce.service import get_city_centroid
from backend.app.config import get_settings


def create_user(
    db: Session,
    email: str,
    password: str,
    *,
    city: str = "Bengaluru",
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    address: str = "",
    default_budget: int | None = None,
) -> User:
    norm_email = email.strip().lower()
    existing = db.execute(select(User).where(User.email == norm_email)).scalar_one_or_none()
    if existing is not None:
        raise errors.CommerceError(errors.VALIDATION_ERROR, "Email is already registered.", status_code=409)

    try:
        norm_city = policy.validate_city(city)
        norm_diet = policy.normalize_diet(diet)
    except ValueError as exc:
        raise errors.CommerceError(errors.VALIDATION_ERROR, str(exc), status_code=400) from exc
    norm_allergens = policy.normalize_allergens(allergens or [])
    lat, lng = get_city_centroid(db, norm_city)

    user = User(
        id=str(uuid.uuid4()),
        email=norm_email,
        password_hash=hash_password(password),
        is_eval=False,
        created_at=now_utc(),
    )
    db.add(user)
    db.flush()

    profile = Profile(
        user_id=user.id,
        address=policy.sanitize_name(address, 500),
        city=norm_city,
        lat=lat,
        lng=lng,
        diet=norm_diet,
        allergens_json=norm_allergens,
        default_budget=default_budget,
    )
    db.add(profile)
    db.commit()
    db.refresh(user)
    return user


def authenticate_user(db: Session, email: str, password: str) -> User | None:
    norm_email = email.strip().lower()
    user = db.execute(select(User).where(User.email == norm_email)).scalar_one_or_none()
    if user is None or user.is_eval:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def issue_token(
    db: Session,
    user: User,
    *,
    label: str = "default",
    is_session: bool = False,
    ttl_days: int | None = None,
    ttl_hours: int | None = None,
) -> tuple[str, ApiToken]:
    settings = get_settings()
    raw = generate_token(32)
    current = now_utc()
    if ttl_hours is not None:
        expires = current + timedelta(hours=ttl_hours)
    else:
        days = ttl_days if ttl_days is not None else (settings.session_ttl_days if is_session else settings.token_ttl_days)
        expires = current + timedelta(days=days)

    row = ApiToken(
        id=str(uuid.uuid4()),
        user_id=user.id,
        label=label,
        token_sha256=hash_token(raw),
        is_session=is_session,
        created_at=current,
        expires_at=expires,
        revoked_at=None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return raw, row


def resolve_user_by_token(db: Session, raw_token: str | None) -> User | None:
    if not raw_token:
        return None
    digest = hash_token(raw_token.strip())
    row = db.execute(select(ApiToken).where(ApiToken.token_sha256 == digest)).scalar_one_or_none()
    if row is None:
        return None
    if row.revoked_at is not None:
        return None
    if ensure_utc(row.expires_at) < now_utc():
        return None
    return db.get(User, row.user_id)


def revoke_token(db: Session, user: User, token_id: str) -> bool:
    row = db.execute(
        select(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == user.id)
    ).scalar_one_or_none()
    if row is None:
        return False
    row.revoked_at = now_utc()
    db.commit()
    return True


def revoke_raw_token(db: Session, raw_token: str) -> None:
    digest = hash_token(raw_token.strip())
    row = db.execute(select(ApiToken).where(ApiToken.token_sha256 == digest)).scalar_one_or_none()
    if row is not None and row.revoked_at is None:
        row.revoked_at = now_utc()
        db.commit()


def create_eval_user_and_token(
    db: Session,
    *,
    diet: str,
    allergens: list[str],
    city: str,
    budget: int | None = None,
) -> tuple[User, str]:
    try:
        norm_city = policy.validate_city(city)
        norm_diet = policy.normalize_diet(diet)
    except ValueError as exc:
        raise errors.CommerceError(errors.VALIDATION_ERROR, str(exc), status_code=400) from exc
    norm_allergens = policy.normalize_allergens(allergens)
    lat, lng = get_city_centroid(db, norm_city)

    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"eval-{uid}@twiggy.local",
        password_hash=None,
        is_eval=True,
        created_at=now_utc(),
    )
    db.add(user)
    db.flush()

    profile = Profile(
        user_id=user.id,
        address="",
        city=norm_city,
        lat=lat,
        lng=lng,
        diet=norm_diet,
        allergens_json=norm_allergens,
        default_budget=budget,
    )
    db.add(profile)
    db.commit()

    raw_token, _ = issue_token(db, user, label="eval", is_session=False, ttl_days=1)
    return user, raw_token
