"""Test-Konfiguration: Isolation VOR jedem App-Import (Env wird beim Import
gelesen, daher hier ganz oben setzen)."""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="immo-test-")
os.environ["IMMO_DATA_DIR"] = _TMP
os.environ["IMMO_DB_PATH"] = os.path.join(_TMP, "test.db")
os.environ["IMMO_LOG_PATH"] = os.path.join(_TMP, "test.log")
os.environ["IMMO_RESPECT_ROBOTS_TXT"] = "0"
os.environ["IMMO_CRAWL_INTERVAL_MINUTES"] = "60"

import pytest  # noqa: E402


@pytest.fixture
def session():
    """DB-Session pro Test; Änderungen werden zurückgerollt (Isolation)."""
    from app.database import SessionLocal, init_db

    init_db()  # idempotent (create_all) – auch ohne TestClient-Startup
    s = SessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


@pytest.fixture
def auction_factory(session):
    def _make(**kwargs):
        from app.models import Auction

        auc = Auction(**kwargs)
        session.add(auc)
        session.flush()
        return auc

    return _make


@pytest.fixture
def source_factory(session):
    def _make(**kwargs):
        from app.models import Source

        kwargs.setdefault("name", "Testquelle")
        kwargs.setdefault("kind", "http")
        kwargs.setdefault("url", "https://portal.example/suche")
        src = Source(**kwargs)
        session.add(src)
        session.flush()
        return src

    return _make
