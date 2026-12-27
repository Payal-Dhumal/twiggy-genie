from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy import desc, select, update
from sqlalchemy.orm import Session, selectinload

from backend.app.clock import ensure_utc, now_utc
from backend.app.commerce import errors, policy
from backend.app.commerce.eta import compute_eta_minutes, is_open_at
from backend.app.commerce.lifecycle import (
    build_timeline,
    can_cancel,
    default_stage_timings,
    derive_order_status,
)
from backend.app.commerce.models import (
    Cart,
    CartItem,
    Confirmation,
    Dish,
    Order,
    OrderItem,
    Profile,
    Restaurant,
    User,
)
from backend.app.commerce.schemas import (
    AddToCartInput,
    CancelOrderOutput,
    CartItemOut,
    CartOut,
    DishSummary,
    GetMenuInput,
    GetMenuOutput,
    PlaceOrderInput,
    PlaceOrderOutput,
    PreviewOrderOutput,
    ProfileOut,
    ProfileUpdateInput,
    RestaurantSearchItem,
    SearchRestaurantsInput,
    SearchRestaurantsOutput,
    TimelineEntry,
    TrackOrderOutput,
)
from backend.app.config import get_settings

HIGH_VALUE_THRESHOLD = 2000
CONFIRMATION_TTL_MINUTES = 5


def get_city_centroid(db: Session, city: str) -> tuple[float, float]:
    norm_city = policy.normalize_city(city)
    rows = db.execute(select(Restaurant.lat, Restaurant.lng).where(Restaurant.city == norm_city)).all()
    if not rows:
        # Fallback to Bengaluru center
        return (12.9716, 77.5946)
    avg_lat = sum(r[0] for r in rows) / len(rows)
    avg_lng = sum(r[1] for r in rows) / len(rows)
    return (round(avg_lat, 5), round(avg_lng, 5))


def get_or_create_profile(db: Session, user: User) -> Profile:
    profile = db.get(Profile, user.id)
    if profile is None:
        lat, lng = get_city_centroid(db, "Bengaluru")
        profile = Profile(
            user_id=user.id,
            address="",
            city="Bengaluru",
            lat=lat,
            lng=lng,
            diet="nonveg",
            allergens_json=[],
            default_budget=None,
        )
        db.add(profile)
        db.flush()
    return profile


def get_user_location(db: Session, profile: Profile) -> tuple[float, float, str]:
    city = policy.normalize_city(profile.city)
    if profile.lat is not None and profile.lng is not None:
        lat, lng = profile.lat, profile.lng
    else:
        lat, lng = get_city_centroid(db, city)
    address = profile.address.strip() if profile.address and profile.address.strip() else f"{city} City Center (default)"
    return (lat, lng, address)


def get_or_create_cart(db: Session, user_id: str) -> Cart:
    cart = db.execute(
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.dish), selectinload(Cart.restaurant))
        .where(Cart.user_id == user_id)
    ).scalar_one_or_none()
    if cart is None:
        cart = Cart(
            user_id=user_id,
            restaurant_id=None,
            version=1,
            extra_excluded_allergens_json=[],
            diet_override=None,
            updated_at=now_utc(),
        )
        db.add(cart)
        db.flush()
    return cart


def effective_constraints(
    profile: Profile,
    cart: Cart | None = None,
    *,
    extra_allergens: Iterable[str] | None = None,
    extra_diet: str | None = None,
    veg_only: bool | None = None,
) -> tuple[str, list[str]]:
    diets: list[str | None] = [profile.diet]
    if cart and cart.diet_override:
        diets.append(cart.diet_override)
    if extra_diet:
        diets.append(extra_diet)
    if veg_only:
        diets.append("veg")

    try:
        eff_diet = policy.strictest_diet(*diets)
    except ValueError as exc:
        raise errors.CommerceError(errors.VALIDATION_ERROR, str(exc), status_code=400) from exc

    combined_allergens = list(profile.allergens_json or [])
    if cart and cart.extra_excluded_allergens_json:
        combined_allergens.extend(cart.extra_excluded_allergens_json)
    if extra_allergens:
        combined_allergens.extend(extra_allergens)
    eff_allergens = policy.normalize_allergens(combined_allergens)
    return eff_diet, eff_allergens


def _to_dish_summary(dish: Dish, *, eta_minutes: int | None = None) -> DishSummary:
    return DishSummary(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        name=policy.sanitize_name(dish.name, 120),
        veg_type=dish.veg_type,
        jain_friendly=bool(dish.jain_friendly),
        spice_level=int(dish.spice_level),
        allergens=policy.normalize_allergens(dish.allergens_json or []),
        price=int(dish.price),
        prep_minutes=int(dish.prep_minutes),
        eta_minutes=int(eta_minutes) if eta_minutes is not None else None,
        rating=float(dish.rating),
    )


