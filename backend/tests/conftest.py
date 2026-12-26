from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from backend.app.clock import IST, reset_clock, set_fixed_clock
from backend.app.db import Base, SessionLocal, configure_database, init_db
from backend.scripts.seed import seed_database


@pytest.fixture(scope="session")
def test_db_url(tmp_path_factory: pytest.TempPathFactory) -> str:
    db_file = tmp_path_factory.mktemp("twiggy_test") / "test.db"
    url = f"sqlite:///{Path(db_file).as_posix()}"
    configure_database(url)
    init_db()
    with SessionLocal() as db:
        seed_database(db)
    return url


@pytest.fixture(autouse=True)
def fixed_daytime_clock():
    # 14:00 IST — daytime restaurants (10:00-23:00) open, is_open=false remain closed
    set_fixed_clock(datetime(2026, 12, 22, 14, 0, 0, tzinfo=IST))
    yield
    reset_clock()


@pytest.fixture()
def db(test_db_url: str):
    with SessionLocal() as session:
        yield session
