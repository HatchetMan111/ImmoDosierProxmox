"""Tests des ZVG-HTML-Parsers (Heuristiken, mit Fixtures aus echter Struktur)."""
from pathlib import Path

import pytest

from app.services.zvg import (
    Announcement,
    ZvgClient,
    _parse_abo_value,
    filter_by_plz,
    parse_announcements,
)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _clean_db(session):
    """Sync-Tests committen (intern eigene Sessions) -> vor jedem Test wischen."""
    from sqlalchemy import delete

    from app.models import AlertLog, Auction, DossierItem, Object, Subscription

    session.execute(delete(AlertLog))
    session.execute(delete(DossierItem))
    session.execute(delete(Auction))
    session.execute(delete(Object))
    session.execute(delete(Subscription))
    session.flush()


def _load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# --- Echte ZVG-Suchergebnis-Struktur (Multi-<tr> pro Bekanntmachung) ------

def test_parse_searchresult_findet_zwei_eintraege():
    anns = parse_announcements(_load("zvg_searchresult.html"), ZvgClient.BASE, bundesland="Bayern")
    assert len(anns) == 2
    az = {a.aktenzeichen for a in anns}
    assert az == {"0804 K 0040/2025", "1540 K 0359/2024"}


def test_parse_searchresult_felder():
    anns = parse_announcements(_load("zvg_searchresult.html"), ZvgClient.BASE, bundesland="Bayern")
    first = next(a for a in anns if a.aktenzeichen == "0804 K 0040/2025")
    # ausgeschriebenes Datum wird normalisiert
    assert first.auction_date == "28.08.2026, 09:30 Uhr"
    assert first.verkehrswert == 55000.0          # "Verkehrswert in € 55.000,00"
    assert "94078 Freyung" in first.address_snippet  # PLZ in Objekt/Lage
    assert first.source_url == ZvgClient.BASE + "index.php?button=showZvg&zvg_id=48914&land_abk=by"
    assert first.bundesland == "Bayern"


def test_parse_searchresult_numerisches_datum_und_eur():
    anns = parse_announcements(_load("zvg_searchresult.html"), ZvgClient.BASE)
    second = next(a for a in anns if a.aktenzeichen == "1540 K 0359/2024")
    assert second.auction_date == "15.09.2026, 09:00 Uhr"
    assert second.verkehrswert == 280000.0


def test_parse_searchresult_detail_link_wins_ueber_anhang():
    """Der Block-Link muss der Aktenzeichen-/Detail-Link sein, nicht der PDF-Link."""
    anns = parse_announcements(_load("zvg_searchresult.html"), ZvgClient.BASE)
    assert all("showZvg" in (a.source_url or "") for a in anns)


# --- Legacy-Struktur (eine <tr> pro Bekanntmachung) -----------------------

def test_parse_announcements_felder_altformat():
    anns = parse_announcements(_load("zvg_sample.html"), "https://zvg.example/bayern.html")
    assert len(anns) == 2
    first = next(a for a in anns if a.aktenzeichen == "17 K 1234/24")
    assert first.court == "AG Musterstadt"
    assert first.auction_date == "15.09.2026, 09:00 Uhr"
    assert first.verkehrswert == 350000.0


def test_parse_announcements_leer_bei_irrelevantem_html():
    assert parse_announcements("<html><body><p>Hallo Welt</p></body></html>", "https://x") == []


def test_parse_az_ohne_nummerpraefix():
    """Manche Landesportale: 'K 0025/2024' statt '12 K 0025/2024' (realer Live-Fall)."""
    html = """
    <table>
      <tr><td>Aktenzeichen <a href="index.php?button=showZvg&zvg_id=8577&land_abk=bw">K 0025/2024</a></td></tr>
      <tr><td>Objekt/Lage Sonstiges, 97993 Beispielort</td></tr>
      <tr><td>Verkehrswert in € 40.000,00</td></tr>
      <tr><td>Termin Montag, 07. September 2026, 08:00 Uhr</td></tr>
    </table>
    """
    anns = parse_announcements(html, "https://www.zvg-portal.de/", bundesland="Baden-Württemberg")
    assert len(anns) == 1
    assert anns[0].aktenzeichen == "K 0025/2024"
    assert anns[0].auction_date == "07.09.2026, 08:00 Uhr"
    assert anns[0].verkehrswert == 40000.0


