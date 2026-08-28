"""ZVG-Adapter (Zwangsversteigerungen).

Rechtlicher Rahmen: amtliche Bekanntmachungen der Amtsgerichte (§ 41 ZVG).
Abruf ist bewusst *respektvoll* gestaltet:
  - Rate-Limit (app.services.http.RateLimiter)
  - eindeutiger User-Agent
  - robots.txt-Befolgung
  - Deduplizierung in der lokalen Datenbank

Die HTML-Struktur der Bundesland-Portale variiert; der Parser arbeitet
daher mit defensiven Heuristiken (Aktenzeichen-/Datums-/Verkehrswert-Muster)
und ist bewusst erweiterbar. Fehlschläge werden transparent geloggt und in
`subscriptions.last_error` sichtbar gemacht.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from sqlalchemy import select

from app import config
from app.models import Auction, Subscription, utcnow
from app.services.http import http_get

log = logging.getLogger("immoodossier.zvg")

BUNDESLAENDER = [
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen",
    "Hamburg", "Hessen", "Mecklenburg-Vorpommern", "Niedersachsen",
    "Nordrhein-Westfalen", "Rheinland-Pfalz", "Saarland", "Sachsen",
    "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen",
]

# Typische Aktenzeichen: "12 K 3456/21", "2 K 0345/2021", "17 K 1234/99"
AKTENZEICHEN_RE = re.compile(
    r"\b(\d{1,4}\s?[A-Za-z]{0,2}\s?\d{1,6}\s*/\s*\d{2,4})\b"
)
DATUM_UHR_RE = re.compile(
    r"(\d{1,2}\.\d{1,2}\.\d{4}),?\s*(\d{1,2}:\d{2})\s*Uhr"
)
VERKEHRSWERT_RE = re.compile(
    r"Verkehrswert[:\s]*([\d.]+(?:,\d{1,2})?)\s*(?:EUR|Euro|€)?", re.I
)
GERICHT_RE = re.compile(r"\b((?:AG|LG)\s+[A-Za-zÄÖÜäöüß.\-]+(?:\s+[A-Za-zÄÖÜäöüß.\-]+)?)")

EURO_CLEAN_RE = re.compile(r"[.\s]")


@dataclass
class Announcement:
    aktenzeichen: str | None = None
    court: str | None = None
    auction_date: str | None = None
    verkehrswert: float | None = None
    address_snippet: str | None = None
    source_url: str | None = None
    raw_text: str = ""
    bundesland: str | None = None
    extras: dict = field(default_factory=dict)

    def key(self) -> tuple:
        return (self.aktenzeichen or "", self.source_url or "")


def _clean_euro(raw: str) -> float | None:
    try:
        return float(EURO_CLEAN_RE.sub("", raw).replace(",", "."))
    except ValueError:
        return None


def parse_state_links(html: str, base_url: str) -> list[dict]:
    """Findet Bundesland-Links auf der ZVG-Einstiegsseite."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, dict] = {}
    for a in soup.find_all("a", href=True):
        label = " ".join(a.get_text(" ", strip=True).split())
        for land in BUNDESLAENDER:
            if land.lower() in label.lower() and land not in found:
                found[land] = {"name": land, "url": urljoin(base_url, a["href"])}
    return sorted(found.values(), key=lambda d: d["name"])


def _candidate_text_blocks(soup: BeautifulSoup, base_url: str) -> list[tuple[str, str | None]]:
    """Kandidaten-Blöcke: Tabellenzeilen, Absätze, Listeneinträge (+ zugehöriger Link)."""
    blocks: list[tuple[str, str | None]] = []
    seen_texts: set[str] = set()

    def add(el, link_href: str | None) -> None:
        text = " ".join(el.get_text(" ", strip=True).split())
        if not text or len(text) > 4000 or text in seen_texts:
            return
        seen_texts.add(text)
        blocks.append((text, link_href))

    for tr in soup.find_all("tr"):
        a = tr.find("a", href=True)
        add(tr, urljoin(base_url, a["href"]) if a else None)
    for tag in soup.find_all(["p", "li", "div"]):
        if tag.find(["tr", "p", "li", "div"]):
            continue  # nur Blätter-Elemente, keine Doppelung
        a = tag.find("a", href=True)
        add(tag, urljoin(base_url, a["href"]) if a else None)
    return blocks


