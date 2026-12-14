"""Smoke-Tests der Web-App (FastAPI TestClient, keine Netzaufrufe)."""
from urllib.parse import unquote_plus as unquote

from fastapi.testclient import TestClient

from app.main import app
from app.database import session_scope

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
                           follow_redirects=True)
        # Kein Redirect mehr: Fehler wird direkt gerendert und der eingegebene
        # Text bleibt erhalten, damit man nur die Stelle korrigieren muss.
        assert resp.status_code == 200
        assert "Import-Fehler" in resp.text
        assert "{{{kein json" in resp.text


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


def test_zvg_plz_subscription_validation():
    with TestClient(app) as client:
        resp = client.post(
            "/zvg/subscriptions",
            data={"kind": "plz", "value": "Bayern:80331,86150"},
            follow_redirects=False,
        )
        assert "angelegt" in unquote(resp.headers["location"])

        bad = client.post(
            "/zvg/subscriptions",
            data={"kind": "plz", "value": "Bayern:80x"},
            follow_redirects=False,
        )
        assert "Ungültige PLZ" in unquote(bad.headers["location"])

        incomplete = client.post(
            "/zvg/subscriptions",
            data={"kind": "gericht", "value": "Bayern"},
            follow_redirects=False,
        )
        assert "unvollständig" in unquote(incomplete.headers["location"])


def test_zvg_subscription_structured_form_fields():
    """Standard-Weg in der Web-UI: Auswahllisten, kein Format-Wissen nötig."""
    with TestClient(app) as client:
        # PLZ-Filter über Dropdown + PLZ-Feld
        resp = client.post(
            "/zvg/subscriptions",
            data={"kind": "plz", "land": "Baden-Württemberg", "plz": "97993, 80331"},
            follow_redirects=False,
        )
        assert "Baden-Württemberg:97993,80331" in unquote(resp.headers["location"])

        # Gericht über Dropdown + Gericht-Feld (anderes Gericht als im
        # früheren Test, damit kein Duplicate entsteht – DB teilt sich)
        resp = client.post(
            "/zvg/subscriptions",
            data={"kind": "gericht", "land": "Bayern", "gericht": "AG Nürnberg"},
            follow_redirects=False,
        )
        assert "Bayern:AG Nürnberg" in unquote(resp.headers["location"])

        # fehlende PLZ -> verständlicher Fehler
        resp = client.post(
            "/zvg/subscriptions",
            data={"kind": "plz", "land": "Bayern", "plz": ""},
            follow_redirects=False,
        )
        assert "mindestens eine PLZ" in unquote(resp.headers["location"])

        # fehlendes Bundesland -> verständlicher Fehler
        resp = client.post(
            "/zvg/subscriptions",
            data={"kind": "plz", "land": "", "plz": "80331"},
            follow_redirects=False,
        )
        assert "Bundesland auswählen" in unquote(resp.headers["location"])

        page = client.get("/zvg")
        assert "PLZ (mehrere mit Komma)" in page.text
        assert "Baden-Württemberg" in page.text  # Dropdown gefüllt


def test_sources_crud_and_validation():
    with TestClient(app) as client:
        # ohne Rechts-Bestätigung abgelehnt
        resp = client.post(
            "/sources",
            data={"name": "Q0", "kind": "http", "url": "https://x.example/s", "confirm": ""},
            follow_redirects=False,
        )
        assert "verantwortlich" in unquote(resp.headers["location"])

        # Firecrawl ohne Key abgelehnt
        resp = client.post(
            "/sources",
            data={"name": "QF", "kind": "firecrawl", "url": "https://x.example/",
                  "api_key": "", "confirm": "1"},
            follow_redirects=False,
        )
        assert "API-Key" in unquote(resp.headers["location"])

        # gültig
        resp = client.post(
            "/sources",
            data={"name": "QuelleA", "kind": "http", "url": "https://x.example/suche",
                  "interval_hours": "2", "confirm": "1"},
            follow_redirects=False,
        )
        assert "angelegt" in unquote(resp.headers["location"])

        # ungültige URL abgelehnt
        resp = client.post(
            "/sources",
            data={"name": "QB", "kind": "http", "url": "ftp://x", "confirm": "1"},
            follow_redirects=False,
        )
        assert "Ungültige URL" in unquote(resp.headers["location"])

        page = client.get("/sources")
        assert "QuelleA" in page.text

        # Delete
        from sqlalchemy import select

        from app.models import Source

        with session_scope() as s:
            src = s.execute(select(Source).where(Source.name == "QuelleA")).scalar_one()
            sid = src.id
        resp = client.post(f"/sources/{sid}/delete", follow_redirects=False)
        assert "entfernt" in unquote(resp.headers["location"])


