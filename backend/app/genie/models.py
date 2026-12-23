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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)

    messages: Mapped[list[GenieMessage]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="GenieMessage.created_at",
    )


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