def parse_announcements(html: str, base_url: str, bundesland: str | None = None) -> list[Announcement]:
    """Extrahiert Bekanntmachungen per Heuristik aus beliebigem ZVG-HTML."""
    soup = BeautifulSoup(html, "html.parser")
    results: dict[tuple, Announcement] = {}

    for text, link in _candidate_text_blocks(soup, base_url):
        az_match = AKTENZEICHEN_RE.search(text)
        if not az_match:
            continue
        az = re.sub(r"\s+", " ", az_match.group(1))
        date_match = DATUM_UHR_RE.search(text)
        vw_match = VERKEHRSWERT_RE.search(text)
        court_match = GERICHT_RE.search(text)
        ann = Announcement(
            aktenzeichen=az,
            court=court_match.group(1).strip() if court_match else None,
            auction_date=f"{date_match.group(1)}, {date_match.group(2)} Uhr"
            if date_match
            else None,
            verkehrswert=_clean_euro(vw_match.group(1)) if vw_match else None,
            address_snippet=text[:500],
            source_url=link or base_url,
            raw_text=text[:2000],
            bundesland=bundesland,
        )
        key = ann.key()
        if key in results:
            existing = results[key]
            # reichere Daten bevorzugen
            for attr in ("court", "auction_date", "verkehrswert"):
                if getattr(existing, attr) is None:
                    setattr(existing, attr, getattr(ann, attr))
        else:
            results[key] = ann

    return list(results.values())


class ZvgClient:
    """Respektvoller Client für das ZVG-Portal."""

    def __init__(self, landing_url: str | None = None):
        self.landing_url = landing_url or config.ZVG_PORTAL_URL

    def fetch_landing(self) -> list[dict]:
        resp = http_get(self.landing_url)
        return parse_state_links(resp.text, self.landing_url)

    def fetch_state_page(self, state_url: str) -> list[Announcement]:
        resp = http_get(state_url)
        land = next(
            (l["name"] for l in self.fetch_landing() if l["url"] == state_url), None
        )
        return parse_announcements(resp.text, state_url, bundesland=land)


# --------------------------------------------------------------------------
# Synchronisation mit der Datenbank
# --------------------------------------------------------------------------

def _match_text(text: str | None, needle: str) -> bool:
    if not text or not needle:
        return False
    return needle.lower() in text.lower()


def _norm_land(text: str | None) -> str:
    """Normalisiert Bundesland-Namen für Toleranz-Matching
    ('Baden-Württemberg' == 'BadenWürttemberg' == 'baden württemberg')."""
    return re.sub(r"[^a-zäöüß]", "", (text or "").lower())


def match_bundesland(text: str | None) -> str | None:
    """Findet das kanonische Bundesland für (fast) beliebige Schreibweisen."""
    needle = _norm_land(text)
    if not needle:
        return None
    for land in BUNDESLAENDER:            # exakt (normalisiert)
        if _norm_land(land) == needle:
            return land
    for land in BUNDESLAENDER:            # Präfix-Toleranz ("Baye", "Nordrhein")
        canonical = _norm_land(land)
        if canonical.startswith(needle) or needle.startswith(canonical):
            return land
    return None


def _parse_abo_value(kind: str, value: str) -> tuple[str, str | None, list[str]]:
    """Parst den Abo-Wert. Rückgabe: (bundesland, gericht_filter, plz_liste).

    Tolerante Formate (Bundesland wird fuzzy-erkannt):
      bundesland : "Bayern", "baden württemberg"
      gericht    : "Bayern:AG München" | "Bayern, AG München" | "Bayern AG München"
      plz        : "Bayern:80331,86150" | "Bayern 80331 86150" | "BadenWürttemberg 97993"
    """
    value = (value or "").strip()
    if kind not in ("bundesland", "gericht", "plz"):
        raise ValueError(f"Unbekannter Abo-Typ: {kind}")

    if kind == "bundesland":
        if not value:
            raise ValueError("Bitte ein Bundesland angeben (z. B. 'Bayern')")
        return (match_bundesland(value) or value), None, []

    land_part: str | None = None
    spec: str | None = None

    if ":" in value:
        land_part, spec = (p.strip() for p in value.split(":", 1))
    else:
        # Tolerant: "Bayern 80331, 86150", "Bayern, AG München", "BadenWürttemberg 97993"
        parts = re.split(r"[\s,;]+", value, maxsplit=1)
        if len(parts) == 2 and match_bundesland(parts[0]):
            land_part, spec = parts[0], parts[1].strip()

    if land_part is None:
        wanted = "das Gericht" if kind == "gericht" else "eine PLZ"
        example = "AG München" if kind == "gericht" else "80331,86150"
        raise ValueError(
            f"'{value}' ist unvollständig. Wähle im Formular ein Bundesland und "
            f"trage {wanted} ein – oder tippe 'Bundesland:{example}'"
        )
    if not spec:
        missing = (
            "Bitte ein Gericht angeben (z. B. 'AG München')"
            if kind == "gericht"
            else "Bitte mindestens eine PLZ angeben (z. B. '80331,86150')"
        )
        raise ValueError(f"Bundesland '{land_part}' erkannt – aber {missing}")

    land = match_bundesland(land_part) or land_part

    if kind == "gericht":
        return land, spec, []

    # kind == "plz"
    plz_list = [p.strip() for p in re.split(r"[,;\s]+", spec) if p.strip()]
    if not plz_list:
        raise ValueError("Bitte mindestens eine PLZ angeben (z. B. '80331,86150')")
    for plz in plz_list:
        if not re.fullmatch(r"\d{4,5}", plz):
            raise ValueError(
                f"Ungültige PLZ: '{plz}' – nur 4–5 Ziffern erlaubt"
            )
    return land, None, plz_list