def test_settings_invalid_interval_saves_nothing():
    """Regression: ungültiges Intervall darf keine halb-gespeicherte DB hinterlassen."""
    from app.database import get_setting

    before = get_setting("notify_urls", [])
    with TestClient(app) as client:
        resp = client.post(
            "/settings",
            data={
                "notify_urls": "ntfy://example.local/darf-nicht-gespeichert-werden",
                "crawl_interval_minutes": "null",
                "kaufnebenkosten_pct": "10",
                "link_templates": "X|https://example/x",
            },
            follow_redirects=False,
        )
        assert "Ungültiges Intervall" in unquote(resp.headers["location"])
    assert get_setting("notify_urls", []) == before


def test_settings_nebenkosten_range():
    with TestClient(app) as client:
        resp = client.post(
            "/settings",
            data={"notify_urls": "", "crawl_interval_minutes": "30",
                  "kaufnebenkosten_pct": "150", "link_templates": ""},
            follow_redirects=False,
        )
        assert "zwischen 0 und 50" in unquote(resp.headers["location"])


def test_default_alert_rule_seeded():
    """Ohne Default-Regel würden nie Alerts erzeugt (Digest leer für immer)."""
    from sqlalchemy import select

    from app.database import session_scope
    from app.models import AlertRule

    with session_scope() as s:
        rule = s.execute(
            select(AlertRule).where(AlertRule.kind == "new_filing")
        ).scalar_one_or_none()
    assert rule is not None
    assert rule.active is True


def test_objects_search_and_eur_format():
    with TestClient(app) as client:
        client.post("/objects", data={"title": "SucheTestETW", "city": "Passau",
                                      "price": "280.000"}, follow_redirects=False)
        found = client.get("/objects?q=Passau")
        assert "SucheTestETW" in found.text
        assert "280.000 €" in found.text  # deutsches Format, kein "280,000"
        assert "280,000" not in found.text
        empty = client.get("/objects?q=gibtesnichtxyz")
        assert "SucheTestETW" not in empty.text


def test_object_negative_price_rejected():
    with TestClient(app) as client:
        resp = client.post("/objects", data={"title": "NegativTest", "price": "-5"},
                           follow_redirects=False)
        assert "negativ" in unquote(resp.headers["location"])


def test_flush_marks_only_sent_batch(monkeypatch):
    """Digest darf nur die im Body versendeten Alerts (max 50) als gesendet markieren."""
    from sqlalchemy import select

    from app.database import session_scope
    from app.models import AlertLog
    from app.services import notify

    with session_scope() as s:
        for i in range(60):
            s.add(AlertLog(message=f"Test-Alert {i}"))
    monkeypatch.setattr(notify, "send", lambda t, b: (True, "ok"))
    sent = notify.flush_alert_queue()
    assert sent == 50
    with session_scope() as s:
        pending = s.execute(
            select(AlertLog).where(AlertLog.sent_at == None)  # noqa: E711
        ).scalars().all()
    assert len(pending) == 10
    # Aufräumen für nachfolgende Tests
    with session_scope() as s:
        for row in s.execute(select(AlertLog)).scalars().all():
            s.delete(row)


