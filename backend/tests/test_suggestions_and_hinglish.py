"""Tests for 7.2 (time & weather suggestions) and 7.3 (full Hinglish constraints)."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.app.genie.constraints import extract_constraints, is_clear_no, is_clear_yes
from backend.app.suggestions.context import build_suggestions, get_meal_period


def test_hinglish_constraints_before_and_after_negation():
    c1 = extract_constraints("peanut nahi chahiye, sirf veg")
    assert "peanut" in c1.allergens
    assert c1.diet == "veg"

    c2 = extract_constraints("bina doodh aur moongphali se allergy hai")
    assert "dairy" in c2.allergens

    c3 = extract_constraints("moongfali se allergy hai, jain hoon, 300 ke andar, 30 minute mein")
    assert "peanut" in c3.allergens
    assert c3.diet == "jain"
    assert c3.max_price == 300
    assert c3.max_eta_minutes == 30


def test_hinglish_confirmations_strict():
    assert is_clear_yes("haan") is True
    assert is_clear_yes("haan order kar do") is True
    assert is_clear_no("nahi") is True
    assert is_clear_no("ruko") is True

    # Per 7.3: "ok" and "theek hai" MUST NOT count as yes
    assert is_clear_yes("ok") is False
    assert is_clear_yes("theek hai") is False
    # Partial/modified confirmation MUST NOT count as yes
    assert is_clear_yes("haan, but make it two") is False


def test_suggestions_time_and_weather_deterministic():
    # 2026-12-24 04:00 UTC = 09:30 IST -> breakfast
    dt_breakfast = datetime(2026, 12, 24, 4, 0, tzinfo=timezone.utc)
    assert get_meal_period(dt_breakfast) == "breakfast"
    s_rain = build_suggestions("Bengaluru", now_dt=dt_breakfast, weather={"rain_mm": 2.5, "temp_c": 22})
    assert s_rain["meal_period"] == "breakfast"
    assert "soup" in s_rain["chips"][0].lower()

    # 2026-12-24 14:30 UTC = 20:00 IST -> dinner
    dt_dinner = datetime(2026, 12, 24, 14, 30, tzinfo=timezone.utc)
    assert get_meal_period(dt_dinner) == "dinner"
    s_hot = build_suggestions("Mumbai", now_dt=dt_dinner, weather={"rain_mm": 0.0, "temp_c": 35})
    assert "cold" in s_hot["chips"][1].lower()