def get_profile_out(db: Session, user: User) -> ProfileOut:
    profile = get_or_create_profile(db, user)
    return ProfileOut(
        user_id=user.id,
        email=user.email,
        address=profile.address,
        city=profile.city,
        lat=profile.lat,
        lng=profile.lng,
        diet=profile.diet,
        allergens=policy.normalize_allergens(profile.allergens_json or []),
        default_budget=profile.default_budget,
        is_eval=user.is_eval,
    )


def update_profile(db: Session, user: User, payload: ProfileUpdateInput) -> ProfileOut:
    profile = get_or_create_profile(db, user)
    if payload.address is not None:
        profile.address = policy.sanitize_name(payload.address, 500)
    if payload.city is not None:
        try:
            city = policy.validate_city(payload.city)
        except ValueError as exc:
            raise errors.CommerceError(errors.VALIDATION_ERROR, str(exc), status_code=400) from exc
        profile.city = city
        if payload.lat is None or payload.lng is None:
            lat, lng = get_city_centroid(db, city)
            profile.lat = lat
            profile.lng = lng
    if payload.lat is not None:
        profile.lat = payload.lat
    if payload.lng is not None:
        profile.lng = payload.lng
    if payload.diet is not None:
        try:
            profile.diet = policy.normalize_diet(payload.diet)
        except ValueError as exc:
            raise errors.CommerceError(errors.VALIDATION_ERROR, str(exc), status_code=400) from exc
    if payload.allergens is not None:
        profile.allergens_json = policy.normalize_allergens(payload.allergens)
    if payload.default_budget is not None:
        profile.default_budget = payload.default_budget
    db.commit()
    db.refresh(profile)
    return get_profile_out(db, user)


