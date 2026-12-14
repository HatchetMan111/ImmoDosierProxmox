"""Datenbank-Setup, Session-Handling und Settings-Store."""
from __future__ import annotations

import json
import logging
from contextlib import contextmanager

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app import config
from app.models import Base, utcnow

log = logging.getLogger("immoodossier.db")

engine = create_engine(
    f"sqlite:///{config.DB_PATH}",
    connect_args={"check_same_thread": False},
    future=True,
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)


def init_db() -> None:
    config.ensure_dirs()
    Base.metadata.create_all(engine)
    _seed_defaults()
    _migrate_settings()
    log.info("Datenbank bereit: %s", config.DB_PATH)


@contextmanager
def session_scope() -> Session:
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


# --------------------------------------------------------------------------
# Settings-Store (JSON-Werte, Web-UI-pflegbar)
# --------------------------------------------------------------------------

DEFAULT_SETTINGS: dict = {
    "notify_urls": [],            # z. B. "ntfy://host/topic", "mailto://..."
    "crawl_interval_minutes": config.CRAWL_INTERVAL_MINUTES,
    "enrich_enabled": True,
    "respect_robots_txt": config.RESPECT_ROBOTS_TXT,
    "link_templates": [
        {
            "name": "Hochwasserzentralen (Länder)",
            "url": "https://www.hochwasserzentralen.de/",
        },
        {
            "name": "Lärm & Wirkung (UBA)",
            "url": "https://www.umweltbundesamt.de/themen/laerm",
        },
        {
            "name": "Klima-Indikatoren (UBA)",
            "url": "https://www.umweltbundesamt.de/daten/klima",
        },
        {
            "name": "Klimadaten Deutschland (DWD)",
            "url": "https://www.dwd.de/DE/leistungen/klimadatendeutschland/klimadatendeutschland.html",
        },
        {
            "name": "Mietspiegel-Suche",
            "url": "https://duckduckgo.com/?q=Mietspiegel+{city}",
        },
        {
            "name": "Regionaldatenbank",
            "url": "https://www.regionalstatistik.de/",
        },
        {
            "name": "Geoportal Bund/Länder",
            "url": "https://geoportal.de/",
        },
    ],
    "kaufnebenkosten_pct": 10.0,
}

# Historische Defaults (0.1.0) – für die Migration bestehender Instanzen
_OLD_LINK_TEMPLATES = [
    {"name": "Lärm-Mapper (UBA)", "url": "https://www.laermmapper.de/"},
    {"name": "Hochwasser-Assistenz (BfG)", "url": "https://www.hochwasser-assistenz.de/"},
    {"name": "Klima-Indikatoren (UBA)", "url": "https://www.umweltbundesamt.de/daten/klima"},
    {"name": "Mietspiegel-Suche", "url": "https://duckduckgo.com/?q=Mietspiegel+{city}"},
    {"name": "Regionaldatenbank", "url": "https://www.regionalstatistik.de/"},
]


def _seed_defaults() -> None:
    from app.models import AlertRule, Setting  # lokaler Import vermeidet Zyklen

    with session_scope() as s:
        for key, value in DEFAULT_SETTINGS.items():
            if s.execute(select(Setting).where(Setting.key == key)).scalar_one_or_none() is None:
                s.add(Setting(key=key, value_json=json.dumps(value)))
        # Ohne Default-Regel erzeugt queue_alerts_for_new_auctions nie Alerts
        # und der Digest bleibt für immer leer – daher "Neue Bekanntmachung"
        # direkt beim ersten Start anlegen (bewusst: Nutzer kann sie in der DB
        # deaktivieren; UI-Regelverwaltung ist nicht vorgesehen).
        has_rule = s.execute(
            select(AlertRule).where(AlertRule.kind == "new_filing")
        ).scalar_one_or_none()
        if has_rule is None:
            s.add(AlertRule(name="Neue Bekanntmachung", kind="new_filing", active=True))


def _migrate_settings() -> None:
    """Migration 0.1.x -> 0.2: alte Link-Defaults (z. T. nicht erreichbare
    URLs) gegen verifizierte ersetzen – aber nur, wenn der Nutzer sie nicht
    selbst geändert hat."""
    current = get_setting("link_templates")
    if current == _OLD_LINK_TEMPLATES:
        log.info("Migration: Link-Vorlagen auf verifizierte Defaults aktualisiert")
        set_setting("link_templates", DEFAULT_SETTINGS["link_templates"])


def get_setting(key: str, default=None):
    from app.models import Setting

    with session_scope() as s:
        row = s.execute(select(Setting).where(Setting.key == key)).scalar_one_or_none()
        if row is None:
            return DEFAULT_SETTINGS.get(key, default)
        return json.loads(row.value_json)


def set_setting(key: str, value) -> None:
    from app.models import Setting

    with session_scope() as s:
        row = s.execute(select(Setting).where(Setting.key == key)).scalar_one_or_none()
        if row is None:
            s.add(Setting(key=key, value_json=json.dumps(value)))
        else:
            row.value_json = json.dumps(value)
            row.updated_at = utcnow()
