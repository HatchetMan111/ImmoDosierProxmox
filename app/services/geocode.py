"""Geokodierung via Nominatim (OpenStreetMap).

Nutzungsregeln: max. 1 Anfrage/s, gültiger User-Agent, keine Massenabfragen
– wird durch den globalen Rate-Limiter, eine zusätzliche 1-s-Pause und den
Caching-Charakter (Koordinaten am Objekt) erfüllt. Alternativ kann ein
eigener, lokal laufender Nominatim-Server per IMMO_NOMINATIM_BASE gesetzt
werden (dann bleibt der Abruf komplett im eigenen Netz).
"""
from __future__ import annotations

import logging
import time

import requests

from app import config
from app.models import DossierItem, Object
from app.services.http import GLOBAL_RATE_LIMITER

log = logging.getLogger("immoodossier.geocode")


def geocode_address(address: str) -> dict:
    """Liefert {lat, lon, display_name} oder wirft RuntimeError."""
    from urllib.parse import urlencode

    url = f"{config.NOMINATIM_BASE}/search?" + urlencode(
        {"q": address, "format": "json", "limit": 1, "addressdetails": 0}
    )
    GLOBAL_RATE_LIMITER.wait()
    time.sleep(1.0)  # Nominatim-Policy: max. 1 Anfrage/s
    resp = requests.get(
        url, headers={"User-Agent": config.USER_AGENT}, timeout=config.HTTP_TIMEOUT
    )
    resp.raise_for_status()
    data = resp.json()
    if not data:
        raise RuntimeError(f"Nominatim: keine Treffer für {address!r}")
    hit = data[0]
    return {
        "lat": float(hit["lat"]),
        "lon": float(hit["lon"]),
        "display_name": hit.get("display_name"),
    }


def geocode_object(session, obj: Object, force: bool = False) -> DossierItem:
    """Geokodiert ein Objekt und speichert ein Dossier-Item."""
    address_parts = [obj.street, f"{obj.zip_code or ''} {obj.city or ''}".strip()]
    address = obj.address or ", ".join(p for p in address_parts if p)
    if not address.strip():
        raise RuntimeError("Objekt hat keine Adresse zum Geokodieren")

    if not force and obj.lat is not None and obj.lon is not None:
        payload = {"lat": obj.lat, "lon": obj.lon, "cached": True}
    else:
        result = geocode_address(address)
        obj.lat = result["lat"]
        obj.lon = result["lon"]
        payload = {**result, "cached": False, "query": address}

    item = DossierItem(
        object_id=obj.id,
        kind="geocode",
        title="Geokodierung (Nominatim/OSM)",
        source=config.NOMINATIM_BASE,
        payload=payload,
    )
    session.add(item)
    return item
