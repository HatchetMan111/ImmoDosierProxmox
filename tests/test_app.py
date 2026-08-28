"""Smoke-Tests der Web-App (FastAPI TestClient, keine Netzaufrufe)."""
from urllib.parse import unquote

from fastapi.testclient import TestClient

from app.main import app

JSON_IMPORT = """
[
  {"titel": "ETW AppTest", "stadt": "München", "preis": "350.000,00",
   "kaltmiete": 950, "verkehrswert": 360000}
]
"""


def test_healthz():
    with TestClient(app) as client:
        resp = client.get("/healthz")
        assert resp.status_code == 200
        body = resp.json()
        assert body["db"] is True
        assert body["status"] == "ok"


def test_dashboard():
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "ImmoDossier" in resp.text


def test_object_create_and_detail():
    with TestClient(app) as client:
        resp = client.post(
            "/objects",
            data={
                "title": "ETW Testlauf 1",
                "city": "Augsburg",
                "price": "280.000",
                "rent_monthly": "820",
            },
            follow_redirects=False,
        )
        assert resp.status_code == 303
        location = resp.headers["location"]
        obj_id = location.split("/objects/", 1)[1].split("?", 1)[0]

        detail = client.get(f"/objects/{obj_id}")
        assert detail.status_code == 200
        assert "ETW Testlauf 1" in detail.text
        assert "Augsburg" in detail.text


def test_object_not_found_redirects():
    with TestClient(app) as client:
        resp = client.get("/objects/999999", follow_redirects=False)
        assert resp.status_code == 303
        assert "nicht gefunden" in unquote(resp.headers["location"])


def test_import_endpoint_creates_object():
    with TestClient(app) as client:
        resp = client.post("/import", data={"payload": JSON_IMPORT},
                           follow_redirects=False)
        assert resp.status_code == 303
        assert "1%20Objekt(e)" in resp.headers["location"] or "Objekt" in resp.headers["location"]

        listing = client.get("/objects")
        assert "ETW AppTest" in listing.text


def test_import_endpoint_invalid_shows_error():
    with TestClient(app) as client:
        resp = client.post("/import", data={"payload": "{{{kein json"},
                           follow_redirects=False)
        assert resp.status_code == 303
        assert "err=" in resp.headers["location"]


def test_zvg_page_and_subscription_flow():
    with TestClient(app) as client:
        resp = client.get("/zvg")
        assert resp.status_code == 200
        assert "ZVG-Monitor" in resp.text

        add = client.post(
            "/zvg/subscriptions",
            data={"kind": "gericht", "value": "Bayern:AG München"},
            follow_redirects=False,
        )
        assert add.status_code == 303
        assert "angelegt" in add.headers["location"]

        duplicate = client.post(
            "/zvg/subscriptions",
            data={"kind": "gericht", "value": "Bayern:AG München"},
            follow_redirects=False,
        )
        assert "bereits" in duplicate.headers["location"]


def test_settings_save_and_reload():
    with TestClient(app) as client:
        resp = client.post(
            "/settings",
            data={
                "notify_urls": "ntfy://example.local/testtopic",
                "crawl_interval_minutes": "45",
                "enrich_enabled": "1",
                "kaufnebenkosten_pct": "12",
                "link_templates": "Hochwasser|https://example/hw",
            },
            follow_redirects=False,
        )
        assert resp.status_code == 303
        assert "msg=" in resp.headers["location"]

        page = client.get("/settings")
        assert "ntfy://example.local/testtopic" in page.text
        assert "45" in page.text

        from app.database import get_setting

        assert get_setting("crawl_interval_minutes") == 45
        assert get_setting("kaufnebenkosten_pct") == 12.0


def test_settings_invalid_interval_shows_error():
    with TestClient(app) as client:
        resp = client.post(
            "/settings",
            data={
                "notify_urls": "",
                "crawl_interval_minutes": "null",
                "kaufnebenkosten_pct": "10",
                "link_templates": "",
            },
            follow_redirects=False,
        )
        assert "Ungültiges Intervall" in unquote(resp.headers["location"])


def test_notify_test_without_channels_reports_error():
    with TestClient(app) as client:
        resp = client.post("/settings/notify/test", follow_redirects=False)
        assert "Test fehlgeschlagen" in unquote(resp.headers["location"])