def _make_auction(**kw):
    from app.database import session_scope
    from app.models import Auction

    kw.setdefault("aktenzeichen", "99 K 999/26")
    kw.setdefault("verkehrswert", 250000.0)
    kw.setdefault("address_snippet", "Am Feldrain 3, 86150 Augsburg – Reihenhaus")
    kw.setdefault("source_url", "https://www.zvg-portal.de/test99")
    with session_scope() as s:
        a = Auction(**kw)
        s.add(a)
        s.flush()
        return a.id


def test_auction_to_object_flow_and_dedupe():
    aid = _make_auction()
    with TestClient(app) as client:
        resp = client.post(f"/zvg/auctions/{aid}/to-object", follow_redirects=False)
        assert resp.status_code == 303
        loc = unquote(resp.headers["location"])
        assert "übernommen" in loc
        obj_id = loc.split("/objects/", 1)[1].split("?", 1)[0]
        page = client.get(f"/objects/{obj_id}")
        assert "86150" in page.text and "Augsburg" in page.text
        # Vault: Verkehrswert aus der Bekanntmachung
        assert "250.000 €" in page.text
        # Erneuter Klick: kein Duplikat, Weiterleitung auf dasselbe Objekt
        again = client.post(f"/zvg/auctions/{aid}/to-object", follow_redirects=False)
        assert f"/objects/{obj_id}" in again.headers["location"]
        assert "bereits" in unquote(again.headers["location"])


def test_object_edit_and_coord_invalidation():
    with TestClient(app) as client:
        resp = client.post("/objects", data={"title": "EditTest", "city": "Augsburg",
                                             "price": "280.000"},
                           follow_redirects=False)
        obj_id = resp.headers["location"].split("/objects/", 1)[1].split("?", 1)[0]
        from app.database import session_scope
        from app.models import Object

        with session_scope() as s:
            o = s.get(Object, int(obj_id))
            o.lat, o.lon = 48.35, 10.89
        edit = client.post(f"/objects/{obj_id}/edit", data={
            "title": "EditTest Neu", "city": "München", "zip_code": "80331",
            "street": "Hauptstr. 1", "price": "300.000", "status": "interessant",
        }, follow_redirects=False)
        assert "gespeichert" in unquote(edit.headers["location"])
        with session_scope() as s:
            o = s.get(Object, int(obj_id))
            assert o.city == "München"
            assert o.status == "interessant"
            assert o.lat is None and o.lon is None  # Adresse geändert -> Cache verworfen
        bad = client.post(f"/objects/{obj_id}/edit", data={
            "title": "EditTest Neu", "price": "-100"}, follow_redirects=False)
        assert "negativ" in unquote(bad.headers["location"])


def test_objects_export_csv():
    with TestClient(app) as client:
        client.post("/objects", data={"title": "ExportTestObjekt", "city": "Passau",
                                      "price": "199.000"}, follow_redirects=False)
        resp = client.get("/objects/export.csv")
        assert resp.status_code == 200
        assert "ExportTestObjekt" in resp.text
        assert "Kaufpreis" in resp.text
        assert "attachment" in resp.headers["content-disposition"]


def test_enrichment_skips_umkreis_without_coords(session):
    """Ohne Koordinaten nur EIN Fehler-Item (Geocode), Umkreis wird übersprungen."""
    from app.models import DossierItem, Object
    from app.services.enrichment import run_enrichment
    from sqlalchemy import select

    obj = Object(title="OhneAdresse")
    session.add(obj)
    session.flush()
    summary = run_enrichment(session, obj)
    assert summary["steps"]["umkreis"].startswith("übersprungen")
    errors = session.execute(
        select(DossierItem).where(DossierItem.object_id == obj.id, DossierItem.kind == "error")
    ).scalars().all()
    assert len(errors) == 1  # nur Geocode, nicht doppelt


def test_digest_flush_endpoint(monkeypatch):
    from app.database import session_scope
    from app.models import AlertLog
    from app.services import notify

    monkeypatch.setattr(notify, "send", lambda t, b: (True, "ok"))
    with session_scope() as s:
        s.add(AlertLog(message="Flush-Test-Alert"))
    with TestClient(app) as client:
        resp = client.post("/settings/notify/flush", follow_redirects=False)
        assert "Digest versendet" in unquote(resp.headers["location"])