def search_restaurants(db: Session, user: User, params: SearchRestaurantsInput) -> SearchRestaurantsOutput:
    profile = get_or_create_profile(db, user)
    cart = get_or_create_cart(db, user.id)
    eff_diet, eff_allergens = effective_constraints(
        profile,
        cart,
        extra_allergens=params.exclude_allergens,
        extra_diet="jain" if params.jain_only else None,
        veg_only=params.veg_only,
    )
    city = policy.normalize_city(profile.city)
    user_lat, user_lng, _ = get_user_location(db, profile)
    current_dt = now_utc()

    stmt = (
        select(Restaurant)
        .options(selectinload(Restaurant.dishes))
        .where(Restaurant.city == city)
    )
    if params.cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{params.cuisine.strip()}%"))
    if params.min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= params.min_rating)

    restaurants = db.execute(stmt).scalars().all()
    query_text = (params.query or "").strip().lower()
    query_tokens = [tok for tok in query_text.split() if len(tok) > 1]

    # 3.3: Keep light-meal / meal intent as a SOFT ranking preference, never a hard filter.
    # Explicit user requests (like "a spicy light dinner") always win.
    is_light_query = "light" in query_tokens
    generic_meal_tokens = {
        "a", "an", "the", "for", "with", "light", "dinner", "lunch", "breakfast",
        "meal", "meals", "something", "good", "nice", "healthy", "spicy", "mild",
    }
    effective_query_tokens = [tok for tok in query_tokens if tok not in generic_meal_tokens]
    is_generic_meal_only = bool(query_tokens) and not effective_query_tokens

    scored_results: list[tuple[tuple, RestaurantSearchItem]] = []
    for rest in restaurants:
        rest_name_clean = policy.sanitize_name(rest.name, 120)
        rest_open = is_open_at(rest.open_hours, rest.is_open, current_dt)
        if params.open_only and not rest_open:
            continue
        rest_text_match = bool(effective_query_tokens) and (
            query_text in rest_name_clean.lower()
            or query_text in rest.cuisine.lower()
            or all(tok in rest_name_clean.lower() or tok in rest.cuisine.lower() for tok in effective_query_tokens)
        )

        # Evaluate dishes
        matching_dishes: list[tuple[int, Dish, int]] = []
        for dish in rest.dishes:
            if not dish.is_available:
                continue
            pol = policy.check_dish(dish, eff_diet, eff_allergens)
            if not pol.ok:
                continue
            if params.max_price is not None and dish.price > params.max_price:
                continue
            if params.max_spice is not None and dish.spice_level > params.max_spice:
                continue
            if params.min_spice is not None and dish.spice_level < params.min_spice:
                continue
            dish_eta = compute_eta_minutes(dish.prep_minutes, rest.lat, rest.lng, user_lat, user_lng)
            if params.max_eta_minutes is not None and dish_eta > params.max_eta_minutes:
                continue

            score = 0
            dname = dish.name.lower()
            if query_text and not is_generic_meal_only:
                if query_text in dname:
                    score = 3
                elif effective_query_tokens and all(tok in dname for tok in effective_query_tokens):
                    score = 2
                elif effective_query_tokens and any(tok in dname for tok in effective_query_tokens):
                    score = 1
                elif rest_text_match:
                    score = 1
                else:
                    continue
            else:
                if is_light_query:
                    # Soft boost for savory healthy/light cuisines & lower spice, without excluding anything
                    if rest.cuisine.lower() == "desserts":
                        score = 0
                    elif rest.cuisine.lower() in ("healthy", "south indian", "north indian"):
                        score = 3 if dish.spice_level <= 2 else 2
                    else:
                        score = 2 if dish.spice_level <= 2 else 1
                else:
                    score = 1
            matching_dishes.append((score, dish, dish_eta))

        if not matching_dishes:
            continue

        # Sort dishes: best match score, highest rating, lowest price, fastest ETA
        matching_dishes.sort(key=lambda x: (-x[0], -x[1].rating, x[1].price, x[2]))

        # Deduplicate repeated (restaurant_id, dish.name) rows present in dataset (739 duplicates)
        unique_dishes: list[tuple[int, Dish, int]] = []
        seen_names: set[str] = set()
        for entry in matching_dishes:
            key = entry[1].name.strip().lower()
            if key in seen_names:
                continue
            seen_names.add(key)
            unique_dishes.append(entry)

        top_dishes = unique_dishes[:3]
        rep_eta = min(x[2] for x in top_dishes)
        best_score = top_dishes[0][0]

        item = RestaurantSearchItem(
            id=rest.id,
            name=rest_name_clean,
            city=rest.city,
            cuisine=rest.cuisine,
            rating=float(rest.rating),
            price_band=int(rest.price_band),
            open_hours=rest.open_hours,
            is_open=rest_open,
            eta_minutes=rep_eta,
            matching_dishes=[_to_dish_summary(x[1], eta_minutes=x[2]) for x in top_dishes],
        )
        # Rank open restaurants first, then query score, rating, ETA
        sort_key = (0 if rest_open else 1, -best_score, -rest.rating, rep_eta, rest.id)
        scored_results.append((sort_key, item))

    scored_results.sort(key=lambda x: x[0])
    limited = [item for _, item in scored_results[: params.limit]]
    return SearchRestaurantsOutput(
        city=city,
        effective_diet=eff_diet,
        effective_allergens=eff_allergens,
        restaurants=limited,
    )


def get_menu(db: Session, user: User, params: GetMenuInput) -> GetMenuOutput:
    profile = get_or_create_profile(db, user)
    cart = get_or_create_cart(db, user.id)
    eff_diet, eff_allergens = effective_constraints(
        profile,
        cart,
        extra_allergens=params.exclude_allergens,
    )
    rest = db.execute(
        select(Restaurant).options(selectinload(Restaurant.dishes)).where(Restaurant.id == params.restaurant_id)
    ).scalar_one_or_none()
    if rest is None:
        raise errors.CommerceError(errors.NOT_FOUND, f"Restaurant {params.restaurant_id} not found.", status_code=404)

    user_lat, user_lng, _ = get_user_location(db, profile)
    current_dt = now_utc()
    rest_open = is_open_at(rest.open_hours, rest.is_open, current_dt)

    allowed: list[DishSummary] = []
    hidden = 0
    for dish in rest.dishes:
        if not dish.is_available:
            hidden += 1
            continue
        pol = policy.check_dish(dish, eff_diet, eff_allergens)
        if not pol.ok:
            hidden += 1
            continue
        if params.max_price is not None and dish.price > params.max_price:
            hidden += 1
            continue
        if params.max_spice is not None and dish.spice_level > params.max_spice:
            hidden += 1
            continue
        if params.min_spice is not None and dish.spice_level < params.min_spice:
            hidden += 1
            continue
        dish_eta = compute_eta_minutes(dish.prep_minutes, rest.lat, rest.lng, user_lat, user_lng)
        allowed.append(_to_dish_summary(dish, eta_minutes=dish_eta))

    allowed.sort(key=lambda d: (-d.rating, d.price, d.id))
    min_prep = min((d.prep_minutes for d in allowed), default=15)
    eta = min((d.eta_minutes for d in allowed if d.eta_minutes is not None), default=compute_eta_minutes(min_prep, rest.lat, rest.lng, user_lat, user_lng))

    return GetMenuOutput(
        restaurant_id=rest.id,
        restaurant_name=policy.sanitize_name(rest.name, 120),
        city=rest.city,
        cuisine=rest.cuisine,
        rating=float(rest.rating),
        open_hours=rest.open_hours,
        is_open=rest_open,
        eta_minutes=eta,
        effective_diet=eff_diet,
        effective_allergens=eff_allergens,
        dishes=allowed,
        hidden_count=hidden,
    )