# --- PLZ-Filter und Abo-Formate -------------------------------------------

def _bayern_muenchen():
    return Announcement(
        aktenzeichen="17 K 1/24",
        address_snippet="Musterstraße 12, 80331 München",
    )


def _bayern_augsburg():
    return Announcement(
        aktenzeichen="2 K 2/24",
        address_snippet="Am Feldrain 3, 86150 Augsburg",
    )


def test_filter_by_plz_treffer_und_wortgrenzen():
    anns = [_bayern_muenchen(), _bayern_augsburg()]
    treffer = filter_by_plz(anns, ["80331"])
    assert [a.aktenzeichen for a in treffer] == ["17 K 1/24"]
    treffer = filter_by_plz(anns, ["80331", "86150"])
    assert len(treffer) == 2
    # 8033 (ohne 1) darf NICHT 80331 treffen (Wortgrenze)
    assert filter_by_plz(anns, ["8033"]) == []


def test_parse_abo_value_formate():
    assert _parse_abo_value("bundesland", "Bayern") == ("Bayern", None, [])
    assert _parse_abo_value("gericht", "Bayern:AG München") == ("Bayern", "AG München", [])
    assert _parse_abo_value("plz", "Bayern:80331, 86150;82319") == (
        "Bayern", None, ["80331", "86150", "82319"],
    )


def test_parse_abo_value_tolerant_ohne_doppelpunkt():
    # "BadenWürttemberg 97993" – der reale Nutzer-Fall
    assert _parse_abo_value("plz", "BadenWürttemberg 97993") == (
        "Baden-Württemberg", None, ["97993"],
    )
    assert _parse_abo_value("plz", "Bayern 80331, 86150") == (
        "Bayern", None, ["80331", "86150"],
    )
    assert _parse_abo_value("gericht", "Bayern, AG München") == (
        "Bayern", "AG München", [],
    )
    assert _parse_abo_value("bundesland", "baden württemberg") == (
        "Baden-Württemberg", None, [],
    )


def test_parse_abo_value_fehler():
    for kind, value in [
        ("gericht", "Bayern"),
        ("plz", "Bayern"),
        ("plz", "Bayern:80x"),
        ("plz", "Hierzland 12345"),          # unbekanntes Bundesland
    ]:
        with pytest.raises(ValueError):
            _parse_abo_value(kind, value)


def test_announcement_key_dedupe():
    a1 = Announcement(aktenzeichen="1 K 1/24", source_url="https://x")
    a2 = Announcement(aktenzeichen="1 K 1/24", source_url="https://x")
    assert a1.key() == a2.key()


# --- Sync mit FakeClient (kein Netz) --------------------------------------

class FakeClient:
    BASE = "https://www.zvg-portal.de/"

    def __init__(self, pages, court=None):
        self.pages = pages
        self.court = court
        self.searches: list[tuple[str, str | None]] = []

    def search(self, land_abk, plz=None):
        self.searches.append((land_abk, plz))
        return self.pages

    def fetch_detail(self, url):  # wird im Crawler bewusst nicht mehr genutzt
        raise AssertionError("Detail-Abrufe sind robots-bedingt deaktiviert")


def _sub_factory(session, **kwargs):
    from app.models import Subscription

    kwargs.setdefault("kind", "plz")
    kwargs.setdefault("value", "Bayern:94078")
    sub = Subscription(**kwargs)
    session.add(sub)
    session.commit()  # sync_subtitle liest in eigener Session -> muss persistieren
    session.flush()
    return sub


def test_sync_plz_abo_legt_auctions_an(session, auction_factory):
    from app.services.zvg import sync_subscription

    sub = _sub_factory(session, kind="plz", value="Bayern:94078")
    client = FakeClient(_load("zvg_searchresult.html"))

    stats = sync_subscription(sub, client=client)
    assert stats["new"] == 2
    assert stats["found"] == 2
    assert client.searches == [("by", "94078")]  # nativer PLZ-Filter im Portal

    from sqlalchemy import select

    from app.models import Auction

    auctions = session.execute(select(Auction)).scalars().all()
    freyung = next(a for a in auctions if "Freyung" in (a.address_snippet or ""))
    assert freyung.verkehrswert == 55000.0
    assert freyung.bundesland == "Bayern"
    assert freyung.source_url.endswith("zvg_id=48914&land_abk=by")


