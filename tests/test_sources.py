"""Tests des Quellen-Moduls (Firecrawl/HTTP-Extraktion, generisch)."""
import pytest

from app.services.sources import (
    extract_listings,
    fetch_firecrawl,
    sync_source,
)

JSONLD_HTML = """
<html><body>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@graph": [
    {"@type": "Organization", "name": "Portal GmbH"},
    {
      "@type": "RealEstateListing",
      "name": "Schöne 3-Zimmer-Wohnung",
      "url": "https://portal.example/immobilie/123",
      "address": {"@type": "PostalAddress", "streetAddress": "Musterweg 5",
                  "postalCode": "86150", "addressLocality": "Augsburg"},
      "offers": {"@type": "Offer", "price": "320000"}
    }
  ]
}
</script>
</body></html>
"""

MARKDOWN = """
# Suchergebnisse

**ETW am Stadtpark**

Preis: 350.000 € · 78 m² · 3 Zi.
Musterstraße 12, 80331 München
[Details ansehen](https://portal.example/expose/456)

Zwischentext ohne Preis bleibt außen vor.

**Haus am See**
Kaufpreis € 480.000,00
Am Ufer 1, 82319 Starnberg
"""


def test_extract_listings_jsonld():
    listings = extract_listings("", JSONLD_HTML, "https://portal.example/suche")
    assert len(listings) == 1
    rec = listings[0]
    assert rec["title"] == "Schöne 3-Zimmer-Wohnung"
    assert rec["zip_code"] == "86150"
    assert rec["city"] == "Augsburg"
    assert rec["price"] == 320000.0
    assert rec["herkunft"] == "json-ld"


def test_extract_listings_markdown_heuristik():
    listings = extract_listings(MARKDOWN, "", "https://portal.example/suche")
    assert len(listings) == 2
    first = listings[0]
    assert first["price"] == 350000.0
    assert first["zip_code"] == "80331"
    assert first["city"] == "München"
    assert first["street"].startswith("Musterstraße 12")
    assert first["source_url"] == "https://portal.example/expose/456"
    second = listings[1]
    assert second["price"] == 480000.0


def test_extract_listings_leer():
    assert extract_listings("nix drin", "<p>keine Listings</p>", "https://x") == []


def test_sync_source_legt_objekte_an(session, source_factory):
    source = source_factory(kind="http", url="https://portal.example/suche")

    def fake_fetcher(url):
        return MARKDOWN, JSONLD_HTML, url

    stats = sync_source(session, source, fetcher=fake_fetcher)
    assert stats["new"] == 3  # 1x JSON-LD + 2x Heuristik
    assert stats["found"] == 3

    from sqlalchemy import select

    from app.models import Object

    objs = session.execute(
        select(Object).where(Object.status == "quelle")  # DB wird über Tests geteilt
    ).scalars().all()
    assert len(objs) == 3
    # JSON-LD-Datensatz hat Stadt/Preis aus strukturierten Daten
    jld = next(o for o in objs if o.city == "Augsburg")
    assert jld.price == 320000.0


def test_sync_source_dedupe(session, source_factory):
    source = source_factory(kind="http", url="https://portal.example/suche")

    def fake_fetcher(url):
        return MARKDOWN, JSONLD_HTML, url

    sync_source(session, source, fetcher=fake_fetcher)
    stats = sync_source(session, source, fetcher=fake_fetcher)
    assert stats["new"] == 0
    assert stats["skipped"] == 3


def test_fetch_firecrawl_ohne_key():
    with pytest.raises(RuntimeError, match="ohne API-Key"):
        fetch_firecrawl("https://x", "")


def test_fetch_firecrawl_fehlermeldung(session, source_factory, monkeypatch):
    import app.services.sources as src_mod

    source = source_factory(kind="firecrawl", url="https://portal.example",
                            api_key="fc-test")

    def fake_post(url, json=None, headers=None, timeout=None):  # noqa: A002
        class Resp:
            def raise_for_status(self): pass
            def json(self): return {"success": False, "error": "bad key"}
        return Resp()

    monkeypatch.setattr(src_mod.requests, "post", fake_post)
    with pytest.raises(RuntimeError, match="bad key"):
        sync_source(session, source)
    # Fehler transparent an der Quelle sichtbar
    assert "bad key" in (source.last_error or "")