def filter_by_plz(
    announcements: list[Announcement], plz_list: list[str]
) -> list[Announcement]:
    """Behält Bekanntmachungen, in deren Text mindestens eine PLZ vorkommt."""
    patterns = [re.compile(rf"\b{re.escape(plz)}\b") for plz in plz_list]
    return [
        ann
        for ann in announcements
        if any(p.search(ann.address_snippet or "") for p in patterns)
    ]


def sync_subscription(
    sub: Subscription, client: ZvgClient | None = None
) -> dict:
    """Crawlt ein Abo, legt neue Auctions an, erzeugt Alerts. Rückgabe: Stats."""
    from app.database import session_scope
    from app.services.notify import queue_alerts_for_new_auctions

    client = client or ZvgClient()
    stats = {"found": 0, "new": 0, "kept": 0}

    with session_scope() as session:
        sub = session.get(Subscription, sub.id)
        try:
            land, gericht_filter, plz_list = _parse_abo_value(sub.kind, sub.value)
            landing = client.fetch_landing()
            url = next(
                (e["url"] for e in landing if e["name"].lower() == land.lower()),
                None,
            )
            if url is None:
                raise LookupError(
                    f"Bundesland-Link '{land}' auf {client.landing_url} nicht gefunden"
                )

            resp = http_get(url)
            announcements = parse_announcements(resp.text, url, bundesland=land)
            stats["found"] = len(announcements)

            if sub.kind == "gericht":
                announcements = [
                    a
                    for a in announcements
                    if _match_text(a.court, gericht_filter)
                    or _match_text(a.address_snippet, gericht_filter)
                ]
            elif sub.kind == "plz":
                announcements = filter_by_plz(announcements, plz_list)

            for ann in announcements:

                existing = session.execute(
                    select(Auction).where(
                        Auction.aktenzeichen == ann.aktenzeichen,
                        Auction.source_url == ann.source_url,
                    )
                ).scalar_one_or_none()
                if existing:
                    stats["kept"] += 1
                    continue

                auction = Auction(
                    aktenzeichen=ann.aktenzeichen,
                    court=ann.court,
                    bundesland=ann.bundesland,
                    auction_date=ann.auction_date,
                    verkehrswert=ann.verkehrswert,
                    address_snippet=ann.address_snippet,
                    source_url=ann.source_url,
                    raw_text=ann.raw_text,
                )
                session.add(auction)
                session.flush()
                stats["new"] += 1

            sub.last_crawled_at = utcnow()
            sub.last_result_count = stats["found"]
            sub.last_error = None
            session.commit()
            log.info(
                "Abo %s (%s): %s gefunden, %s neu",
                sub.value, sub.kind, stats["found"], stats["new"],
            )
        except Exception as exc:  # bewusst breit: Fehler sichtbar machen
            sub.last_crawled_at = utcnow()
            sub.last_error = f"{type(exc).__name__}: {exc}"
            session.commit()
            log.exception("Crawl fehlgeschlagen für Abo %s", sub.value)
            raise

    if stats["new"]:
        queue_alerts_for_new_auctions()
    return stats


def crawl_all_subscriptions() -> dict:
    """Scheduler-Job: alle aktiven Abos crawlen."""
    from app.database import session_scope

    results: dict = {}
    with session_scope() as session:
        subs = session.execute(
            select(Subscription).where(Subscription.active == True)  # noqa: E712
        ).scalars().all()
        sub_ids = [s.id for s in subs]

    for sid in sub_ids:
        try:
            with session_scope() as session:
                sub = session.get(Subscription, sid)
            results[str(sid)] = sync_subscription(sub)
        except Exception as exc:
            results[str(sid)] = {"error": f"{type(exc).__name__}: {exc}"}
    return results