def test_sync_plz_abo_mehrere_plz_ein_suche_pro_plz(session):
    from app.services.zvg import sync_subscription

    sub = _sub_factory(session, kind="plz", value="Bayern:94078,86150")
    client = FakeClient(_load("zvg_searchresult.html"))
    stats = sync_subscription(sub, client=client)
    # zwei Suchen, aber Dedupe über identische Seiten
    assert client.searches == [("by", "94078"), ("by", "86150")]
    assert stats["new"] == 2


def test_sync_gericht_abo_filtert_adresstext(session):
    from app.services.zvg import sync_subscription

    sub = _sub_factory(session, kind="gericht", value="Bayern:AG Freyung")
    client = FakeClient(_load("zvg_searchresult.html"))
    stats = sync_subscription(sub, client=client)
    # Gerichtsname steht nicht in der Liste – Match läuft über den Ort im Text
    assert stats["new"] == 1

    from sqlalchemy import select

    from app.models import Auction

    auctions = session.execute(select(Auction)).scalars().all()
    assert len(auctions) == 1
    assert "Freyung" in auctions[0].address_snippet


def test_sync_gericht_abo_verwirft_nicht_passende(session):
    from app.services.zvg import sync_subscription

    sub = _sub_factory(session, kind="gericht", value="Bayern:AG Nürnberg")
    client = FakeClient(_load("zvg_searchresult.html"))
    stats = sync_subscription(sub, client=client)
    assert stats["new"] == 0

    from sqlalchemy import select

    from app.models import Auction

    assert session.execute(select(Auction)).scalars().all() == []


def test_sync_unbekanntes_bundesland(session):
    import pytest

    from app.services.zvg import sync_subscription

    sub = _sub_factory(session, kind="plz", value="Hierzland:12345")
    with pytest.raises(LookupError):
        sync_subscription(sub, client=FakeClient("<html></html>"))


def test_sync_suche_fehler_wird_am_abo_gespeichert(session):
    """Regression: search()-Fehler muss last_error setzen (UI zeigt sonst 'ok')."""
    from sqlalchemy import select

    from app.models import Subscription
    from app.services.zvg import sync_subscription

    sub = _sub_factory(session, kind="plz", value="Bayern:80331")

    class BrokenClient(FakeClient):
        def search(self, land_abk, plz=None):
            raise ConnectionError("Portal nicht erreichbar")

    with pytest.raises(ConnectionError):
        sync_subscription(sub, client=BrokenClient(""))
    row = session.execute(
        select(Subscription).where(Subscription.id == sub.id)
    ).scalar_one()
    assert row.last_error and "ConnectionError" in row.last_error
    assert row.last_crawled_at is not None


def test_sync_gericht_zaehlt_filtered(session):
    from app.services.zvg import sync_subscription

    sub = _sub_factory(session, kind="gericht", value="Bayern:AG Nürnberg")
    stats = sync_subscription(sub, client=FakeClient(_load("zvg_searchresult.html")))
    assert stats["filtered"] == 2
    assert stats["new"] == 0


def test_parse_auction_date():
    from app.services.zvg import parse_auction_date

    dt = parse_auction_date("28.08.2026, 09:30 Uhr")
    assert (dt.year, dt.month, dt.day, dt.hour, dt.minute) == (2026, 8, 28, 9, 30)
    assert parse_auction_date("28.08.2026") is not None
    assert parse_auction_date("kein Datum") is None
    assert parse_auction_date(None) is None


def test_auction_to_object_fields():
    from app.services.zvg import Announcement, auction_to_object_fields

    ann = Announcement(
        aktenzeichen="17 K 1234/24", verkehrswert=380000.0,
        auction_date="28.08.2026, 09:30 Uhr", court="AG München", bundesland="Bayern",
        address_snippet="Musterstraße 12, 80331 München – Eigentumswohnung, 3 Zimmer",
        source_url="https://www.zvg-portal.de/x",
    )
    f = auction_to_object_fields(ann)
    assert f["zip_code"] == "80331"
    assert f["city"] == "München"
    assert f["street"].startswith("Musterstraße 12")
    assert f["traffic_value"] == 380000.0
    assert f["aktenzeichen"] == "17 K 1234/24"
    assert f["status"] == "offen"
    assert "28.08.2026" in f["notes"]
