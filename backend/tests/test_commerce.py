from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth.service import create_eval_user_and_token
from backend.app.clock import IST, set_fixed_clock
from backend.app.commerce import errors, service
from backend.app.commerce.eta import is_open_at
from backend.app.commerce.models import Dish, Restaurant
from backend.app.commerce.schemas import AddToCartInput, PlaceOrderInput


def _find_open_dish(db: Session, city: str = "Bengaluru", *, veg_type: str | None = None, no_allergens: bool = False):
    stmt = (
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == city, Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00")
    )
    if veg_type:
        stmt = stmt.where(Dish.veg_type == veg_type)
    for d in db.execute(stmt).scalars():
        if no_allergens and d.allergens_json:
            continue
        return d
    raise AssertionError("No matching dish found")


def test_seed_counts(db: Session):
    assert db.scalar(select(func.count(Restaurant.id))) == 120
    assert db.scalar(select(func.count(Dish.id))) == 3000


def test_opening_hours_cross_midnight():
    # 18:00-02:00 IST
    assert is_open_at("18:00-02:00", True, datetime(2026, 12, 22, 19, 30, tzinfo=IST)) is True
    assert is_open_at("18:00-02:00", True, datetime(2026, 12, 23, 1, 30, tzinfo=IST)) is True
    assert is_open_at("18:00-02:00", True, datetime(2026, 12, 22, 14, 0, tzinfo=IST)) is False
    assert is_open_at("18:00-02:00", False, datetime(2026, 12, 22, 20, 0, tzinfo=IST)) is False


def test_closed_restaurant_rejected(db: Session):
    user, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    closed_dish = db.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(False))
        .limit(1)
    ).scalar_one()
    with pytest.raises(errors.CommerceError) as exc:
        service.add_to_cart(db, user, AddToCartInput(dish_id=closed_dish.id, quantity=1))
    assert exc.value.code == errors.RESTAURANT_CLOSED


def test_single_restaurant_and_out_of_city(db: Session):
    user, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    d1 = _find_open_dish(db, "Bengaluru")
    d2 = db.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(
            Restaurant.city == "Bengaluru",
            Restaurant.is_open.is_(True),
            Restaurant.open_hours == "10:00-23:00",
            Restaurant.id != d1.restaurant_id,
        )
        .limit(1)
    ).scalar_one()
    mumbai_dish = _find_open_dish(db, "Mumbai")

    service.add_to_cart(db, user, AddToCartInput(dish_id=d1.id, quantity=1))

    with pytest.raises(errors.CommerceError) as exc:
        service.add_to_cart(db, user, AddToCartInput(dish_id=d2.id, quantity=1))
    assert exc.value.code == errors.DIFFERENT_RESTAURANT

    # replace_cart=True succeeds
    cart = service.add_to_cart(db, user, AddToCartInput(dish_id=d2.id, quantity=1, replace_cart=True))
    assert cart.restaurant_id == d2.restaurant_id

    # Out-of-city rejected
    with pytest.raises(errors.CommerceError) as exc:
        service.add_to_cart(db, user, AddToCartInput(dish_id=mumbai_dish.id, quantity=1, replace_cart=True))
    assert exc.value.code == errors.OUT_OF_CITY


