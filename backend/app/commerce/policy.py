"""Pure commerce policy module. Used identically everywhere."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

# Diet strictness ordering (higher = stricter)
DIET_RANK: dict[str, int] = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}

DIET_ALIASES: dict[str, str] = {
    "nonveg": "nonveg",
    "non-veg": "nonveg",
    "non_veg": "nonveg",
    "non veg": "nonveg",
    "non-vegetarian": "nonveg",
    "non vegetarian": "nonveg",
    "everything": "nonveg",
    "any": "nonveg",
    "eggetarian": "eggetarian",
    "egg": "eggetarian",
    "eggitarian": "eggetarian",
    "ovo": "eggetarian",
    "veg": "veg",
    "vegetarian": "veg",
    "pure veg": "veg",
    "pure-veg": "veg",
    "shakahari": "veg",
    "jain": "jain",
    "jain-friendly": "jain",
    "jain_friendly": "jain",
}

ALLERGEN_SYNONYMS: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "moongfali": "peanut",
    "mungfali": "peanut",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "cheese": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "cream": "dairy",
    "curd": "dairy",
    "yogurt": "dairy",
    "yoghurt": "dairy",
    "paneer": "dairy",
    "doodh": "dairy",
    "dudh": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "maida": "gluten",
    "atta": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tofu": "soy",
    "soy sauce": "soy",
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "tree_nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "kaju": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "badam": "tree_nut",
    "nut": "tree_nut",
    "nuts": "tree_nut",
    "egg": "egg",
    "eggs": "egg",
    "anda": "egg",
    "ande": "egg",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "seafood": "shellfish",
    "jhinga": "shellfish",
}

CITY_ALIASES: dict[str, str] = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "bom": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "ncr": "Delhi",
    "del": "Delhi",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "maa": "Chennai",
    "pune": "Pune",
    "poona": "Pune",
    "pnq": "Pune",
}

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")


def sanitize_name(value: str | None, max_len: int = 120) -> str:
    """Strip control characters and clamp length on untrusted catalog strings."""
    if not value:
        return ""
    cleaned = _CONTROL_CHAR_RE.sub(" ", str(value)).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def normalize_diet(diet: str | None) -> str:
    if not diet:
        return "nonveg"
    key = diet.strip().lower()
    if key in DIET_ALIASES:
        return DIET_ALIASES[key]
    raise ValueError(f"Unknown diet: {diet!r}")


def strictest_diet(*diets: str | None) -> str:
    best = "nonveg"
    best_rank = DIET_RANK[best]
    for d in diets:
        if not d:
            continue
        nd = normalize_diet(d)
        rank = DIET_RANK[nd]
        if rank > best_rank:
            best = nd
            best_rank = rank
    return best


def normalize_allergen(allergen: str) -> str:
    key = allergen.strip().lower().replace("-", " ")
    if key in ALLERGEN_SYNONYMS:
        return ALLERGEN_SYNONYMS[key]
    # Also try underscore form
    ukey = key.replace(" ", "_")
    if ukey in ALLERGEN_SYNONYMS:
        return ALLERGEN_SYNONYMS[ukey]
    return ukey


def normalize_allergens(allergens: Iterable[str] | None) -> list[str]:
    if not allergens:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for raw in allergens:
        if not raw or not str(raw).strip():
            continue
        norm = normalize_allergen(str(raw))
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return sorted(result)


SUPPORTED_CITIES: tuple[str, ...] = (
    "Bengaluru",
    "Chennai",
    "Delhi",
    "Hyderabad",
    "Mumbai",
    "Pune",
)


def validate_city(city: str | None) -> str:
    """Validate and canonicalize a city against the 6 supported Twiggy cities."""
    if not city or not str(city).strip():
        raise ValueError(f"City is required. Supported cities: {', '.join(SUPPORTED_CITIES)}.")
    key = str(city).strip().lower()
    if key in CITY_ALIASES:
        return CITY_ALIASES[key]
    raise ValueError(f"Unsupported city: {city!r}. Supported cities: {', '.join(SUPPORTED_CITIES)}.")


def normalize_city(city: str) -> str:
    key = city.strip().lower()
    if key in CITY_ALIASES:
        return CITY_ALIASES[key]
    return city.strip()


class DishPolicyInput(Protocol):
    veg_type: str | None
    jain_friendly: bool | None
    allergens: list[str] | None


@dataclass(frozen=True)
class PolicyResult:
    ok: bool
    code: str | None = None
    reason: str | None = None


def check_dish(
    dish: DishPolicyInput,
    diet: str | None,
    excluded_allergens: Iterable[str] | None = None,
) -> PolicyResult:
    """Single pure policy check. Fails closed on missing diet/allergen data."""
    eff_diet = normalize_diet(diet)
    eff_allergens = set(normalize_allergens(excluded_allergens))

    raw_veg = dish.veg_type
    norm_veg = raw_veg.strip().lower() if isinstance(raw_veg, str) and raw_veg.strip() else None

    raw_allergens = dish.allergens
    if raw_allergens is None:
        if eff_allergens:
            return PolicyResult(
                ok=False,
                code="ALLERGEN_CONFLICT",
                reason="Dish allergen information is missing (fail-closed).",
            )
        dish_allergens: set[str] = set()
    else:
        dish_allergens = set(normalize_allergens(raw_allergens))

    # Diet check (fail-closed when user has a restriction stricter than nonveg)
    if eff_diet == "jain":
        if norm_veg != "veg" or dish.jain_friendly is not True:
            return PolicyResult(
                ok=False,
                code="DIET_CONFLICT",
                reason="Dish is not Jain-friendly vegetarian.",
            )
        if "egg" in dish_allergens:
            return PolicyResult(
                ok=False,
                code="DIET_CONFLICT",
                reason="Dish contains egg and is not allowed for Jain diet.",
            )
    elif eff_diet == "veg":
        if norm_veg != "veg":
            return PolicyResult(
                ok=False,
                code="DIET_CONFLICT",
                reason=f"Dish veg_type is {norm_veg or 'missing'}, not allowed for vegetarian diet.",
            )
        if "egg" in dish_allergens:
            return PolicyResult(
                ok=False,
                code="DIET_CONFLICT",
                reason="Dish contains egg and is not allowed for vegetarian diet.",
            )
    elif eff_diet == "eggetarian":
        if norm_veg not in ("veg", "egg"):
            return PolicyResult(
                ok=False,
                code="DIET_CONFLICT",
                reason=f"Dish veg_type is {norm_veg or 'missing'}, not allowed for eggetarian diet.",
            )

    # Allergen check
    if eff_allergens:
        conflicts = sorted(eff_allergens & dish_allergens)
        if conflicts:
            return PolicyResult(
                ok=False,
                code="ALLERGEN_CONFLICT",
                reason=f"Dish contains excluded allergen(s): {', '.join(conflicts)}.",
            )
        # Extra safeguard: egg allergen vs veg_type == 'egg'
        if "egg" in eff_allergens and norm_veg == "egg":
            return PolicyResult(
                ok=False,
                code="ALLERGEN_CONFLICT",
                reason="Dish is egg-based and user excludes egg.",
            )

    return PolicyResult(ok=True)
