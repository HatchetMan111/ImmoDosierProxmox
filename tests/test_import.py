"""Tests des manuellen Imports (JSON/CSV, Nutzer-Daten)."""
import pytest

from app.services.import_portal import ImportError_, create_objects_from_import, parse_payload


@pytest.fixture(autouse=True)
def _clean_db(session):
    """Wipe relevanter Tabellen – Test-DB wird über den ganzen Lauf geteilt."""
    from sqlalchemy import delete

    from app.models import Auction, DossierItem, Import, Object

    session.execute(delete(DossierItem))
    session.execute(delete(Auction))
    session.execute(delete(Import))
    session.execute(delete(Object))
    session.flush()

JSON_INPUT = """
[
  {"titel": "ETW Musterstr 1", "strasse": "Musterstr 1", "plz": "80331",
   "stadt": "München", "typ": "ETW", "preis": "350.000,00", "kaltmiete": 950,
   "aktenzeichen": "17 K 1234/24"}
]
"""

CSV_INPUT = """titel;stadt;preis;kaltmiete
ETW Beispielort;Augsburg;280000;820
"""


def test_parse_payload_json():
    kind, records = parse_payload(JSON_INPUT)
    assert kind == "json"
    assert len(records) == 1
    rec = records[0]
    assert rec["title"] == "ETW Musterstr 1"
    assert rec["price"] == 350000.0
    assert rec["rent_monthly"] == 950
    assert rec["city"] == "München"


def test_parse_payload_csv():
    kind, records = parse_payload(CSV_INPUT)
    assert kind == "csv"
    assert records[0]["price"] == 280000.0
    assert records[0]["rent_monthly"] == 820


def test_parse_payload_leer():
    with pytest.raises(ImportError_):
        parse_payload("   ")


def test_parse_payload_kaputtes_json():
    with pytest.raises(ImportError_) as exc_info:
        parse_payload('[{"titel": "kaputt"')
    assert "Ungültiges JSON" in str(exc_info.value)


def test_parse_payload_unbekannte_nur_schluessel():
    with pytest.raises(ImportError_) as exc_info:
        parse_payload('{"xyz": "unbekannt"}')
    assert "ohne erkennbaren Titel" in str(exc_info.value)


def test_create_objects(session):
    result = create_objects_from_import(session, JSON_INPUT)
    assert result["created"] == 1
    from sqlalchemy import select

    from app.models import Object

    obj = session.execute(select(Object)).scalars().one()
    assert obj.title == "ETW Musterstr 1"
    assert obj.city == "München"
    assert obj.price == 350000.0


def test_create_objects_verknuepft_aktenzeichen(session, auction_factory):
    auction_factory(aktenzeichen="17 K 1234/24", verkehrswert=360000.0)
    result = create_objects_from_import(session, JSON_INPUT)
    from sqlalchemy import select

    from app.models import Auction, Object

    obj = session.execute(select(Object)).scalars().one()
    auc = session.execute(select(Auction)).scalars().one()
    assert obj.traffic_value == 360000.0
    assert auc.object_id == obj.id
