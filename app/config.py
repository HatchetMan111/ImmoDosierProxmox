"""Zentrale Konfiguration.

Alle Werte sind über Umgebungsvariablen (IMMO_*) überschreibbar.
Laufzeit-Einstellungen (Benachrichtigungen, Crawl-Intervall, Link-Vorlagen)
liegen zusätzlich in der Settings-Tabelle und sind über die Web-UI pflegbar.
"""
from __future__ import annotations

import os
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# --- Pfade ---------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("IMMO_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = Path(os.getenv("IMMO_DB_PATH", str(DATA_DIR / "immodossier.db")))
LOG_PATH = Path(os.getenv("IMMO_LOG_PATH", str(DATA_DIR / "app.log")))

# --- Webserver -----------------------------------------------------------
HOST = os.getenv("IMMO_HOST", "0.0.0.0")
PORT = _int("IMMO_PORT", 8080)

# --- Respektvoller Abruf (ZVG & Open-Data-Dienste) -----------------------
USER_AGENT = os.getenv(
    "IMMO_USER_AGENT",
    "ImmoDossier/0.1 (self-hosted single-user; https://github.com/HatchetMan111/ImmoDosierProxmox)",
)
# Mindestabstand zwischen zwei HTTP-Anfragen an dieselbe Quelle (Sekunden)
REQUEST_INTERVAL_SECONDS = _float("IMMO_REQUEST_INTERVAL", 1.5)
HTTP_TIMEOUT = _int("IMMO_HTTP_TIMEOUT", 20)
# robots.txt einhalten (nur mit bewusster Entscheidung abschalten)
RESPECT_ROBOTS_TXT = _bool("IMMO_RESPECT_ROBOTS_TXT", True)

# --- ZVG -----------------------------------------------------------------
ZVG_PORTAL_URL = os.getenv("IMMO_ZVG_PORTAL_URL", "https://www.zvg-portal.de/")
CRAWL_INTERVAL_MINUTES = _int("IMMO_CRAWL_INTERVAL_MINUTES", 30)

# --- Open-Data-Dienste ---------------------------------------------------
NOMINATIM_BASE = os.getenv(
    "IMMO_NOMINATIM_BASE", "https://nominatim.openstreetmap.org"
)
OVERPASS_URL = os.getenv(
    "IMMO_OVERPASS_URL", "https://overpass-api.de/api/interpreter"
)
# Suchradius für die Umkreis-Analyse (Meter)
RADIUS_METERS = _int("IMMO_RADIUS_METERS", 1000)

# --- Verschiedenes -------------------------------------------------------
LOG_LEVEL = os.getenv("IMMO_LOG_LEVEL", "INFO")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
