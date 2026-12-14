"""Enrichment-Orchestrator: reichert ein Objekt mit allen Services an.

Fehlschläge einzelner Schritte werden als Dossier-Item vom Typ 'error'
transparent dokumentiert (vollständige Fehlerkette im Anwendungslog).
"""
from __future__ import annotations

import logging

from app.database import get_setting
from app.models import DossierItem, Object, utcnow
from app.services.calc import objekt_rechnung
from app.services.enrich_links import enrich_links
from app.services.enrich_radius import enrich_radius
from app.services.geocode import geocode_object

log = logging.getLogger("immoodossier.enrich")


def _add_error(session, obj: Object, step: str, exc: Exception) -> None:
    session.add(DossierItem(
        object_id=obj.id,
        kind="error",
        title=f"Schritt '{step}' fehlgeschlagen",
        source=None,
        payload={"step": step, "error": f"{type(exc).__name__}: {exc}"},
        fetched_at=utcnow(),
    ))


def run_enrichment(session, obj: Object, force: bool = False) -> dict:
    """Führt Geocoding -> Umkreis -> Links -> Rechnung aus."""
    summary: dict = {"steps": {}, "errors": 0}

    if not get_setting("enrich_enabled", True) and not force:
        log.info("Enrichment deaktiviert (Einstellungen) – übersprungen")
        summary["skipped"] = True
        return summary

    def step(name: str, fn):
        try:
            fn()
            summary["steps"][name] = "ok"
        except Exception as exc:
            log.exception("Enrichment-Schritt '%s' fehlgeschlagen", name)
            _add_error(session, obj, name, exc)
            summary["steps"][name] = f"Fehler: {exc}"
            summary["errors"] += 1

    step("geocode", lambda: geocode_object(session, obj, force=force))
    if obj.lat is not None and obj.lon is not None:
        step("umkreis", lambda: enrich_radius(session, obj))
    else:
        # Kein zweites Fehler-Dossier-Item für dieselbe Ursache (fehlende
        # Koordinaten) – der Geocode-Fehler oben erklärt es bereits.
        summary["steps"]["umkreis"] = "übersprungen (keine Koordinaten)"
    step("links", lambda: enrich_links(session, obj))

    try:
        payload = objekt_rechnung(
            obj.price,
            obj.rent_monthly,
            obj.traffic_value,
            kaufnebenkosten_pct=float(get_setting("kaufnebenkosten_pct", 10.0)),
        )
        if payload:
            session.add(DossierItem(
                object_id=obj.id,
                kind="calc",
                title="Wirtschaftliche Rechnung",
                source="app.services.calc",
                payload=payload,
            ))
        summary["steps"]["calc"] = "ok"
    except Exception as exc:
        log.exception("Rechnung fehlgeschlagen")
        _add_error(session, obj, "calc", exc)
        summary["steps"]["calc"] = f"Fehler: {exc}"
        summary["errors"] += 1

    return summary
