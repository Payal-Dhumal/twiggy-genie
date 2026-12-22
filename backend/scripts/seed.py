"""Seed the database from data/twiggy_genie_v1 JSON files (idempotent)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy.orm import Session

from backend.app.commerce.models import Dish, Restaurant
from backend.app.config import get_settings
from backend.app.db import SessionLocal, init_db


def seed_database(db: Session, data_dir: Path | None = None) -> tuple[int, int]:
    target_dir = data_dir or get_settings().data_dir
    restaurants_path = target_dir / "restaurants.json"
    dishes_path = target_dir / "dishes.json"

    with restaurants_path.open(encoding="utf-8") as f:
        rest_rows = json.load(f)
    with dishes_path.open(encoding="utf-8") as f:
        dish_rows = json.load(f)

    for r in rest_rows:
        db.merge(
            Restaurant(
                id=r["id"],
                name=r["name"],
                city=r["city"],
                cuisine=r["cuisine"],
                description=r.get("description", ""),
                lat=float(r["lat"]),
                lng=float(r["lng"]),
                rating=float(r["rating"]),
                open_hours=r["open_hours"],
                is_open=bool(r["is_open"]),
                price_band=int(r.get("price_band", 2)),
            )
        )
    db.flush()

    for d in dish_rows:
        db.merge(
            Dish(
                id=d["id"],
                restaurant_id=d["restaurant_id"],
                name=d["name"],
                veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                spice_level=int(d["spice_level"]),
                allergens_json=list(d.get("allergens", [])) if d.get("allergens") is not None else None,
                price=int(d["price"]),
                prep_minutes=int(d["prep_minutes"]),
                rating=float(d["rating"]),
                is_available=True,
            )
        )
    db.commit()
    return len(rest_rows), len(dish_rows)


def main() -> None:
    init_db()
    with SessionLocal() as db:
        r_count, d_count = seed_database(db)
    print(f"Seeded {r_count} restaurants and {d_count} dishes.")


if __name__ == "__main__":
    main()