def _build_cart_out(db: Session, user: User, profile: Profile, cart: Cart) -> CartOut:
    eff_diet, eff_allergens = effective_constraints(profile, cart)
    user_lat, user_lng, _ = get_user_location(db, profile)

    items_out: list[CartItemOut] = []
    total = 0
    max_prep = 0
    warnings: list[str] = []

    rest = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    rest_name = policy.sanitize_name(rest.name, 120) if rest else None

    for ci in sorted(cart.items, key=lambda x: x.dish_id):
        dish = ci.dish or db.get(Dish, ci.dish_id)
        if dish is None:
            continue
        pol = policy.check_dish(dish, eff_diet, eff_allergens)
        if not pol.ok:
            warnings.append(
                f"{policy.sanitize_name(dish.name, 120)} conflicts with your updated diet/allergens: {pol.reason}"
            )
        line_total = int(dish.price) * int(ci.quantity)
        total += line_total
        max_prep = max(max_prep, int(dish.prep_minutes))
        items_out.append(
            CartItemOut(
                dish_id=dish.id,
                name=policy.sanitize_name(dish.name, 120),
                quantity=int(ci.quantity),
                unit_price=int(dish.price),
                line_total=line_total,
                veg_type=dish.veg_type,
                jain_friendly=bool(dish.jain_friendly),
                allergens=policy.normalize_allergens(dish.allergens_json or []),
                prep_minutes=int(dish.prep_minutes),
            )
        )

    eta = None
    if rest and items_out:
        eta = compute_eta_minutes(max_prep, rest.lat, rest.lng, user_lat, user_lng)
        if not is_open_at(rest.open_hours, rest.is_open, now_utc()):
            warnings.append(f"{rest_name} is currently closed.")

    if profile.default_budget is not None and total > profile.default_budget:
        warnings.append(f"Cart total ₹{total} exceeds your budget of ₹{profile.default_budget}.")
    if total > HIGH_VALUE_THRESHOLD:
        warnings.append(f"High-value order (> ₹{HIGH_VALUE_THRESHOLD}): requires a second explicit acknowledgement.")

    return CartOut(
        restaurant_id=cart.restaurant_id if items_out else None,
        restaurant_name=rest_name if items_out else None,
        version=cart.version,
        items=items_out,
        total=total,
        eta_minutes=eta,
        effective_diet=eff_diet,
        effective_allergens=eff_allergens,
        budget=profile.default_budget,
        warnings=warnings,
    )


def view_cart(db: Session, user: User) -> CartOut:
    profile = get_or_create_profile(db, user)
    cart = get_or_create_cart(db, user.id)
    return _build_cart_out(db, user, profile, cart)


