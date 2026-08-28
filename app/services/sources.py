"""Nutzer-definierte Quellen: Immobilienportale via Firecrawl oder HTTP.

Rechtlicher Rahmen (siehe LEGAL.md):
  - Dieses Modul enthält KEINE vorkonfigurierten Portale und keine
    portal-spezifische Logik. Der Nutzer legt Quellen selbst an und ist
    für deren Rechtmäßigkeit allein verantwortlich (Bestätigungspflicht
    beim Anlegen in der Web-UI).
  - Firecrawl läuft über den Account/Schlüssel des Nutzers; der Schlüssel
    wird ausschließlich lokal in der SQLite-Datenbank gespeichert.
  - Der Extraktor arbeitet generisch: JSON-LD (schema.org), soweit
    vorhanden, plus heuristische Muster (Preis, Fläche, Zimmer, Adresse).
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from sqlalchemy import select

from app.models import DossierItem, Object, Source, utcnow
from app.services.http import http_get

log = logging.getLogger("immoodossier.sources")

FIRECRAWL_API = "https://api.firecrawl.dev/v1/scrape"

# --- Heuristische Muster (generisch, nicht portal-spezifisch) --------------
PRICE_RE = re.compile(
    r"(?:€\s*(\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?)"
    r"|(\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?)\s*(?:€|EUR|Euro))",
    re.I,
)
AREA_RE = re.compile(r"(\d{2,6}(?:,\d)?)\s*(?:m²|m2|m\^2)", re.I)
ROOMS_RE = re.compile(r"(\d{1,2}(?:,\d)?)\s*(?:Zi\.?|Zimmer)\b", re.I)
PLZ_CITY_RE = re.compile(r"\b(\d{5})\s+([A-ZÄÖÜ][a-zäöüß\- ]{2,40})")
STREET_RE = re.compile(
    r"\b([A-ZÄÖÜ][\wäöüß\-]{1,30}(?:str\.|straße|strasse|weg|allee|gasse|platz|damm|ring|ufer|berg|tal)"
    r"(?:\s+[\w\-]{1,20})?\s+\d{1,4}[a-zA-Z]?)"
)
MD_LINK_RE = re.compile(r"\[[^\]]*\]\((https?://[^)\s]+)\)")
LD_TYPES = {
    "RealEstateListing", "Offer", "Product", "Residence", "Apartment",
    "SingleFamilyResidence", "House", "Accommodation",
}

MAX_LISTINGS = 100


# --------------------------------------------------------------------------
# Abruf
# --------------------------------------------------------------------------
def fetch_firecrawl(url: str, api_key: str) -> tuple[str, str, str]:
    """Firecrawl v1 scrape. Rückgabe: (markdown, html, source_url)."""
    if not api_key:
        raise RuntimeError("Firecrawl-Quelle ohne API-Key (in der Quelle hinterlegen)")
    resp = requests.post(
        FIRECRAWL_API,
        json={"url": url, "formats": ["markdown", "html"]},
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=120,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("success") is False:
        raise RuntimeError(f"Firecrawl meldet Fehler: {data.get('error') or data}")
    d = data.get("data") or {}
    md = d.get("markdown") or ""
    html = d.get("html") or ""
    if not md and not html:
        raise RuntimeError("Firecrawl lieferte weder markdown noch html")
    source_url = (d.get("metadata") or {}).get("sourceURL") or url
    return md, html, source_url


def fetch_http(url: str) -> tuple[str, str, str]:
    """Direkter, respektvoller HTTP-Abruf (Rate-Limit, UA, robots.txt)."""
    resp = http_get(url)
    return "", resp.text, url


# --------------------------------------------------------------------------
# Extraktion
# --------------------------------------------------------------------------
def _first_price(text: str) -> float | None:
    m = PRICE_RE.search(text)
    if not m:
        return None
    raw = m.group(1) or m.group(2)
    try:
        return float(raw.replace(".", "").replace(",", "."))
    except ValueError:
        return None


def _parse_plain_number(raw) -> float | None:
    """Zahlen ohne Währungssymbol (z. B. JSON-LD price)."""
    if raw is None:
        return None
    try:
        return float(str(raw).replace(".", "").replace(",", "."))
    except (TypeError, ValueError):
        return None


def _flatten_ld(item: dict) -> list[dict]:
    """JSON-LD-Objekt inkl. @graph-Rekursion in Kandidaten zerlegen."""
    found: list[dict] = []
    stack = [item]
    while stack:
        current = stack.pop()
        if isinstance(current, list):
            stack.extend(current)
            continue
        if not isinstance(current, dict):
            continue
        if "@graph" in current:
            stack.append(current["@graph"])
            continue
        types = current.get("@type")
        types = {types} if isinstance(types, str) else (types or [])
        if not (LD_TYPES & set(types)):
            continue
        found.append(current)
    return found


def _address_from_ld(address) -> tuple[str, str, str] | tuple[None, None, None]:
    """(street, plz, city) aus JSON-LD-Adresse (str oder PostalAddress)."""
    if isinstance(address, str):
        return address, "", ""
    if isinstance(address, dict):
        return (
            address.get("streetAddress") or "",
            str(address.get("postalCode") or ""),
            address.get("addressLocality") or "",
        )
    return None, None, None


def _jsonld_listings(html: str, base_url: str) -> list[dict]:
    out: list[dict] = []
    if not html:
        return out
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for item in _flatten_ld(data):
            street, plz, city = _address_from_ld(item.get("address"))
            price = None
            offers = item.get("offers")
            if isinstance(offers, dict):
                price = _parse_plain_number(offers.get("price"))
                if price is None:
                    price = _first_price(str(offers.get("price") or ""))
            elif isinstance(offers, list) and offers:
                price = _parse_plain_number(offers[0].get("price"))
            out.append({
                "title": (item.get("name") or "").strip() or "Objekt (JSON-LD)",
                "street": street or "",
                "zip_code": plz or "",
                "city": city or "",
                "price": price,
                "area_m2": item.get("floorSize", {}).get("value")
                if isinstance(item.get("floorSize"), dict) else None,
                "rooms": item.get("numberOfRooms"),
                "source_url": urljoin(base_url, item["url"]) if item.get("url") else base_url,
                "herkunft": "json-ld",
                "raw": json.dumps(item, ensure_ascii=False)[:4000],
            })
    return out


def _markdown_listings(markdown: str, base_url: str) -> list[dict]:
    out: list[dict] = []
    for block in re.split(r"\n\s*\n", markdown or ""):
        if len(block) > 3000 or not PRICE_RE.search(block):
            continue
        title_line = next(
            (ln for ln in block.splitlines() if ln.strip()), ""
        ).strip(" #*_>")
        plz_m = PLZ_CITY_RE.search(block)
        street_m = STREET_RE.search(block)
        link_m = MD_LINK_RE.search(block)
        area_m = AREA_RE.search(block)
        rooms_m = ROOMS_RE.search(block)
        out.append({
            "title": title_line[:200] or "Objekt (Heuristik)",
            "street": street_m.group(1).strip() if street_m else "",
            "zip_code": plz_m.group(1) if plz_m else "",
            "city": plz_m.group(2).strip() if plz_m else "",
            "price": _first_price(block),
            "area_m2": float(area_m.group(1).replace(",", ".")) if area_m else None,
            "rooms": float(rooms_m.group(1).replace(",", ".")) if rooms_m else None,
            "source_url": urljoin(base_url, link_m.group(1)) if link_m else base_url,
            "herkunft": "heuristik",
            "raw": block[:4000],
        })
        if len(out) >= MAX_LISTINGS:
            break
    return out


def extract_listings(markdown: str, html: str, base_url: str) -> list[dict]:
    """JSON-LD (bevorzugt) + Markdown-Heuristik, dedupliziert."""
    listings = _jsonld_listings(html, base_url)
    seen = {(l.get("source_url"), l.get("title")) for l in listings}
    for cand in _markdown_listings(markdown, base_url):
        key = (cand.get("source_url"), cand.get("title"))
        if key not in seen:
            seen.add(key)
            listings.append(cand)
    return listings[:MAX_LISTINGS]


# --------------------------------------------------------------------------
# Synchronisation
# --------------------------------------------------------------------------
def sync_source(session, source: Source, fetcher=None) -> dict:
    """Holt die Quelle und legt neue Objekte an. Rückgabe: Stats."""
    stats = {"found": 0, "new": 0, "skipped": 0}
    try:
        if fetcher is None:
            if source.kind == "firecrawl":
                fetcher = lambda u: fetch_firecrawl(u, source.api_key or "")  # noqa: E731
            elif source.kind == "http":
                fetcher = fetch_http
            else:
                raise ValueError(f"Unbekannter Quellen-Typ: {source.kind}")

        markdown, html, base_url = fetcher(source.url)
        listings = extract_listings(markdown, html, base_url)
        stats["found"] = len(listings)

        for rec in listings:
            src_url = rec.get("source_url") or source.url
            existing = session.execute(
                select(Object).where(Object.source_url == src_url)
            ).scalars().first()
            if existing:
                stats["skipped"] += 1
                continue

            title = rec.get("title") or "Objekt aus Quelle"
            parts = [p for p in [rec.get("street"), rec.get("zip_code"), rec.get("city")] if p]
            obj = Object(
                title=title[:200],
                address=", ".join(parts) or None,
                street=rec.get("street") or None,
                zip_code=rec.get("zip_code") or None,
                city=rec.get("city") or None,
                price=rec.get("price"),
                property_type="Quelle",
                source_url=src_url,
                status="quelle",
            )
            session.add(obj)
            session.flush()
            session.add(DossierItem(
                object_id=obj.id,
                kind="quelle_roh",
                title=f"Rohdaten Quelle: {source.name} ({rec.get('herkunft')})",
                source=source.url,
                payload=rec,
            ))
            stats["new"] += 1

        source.last_run_at = utcnow()
        source.last_result_count = stats["found"]
        source.last_error = None
        session.commit()
        log.info(
            "Quelle '%s': %s gefunden, %s neu, %s übersprungen",
            source.name, stats["found"], stats["new"], stats["skipped"],
        )
    except Exception as exc:
        source.last_run_at = utcnow()
        source.last_error = f"{type(exc).__name__}: {exc}"
        session.commit()
        log.exception("Quelle '%s' fehlgeschlagen", source.name)
        raise
    return stats
