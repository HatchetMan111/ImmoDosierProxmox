"""Manueller Import: Nutzer fügt selbst eingefügte Daten ein (JSON/CSV).

KEIN Scraping kommerzieller Portale – hier fließen ausschließlich Daten ein,
die der Nutzer selbst geliefert hat. Für Herkunft und Rechtmäßigkeit ist
allein der Nutzer verantwortlich (siehe LEGAL.md).
"""
from __future__ import annotations

import csv
import io
import json
import logging

from sqlalchemy import select

from app.models import Auction, Import, Object, utcnow

log = logging.getLogger("immoodossier.import")

# akzeptierte Schlüssel (DE + EN) -> Objektfeld
KEY_MAP: dict[str, str] = {
    "titel": "title", "title": "title", "name": "title",
    "adresse": "address", "address": "address", "anschrift": "address",
    "strasse": "street", "straße": "street", "street": "street",
    "plz": "zip_code", "zip": "zip_code", "postcode": "zip_code",
    "stadt": "city", "ort": "city", "city": "city",
    "typ": "property_type", "art": "property_type", "type": "property_type",
    "preis": "price", "kaufpreis": "price", "price": "price",
    "miete": "rent_monthly", "kaltmiete": "rent_monthly",
    "miete_monatlich": "rent_monthly", "rent": "rent_monthly",
    "verkehrswert": "traffic_value", "traffic_value": "traffic_value",
    "aktenzeichen": "aktenzeichen", "az": "aktenzeichen",
    "url": "source_url", "link": "source_url", "source_url": "source_url",
    "notiz": "notes", "notizen": "notes", "notes": "notes",
    "status": "status",
}

NUMERIC_FIELDS = {"price", "rent_monthly", "traffic_value"}


class ImportError_(ValueError):
    """Verständlicher Import-Fehler (vollständige Ursache in message)."""


def _to_float(raw) -> float | None:
    if raw in (None, ""):
        return None
    try:
        return float(str(raw).replace(".", "").replace(",", ".")) if "," in str(raw) else float(raw)
    except (TypeError, ValueError) as exc:
        raise ImportError_(f"Ungültiger Zahlenwert: {raw!r} ({exc})") from exc


def _normalize(record: dict) -> dict:
    out: dict = {}
    for key, value in record.items():
        norm_key = KEY_MAP.get(str(key).strip().lower())
        if norm_key is None:
            continue
        if norm_key in NUMERIC_FIELDS:
            out[norm_key] = _to_float(value)
        else:
            text = str(value).strip() if value is not None else ""
            if text:
                out[norm_key] = text
    if not out.get("title"):
        # Titel aus Adresse/Ort ableiten, damit das Objekt ansprechbar bleibt
        base = out.get("address") or out.get("city") or out.get("street")
        if not base:
            raise ImportError_(
                f"Datensatz ohne erkennbaren Titel/Adresse: Schlüssel waren "
                f"{list(record.keys())} – erwartet mindestens 'titel' oder 'adresse'"
            )
        out["title"] = base
    return out


def parse_payload(text: str) -> tuple[str, list[dict]]:
    """Erkennt JSON oder CSV, liefert (kind, [normalisierte Datensätze])."""
    text = text.strip()
    if not text:
        raise ImportError_("Eingabe ist leer – JSON oder CSV einfügen")

    if text[0] in "[{":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ImportError_(
                f"Ungültiges JSON (Zeile {exc.lineno}, Spalte {exc.colno}): {exc.msg}"
            ) from exc
        records = data if isinstance(data, list) else [data]
    else:
        try:
            dialect = csv.Sniffer().sniff(text[:2048], delimiters=";,\t")
        except csv.Error:
            dialect = csv.excel  # Fallback: Komma
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        if not reader.fieldnames:
            raise ImportError_("CSV ohne Kopfzeile")
        records = list(reader)

    normalized = [_normalize(r) for r in records if r]
    if not normalized:
        raise ImportError_(
            "Kein Datensatz erkannt – erlaubte Schlüssel: "
            + ", ".join(sorted(KEY_MAP))
        )
    kind = "json" if text[0] in "[{" else "csv"
    return kind, normalized


def create_objects_from_import(session, text: str) -> dict:
    """Legt Objekte an; verknüpft Aktenzeichen mit bestehenden ZVG-Einträgen."""
    kind, records = parse_payload(text)
    created_ids: list[int] = []

    for rec in records:
        az = rec.pop("aktenzeichen", None)
        obj = Object(
            title=rec.pop("title", "Ohne Titel"),
            status=rec.pop("status", "importiert"),
            **{k: v for k, v in rec.items() if hasattr(Object, k)},
        )
        session.add(obj)
        session.flush()  # obj.id verfügbar
        created_ids.append(obj.id)

        if az:
            obj.aktenzeichen = az
            auction = session.execute(
                select(Auction).where(Auction.aktenzeichen == az)
            ).scalars().first()
            if auction:
                obj.traffic_value = obj.traffic_value or auction.verkehrswert
                obj.source_url = obj.source_url or auction.source_url
                auction.object_id = obj.id

    imp = Import(kind=kind, created_count=len(created_ids),
                 payload={"ids": created_ids}, created_at=utcnow())
    session.add(imp)
    log.info("Import (%s): %s Objekte angelegt", kind, len(created_ids))
    return {"kind": kind, "created": len(created_ids), "ids": created_ids}