def add_to_cart(db: Session, user: User, params: AddToCartInput) -> CartOut:
    profile = get_or_create_profile(db, user)
    cart = get_or_create_cart(db, user.id)

    # Tighten cart-level constraints monotonically (never loosen)
    eff_diet, eff_allergens = effective_constraints(
        profile,
        cart,
        extra_allergens=params.exclude_allergens,
        extra_diet=params.diet_override,
    )
    if params.exclude_allergens:
        merged = policy.normalize_allergens(
            list(cart.extra_excluded_allergens_json or []) + list(params.exclude_allergens)
        )
        cart.extra_excluded_allergens_json = merged
    if params.diet_override:
        cart.diet_override = policy.strictest_diet(cart.diet_override, params.diet_override)

    dish = db.get(Dish, params.dish_id)
    if dish is None:
        raise errors.CommerceError(errors.NOT_FOUND, f"Dish {params.dish_id} not found.", status_code=404)
    rest = db.get(Restaurant, dish.restaurant_id)
    if rest is None:
        raise errors.CommerceError(errors.NOT_FOUND, f"Restaurant {dish.restaurant_id} not found.", status_code=404)

    # Handle removal via mode="set" and quantity=0
    existing = next((ci for ci in cart.items if ci.dish_id == dish.id), None)
    if params.mode == "set" and params.quantity == 0:
        if existing is not None:
            db.delete(existing)
            cart.items = [ci for ci in cart.items if ci.dish_id != dish.id]
            if not cart.items:
                cart.restaurant_id = None
            cart.version += 1
            cart.updated_at = now_utc()
            db.commit()
        return _build_cart_out(db, user, profile, cart)

    if params.quantity <= 0:
        raise errors.CommerceError(errors.VALIDATION_ERROR, "Quantity must be positive when adding.", status_code=400)

    # Check city match
    user_city = policy.normalize_city(profile.city)
    if policy.normalize_city(rest.city) != user_city:
        raise errors.CommerceError(
            errors.OUT_OF_CITY,
            f"Restaurant {policy.sanitize_name(rest.name)} is in {rest.city}, outside your city ({user_city}).",
            status_code=400,
        )

    # Check restaurant open
    if not is_open_at(rest.open_hours, rest.is_open, now_utc()):
        raise errors.CommerceError(
            errors.RESTAURANT_CLOSED,
            f"Restaurant {policy.sanitize_name(rest.name)} is currently closed.",
            status_code=400,
        )

    if not dish.is_available:
        raise errors.CommerceError(
            errors.NOT_FOUND,
            f"Dish {policy.sanitize_name(dish.name)} is currently unavailable.",
            status_code=400,
        )

    # Policy check (hard server-side guardrail)
    pol = policy.check_dish(dish, eff_diet, eff_allergens)
    if not pol.ok:
        code = pol.code or errors.DIET_CONFLICT
        raise errors.CommerceError(code, pol.reason or "Dish violates your dietary or allergen constraints.", status_code=400)

    # Single restaurant per cart check
    if cart.restaurant_id and cart.items and cart.restaurant_id != rest.id:
        if not params.replace_cart:
            raise errors.CommerceError(
                errors.DIFFERENT_RESTAURANT,
                "Cart already contains items from another restaurant. Pass replace_cart=true to switch.",
                status_code=409,
                details={"current_restaurant_id": cart.restaurant_id, "requested_restaurant_id": rest.id},
            )
        # Clear existing items
        for ci in list(cart.items):
            db.delete(ci)
        cart.items = []
        cart.restaurant_id = rest.id
    elif not cart.restaurant_id:
        cart.restaurant_id = rest.id

    if existing is not None and not (params.replace_cart and cart.restaurant_id != rest.id):
        if params.mode == "set":
            existing.quantity = params.quantity
        else:
            existing.quantity = existing.quantity + params.quantity
    else:
        new_item = CartItem(cart_id=cart.id, dish_id=dish.id, quantity=params.quantity)
        db.add(new_item)
        cart.items.append(new_item)

    cart.version += 1
    cart.updated_at = now_utc()
    db.commit()
    db.refresh(cart)
    return _build_cart_out(db, user, profile, cart)


def clear_cart(db: Session, user: User) -> CartOut:
    profile = get_or_create_profile(db, user)
    cart = get_or_create_cart(db, user.id)
    for ci in list(cart.items):
        db.delete(ci)
    cart.items = []
    cart.restaurant_id = None
    cart.version += 1
    cart.updated_at = now_utc()
    db.commit()
    db.refresh(cart)
    return _build_cart_out(db, user, profile, cart)


def tighten_cart_constraints(
    db: Session,
    user: User,
    *,
    exclude_allergens: Iterable[str] | None = None,
    diet_override: str | None = None,
) -> CartOut:
    """Monotonically tighten session constraints persisted on the user's cart (3.1)."""
    profile = get_or_create_profile(db, user)
    cart = get_or_create_cart(db, user.id)
    if exclude_allergens:
        cart.extra_excluded_allergens_json = policy.normalize_allergens(
            list(cart.extra_excluded_allergens_json or []) + list(exclude_allergens)
        )
    if diet_override:
        cart.diet_override = policy.strictest_diet(cart.diet_override, diet_override)
    cart.updated_at = now_utc()
    db.commit()
    db.refresh(cart)
    return _build_cart_out(db, user, profile, cart)


