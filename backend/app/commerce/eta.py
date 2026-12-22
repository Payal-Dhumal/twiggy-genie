from __future__ import annotations

import math
from datetime import datetime

from backend.app.clock import IST

EARTH_RADIUS_KM = 6371.0
DELIVERY_SPEED_KMH = 20.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    rlat1, rlng1 = math.radians(lat1), math.radians(lng1)
    rlat2, rlng2 = math.radians(lat2), math.radians(lng2)
    dlat = rlat2 - rlat1
    dlng = rlng2 - rlng1
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlng / 2) ** 2
    c = 2 * math.asin(min(1.0, math.sqrt(a)))
    return EARTH_RADIUS_KM * c


def compute_eta_minutes(
    prep_minutes: int,
    rest_lat: float,
    rest_lng: float,
    user_lat: float,
    user_lng: float,
) -> int:
    dist_km = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    travel_min = max(1, math.ceil((dist_km / DELIVERY_SPEED_KMH) * 60.0))
    return int(prep_minutes) + travel_min


def _parse_hhmm(value: str) -> int:
    hour_s, min_s = value.strip().split(":", 1)
    return int(hour_s) * 60 + int(min_s)


def is_open_at(open_hours: str, is_open_flag: bool, dt_utc: datetime) -> bool:
    """Evaluate restaurant open status in Asia/Kolkata, supporting cross-midnight windows."""
    if not is_open_flag:
        return False
    if not open_hours or "-" not in open_hours:
        return False
    start_s, end_s = open_hours.split("-", 1)
    try:
        start_m = _parse_hhmm(start_s)
        end_m = _parse_hhmm(end_s)
    except ValueError:
        return False

    local = dt_utc.astimezone(IST)
    cur_m = local.hour * 60 + local.minute

    if start_m == end_m:
        return True
    if start_m < end_m:
        return start_m <= cur_m < end_m
    # Crosses midnight, e.g. 18:00-02:00
    return cur_m >= start_m or cur_m < end_m
