"""Tests der reinen Berechnungen."""
import pytest

from app.services.calc import (
    abweichung_pct,
    brutto_mietmultiplikator,
    mietrendite_pct,
    objekt_rechnung,
)


def test_mietrendite_basic():
    # 12.000 € Jahresnettomiete auf 300.000 € Kaufpreis, 10 % Nebenkosten
    assert mietrendite_pct(300_000, 12_000, 10.0) == 3.64


def test_mietrendite_ohne_nebenkosten():
    assert mietrendite_pct(300_000, 12_000, 0.0) == 4.0


def test_mietrendite_ungueltiger_kaufpreis():
    with pytest.raises(ValueError):
        mietrendite_pct(0, 12_000)


def test_mietmultiplikator():
    assert brutto_mietmultiplikator(300_000, 12_000) == 25.0


def test_abweichung_zuschlag_unter_verkehrswert():
    # Zuschlag 280.000 € bei Verkehrswert 350.000 € -> -20 %
    assert abweichung_pct(280_000, 350_000) == -20.0


def test_objekt_rechnung_vollständig():
    result = objekt_rechnung(price=300_000, rent_monthly=1_000, traffic_value=350_000)
    assert result["jahresnettomiete"] == 12_000
    assert result["mietrendite_pct"] == 3.64
    assert result["mietmultiplikator"] == 25.0
    assert result["preis_vs_verkehrswert_pct"] == -14.3


def test_objekt_rechnung_unvollständig():
    result = objekt_rechnung(price=None, rent_monthly=None, traffic_value=350_000)
    assert result == {}


def test_parse_de_number_formate():
    from app.services.calc import parse_de_number

    assert parse_de_number("280.000") == 280000.0
    assert parse_de_number("280.000,00") == 280000.0
    assert parse_de_number("950,50") == 950.5
    assert parse_de_number("12.5") == 12.5  # Punkt von Tastatur = Dezimal
    assert parse_de_number("1.234.567,89") == 1234567.89
    assert parse_de_number("1,234,567.89") == 1234567.89  # EN-Format
    assert parse_de_number(" 350 000 € ") == 350000.0
    assert parse_de_number("") is None
    assert parse_de_number(None) is None
    assert parse_de_number(950) == 950.0
    with pytest.raises(ValueError):
        parse_de_number("abc")
    with pytest.raises(ValueError):
        parse_de_number("12a34")