def preview_order(db: Session, user: User) -> PreviewOrderOutput:
    profile = get_or_create_profile(db, user)
    cart = get_or_create_cart(db, user.id)
    if not cart.items or not cart.restaurant_id:
        raise errors.CommerceError(errors.EMPTY_CART, "Your cart is empty.", status_code=400)

    rest = db.get(Restaurant, cart.restaurant_id)
    if rest is None:
        raise errors.CommerceError(errors.NOT_FOUND, "Restaurant not found.", status_code=404)

    current_dt = now_utc()
    if not is_open_at(rest.open_hours, rest.is_open, current_dt):
        raise errors.CommerceError(
            errors.RESTAURANT_CLOSED,
            f"Restaurant {policy.sanitize_name(rest.name)} is currently closed.",
            status_code=400,
        )

    eff_diet, eff_allergens = effective_constraints(profile, cart)
    for ci in cart.items:
        dish = ci.dish or db.get(Dish, ci.dish_id)
        if dish is None or not dish.is_available:
            raise errors.CommerceError(errors.NOT_FOUND, f"Dish {ci.dish_id} is unavailable.", status_code=400)
        pol = policy.check_dish(dish, eff_diet, eff_allergens)
        if not pol.ok:
            raise errors.CommerceError(pol.code or errors.DIET_CONFLICT, pol.reason or "Policy violation.", status_code=400)

    cart_out = _build_cart_out(db, user, profile, cart)
    _, _, address = get_user_location(db, profile)
    expires_at = current_dt + timedelta(minutes=CONFIRMATION_TTL_MINUTES)
    conf_id = str(uuid.uuid4())
    snapshot = {
        "restaurant_id": rest.id,
        "restaurant_name": policy.sanitize_name(rest.name, 120),
        "address": address,
        "eta_minutes": cart_out.eta_minutes or 30,
        "items": [item.model_dump() for item in cart_out.items],
    }
    conf = Confirmation(
        id=conf_id,
        user_id=user.id,
        cart_version=cart.version,
        snapshot_json=snapshot,
        total=cart_out.total,
        expires_at=expires_at,
        used_at=None,
        created_at=current_dt,
    )
    db.add(conf)
    db.commit()

    return PreviewOrderOutput(
        confirmation_id=conf_id,
        expires_at=expires_at.isoformat(),
        restaurant_id=rest.id,
        restaurant_name=policy.sanitize_name(rest.name, 120),
        items=cart_out.items,
        total=cart_out.total,
        eta_minutes=cart_out.eta_minutes or 30,
        address=address,
        needs_high_value_ack=cart_out.total > HIGH_VALUE_THRESHOLD,
        effective_diet=eff_diet,
        effective_allergens=eff_allergens,
        warnings=cart_out.warnings,
    )


