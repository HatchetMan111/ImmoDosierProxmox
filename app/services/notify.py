"""Benachrichtigungen via Apprise (ntfy, E-Mail/SMTP, u. v. m.).

Die Kanal-URLs (z. B. ntfy://host/topic oder mailto://user:pass@smtp/to)
liegen in der Settings-Tabelle und werden exklusiv vom Nutzer selbst
eingerichtet – alles lokal, kein Drittdienst des Repos.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.database import get_setting, session_scope
from app.models import AlertLog, utcnow

log = logging.getLogger("immoodossier.notify")


def _build_apprise():
    import apprise

    urls = get_setting("notify_urls", [])
    ap = apprise.Apprise()
    added = 0
    for url in urls:
        if url and ap.add(url):
            added += 1
        else:
            log.warning("Ungültige Notify-URL übersprungen: %r", url)
    return ap, added


def send(title: str, body: str) -> tuple[bool, str]:
    """Sendet sofort; liefert (erfolg, beschreibung)."""
    ap, count = _build_apprise()
    if count == 0:
        return False, "Keine gültigen Notify-URLs konfiguriert (Einstellungen)"
    try:
        ok = ap.notify(title=title, body=body)
        detail = "gesendet" if ok else "apprise.notify() meldete Fehlschlag"
        if not ok:
            log.error("Notify fehlgeschlagen: %s | Titel: %s", detail, title)
        return bool(ok), detail
    except Exception as exc:
        log.exception("Notify-Ausnahme (volle Kette im Log)")
        return False, f"{type(exc).__name__}: {exc}"


def queue_alerts_for_new_auctions() -> int:
    """Erzeugt Alert-Einträge für neue ZVG-Funde gemäß aktiver Regeln."""
    from app.models import AlertRule, Auction

    created = 0
    with session_scope() as session:
        rules = session.execute(
            select(AlertRule).where(AlertRule.active == True)  # noqa: E712
        ).scalars().all()
        if not any(r.kind == "new_filing" for r in rules):
            return 0
        auctions = session.execute(
            select(Auction).where(Auction.status == "neu")
        ).scalars().all()
        for auction in auctions:
            exists = session.execute(
                select(AlertLog).where(AlertLog.auction_id == auction.id)
            ).scalars().first()
            if exists:
                continue
            session.add(AlertLog(
                rule_id=next(
                    (r.id for r in rules if r.kind == "new_filing"), None
                ),
                auction_id=auction.id,
                message=(
                    f"Neue Bekanntmachung {auction.aktenzeichen or ''} "
                    f"– {auction.court or (auction.address_snippet or '')[:80] or 'Details im Dashboard'} "
                    f"– Termin: {auction.auction_date or 'n/a'}"
                ),
            ))
            created += 1
    return created


def flush_alert_queue() -> int:
    """Scheduler-Job/Digest: wartende Alerts senden und markieren."""
    sent = 0
    with session_scope() as session:
        pending = session.execute(
            select(AlertLog).where(AlertLog.sent_at == None)  # noqa: E711
        ).scalars().all()
        if not pending:
            return 0
        # Nur die tatsächlich versendeten (max. 50) als gesendet markieren –
        # der Rest bleibt offen und geht im nächsten Digest raus.
        batch = pending[:50]
        body = "\n\n".join(a.message for a in batch)
        ok, detail = send("ImmoDossier – ZVG-Alerts", body)
        if ok:
            for a in batch:
                a.sent_at = utcnow()
            sent = len(batch)
        else:
            log.error("Alert-Flush gescheitert: %s", detail)
    return sent
