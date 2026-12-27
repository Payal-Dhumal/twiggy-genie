"""Time-of-day (IST) and weather suggestion context (7.2).

Soft ranking / suggestion chips ONLY — never filters, never overrides diet or allergies.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx

IST = timezone(timedelta(hours=5, minutes=30))
CITY_COORDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Pune": (18.5204, 73.8567),
    "Chennai": (13.0827, 80.2707),
    "Kolkata": (22.5726, 88.3639),
}

_weather_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_CACHE_TTL_SEC = 1800.0  # 30 minutes
_FAIL_CACHE_TTL_SEC = 600.0  # 10 minutes backoff on 429 / failure


def get_meal_period(now_dt: datetime | None = None) -> str:
    dt = (now_dt or datetime.now(timezone.utc)).astimezone(IST)
    h = dt.hour
    if 7 <= h <= 11:
        return "breakfast"
    if 12 <= h <= 15:
        return "lunch"
    if 16 <= h <= 18:
        return "snacks"
    if 19 <= h <= 22:
        return "dinner"
    return "late"


def fetch_weather_cached(
    city: str,
    *,
    client: httpx.Client | None = None,
    now_monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any] | None:
    """Fetch current weather from Open-Meteo (1s timeout, 30-min cache, silent skip on failure)."""
    coords = CITY_COORDS.get(city)
    if not coords:
        return None
    ts = now_monotonic()
    cached = _weather_cache.get(city)
    if cached:
        ttl = _CACHE_TTL_SEC if cached[1] is not None else _FAIL_CACHE_TTL_SEC
        if (ts - cached[0]) < ttl:
            return cached[1]

    lat, lng = coords
    url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lng}&current=temperature_2m,rain"
    try:
        if client is not None:
            r = client.get(url, timeout=1.0)
        else:
            with httpx.Client(timeout=1.0) as c:
                r = c.get(url)
        r.raise_for_status()
        cur = (r.json() or {}).get("current") or {}
        data = {
            "temp_c": cur.get("temperature_2m"),
            "rain_mm": cur.get("rain", 0.0),
        }
        _weather_cache[city] = (ts, data)
        return data
    except Exception:
        _weather_cache[city] = (ts, None)
        return None


def build_suggestions(
    city: str,
    *,
    now_dt: datetime | None = None,
    weather: dict[str, Any] | None = None,
) -> dict[str, Any]:
    period = get_meal_period(now_dt)
    chips: list[str] = []
    if period == "breakfast":
        chips = ["Quick breakfast under ₹200", "South Indian tiffin", "My usual"]
    elif period == "lunch":
        chips = ["Quick lunch under ₹300", "Light lunch", "My usual"]
    elif period == "snacks":
        chips = ["Evening snacks under ₹200", "Hot chai & chaat", "My usual"]
    elif period == "dinner":
        chips = ["Spicy under ₹300", "Quick dinner", "My usual"]
    else:
        chips = ["Late-night snack", "Quick bite under ₹300", "My usual"]

    hint = f"Meal time in IST: {period}."
    if weather:
        rain = float(weather.get("rain_mm") or 0.0)
        temp = weather.get("temp_c")
        if rain > 0:
            chips[0] = "Hot soup or snacks"
            hint += " Rainy weather: gently favor soups and hot snacks."
        elif isinstance(temp, (int, float)) and temp >= 32:
            chips[1] = "Cold drinks & light meal"
            hint += f" Hot weather ({temp}°C): gently favor refreshing cold drinks."

    return {
        "city": city,
        "meal_period": period,
        "weather": weather,
        "chips": chips,
        "context_line": hint,
    }