def test_confirmation_invariants(db: Session):
    user_a, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    user_b, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    dish = _find_open_dish(db, "Bengaluru")

    service.add_to_cart(db, user_a, AddToCartInput(dish_id=dish.id, quantity=1))
    prev = service.preview_order(db, user_a)

    # Random confirmation ID fails
    with pytest.raises(errors.CommerceError) as exc:
        service.place_order(db, user_a, PlaceOrderInput(confirmation_id="does-not-exist"))
    assert exc.value.code == errors.CONFIRMATION_INVALID

    # Another user cannot use user_a's confirmation ID
    with pytest.raises(errors.CommerceError) as exc:
        service.place_order(db, user_b, PlaceOrderInput(confirmation_id=prev.confirmation_id))
    assert exc.value.code == errors.CONFIRMATION_INVALID

    # Cart changed after preview invalidates confirmation
    service.add_to_cart(db, user_a, AddToCartInput(dish_id=dish.id, quantity=1))
    with pytest.raises(errors.CommerceError) as exc:
        service.place_order(db, user_a, PlaceOrderInput(confirmation_id=prev.confirmation_id))
    assert exc.value.code == errors.CART_CHANGED

    # Expired confirmation fails
    prev2 = service.preview_order(db, user_a)
    set_fixed_clock(datetime(2026, 12, 22, 14, 10, 0, tzinfo=IST))
    with pytest.raises(errors.CommerceError) as exc:
        service.place_order(db, user_a, PlaceOrderInput(confirmation_id=prev2.confirmation_id))
    assert exc.value.code == errors.CONFIRMATION_EXPIRED

    # Valid placement succeeds and reuse fails
    set_fixed_clock(datetime(2026, 12, 22, 14, 0, 0, tzinfo=IST))
    prev3 = service.preview_order(db, user_a)
    placed = service.place_order(db, user_a, PlaceOrderInput(confirmation_id=prev3.confirmation_id))
    assert placed.status == "PLACED"

    with pytest.raises(errors.CommerceError) as exc:
        service.place_order(db, user_a, PlaceOrderInput(confirmation_id=prev3.confirmation_id))
    assert exc.value.code == errors.CONFIRMATION_INVALID


def test_high_value_exact_2000_vs_2001(db: Session):
    """Invariant 4: exactly ₹2,000 passes normally; ₹2,001 requires acknowledged_total."""
    user, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    # Create/modify a test dish temporarily with exact price 1999, 2000, and 2001 and restore after
    dish = _find_open_dish(db, "Bengaluru")
    orig_price = dish.price
    try:
        dish.price = 1999
        db.commit()
        service.add_to_cart(db, user, AddToCartInput(dish_id=dish.id, quantity=1, mode="set"))
        p1999 = service.preview_order(db, user)
        assert p1999.total == 1999
        assert p1999.needs_high_value_ack is False
        placed_1999 = service.place_order(db, user, PlaceOrderInput(confirmation_id=p1999.confirmation_id))
        assert placed_1999.total == 1999

        dish.price = 2000
        db.commit()
        service.add_to_cart(db, user, AddToCartInput(dish_id=dish.id, quantity=1, mode="set"))
        p2000 = service.preview_order(db, user)
        assert p2000.total == 2000
        assert p2000.needs_high_value_ack is False
        placed = service.place_order(db, user, PlaceOrderInput(confirmation_id=p2000.confirmation_id))
        assert placed.total == 2000

        dish.price = 2001
        db.commit()
        service.add_to_cart(db, user, AddToCartInput(dish_id=dish.id, quantity=1, mode="set"))
        p2001 = service.preview_order(db, user)
        assert p2001.total == 2001
        assert p2001.needs_high_value_ack is True

        with pytest.raises(errors.CommerceError) as exc:
            service.place_order(db, user, PlaceOrderInput(confirmation_id=p2001.confirmation_id))
        assert exc.value.code == errors.HIGH_VALUE_ACK_REQUIRED

        placed_hv = service.place_order(
            db,
            user,
            PlaceOrderInput(confirmation_id=p2001.confirmation_id, acknowledged_total=2001),
        )
        assert placed_hv.total == 2001
    finally:
        dish.price = orig_price
        db.commit()


