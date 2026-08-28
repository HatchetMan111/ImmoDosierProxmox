"""Reine Berechnungen (kein Netz, gut testbar)."""

from __future__ import annotations


def mietrendite_pct(
    kaufpreis: float,
    jahresnettomiete: float,
    kaufnebenkosten_pct: float = 0.0,
) -> float:
    """Brutto-Anfangsrendite in Prozent.

    Rendite = Jahresnettomiete / (Kaufpreis + Nebenkosten) * 100
    """
    if kaufpreis <= 0:
        raise ValueError("Kaufpreis muss > 0 sein")
    invest = kaufpreis * (1 + max(0.0, kaufnebenkosten_pct) / 100.0)
    return round(jahresnettomiete / invest * 100.0, 2)


def brutto_mietmultiplikator(kaufpreis: float, jahresnettomiete: float) -> float:
    """Kaufpreis / Jahresnettomiete (Faktor)."""
    if jahresnettomiete <= 0:
        raise ValueError("Jahresnettomiete muss > 0 sein")
    return round(kaufpreis / jahresnettomiete, 1)


def abweichung_pct(wert: float, referenz: float) -> float:
    """Abweichung von `referenz` in Prozent, z. B. Zuschlag vs. Verkehrswert."""
    if referenz == 0:
        raise ValueError("Referenzwert darf nicht 0 sein")
    return round((wert - referenz) / abs(referenz) * 100.0, 1)


def objekt_rechnung(
    price: float | None,
    rent_monthly: float | None,
    traffic_value: float | None,
    kaufnebenkosten_pct: float = 10.0,
) -> dict:
    """Führt alle möglichen Berechnungen aus; fehlende Werte -> None."""
    result: dict = {}
    jahresmiete = rent_monthly * 12 if rent_monthly else None

    if price and jahresmiete:
        result["kaufnebenkosten_pct"] = kaufnebenkosten_pct
        result["mietrendite_pct"] = mietrendite_pct(
            price, jahresmiete, kaufnebenkosten_pct
        )
        result["mietmultiplikator"] = brutto_mietmultiplikator(price, jahresmiete)
    if price and traffic_value:
        result["preis_vs_verkehrswert_pct"] = abweichung_pct(price, traffic_value)
    result["jahresnettomiete"] = jahresmiete
    return {k: v for k, v in result.items() if v is not None}
