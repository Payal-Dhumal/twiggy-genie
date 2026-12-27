from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import get_current_user
from backend.app.commerce import errors, service
from backend.app.commerce.models import User
from backend.app.commerce.schemas import (
    AddToCartInput,
    CancelOrderOutput,
    CartOut,
    GetMenuInput,
    GetMenuOutput,
    PlaceOrderInput,
    PlaceOrderOutput,
    PreviewOrderOutput,
    SearchRestaurantsInput,
    SearchRestaurantsOutput,
    TrackOrderOutput,
)
from backend.app.db import get_db

router = APIRouter(prefix="/api", tags=["commerce"])


def _handle(fn):
    try:
        return fn()
    except errors.CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_dict()) from exc


@router.get("/restaurants", response_model=SearchRestaurantsOutput)
def list_restaurants(
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool | None = None,
    jain_only: bool | None = None,
    max_price: int | None = Query(default=None, ge=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    exclude_allergens: str | None = None,
    limit: int = Query(default=10, ge=1, le=25),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    allergens_list = [a.strip() for a in exclude_allergens.split(",") if a.strip()] if exclude_allergens else None
    params = SearchRestaurantsInput(
        query=query,
        cuisine=cuisine,
        veg_only=veg_only,
        jain_only=jain_only,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        max_spice=max_spice,
        min_spice=min_spice,
        exclude_allergens=allergens_list,
        limit=limit,
    )
    return _handle(lambda: service.search_restaurants(db, user, params))


@router.get("/restaurants/{restaurant_id}/menu", response_model=GetMenuOutput)
def restaurant_menu(
    restaurant_id: str,
    max_price: int | None = Query(default=None, ge=0),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    exclude_allergens: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    allergens_list = [a.strip() for a in exclude_allergens.split(",") if a.strip()] if exclude_allergens else None
    params = GetMenuInput(
        restaurant_id=restaurant_id,
        max_price=max_price,
        max_spice=max_spice,
        min_spice=min_spice,
        exclude_allergens=allergens_list,
    )
    return _handle(lambda: service.get_menu(db, user, params))


@router.get("/cart", response_model=CartOut)
def get_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.view_cart(db, user))


@router.post("/cart/items", response_model=CartOut)
def add_cart_item(
    payload: AddToCartInput,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _handle(lambda: service.add_to_cart(db, user, payload))


@router.delete("/cart", response_model=CartOut)
def empty_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.clear_cart(db, user))


@router.post("/cart/constraints", response_model=CartOut)
def apply_cart_constraints(
    payload: dict,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    allergens = payload.get("exclude_allergens") or []
    diet = payload.get("diet_override")
    return _handle(
        lambda: service.tighten_cart_constraints(
            db,
            user,
            exclude_allergens=allergens if isinstance(allergens, list) else [],
            diet_override=str(diet) if diet else None,
        )
    )


@router.post("/orders/preview", response_model=PreviewOrderOutput)
def create_order_preview(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.preview_order(db, user))


@router.post("/orders", response_model=PlaceOrderOutput)
def create_order(
    payload: PlaceOrderInput,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _handle(lambda: service.place_order(db, user, payload))


@router.get("/orders", response_model=list[TrackOrderOutput])
def get_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.list_orders(db, user))


@router.get("/orders/usual")
def get_usual(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.get_usual_order(db, user))


@router.get("/orders/stream")
async def orders_stream(user: User = Depends(get_current_user)):
    """Bug 4: Push live status updates for all active orders over SSE (no polling).

    Opens a short DB session per tick, closes it BEFORE sleeping, sends heartbeats
    every 15s, and emits `idle` once no orders are active so clients call EventSource.close().
    """
    from backend.app.db import SessionLocal

    user_id = user.id

    async def event_stream():
        last_statuses: dict[str, str] = {}
        seen_ids: set[str] = set()
        ticks_since_event = 0
        for _ in range(360):
            with SessionLocal() as s:
                u = s.get(User, user_id)
                if u is None:
                    yield "event: idle\ndata: {}\n\n"
                    return
                orders = service.list_orders(s, u, limit=15)
                payloads = [o.model_dump() for o in orders]

            active_count = 0
            emitted = False
            for data in payloads:
                oid = data["order_id"]
                status = data["status"]
                is_terminal = status in ("DELIVERED", "CANCELLED")
                if not is_terminal:
                    active_count += 1
                    seen_ids.add(oid)
                if (oid in seen_ids or not is_terminal) and last_statuses.get(oid) != status:
                    yield f"event: order_status\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                    last_statuses[oid] = status
                    emitted = True
                    ticks_since_event = 0

            if active_count == 0:
                yield "event: idle\ndata: {}\n\n"
                return

            if not emitted:
                ticks_since_event += 1
                if ticks_since_event >= 3:
                    yield ": heartbeat\n\n"
                    ticks_since_event = 0

            await asyncio.sleep(2.0)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/orders/{order_id}", response_model=TrackOrderOutput)
def get_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.track_order(db, user, order_id))


@router.post("/orders/{order_id}/cancel", response_model=CancelOrderOutput)
def cancel_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.cancel_order(db, user, order_id))


@router.get("/orders/{order_id}/events")
async def order_events(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from backend.app.db import SessionLocal

    # Validate ownership immediately, then use short sessions per tick (never hold across sleep)
    _handle(lambda: service.track_order(db, user, order_id))
    user_id = user.id

    async def event_stream():
        last_status = None
        for _ in range(120):
            try:
                with SessionLocal() as s:
                    u = s.get(User, user_id)
                    if u is None:
                        return
                    out = service.track_order(s, u, order_id)
            except errors.CommerceError as exc:
                yield f"event: error\ndata: {json.dumps(exc.to_dict())}\n\n"
                return
            if out.status != last_status:
                yield f"event: order_status\ndata: {out.model_dump_json()}\n\n"
                last_status = out.status
            if out.status in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(2.0)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