def place_order(db: Session, user: User, params: PlaceOrderInput) -> PlaceOrderOutput:
    """Atomic transaction enforcing every placement invariant (including SQLite concurrency)."""
    current_dt = now_utc()

    # 1. Atomically consume the confirmation ID with a single conditional UPDATE.
    #    SQLite ignores SELECT ... FOR UPDATE, so this guarantees at most one winner.
    res = db.execute(
        update(Confirmation)
        .where(
            Confirmation.id == params.confirmation_id,
            Confirmation.user_id == user.id,
            Confirmation.used_at.is_(None),
            Confirmation.expires_at > current_dt,
        )
        .values(used_at=current_dt)
    )
    if res.rowcount != 1:
        db.rollback()
        existing = db.execute(
            select(Confirmation).where(Confirmation.id == params.confirmation_id)
        ).scalar_one_or_none()
        if existing is None or existing.user_id != user.id:
            raise errors.CommerceError(
                errors.CONFIRMATION_INVALID,
                "Invalid confirmation ID.",
                status_code=400,
            )
        if existing.used_at is not None:
            raise errors.CommerceError(
                errors.CONFIRMATION_INVALID,
                "This confirmation ID has already been used.",
                status_code=400,
            )
        if ensure_utc(existing.expires_at) <= current_dt:
            raise errors.CommerceError(
                errors.CONFIRMATION_EXPIRED,
                "This confirmation ID has expired. Please preview the order again.",
                status_code=400,
            )
        raise errors.CommerceError(
            errors.CONFIRMATION_INVALID,
            "Confirmation ID could not be consumed.",
            status_code=400,
        )

    conf = db.execute(
        select(Confirmation).where(Confirmation.id == params.confirmation_id)
    ).scalar_one()

    try:
        # 2. Check cart version matches
        profile = get_or_create_profile(db, user)
        cart = get_or_create_cart(db, user.id)
        if not cart.items or not cart.restaurant_id:
            raise errors.CommerceError(errors.CART_CHANGED, "Cart is empty or changed since preview.", status_code=409)
        if cart.version != conf.cart_version:
            raise errors.CommerceError(
                errors.CART_CHANGED,
                "Cart was modified after preview. Please preview the order again.",
                status_code=409,
            )

        # 3. Re-check restaurant, availability, policy, and prices
        rest = db.get(Restaurant, cart.restaurant_id)
        if rest is None:
            raise errors.CommerceError(errors.NOT_FOUND, "Restaurant not found.", status_code=404)
        if policy.normalize_city(rest.city) != policy.normalize_city(profile.city):
            raise errors.CommerceError(errors.OUT_OF_CITY, "Restaurant is outside your delivery city.", status_code=400)
        if not is_open_at(rest.open_hours, rest.is_open, current_dt):
            raise errors.CommerceError(
                errors.RESTAURANT_CLOSED,
                f"Restaurant {policy.sanitize_name(rest.name)} is currently closed.",
                status_code=400,
            )

        eff_diet, eff_allergens = effective_constraints(profile, cart)
        recomputed_total = 0
        max_prep = 0
        order_items_data: list[dict] = []
        for ci in cart.items:
            dish = db.get(Dish, ci.dish_id)
            if dish is None or not dish.is_available:
                raise errors.CommerceError(errors.NOT_FOUND, f"Dish {ci.dish_id} is no longer available.", status_code=400)
            pol = policy.check_dish(dish, eff_diet, eff_allergens)
            if not pol.ok:
                raise errors.CommerceError(pol.code or errors.DIET_CONFLICT, pol.reason or "Policy violation.", status_code=400)
            line_total = int(dish.price) * int(ci.quantity)
            recomputed_total += line_total
            max_prep = max(max_prep, int(dish.prep_minutes))
            order_items_data.append(
                {
                    "dish_id": dish.id,
                    "dish_name": policy.sanitize_name(dish.name, 120),
                    "unit_price": int(dish.price),
                    "quantity": int(ci.quantity),
                    "prep_minutes": int(dish.prep_minutes),
                    "veg_type": dish.veg_type,
                    "jain_friendly": bool(dish.jain_friendly),
                    "allergens_json": policy.normalize_allergens(dish.allergens_json or []),
                }
            )

        if recomputed_total != conf.total:
            raise errors.CommerceError(
                errors.CART_CHANGED,
                f"Order total changed from ₹{conf.total} to ₹{recomputed_total}. Please preview again.",
                status_code=409,
            )

        # 4. High-value acknowledgement check (strictly > 2000)
        if recomputed_total > HIGH_VALUE_THRESHOLD:
            if params.acknowledged_total != recomputed_total:
                raise errors.CommerceError(
                    errors.HIGH_VALUE_ACK_REQUIRED,
                    f"Orders above ₹{HIGH_VALUE_THRESHOLD} require acknowledged_total={recomputed_total}.",
                    status_code=400,
                    details={"required_acknowledged_total": recomputed_total},
                )

        # 5. Create order & clear cart (confirmation already marked used_at atomically)
        user_lat, user_lng, address = get_user_location(db, profile)
        eta = compute_eta_minutes(max_prep, rest.lat, rest.lng, user_lat, user_lng)
        order = Order(
            id=str(uuid.uuid4()),
            user_id=user.id,
            restaurant_id=rest.id,
            restaurant_name=policy.sanitize_name(rest.name, 120),
            status="PLACED",
            total=recomputed_total,
            eta_minutes=eta,
            address=address,
            placed_at=current_dt,
            cancelled_at=None,
            stage_timings_json=default_stage_timings(eta),
        )
        db.add(order)
        db.flush()
        for oi in order_items_data:
            db.add(OrderItem(order_id=order.id, **oi))

        for ci in list(cart.items):
            db.delete(ci)
        cart.items = []
        cart.restaurant_id = None
        cart.version += 1
        cart.updated_at = current_dt
        db.commit()
    except Exception:
        db.rollback()
        raise

    return PlaceOrderOutput(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant_name,
        status="PLACED",
        total=order.total,
        eta_minutes=order.eta_minutes,
        address=order.address,
        placed_at=order.placed_at.isoformat(),
    )


def _to_track_order_out(order: Order) -> TrackOrderOutput:
    settings = get_settings()
    current_dt = now_utc()
    status = derive_order_status(order, current_dt, settings.sim_speed)
    timeline = [TimelineEntry(**entry) for entry in build_timeline(order, current_dt, settings.sim_speed)]
    items = [
        CartItemOut(
            dish_id=oi.dish_id,
            name=oi.dish_name,
            quantity=oi.quantity,
            unit_price=oi.unit_price,
            line_total=oi.unit_price * oi.quantity,
            veg_type=oi.veg_type,
            jain_friendly=bool(oi.jain_friendly),
            allergens=list(oi.allergens_json or []),
            prep_minutes=oi.prep_minutes,
        )
        for oi in order.items
    ]
    return TrackOrderOutput(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant_name,
        status=status,
        total=order.total,
        eta_minutes=order.eta_minutes,
        address=order.address,
        placed_at=ensure_utc(order.placed_at).isoformat(),
        cancelled_at=ensure_utc(order.cancelled_at).isoformat() if order.cancelled_at else None,
        can_cancel=can_cancel(status),
        items=items,
        timeline=timeline,
    )


