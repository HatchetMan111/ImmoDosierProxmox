"""Konfigurierbare Deep-Link-Vorlagen zu Open-Data-/Geoportalen.

Kein Abruf – es werden nur Links generiert, die der Nutzer in *seinem*
Browser öffnet. Damit bleiben Nutzungsbedingungen der Zielportale beim
Nutzer. Vorlagen unterstützen Platzhalter: {address} {zip} {city} {lat} {lon}.
"""
from __future__ import annotations

from app.database import get_setting
from app.models import DossierItem, Object


def _fmt_url(tmpl: str, obj: Object) -> str:
    from urllib.parse import quote_plus

    address = obj.address or " ".join(
        p for p in [obj.street, obj.zip_code, obj.city] if p
    )
    # Werte URL-sicher einsetzen (Leerzeichen -> +, &/Umlaute codiert),
    # damit Straßennamen wie "Müller & Sohn" die URL nicht zerreißen.
    return (
        tmpl.replace("{address}", quote_plus(address or ""))
        .replace("{zip}", quote_plus(obj.zip_code or ""))
        .replace("{city}", quote_plus(obj.city or ""))
        .replace("{lat}", str(obj.lat or ""))
        .replace("{lon}", str(obj.lon or ""))
    )


def enrich_links(session, obj: Object) -> DossierItem:
    templates = get_setting("link_templates", [])
    links = [
        {"name": t.get("name", "Link"), "url": _fmt_url(t.get("url", ""), obj)}
        for t in templates
        if t.get("url")
    ]
    item = DossierItem(
        object_id=obj.id,
        kind="links",
        title="Deep-Links zu Risiko-/Open-Data-Portalen",
        source="Einstellungen (link_templates)",
        payload={"links": links},
    )
    session.add(item)
    return item
