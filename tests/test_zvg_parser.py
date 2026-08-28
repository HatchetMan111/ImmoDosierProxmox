"""Tests des ZVG-HTML-Parsers (Heuristiken, mit Fixtures)."""
from pathlib import Path

from app.services.zvg import (
    Announcement,
    _parse_abo_value,
    filter_by_plz,
    parse_announcements,
    parse_state_links,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_announcements_findet_zwei_eintraege():
    anns = parse_announcements(_load("zvg_sample.html"), "https://zvg.example/bayern.html")
    assert len(anns) == 2
    az = {a.aktenzeichen for a in anns}
    assert az == {"17 K 1234/24", "2 K 987/23"}


def test_parse_announcements_felder():
    anns = parse_announcements(_load("zvg_sample.html"), "https://zvg.example/bayern.html")
    first = next(a for a in anns if a.aktenzeichen == "17 K 1234/24")
    assert first.court == "AG Musterstadt"
    assert first.auction_date == "15.09.2026, 09:00 Uhr"
    assert first.verkehrswert == 350000.0
    assert first.source_url == "https://zvg.example/index.php?aktenzeichen=17+K+1234/24"
    assert "Musterstraße" in first.address_snippet


def test_parse_announcements_verkehrswert_mit_dezimalstellen():
    anns = parse_announcements(_load("zvg_sample.html"), "https://zvg.example/bayern.html")
    second = next(a for a in anns if a.aktenzeichen == "2 K 987/23")
    assert second.verkehrswert == 480000.5


def test_parse_announcements_ignoriert_zeilen_ohne_aktenzeichen():
    anns = parse_announcements(_load("zvg_sample.html"), "https://zvg.example/bayern.html")
    assert all("Hinweis" != a.aktenzeichen for a in anns)


def test_parse_announcements_leer_bei_irrelevantem_html():
    assert parse_announcements("<html><body><p>Hallo Welt</p></body></html>", "https://x") == []


def test_parse_state_links():
    html = """
    <html><body>
      <ul>
        <li><a href="/bayern.html">Zwangsversteigerungen Bayern</a></li>
        <li><a href="/hessen/index.php">Zwangsversteigerungen Hessen</a></li>
        <li><a href="/impressum.html">Impressum</a></li>
      </ul>
    </body></html>
    """
    links = parse_state_links(html, "https://zvg.example/")
    names = {l["name"] for l in links}
    assert "Bayern" in names and "Hessen" in names
    bayern = next(l for l in links if l["name"] == "Bayern")
    assert bayern["url"] == "https://zvg.example/bayern.html"


def test_announcement_key_dedupe():
    a1 = Announcement(aktenzeichen="1 K 1/24", source_url="https://x")
    a2 = Announcement(aktenzeichen="1 K 1/24", source_url="https://x")
    assert a1.key() == a2.key()


# --- PLZ-Filter und Abo-Formate ------------------------------------------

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
    import pytest

    for kind, value in [
        ("gericht", "Bayern"),
        ("plz", "Bayern"),
        ("plz", "Bayern:80x"),
        ("plz", "Hierzland 12345"),          # unbekanntes Bundesland
    ]:
        with pytest.raises(ValueError):
            _parse_abo_value(kind, value)
