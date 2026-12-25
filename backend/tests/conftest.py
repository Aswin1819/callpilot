"""Every test run gets a fresh SQLite database seeded with the fake book of business,
and the offline fake LLM. No network, no API key, no Docker needed."""

import os
import sys
import tempfile
from pathlib import Path

import pytest

_tmp = Path(tempfile.mkdtemp(prefix="callpilot-test-"))
# CI also runs the suite against Postgres by setting TEST_DATABASE_URL.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{(_tmp / 'test.db').as_posix()}"
os.environ["LLM_PROVIDER"] = "fake"
os.environ["RECORDINGS_DIR"] = str(_tmp / "recordings")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def fresh_db():
    from callpilot import db, seed
    from callpilot.config import get_settings

    get_settings.cache_clear()
    db.reset_engine()
    seed.build()
    yield