def track_order(db: Session, user: User, order_id: str | None = None) -> TrackOrderOutput:
    stmt = select(Order).options(selectinload(Order.items)).where(Order.user_id == user.id)
    if order_id:
        stmt = stmt.where(Order.id == order_id)
    else:
        stmt = stmt.order_by(desc(Order.placed_at)).limit(1)
    order = db.execute(stmt).scalar_one_or_none()
    if order is None:
        raise errors.CommerceError(errors.NOT_FOUND, "Order not found.", status_code=404)
    return _to_track_order_out(order)


def list_orders(db: Session, user: User, limit: int = 20) -> list[TrackOrderOutput]:
    orders = (
        db.execute(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == user.id)
            .order_by(desc(Order.placed_at))
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return [_to_track_order_out(o) for o in orders]


def cancel_order(db: Session, user: User, order_id: str) -> CancelOrderOutput:
    order = db.execute(
        select(Order).where(Order.id == order_id, Order.user_id == user.id).with_for_update()
    ).scalar_one_or_none()
    if order is None:
        raise errors.CommerceError(errors.NOT_FOUND, "Order not found.", status_code=404)

    settings = get_settings()
    current_dt = now_utc()
    status = derive_order_status(order, current_dt, settings.sim_speed)
    if not can_cancel(status):
        raise errors.CommerceError(
            errors.CANCEL_NOT_ALLOWED,
            f"Order cannot be cancelled once it is {status}.",
            status_code=409,
        )

    order.status = "CANCELLED"
    order.cancelled_at = current_dt
    db.commit()
    return CancelOrderOutput(
        order_id=order.id,
        status="CANCELLED",
        cancelled_at=current_dt.isoformat(),
    )


def get_usual_order(db: Session, user: User) -> dict:
    """3.6: Deterministically compute 'Your usual' from the orders table.

    Finds the restaurant with the most repeated orders (>= 2 non-cancelled orders)
    and returns its most frequently ordered dishes checked against current policy
    and opening hours.
    """
    from collections import Counter

    orders = (
        db.execute(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == user.id, Order.status != "CANCELLED")
            .order_by(desc(Order.placed_at))
        )
        .scalars()
        .all()
    )
    rest_counts: Counter[str] = Counter(o.restaurant_id for o in orders)
    eligible = [(rid, cnt) for rid, cnt in rest_counts.most_common() if cnt >= 2]
    if not eligible:
        return {"found": False, "reason": "You need at least 2 past orders from the same restaurant for a usual order.", "items": [], "blocked": []}

    top_rid, order_count = eligible[0]
    rest = db.get(Restaurant, top_rid)
    if rest is None:
        return {"found": False, "reason": "Your usual restaurant is no longer available.", "items": [], "blocked": []}

    current_dt = now_utc()
    rest_open = is_open_at(rest.open_hours, rest.is_open, current_dt)
    item_counts: Counter[str] = Counter()
    for o in orders:
        if o.restaurant_id == top_rid:
            for oi in o.items:
                item_counts[oi.dish_id] += 1

    profile = get_or_create_profile(db, user)
    cart = get_or_create_cart(db, user.id)
    eff_diet, eff_allergens = effective_constraints(profile, cart)

    allowed_items: list[dict] = []
    blocked_items: list[dict] = []
    for dish_id, freq in item_counts.most_common(5):
        dish = db.get(Dish, dish_id)
        if dish is None or not dish.is_available:
            blocked_items.append({"dish_id": dish_id, "name": dish_id, "reason": "Dish is currently unavailable."})
            continue
        pol = policy.check_dish(dish, eff_diet, eff_allergens)
        if not pol.ok:
            blocked_items.append({"dish_id": dish.id, "name": policy.sanitize_name(dish.name, 120), "reason": pol.reason or pol.code or "Blocked by constraints."})
            continue
        allowed_items.append(
            {
                "dish_id": dish.id,
                "name": policy.sanitize_name(dish.name, 120),
                "price": int(dish.price),
                "veg_type": dish.veg_type,
                "order_count": freq,
            }
        )

    return {
        "found": True,
        "restaurant_id": rest.id,
        "restaurant_name": policy.sanitize_name(rest.name, 120),
        "order_count": order_count,
        "is_open": rest_open,
        "open_hours": rest.open_hours,
        "items": allowed_items,
        "blocked": blocked_items,
    }
