from __future__ import annotations

from datetime import datetime, timedelta

from backend.app.clock import ensure_utc
from backend.app.commerce.models import Order

ORDER_STAGES = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
]

CANCELLABLE_STAGES = {"PLACED", "ACCEPTED"}


def default_stage_timings(eta_minutes: int) -> dict[str, int]:
    """Return cumulative seconds from placed_at for each lifecycle stage transition."""
    total_sec = max(eta_minutes * 60, 600)
    return {
        "PLACED": 0,
        "ACCEPTED": 60,
        "PREPARING": 180,
        "OUT_FOR_DELIVERY": max(300, int(total_sec * 0.55)),
        "DELIVERED": total_sec,
    }


def derive_order_status(order: Order, now_utc: datetime, sim_speed: float = 1.0) -> str:
    if order.cancelled_at is not None or order.status == "CANCELLED":
        return "CANCELLED"
    speed = max(sim_speed, 0.01)
    placed = ensure_utc(order.placed_at)
    elapsed_virtual_sec = (ensure_utc(now_utc) - placed).total_seconds() * speed
    timings = order.stage_timings_json or default_stage_timings(order.eta_minutes)

    current = "PLACED"
    for stage in ORDER_STAGES:
        threshold = float(timings.get(stage, 0))
        if elapsed_virtual_sec >= threshold:
            current = stage
    return current


def can_cancel(status: str) -> bool:
    return status in CANCELLABLE_STAGES


def build_timeline(order: Order, now_utc: datetime, sim_speed: float = 1.0) -> list[dict]:
    speed = max(sim_speed, 0.01)
    placed = ensure_utc(order.placed_at)
    timings = order.stage_timings_json or default_stage_timings(order.eta_minutes)
    current = derive_order_status(order, now_utc, sim_speed)

    if current == "CANCELLED":
        cancelled_at = ensure_utc(order.cancelled_at or now_utc)
        return [
            {"stage": "PLACED", "reached": True, "at": placed.isoformat()},
            {"stage": "CANCELLED", "reached": True, "at": cancelled_at.isoformat()},
        ]

    current_idx = ORDER_STAGES.index(current)
    timeline: list[dict] = []
    for idx, stage in enumerate(ORDER_STAGES):
        offset_real_sec = float(timings.get(stage, 0)) / speed
        stage_at = placed + timedelta(seconds=offset_real_sec)
        timeline.append(
            {
                "stage": stage,
                "reached": idx <= current_idx,
                "at": stage_at.isoformat(),
            }
        )
    return timeline
