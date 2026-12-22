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


@router.get("/orders/{order_id}", response_model=TrackOrderOutput)
def get_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.track_order(db, user, order_id))


@router.post("/orders/{order_id}/cancel", response_model=CancelOrderOutput)
def cancel_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _handle(lambda: service.cancel_order(db, user, order_id))


@router.get("/orders/{order_id}/events")
async def order_events(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Validate ownership immediately
    _handle(lambda: service.track_order(db, user, order_id))

    async def event_stream():
        last_status = None
        for _ in range(120):
            try:
                out = service.track_order(db, user, order_id)
            except errors.CommerceError as exc:
                yield f"event: error\ndata: {json.dumps(exc.to_dict())}\n\n"
                return
            if out.status != last_status:
                yield f"event: order_status\ndata: {out.model_dump_json()}\n\n"
                last_status = out.status
            if out.status in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(2.0)

    return StreamingResponse(event_stream(), media_type="text/event-stream")
