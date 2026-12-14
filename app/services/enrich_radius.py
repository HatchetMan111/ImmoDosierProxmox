"""Umkreis-Analyse via Overpass API (OpenStreetMap).

Zählt POIs im Umkreis (Standard 1000 m): ÖPNV, Schulen, Kitas, Einkauf.
Overpass-Betreiber bitten um moderaten Gebrauch – Rate-Limit über den
globalen Limiter, Abfrage nur bei Bedarf (neues Objekt / manuell).
"""
from __future__ import annotations

import logging

import requests

from app import config
from app.models import DossierItem, Object
from app.services.http import GLOBAL_RATE_LIMITER

log = logging.getLogger("immoodossier.radius")

POI_TAG_FILTERS: dict[str, str] = {
    "ÖPNV-Haltestelle": '["highway"="bus_stop"]',
    "Bahnhof": '["railway"="station"]',
    "Schule": '["amenity"="school"]',
    "Kindergarten": '["amenity"="kindergarten"]',
    "Supermarkt": '["shop"="supermarket"]',
    "Apotheke": '["amenity"="pharmacy"]',
    "Arzt": '["amenity"="doctors"]',
    "Grünfläche/Park": '["leisure"="park"]',
}


def query_pois(lat: float, lon: float, radius_m: int) -> dict[str, int]:
    """Eine einzelne Overpass-Abfrage, die alle Kategorien abdeckt."""
    body = "\n".join(
        f'node(around:{radius_m},{lat},{lon}){selector};'
        for selector in POI_TAG_FILTERS.values()
    )
    query = f"[out:json][timeout:25];\n(\n{body}\n);\nout center 2000;"

    GLOBAL_RATE_LIMITER.wait()  # Overpass-Betreiber um Zurückhaltung bitten
    resp = requests.post(
        config.OVERPASS_URL,
        data={"data": query},
        headers={"User-Agent": config.USER_AGENT},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()

    counts: dict[str, int] = {name: 0 for name in POI_TAG_FILTERS}
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        if tags.get("highway") == "bus_stop":
            counts["ÖPNV-Haltestelle"] += 1
        if tags.get("railway") == "station":
            counts["Bahnhof"] += 1
        if tags.get("amenity") == "school":
            counts["Schule"] += 1
        if tags.get("amenity") == "kindergarten":
            counts["Kindergarten"] += 1
        if tags.get("shop") == "supermarket":
            counts["Supermarkt"] += 1
        if tags.get("amenity") == "pharmacy":
            counts["Apotheke"] += 1
        if tags.get("amenity") == "doctors":
            counts["Arzt"] += 1
        if tags.get("leisure") == "park":
            counts["Grünfläche/Park"] += 1
    return counts


def enrich_radius(session, obj: Object) -> DossierItem:
    if obj.lat is None or obj.lon is None:
        raise RuntimeError(
            "Umkreis-Analyse braucht Koordinaten – erst Geokodierung ausführen"
        )
    counts = query_pois(obj.lat, obj.lon, config.RADIUS_METERS)
    item = DossierItem(
        object_id=obj.id,
        kind="umkreis",
        title=f"Umkreis-Analyse ({config.RADIUS_METERS} m, OSM/Overpass)",
        source=config.OVERPASS_URL,
        payload={
            "radius_m": config.RADIUS_METERS,
            "lat": obj.lat,
            "lon": obj.lon,
            "counts": counts,
            "lizenz": "Daten © OpenStreetMap-Mitwirkende, ODbL",
        },
    )
    session.add(item)
    return item
