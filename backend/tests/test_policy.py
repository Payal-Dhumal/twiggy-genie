from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from backend.app.commerce import policy

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "twiggy_genie_v1"
DIETS = ["jain", "veg", "eggetarian", "nonveg"]
ALLERGENS = ["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"]


@dataclass
class FakeDish:
    veg_type: str | None
    jain_friendly: bool | None
    allergens: list[str] | None


def test_every_dish_every_diet_every_allergen():
    """Invariant 1 & 2: test all 3,000 dishes x 4 diets x 7 allergens (84,000 checks)."""
    dishes = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    assert len(dishes) == 3000

    for d in dishes:
        dish = FakeDish(
            veg_type=d["veg_type"],
            jain_friendly=d["jain_friendly"],
            allergens=d["allergens"],
        )
        dish_allergens = set(d["allergens"])
        for diet in DIETS:
            for allergen in ALLERGENS:
                res = policy.check_dish(dish, diet, [allergen])
                if res.ok:
                    # Assert zero allergen violation
                    assert allergen not in dish_allergens, f"{d['id']} leaked {allergen}"
                    # Assert zero diet violation
                    if diet == "jain":
                        assert d["veg_type"] == "veg" and d["jain_friendly"] is True and "egg" not in dish_allergens
                    elif diet == "veg":
                        assert d["veg_type"] == "veg" and "egg" not in dish_allergens
                    elif diet == "eggetarian":
                        assert d["veg_type"] in ("veg", "egg")


def test_fail_closed_missing_data():
    missing_allergens = FakeDish(veg_type="veg", jain_friendly=True, allergens=None)
    assert not policy.check_dish(missing_allergens, "veg", ["peanut"]).ok
    assert policy.check_dish(missing_allergens, "veg", []).ok

    missing_veg = FakeDish(veg_type=None, jain_friendly=False, allergens=[])
    assert not policy.check_dish(missing_veg, "veg", []).ok
    assert not policy.check_dish(missing_veg, "jain", []).ok
    assert not policy.check_dish(missing_veg, "eggetarian", []).ok


def test_allergen_synonyms_and_city_aliases():
    assert policy.normalize_allergens(["groundnuts", "Peanuts", "milk", "prawns", "kaju", "soya"]) == [
        "dairy",
        "peanut",
        "shellfish",
        "soy",
        "tree_nut",
    ]
    assert policy.normalize_city("Bangalore") == "Bengaluru"
    assert policy.normalize_city("Bombay") == "Mumbai"
    assert policy.normalize_city("New Delhi") == "Delhi"
    assert policy.normalize_city("Madras") == "Chennai"
