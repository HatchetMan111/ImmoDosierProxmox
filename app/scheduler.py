"""APScheduler: ZVG-Crawl + Alert-Versand als Hintergrundaufträge."""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.database import get_setting, session_scope
from app.models import Setting

log = logging.getLogger("immoodossier.scheduler")

_scheduler: BackgroundScheduler | None = None


def _crawl_job() -> None:
    from app.services.zvg import crawl_all_subscriptions

    try:
        stats = crawl_all_subscriptions()
        log.info("Crawl-Durchlauf: %s", stats)
    except Exception:
        log.exception("Crawl-Job fehlgeschlagen (volle Kette oben)")


def _digest_job() -> None:
    from app.services.notify import flush_alert_queue

    try:
        sent = flush_alert_queue()
        log.info("Alert-Digest versendet: %s", sent)
    except Exception:
        log.exception("Digest-Job fehlgeschlagen (volle Kette oben)")


def _sources_job() -> None:
    """Fällige Quellen (interval_hours > 0) abfragen."""
    from datetime import datetime, timezone

    from sqlalchemy import select

    from app.models import Source
    from app.services.sources import sync_source

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        with session_scope() as session:
            due_ids = []
            for src in session.execute(
                select(Source).where(Source.active == True)  # noqa: E712
            ).scalars().all():
                if not src.interval_hours or src.interval_hours <= 0:
                    continue
                last = src.last_run_at
                if last is None or (now - last).total_seconds() >= src.interval_hours * 3600:
                    due_ids.append(src.id)
        for sid in due_ids:
            with session_scope() as session:
                src = session.get(Source, sid)
                sync_source(session, src)
        if due_ids:
            log.info("Quellen-Job: %s Quelle(n) abgefragt", len(due_ids))
    except Exception:
        log.exception("Quellen-Job fehlgeschlagen (volle Kette oben)")


def _interval_from_settings() -> int:
    try:
        return max(5, int(get_setting("crawl_interval_minutes", 30)))
    except (TypeError, ValueError):
        return 30


def start() -> BackgroundScheduler:
    """Startet den Scheduler (idempotent)."""
    global _scheduler
    if _scheduler and _scheduler.running:
        return _scheduler

    _scheduler = BackgroundScheduler(timezone="UTC")
    _scheduler.add_job(
        _crawl_job,
        IntervalTrigger(minutes=_interval_from_settings()),
        id="zvg_crawl",
        max_instances=1,
        coalesce=True,
        next_run_time=None,  # kein Crawl beim Start; manuell/regulär auslösen
    )
    _scheduler.add_job(
        _digest_job,
        CronTrigger(hour=8, minute=0),
        id="alert_digest",
        max_instances=1,
        coalesce=True,
    )
    _scheduler.add_job(
        _sources_job,
        IntervalTrigger(hours=1),
        id="sources_poll",
        max_instances=1,
        coalesce=True,
        next_run_time=None,
    )
    _scheduler.start()
    log.info(
        "Scheduler gestartet: Crawl alle %s min, Digest 08:00 UTC",
        _interval_from_settings(),
    )
    return _scheduler


def shutdown() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        log.info("Scheduler gestoppt")


def trigger_crawl_now() -> None:
    """Löst einen Crawl-Durchlauf sofort im Hintergrund-Thread aus."""
    import threading

    threading.Thread(target=_crawl_job, name="manual-crawl", daemon=True).start()


def schedule_updated() -> None:
    """Wird nach Settings-Änderung aufgerufen: Intervall neu anwenden."""
    if _scheduler and _scheduler.running:
        _scheduler.reschedule_job(
            "zvg_crawl", trigger=IntervalTrigger(minutes=_interval_from_settings())
        )
        log.info("Crawl-Intervall aktualisiert: %s min", _interval_from_settings())
