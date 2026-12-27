from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.clock import now_utc
from backend.app.db import Base


def _new_uuid() -> str:
    return str(uuid.uuid4())


class GenieConversation(Base):
    __tablename__ = "genie_conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="New order chat", nullable=False)
    extra_excluded_allergens_json: Mapped[list[str]] = mapped_column(
        "extra_excluded_allergens", JSON, default=list, nullable=False
    )
    diet_override: Mapped[str | None] = mapped_column(String(32), nullable=True)
    max_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_eta_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pending_confirmation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    pending_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pending_needs_high_value_ack: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pending_high_value_confirmed_once: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    payment_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payment_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payment_summary: Mapped[str | None] = mapped_column(String(120), nullable=True)
    short_term_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)

    messages: Mapped[list[GenieMessage]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="GenieMessage.created_at",
    )


class GenieUserMemory(Base):
    """Persistent long-term memory per user (preferences & recent order habits).

    Never loosens server-enforced profile diet/allergen rules.
    """

    __tablename__ = "genie_user_memory"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    favorite_cuisines_json: Mapped[list[str]] = mapped_column("favorite_cuisines", JSON, default=list, nullable=False)
    favorite_dishes_json: Mapped[list[str]] = mapped_column("favorite_dishes", JSON, default=list, nullable=False)
    spice_preference: Mapped[str | None] = mapped_column(String(24), nullable=True)
    preferred_payment_method: Mapped[str | None] = mapped_column(String(24), nullable=True)
    typical_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes_json: Mapped[list[str]] = mapped_column("notes", JSON, default=list, nullable=False)
    recent_orders_json: Mapped[list[dict]] = mapped_column("recent_orders", JSON, default=list, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)


class SavedCard(Base):
    """Saved payment card metadata (NEVER stores raw PAN or CVV)."""

    __tablename__ = "saved_cards"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    nickname: Mapped[str] = mapped_column(String(80), nullable=False)
    cardholder_name: Mapped[str] = mapped_column(String(120), nullable=False)
    brand: Mapped[str] = mapped_column(String(32), default="Card", nullable=False)
    last4: Mapped[str] = mapped_column(String(4), nullable=False)
    exp_month: Mapped[int] = mapped_column(Integer, nullable=False)
    exp_year: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)


class GenieMessage(Base):
    __tablename__ = "genie_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("genie_conversations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_trace_json: Mapped[list[dict]] = mapped_column("tool_trace", JSON, default=list, nullable=False)
    meta_json: Mapped[dict] = mapped_column("meta", JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)

    conversation: Mapped[GenieConversation] = relationship(back_populates="messages")
