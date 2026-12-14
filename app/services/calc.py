"""Reine Berechnungen (kein Netz, gut testbar)."""

from __future__ import annotations

import re


def parse_de_number(raw, field: str = "Wert") -> float | None:
    """Deutsches Zahlenformat tolerant parsen (Web-Formular + Import).

    Erlaubt u. a.: "280.000" (Tausenderpunkt), "280.000,00", "950,5",
    "12.5" (Punkt als Dezimal von inputmode-Tastaturen), "1 234 567,89",
    sowie echte Zahlen aus JSON. Ambiguitäts-Regeln (deutsche App):
    Punkt/Komma – das letzte Trennzeichen ist das Dezimalzeichen;
    nur Punkt: bei genau 3 Nachziffern Tausenderpunkt, sonst Dezimal;
    nur Komma: Dezimalkomma (mehrere Kommas = Tausender). "" -> None.
    """
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip().replace("\xa0", " ").replace("€", "").replace("EUR", "")
    s = re.sub(r"\s+", "", s)
    if not s:
        return None
    if not re.fullmatch(r"[+-]?[\d.,]+", s):
        raise ValueError(f"Ungültige Zahl für {field}: {raw!r}")
    try:
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):  # DE: 1.234,56
                return float(s.replace(".", "").replace(",", "."))
            return float(s.replace(",", ""))  # EN: 1,234.56
        if "," in s:
            if s.count(",") > 1:  # EN-Tausender: 1,234,567
                return float(s.replace(",", ""))
            return float(s.replace(",", "."))
        if s.count(".") > 1:  # DE-Tausender: 1.234.567
            return float(s.replace(".", ""))
        if "." in s:
            int_part, frac = s.lstrip("+-").split(".")
            if len(frac) == 3 and int_part != "0":  # 280.000 -> Tausender
                return float(s.replace(".", ""))
            return float(s)
        return float(s)
    except ValueError:
        raise ValueError(f"Ungültige Zahl für {field}: {raw!r}") from None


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
    jahresmiete = rent_monthly * 12 if rent_monthly is not None else None

    if price is not None and price > 0 and jahresmiete is not None and jahresmiete > 0:
        result["kaufnebenkosten_pct"] = kaufnebenkosten_pct
        result["mietrendite_pct"] = mietrendite_pct(
            price, jahresmiete, kaufnebenkosten_pct
        )
        result["mietmultiplikator"] = brutto_mietmultiplikator(price, jahresmiete)
    if price is not None and traffic_value:
        result["preis_vs_verkehrswert_pct"] = abweichung_pct(price, traffic_value)
    result["jahresnettomiete"] = jahresmiete
    return {k: v for k, v in result.items() if v is not None}