def test_order_lifecycle_and_cancel_window(db: Session):
    user, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    dish = _find_open_dish(db, "Bengaluru")
    service.add_to_cart(db, user, AddToCartInput(dish_id=dish.id, quantity=1))
    prev = service.preview_order(db, user)
    order = service.place_order(db, user, PlaceOrderInput(confirmation_id=prev.confirmation_id))

    # Advance 5 minutes -> PREPARING -> cancel disallowed
    set_fixed_clock(datetime(2026, 12, 22, 14, 5, 0, tzinfo=IST))
    tracked = service.track_order(db, user, order.order_id)
    assert tracked.status == "PREPARING"
    assert tracked.can_cancel is False
    with pytest.raises(errors.CommerceError) as exc:
        service.cancel_order(db, user, order.order_id)
    assert exc.value.code == errors.CANCEL_NOT_ALLOWED

    # Advance 2 hours -> DELIVERED
    set_fixed_clock(datetime(2026, 12, 22, 16, 0, 0, tzinfo=IST))
    assert service.track_order(db, user, order.order_id).status == "DELIVERED"

    # Fresh order can be cancelled while PLACED
    set_fixed_clock(datetime(2026, 12, 22, 14, 0, 0, tzinfo=IST))
    service.add_to_cart(db, user, AddToCartInput(dish_id=dish.id, quantity=1))
    p2 = service.preview_order(db, user)
    o2 = service.place_order(db, user, PlaceOrderInput(confirmation_id=p2.confirmation_id))
    cancelled = service.cancel_order(db, user, o2.order_id)
    assert cancelled.status == "CANCELLED"


def test_search_dedup_and_dish_level_eta(db: Session):
    from backend.app.commerce.schemas import GetMenuInput, SearchRestaurantsInput

    user, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    res = service.search_restaurants(db, user, SearchRestaurantsInput(limit=10))
    assert res.restaurants
    for rest in res.restaurants:
        names = [d.name.strip().lower() for d in rest.matching_dishes]
        assert len(names) == len(set(names)), f"Duplicate dish names in {rest.id}: {names}"
        etas = []
        for d in rest.matching_dishes:
            assert d.eta_minutes is not None
            assert d.eta_minutes >= d.prep_minutes + 1
            etas.append(d.eta_minutes)
        assert rest.eta_minutes == min(etas)

    first_id = res.restaurants[0].id
    menu = service.get_menu(db, user, GetMenuInput(restaurant_id=first_id))
    for d in menu.dishes:
        assert d.eta_minutes is not None
        assert d.eta_minutes >= d.prep_minutes + 1


def test_light_dinner_excludes_desserts(db: Session):
    from backend.app.commerce.schemas import SearchRestaurantsInput

    user, _ = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    res = service.search_restaurants(db, user, SearchRestaurantsInput(query="light dinner", limit=10))
    assert res.restaurants
    for rest in res.restaurants:
        assert rest.cuisine.lower() != "desserts", f"Dinner search returned dessert restaurant {rest.name}"
        for d in rest.matching_dishes:
            assert d.spice_level <= 2, f"Light dinner returned high-spice dish {d.name} ({d.spice_level})"

    # Explicit dessert query still returns desserts
    desserts = service.search_restaurants(db, user, SearchRestaurantsInput(cuisine="Desserts", limit=5))
    assert desserts.restaurants
    assert all(r.cuisine == "Desserts" for r in desserts.restaurants)


def test_profile_update_rechecks_existing_cart(db: Session):
    """Changing profile diet or allergens immediately surfaces conflicts in the existing cart."""
    from backend.app.commerce.schemas import ProfileUpdateInput

    user, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    peanut_dish = next(
        d
        for d in db.execute(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00")
        ).scalars()
        if "peanut" in (d.allergens_json or [])
    )
    service.add_to_cart(db, user, AddToCartInput(dish_id=peanut_dish.id, quantity=1))
    before = service.view_cart(db, user)
    assert not any("conflicts with your updated diet/allergens" in w for w in before.warnings)

    service.update_profile(db, user, ProfileUpdateInput(allergens=["peanut"]))
    after = service.view_cart(db, user)
    assert any("conflicts with your updated diet/allergens" in w for w in after.warnings)
    with pytest.raises(errors.CommerceError) as exc:
        service.preview_order(db, user)
    assert exc.value.code == errors.ALLERGEN_CONFLICT

