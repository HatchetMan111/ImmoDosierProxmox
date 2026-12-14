"""ZVG-Adapter (Zwangsversteigerungen).

Rechtlicher Rahmen: amtliche Bekanntmachungen der Amtsgerichte (§ 41 ZVG).
Abruf ist bewusst *respektvoll* gestaltet:
  - Rate-Limit (app.services.http.RateLimiter)
  - eindeutiger User-Agent
  - robots.txt wird STRENG beachtet – das Portal untersagt automatische
    Abrufe der Detailseiten (showZvg/showAnhang); der Crawler wertet
    deshalb ausschließlich die Suchergebnisliste aus. Dort sind alle
    relevanten Felder enthalten: Aktenzeichen, Objekt/Lage (mit PLZ),
    Verkehrswert und Termin.
  - Deduplizierung in der lokalen Datenbank

Technik: das ZVG-Portal (zvg-portal.de) ist eine Suchmaske
(index.php?button=Suchen, POST). Bundesland-Codes: bw, by, be, br, hb, hh,
he, mv, ni, nw, rp, sl, sn, st, sh, th. Die PLZ-Suche ist serverseitig
verfügbar (Parameter `plz`) – der PLZ-Filter läuft daher nativ im Portal.

Die Felder werden per defensiver Heuristik aus dem Ergebnis-HTML geholt;
Pro-Objekt-Zeilen im Portal erstrecken sich über mehrere <tr> – der Parser
akkumuliert Zeilen zu Blöcken (Start = Zeile mit Aktenzeichen).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from sqlalchemy import select

from app import config
from app.models import Auction, Subscription, utcnow
from app.services.http import GLOBAL_RATE_LIMITER, ROBOTS

log = logging.getLogger("immoodossier.zvg")

BUNDESLAENDER = [
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen",
    "Hamburg", "Hessen", "Mecklenburg-Vorpommern", "Niedersachsen",
    "Nordrhein-Westfalen", "Rheinland-Pfalz", "Saarland", "Sachsen",
    "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen",
]

# Kanonischer Name -> land_abk-Code des ZVG-Portals
LAND_ABBREV = {
    "Baden-Württemberg": "bw",
    "Bayern": "by",
    "Berlin": "be",
    "Brandenburg": "br",
    "Bremen": "hb",
    "Hamburg": "hh",
    "Hessen": "he",
    "Mecklenburg-Vorpommern": "mv",
    "Niedersachsen": "ni",
    "Nordrhein-Westfalen": "nw",
    "Rheinland-Pfalz": "rp",
    "Saarland": "sl",
    "Sachsen": "sn",
    "Sachsen-Anhalt": "st",
    "Schleswig-Holstein": "sh",
    "Thüringen": "th",
}

# Typische Aktenzeichen: "12 K 3456/21", "0804 K 0040/2025", "K 0025/2024"
# (einige Landesportale lassen das Nummernpräfix weg – optionaler Buchstaben-Prefix)
AKTENZEICHEN_RE = re.compile(
    r"\b((?:[A-Z]{1,2}\s+)?\d{1,4}\s?[A-Za-z]{0,2}\s?\d{1,6}\s*/\s*\d{2,4})\b"
)
# Numerisch: "15.09.2026, 09:00 Uhr"
DATUM_UHR_RE = re.compile(
    r"(\d{1,2}\.\d{1,2}\.\d{4}),?\s*(\d{1,2}:\d{2})\s*Uhr"
)
# Ausgeschrieben: "Freitag, 28. August 2026, 09:30 Uhr"
_MONATE = {
    "januar": 1, "februar": 2, "märz": 3, "april": 4, "mai": 5, "juni": 6,
    "juli": 7, "august": 8, "september": 9, "oktober": 10, "november": 11,
    "dezember": 12,
}
DATUM_WOERTLICH_RE = re.compile(
    r"(\d{1,2})\.\s?(Januar|Februar|März|April|Mai|Juni|Juli|August|September"
    r"|Oktober|November|Dezember)\s+(\d{4}),?\s+(\d{1,2}:\d{2})\s*Uhr",
    re.I,
)
# "Verkehrswert: 350.000,00 EUR" | "Verkehrswert in € 55.000,00" | "Verkehrswert in €: ..."
VERKEHRSWERT_RE = re.compile(
    r"Verkehrswert(?:\s+in\s+€)?[:\s]*?([\d.]+(?:,\d{1,2})?)"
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


_AUCTION_DATE_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})(?:,\s*(\d{1,2}):(\d{2}))?")
_PLZ_CITY_SNIPPET_RE = re.compile(r"\b(\d{5})\s+([A-ZÄÖÜ][a-zäöüß\- ]{2,40})")
_STREET_SNIPPET_RE = re.compile(
    r"\b([A-ZÄÖÜ][\wäöüß\-]{1,30}(?:str\.|straße|strasse|weg|allee|gasse|platz|damm|ring|ufer|berg|tal)"
    r"(?:\s+[\w\-]{1,20})?\s+\d{1,4}[a-zA-Z]?)"
)


def parse_auction_date(raw: str | None):
    """'28.08.2026, 09:30 Uhr' -> datetime (naiv) oder None."""
    from datetime import datetime

    if not raw:
        return None
    m = _AUCTION_DATE_RE.search(raw)
    if not m:
        return None
    try:
        return datetime(
            int(m.group(3)), int(m.group(2)), int(m.group(1)),
            int(m.group(4) or 0), int(m.group(5) or 0),
        )
    except ValueError:
        return None


def auction_to_object_fields(auction) -> dict:
    """Leitet Objekt-Felder aus einer Bekanntmachung ab (best effort).

    Snippet-Heuristik für Straße/PLZ/Ort; Titel aus dem ersten
    Snippet-Abschnitt. Der Nutzer prüft/korrigiert danach im Formular.
    """
    snippet = (auction.address_snippet or "").strip()
    plz_m = _PLZ_CITY_SNIPPET_RE.search(snippet)
    street_m = _STREET_SNIPPET_RE.search(snippet)
    city = plz_m.group(2).strip().rstrip(",") if plz_m else ""
    # Titel: erster sinnvoller Abschnitt vor " – " bzw. Komma, sonst AZ + Ort
    title_src = snippet.split(" – ")[0].strip()
    if len(title_src) > 80:
        title_src = title_src[:80].rsplit(" ", 1)[0]
    title = title_src or (
        f"ZVG {auction.aktenzeichen or ''} {city}".strip() or "ZVG-Objekt"
    )
    notes_parts = [
        "Aus ZVG-Bekanntmachung übernommen.",
        f"Aktenzeichen: {auction.aktenzeichen}" if auction.aktenzeichen else "",
        f"Gericht: {auction.court}" if auction.court else "",
        f"Termin: {auction.auction_date}" if auction.auction_date else "",
        f"Bundesland: {auction.bundesland}" if auction.bundesland else "",
    ]
    return {
        "title": title[:200],
        "street": street_m.group(1).strip() if street_m else None,
        "zip_code": plz_m.group(1) if plz_m else None,
        "city": city or None,
        "address": snippet[:500] or None,
        "traffic_value": auction.verkehrswert,
        "aktenzeichen": auction.aktenzeichen,
        "source_url": auction.source_url,
        "status": "offen",
        "notes": "\n".join(p for p in notes_parts if p),
    }


def _normalize_date(match: re.Match) -> str:
    """'28. August 2026, 09:30 Uhr' -> '28.08.2026, 09:30 Uhr'."""
    day = int(match.group(1))
    month = _MONATE[match.group(2).lower()]
    return f"{day:02d}.{month:02d}.{match.group(3)}, {match.group(4)} Uhr"


def _table_blocks(soup: BeautifulSoup, base_url: str) -> list[tuple[str, str | None]]:
    """ZVG-Ergebnistabellen: Eine Bekanntmachung = mehrere <tr>.
    Block-Start = Zeile mit Aktenzeichen; Folgezeilen werden angehängt."""
    blocks: list[tuple[str, str | None]] = []
    current: list[str] = []
    current_link: str | None = None

    for tr in soup.find_all("tr"):
        text = " ".join(tr.get_text(" ", strip=True).split())
        if not text:
            continue
        link = tr.find("a", href=True)
        if AKTENZEICHEN_RE.search(text):
            if current:
                blocks.append((" ".join(current), current_link))
            current = [text]
            current_link = urljoin(base_url, link["href"]) if link else None
        elif current:
            current.append(text)
    if current:
        blocks.append((" ".join(current), current_link))
    return blocks


def _candidate_text_blocks(soup: BeautifulSoup, base_url: str) -> list[tuple[str, str | None]]:
    """Fallback für nicht-tabellarische Portale: Blätter-Elemente."""
    blocks: list[tuple[str, str | None]] = []
    seen: set[str] = set()

    def add(el, link_href: str | None) -> None:
        text = " ".join(el.get_text(" ", strip=True).split())
        if not text or len(text) > 4000 or text in seen:
            return
        seen.add(text)
        blocks.append((text, link_href))

    for tag in soup.find_all(["p", "li", "div"]):
        if tag.find(["tr", "p", "li", "div"]):
            continue
        a = tag.find("a", href=True)
        add(tag, urljoin(base_url, a["href"]) if a else None)
    return blocks


def parse_announcements(
    html: str, base_url: str, bundesland: str | None = None
) -> list[Announcement]:
    """Extrahiert Bekanntmachungen per Heuristik aus ZVG-Ergebnis-HTML."""
    soup = BeautifulSoup(html, "html.parser")
    blocks = _table_blocks(soup, base_url) or _candidate_text_blocks(soup, base_url)
    results: dict[tuple, Announcement] = {}

    for text, link in blocks:
        az_match = AKTENZEICHEN_RE.search(text)
        if not az_match:
            continue
        az = re.sub(r"\s+", " ", az_match.group(1))
        date_match = DATUM_WOERTLICH_RE.search(text)
        if date_match:
            date_str = _normalize_date(date_match)
        else:
            date_match = DATUM_UHR_RE.search(text)
            date_str = (
                f"{date_match.group(1)}, {date_match.group(2)} Uhr" if date_match else None
            )
        vw_match = VERKEHRSWERT_RE.search(text)
        court_match = GERICHT_RE.search(text)
        ann = Announcement(
            aktenzeichen=az,
            court=court_match.group(1).strip() if court_match else None,
            auction_date=date_str,
            verkehrswert=_clean_euro(vw_match.group(1)) if vw_match else None,
            address_snippet=text[:500],
            source_url=link or base_url,
            raw_text=text[:2000],
            bundesland=bundesland,
        )
        key = ann.key()
        if key in results:
            existing = results[key]
            for attr in ("court", "auction_date", "verkehrswert"):
                if getattr(existing, attr) is None:
                    setattr(existing, attr, getattr(ann, attr))
        else:
            results[key] = ann

    return list(results.values())


def match_bundesland(text: str | None) -> str | None:
    """Findet das kanonische Bundesland für (fast) beliebige Schreibweisen."""
    def norm(s: str | None) -> str:
        return re.sub(r"[^a-zäöüß]", "", (s or "").lower())

    needle = norm(text)
    if not needle:
        return None
    for land in BUNDESLAENDER:            # exakt (normalisiert)
        if norm(land) == needle:
            return land
    for land in BUNDESLAENDER:            # Präfix-Toleranz ("Baye", "BadenWürttemberg")
        canonical = norm(land)
        if canonical.startswith(needle) or needle.startswith(canonical):
            return land
    return None


def _match_text(text: str | None, needle: str) -> bool:
    if not text or not needle:
        return False
    return needle.lower() in text.lower()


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


def _court_matches(needle: str, court: str | None, text: str | None) -> bool:
    """Toleranter Gerichts-Match: 'AG München' matcht auch '80331 München'
    (die Ergebnisliste des Portals zeigt keine Gerichtsnamen)."""
    core = re.sub(r"^(AG|LG)\s+", "", needle or "", flags=re.I).strip()
    for token in {needle, core}:
        if not token:
            continue
        if _match_text(court, token) or _match_text(text, token):
            return True
    return False


class ZvgClient:
    """Respektvoller Client für das ZVG-Portal (Suche per POST, kein Detail-Crawl)."""

    BASE = "https://www.zvg-portal.de/"
    SEARCH_URL = BASE + "index.php?button=Suchen"
    FORM_URL = BASE + "index.php?button=Termine suchen"

    def __init__(self):
        self._session: requests.Session | None = None

    def _get_session(self) -> requests.Session:
        if self._session is None:
            if not ROBOTS.allowed(self.SEARCH_URL):
                raise PermissionError(
                    "robots.txt verbietet den Abruf des ZVG-Portals"
                )
            self._session = requests.Session()
            self._session.headers.update({"User-Agent": config.USER_AGENT})
            # Suchformular laden (etabliert Server-Kontext; Fehler tolerierbar)
            try:
                GLOBAL_RATE_LIMITER.wait()
                self._session.get(self.FORM_URL, timeout=config.HTTP_TIMEOUT)
            except requests.RequestException as exc:
                log.warning("ZVG-Suchformular nicht ladbar: %s", exc)
        return self._session

    def search(self, land_abk: str, plz: str | None = None) -> str:
        """Führt eine Portal-Suche aus, liefert Ergebnis-HTML (latin-1 dekodiert)."""
        data = {
            "ger_name": "", "az1": "", "az2": "", "az3": "", "az4": "",
            "obj": "", "str": "", "hnr": "", "ort": "", "ortsteil": "",
            "vtermin": "", "btermin": "", "ger_id": "0", "order_by": "2",
            "art": "", "obj_liste": "",
            "land_abk": land_abk, "plz": plz or "",
        }
        session = self._get_session()
        GLOBAL_RATE_LIMITER.wait()
        log.info("ZVG-Suche: land=%s plz=%s", land_abk, plz or "-")
        resp = session.post(self.SEARCH_URL, data=data, timeout=config.HTTP_TIMEOUT)
        resp.raise_for_status()
        html = resp.content.decode("latin-1", errors="replace")
        if "falsche Parameter" in html:
            raise RuntimeError(
                "ZVG-Portal lehnt die Suchparameter ab – vermutlich hat das "
                "Portal sein Formular geändert (Parser anpassen)"
            )
        return html


# --------------------------------------------------------------------------
# Synchronisation mit der Datenbank
# --------------------------------------------------------------------------

def sync_subscription(sub: Subscription, client: ZvgClient | None = None) -> dict:
    """Crawlt ein Abo (Suche im Portal), legt neue Auctions an, erzeugt Alerts."""
    from app.database import session_scope
    from app.services.notify import queue_alerts_for_new_auctions

    client = client or ZvgClient()
    stats = {"found": 0, "new": 0, "kept": 0, "filtered": 0}
    sub_id = sub.id

    def _record_error(exc: Exception) -> None:
        """Fehler sichtbar am Abo persistieren (UI zeigt sonst 'ok')."""
        with session_scope() as err_session:
            row = err_session.get(Subscription, sub_id)
            if row is not None:
                row.last_crawled_at = utcnow()
                row.last_error = f"{type(exc).__name__}: {exc}"
                err_session.commit()

    try:
        land, gericht_filter, plz_list = _parse_abo_value(sub.kind, sub.value)
        land_abk = LAND_ABBREV.get(land)
        if land_abk is None:
            raise LookupError(
                f"Unbekanntes Bundesland: '{land}' – erwartet eines von: "
                + ", ".join(sorted(LAND_ABBREV))
            )

        # Suche: PLZ-Filter nativ im Portal (eine Suche pro PLZ), sonst ganzes Land
        if sub.kind == "plz":
            pages = [client.search(land_abk, plz=plz) for plz in plz_list]
        else:
            pages = [client.search(land_abk)]
    except Exception as exc:
        log.exception("ZVG-Suche fehlgeschlagen für Abo %s", sub.value)
        _record_error(exc)
        raise

    announcements: list[Announcement] = []
    seen: set[tuple] = set()
    for page in pages:
        for ann in parse_announcements(page, client.BASE, bundesland=land):
            if ann.key() in seen:
                continue
            seen.add(ann.key())
            announcements.append(ann)
    stats["found"] = len(announcements)

    with session_scope() as session:
        sub = session.get(Subscription, sub.id)
        try:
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

                if sub.kind == "gericht" and not _court_matches(
                    gericht_filter, ann.court, ann.address_snippet
                ):
                    stats["filtered"] += 1
                    continue  # passt nicht zum Gericht-Filter (kein Speichern)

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
                "Abo %s (%s): %s gefunden, %s neu, %s bekannt",
                sub.value, sub.kind, stats["found"], stats["new"], stats["kept"],
            )
        except Exception as exc:  # bewusst breit: Fehler sichtbar machen
            if sub is not None:
                sub.last_crawled_at = utcnow()
                sub.last_error = f"{type(exc).__name__}: {exc}"
                try:
                    session.commit()
                except Exception:  # Fehler im Fehlerpfad nie das Original verdecken
                    session.rollback()
            log.exception("Crawl fehlgeschlagen für Abo %s", sub_id)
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
