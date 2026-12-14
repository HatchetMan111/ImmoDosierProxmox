"""FastAPI-Anwendung: Web-UI + API für ImmoDossier."""
from __future__ import annotations

import logging
import logging.handlers
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote_plus

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select

from app import __version__, config
from app.database import init_db, session_scope, get_setting, set_setting
from app.models import AlertLog, Auction, DossierItem, Object, Setting, Source, Subscription

# --------------------------------------------------------------------------
# Logging: Datei + Stdout, mit vollständigen Tracebacks
# --------------------------------------------------------------------------
config.ensure_dirs()
logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[
        logging.handlers.RotatingFileHandler(
            config.LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        ),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("immoodossier.app")

BASE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE / "templates"))


def _fmt_eur(value, decimals: int = 0) -> str:
    """Deutsche Geldformatierung: 280.000 € (0 Dezimalen) bzw. mit Dezimalen."""
    if value is None:
        return "–"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "–"
    s = f"{num:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


def _fmt_pct(value) -> str:
    if value is None:
        return "–"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "–"
    s = f"{num:.1f}".replace(".", ",")
    return f"{s} %"


def _fmt_num(value) -> str:
    if value is None:
        return "–"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if num == int(num):
        s = f"{int(num):,}"
    else:
        s = f"{num:,.2f}"
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
        return s
    return s.replace(",", ".")


templates.env.filters["eur"] = _fmt_eur
templates.env.filters["pct"] = _fmt_pct
templates.env.filters["num"] = _fmt_num


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    from app import scheduler as sched

    sched.start()
    log.info("ImmoDossier %s gestartet auf %s:%s", __version__, config.HOST, config.PORT)
    try:
        yield
    finally:
        sched.shutdown()


app = FastAPI(title="ImmoDossier", version=__version__, docs_url="/api/docs", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------
def _redirect(url: str, msg: str | None = None, err: str | None = None):
    # quote_plus: Meldungen mit &, +, # oder Umlauten dürfen die URL nicht zerbrechen
    if msg:
        url += ("&" if "?" in url else "?") + "msg=" + quote_plus(msg)
    if err:
        url += ("&" if "?" in url else "?") + "err=" + quote_plus(err)
    return RedirectResponse(url, status_code=303)


def _common_ctx(request: Request) -> dict:
    with session_scope() as s:
        return {
            "request": request,
            "version": __version__,
            "obj_count": s.execute(select(func.count(Object.id))).scalar_one(),
            "auc_count": s.execute(select(func.count(Auction.id))).scalar_one(),
            "sub_count": s.execute(select(func.count(Subscription.id))).scalar_one(),
            "pending_alerts": s.execute(
                select(func.count(AlertLog.id)).where(AlertLog.sent_at == None)  # noqa: E711
            ).scalar_one(),
        }


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------
OBJECT_STATUSES = ["offen", "beobachtet", "interessant", "verworfen"]


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    ctx = _common_ctx(request)
    from datetime import datetime, timezone

    from app.services.zvg import parse_auction_date

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with session_scope() as s:
        ctx["latest_auctions"] = list(
            s.execute(
                select(Auction).order_by(Auction.first_seen.desc()).limit(15)
            ).scalars().all()
        )
        ctx["latest_alerts"] = list(
            s.execute(
                select(AlertLog).order_by(AlertLog.created_at.desc()).limit(10)
            ).scalars().all()
        )
        ctx["latest_objects"] = list(
            s.execute(
                select(Object).order_by(Object.created_at.desc()).limit(5)
            ).scalars().all()
        )
        # Nächste anstehende Termine (parsebare Zukunfts-Daten, baldeste zuerst)
        upcoming = []
        for auc in s.execute(select(Auction).limit(500)).scalars().all():
            when = parse_auction_date(auc.auction_date)
            if when and when >= now:
                upcoming.append((when, auc))
        upcoming.sort(key=lambda t: t[0])
        ctx["next_auctions"] = [
            {"auction": auc, "when": when, "days": (when.date() - now.date()).days}
            for when, auc in upcoming[:5]
        ]
        ctx["any_crawled"] = s.execute(
            select(func.count(Subscription.id)).where(Subscription.last_crawled_at != None)  # noqa: E711
        ).scalar_one() > 0
    ctx["notify_configured"] = bool(get_setting("notify_urls", []))
    return templates.TemplateResponse(request, "dashboard.html", ctx)


@app.get("/healthz")
def healthz():
    try:
        with session_scope() as s:
            s.execute(select(Setting)).scalars().first()
        db_ok = True
    except Exception:
        log.exception("Health-Check: DB-Fehler")
        db_ok = False
    return JSONResponse(
        {"status": "ok" if db_ok else "degraded", "version": __version__, "db": db_ok}
    )


# --------------------------------------------------------------------------
# Objekte
# --------------------------------------------------------------------------
PER_PAGE = 25


@app.get("/objects", response_class=HTMLResponse)
def objects_page(request: Request, q: str = "", status: str = "", page: int = 1):
    ctx = _common_ctx(request)
    page = max(1, page)
    with session_scope() as s:
        stmt = select(Object)
        if q.strip():
            like = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    Object.title.ilike(like),
                    Object.city.ilike(like),
                    Object.zip_code.ilike(like),
                    Object.street.ilike(like),
                    Object.aktenzeichen.ilike(like),
                )
            )
        if status.strip():
            stmt = stmt.where(Object.status == status.strip())
        total = s.execute(
            select(func.count()).select_from(stmt.subquery())
        ).scalar_one()
        ctx["objects"] = list(
            s.execute(
                stmt.order_by(Object.created_at.desc())
                .offset((page - 1) * PER_PAGE)
                .limit(PER_PAGE)
            ).scalars().all()
        )
        ctx["statuses"] = [
            r[0]
            for r in s.execute(select(Object.status).distinct()).all()
            if r[0]
        ]
    ctx.update(
        q=q,
        status=status,
        page=page,
        per_page=PER_PAGE,
        total=total,
        total_pages=max(1, (total + PER_PAGE - 1) // PER_PAGE),
    )
    return templates.TemplateResponse(request, "objects.html", ctx)


def _parse_money_fields(price: str, rent_monthly: str, traffic_value: str) -> dict:
    """Gemeinsame Validierung für Anlegen/Editieren. Wirft ValueError."""
    from app.services.calc import parse_de_number

    parsed: dict[str, float | None] = {}
    for field_label, raw in (
        ("Kaufpreis", price),
        ("Kaltmiete", rent_monthly),
        ("Verkehrswert", traffic_value),
    ):
        value = parse_de_number(raw, field=field_label)
        if value is not None and value < 0:
            raise ValueError(f"{field_label} darf nicht negativ sein")
        parsed[field_label] = value
    return parsed


def _clean_status(raw: str) -> str:
    raw = (raw or "").strip()
    return raw if raw in OBJECT_STATUSES else "offen"


@app.post("/objects")
def objects_create(
    title: str = Form(...),
    address: str = Form(""),
    city: str = Form(""),
    zip_code: str = Form(""),
    street: str = Form(""),
    property_type: str = Form(""),
    price: str = Form(""),
    rent_monthly: str = Form(""),
    traffic_value: str = Form(""),
    aktenzeichen: str = Form(""),
    status: str = Form("offen"),
    notes: str = Form(""),
):
    if not title.strip():
        return _redirect("/objects", err="Bitte einen Titel angeben")
    try:
        parsed = _parse_money_fields(price, rent_monthly, traffic_value)
    except ValueError as exc:
        return _redirect("/objects", err=str(exc))

    with session_scope() as s:
        obj = Object(
            title=title.strip(),
            address=address.strip() or None,
            street=street.strip() or None,
            zip_code=zip_code.strip() or None,
            city=city.strip() or None,
            property_type=property_type.strip() or None,
            price=parsed["Kaufpreis"],
            rent_monthly=parsed["Kaltmiete"],
            traffic_value=parsed["Verkehrswert"],
            aktenzeichen=aktenzeichen.strip() or None,
            status=_clean_status(status),
            notes=notes.strip() or None,
        )
        s.add(obj)
        s.flush()
        obj_id = obj.id
    return _redirect(f"/objects/{obj_id}", msg=f"Objekt '{title.strip()}' angelegt")


@app.post("/objects/{obj_id}/edit")
def object_edit(
    obj_id: int,
    title: str = Form(...),
    address: str = Form(""),
    city: str = Form(""),
    zip_code: str = Form(""),
    street: str = Form(""),
    property_type: str = Form(""),
    price: str = Form(""),
    rent_monthly: str = Form(""),
    traffic_value: str = Form(""),
    aktenzeichen: str = Form(""),
    status: str = Form("offen"),
    notes: str = Form(""),
):
    if not title.strip():
        return _redirect(f"/objects/{obj_id}", err="Bitte einen Titel angeben")
    try:
        parsed = _parse_money_fields(price, rent_monthly, traffic_value)
    except ValueError as exc:
        return _redirect(f"/objects/{obj_id}", err=str(exc))

    new_address = address.strip() or None
    new_street = street.strip() or None
    new_zip = zip_code.strip() or None
    new_city = city.strip() or None
    with session_scope() as s:
        obj = s.get(Object, obj_id)
        if obj is None:
            return _redirect("/objects", err=f"Objekt {obj_id} nicht gefunden")
        # Adressänderung entwertet die gecachte Geokodierung (sonst läuft die
        # Umkreis-Analyse mit alten Koordinaten weiter).
        address_changed = (
            obj.address, obj.street, obj.zip_code, obj.city
        ) != (new_address, new_street, new_zip, new_city)
        obj.title = title.strip()
        obj.address = new_address
        obj.street = new_street
        obj.zip_code = new_zip
        obj.city = new_city
        obj.property_type = property_type.strip() or None
        obj.price = parsed["Kaufpreis"]
        obj.rent_monthly = parsed["Kaltmiete"]
        obj.traffic_value = parsed["Verkehrswert"]
        obj.aktenzeichen = aktenzeichen.strip() or None
        obj.status = _clean_status(status)
        obj.notes = notes.strip() or None
        if address_changed:
            obj.lat = None
            obj.lon = None
    msg = "Objekt gespeichert"
    if address_changed:
        msg += " – Adresse geändert, Koordinaten werden beim nächsten Dossier-Lauf neu ermittelt"
    return _redirect(f"/objects/{obj_id}", msg=msg)


@app.get("/objects/export.csv")
def objects_export_csv(q: str = "", status: str = ""):
    """CSV-Export aller (gefilterten) Objekte – z. B. für Excel/Weitergabe."""
    import csv
    import io

    with session_scope() as s:
        stmt = select(Object).order_by(Object.created_at.desc())
        if q.strip():
            like = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    Object.title.ilike(like),
                    Object.city.ilike(like),
                    Object.zip_code.ilike(like),
                    Object.street.ilike(like),
                    Object.aktenzeichen.ilike(like),
                )
            )
        if status.strip():
            stmt = stmt.where(Object.status == status.strip())
        rows = s.execute(stmt).scalars().all()
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(
            ["Titel", "Straße", "PLZ", "Ort", "Adresse", "Typ", "Kaufpreis (€)",
             "Kaltmiete (€/Monat)", "Verkehrswert (€)", "Aktenzeichen", "Status",
             "Breitengrad", "Längengrad", "Quelle (URL)", "Notizen", "Angelegt am"]
        )
        for o in rows:
            writer.writerow([
                o.title, o.street or "", o.zip_code or "", o.city or "",
                o.address or "", o.property_type or "",
                "" if o.price is None else f"{o.price:.2f}".replace(".", ","),
                "" if o.rent_monthly is None else f"{o.rent_monthly:.2f}".replace(".", ","),
                "" if o.traffic_value is None else f"{o.traffic_value:.2f}".replace(".", ","),
                o.aktenzeichen or "", o.status or "",
                "" if o.lat is None else str(o.lat).replace(".", ","),
                "" if o.lon is None else str(o.lon).replace(".", ","),
                o.source_url or "", (o.notes or "").replace("\n", " "),
                o.created_at.strftime("%d.%m.%Y %H:%M") if o.created_at else "",
            ])
    body = "\ufeff" + buf.getvalue()  # BOM: Excel erkennt Umlaute korrekt
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="immodossier-objekte.csv"'},
    )



@app.get("/objects/{obj_id}", response_class=HTMLResponse)
def object_detail(request: Request, obj_id: int):
    ctx = _common_ctx(request)
    with session_scope() as s:
        obj = s.get(Object, obj_id)
        if obj is None:
            return _redirect("/objects", err=f"Objekt {obj_id} nicht gefunden")
        items = list(
            s.execute(
                select(DossierItem)
                .where(DossierItem.object_id == obj_id)
                .order_by(DossierItem.fetched_at.desc())
            ).scalars().all()
        )
        ctx.update(
            obj=obj,
            items=items,
            statuses=OBJECT_STATUSES,
            enrich_enabled=get_setting("enrich_enabled", True),
        )
        return templates.TemplateResponse(request, "object_detail.html", ctx)


@app.post("/objects/{obj_id}/delete")
def object_delete(obj_id: int):
    with session_scope() as s:
        obj = s.get(Object, obj_id)
        if obj:
            s.delete(obj)
    return _redirect("/objects", msg=f"Objekt {obj_id} gelöscht")


@app.post("/objects/{obj_id}/enrich")
def object_enrich(obj_id: int, force: str = Form("")):
    from app.services.enrichment import run_enrichment

    # Master-Schalter aus den Einstellungen respektieren – kein stilles
    # Überschreiben per force-Flag mehr (die UI schickt es nicht mehr mit).
    if not get_setting("enrich_enabled", True):
        return _redirect(
            f"/objects/{obj_id}",
            err="Enrichment ist in den Einstellungen deaktiviert – bitte dort aktivieren",
        )
    try:
        with session_scope() as s:
            obj = s.get(Object, obj_id)
            if obj is None:
                return _redirect("/objects", err=f"Objekt {obj_id} nicht gefunden")
            summary = run_enrichment(s, obj, force=force == "1")
        errors = summary.get("errors", 0)
        if errors:
            return _redirect(
                f"/objects/{obj_id}",
                err=f"Enrichment mit {errors} Fehler(n) – Details im Dossier",
            )
        return _redirect(f"/objects/{obj_id}", msg="Enrichment abgeschlossen")
    except Exception as exc:
        log.exception("Enrichment für Objekt %s fehlgeschlagen", obj_id)
        return _redirect(
            f"/objects/{obj_id}",
            err=f"{type(exc).__name__}: {exc} (Details: /data/app.log)",
        )


# --------------------------------------------------------------------------
# ZVG
# --------------------------------------------------------------------------
@app.get("/zvg", response_class=HTMLResponse)
def zvg_page(request: Request, q: str = ""):
    ctx = _common_ctx(request)
    from app.services.zvg import BUNDESLAENDER

    ctx["bundeslaender"] = BUNDESLAENDER
    with session_scope() as s:
        ctx["subs"] = list(
            s.execute(select(Subscription).order_by(Subscription.created_at)).scalars().all()
        )
        stmt = select(Auction)
        if q.strip():
            like = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    Auction.aktenzeichen.ilike(like),
                    Auction.address_snippet.ilike(like),
                    Auction.court.ilike(like),
                    Auction.bundesland.ilike(like),
                )
            )
        ctx["auc_total"] = s.execute(
            select(func.count()).select_from(stmt.subquery())
        ).scalar_one()
        ctx["auctions"] = list(
            s.execute(stmt.order_by(Auction.first_seen.desc()).limit(100)).scalars().all()
        )
    ctx["q"] = q
    return templates.TemplateResponse(request, "zvg.html", ctx)


@app.post("/zvg/subscriptions")
def zvg_subscription_add(
    kind: str = Form(...),
    value: str = Form(""),
    land: str = Form(""),
    gericht: str = Form(""),
    plz: str = Form(""),
):
    """Akzeptiert zwei Wege:
    1. Strukturiertes Formular (land + gericht/plz) – Standard in der Web-UI
    2. Freitext `value` ("Bayern:80331,86150") – für API/Power-User
    """
    import re as _re

    from app.services.zvg import _parse_abo_value

    kind = (kind or "").strip()
    if kind not in ("bundesland", "gericht", "plz"):
        return _redirect("/zvg", err="Ungültiger Abo-Typ")

    if not value.strip():
        land_name = (land or "").strip()
        if not land_name:
            return _redirect("/zvg", err="Bitte ein Bundesland auswählen")
        if kind == "bundesland":
            value = land_name
        elif kind == "gericht":
            gericht_name = (gericht or "").strip()
            if not gericht_name:
                return _redirect(
                    "/zvg", err="Bitte ein Gericht angeben (z. B. 'AG München')"
                )
            value = f"{land_name}:{gericht_name}"
        else:  # plz
            plzs = [p for p in _re.split(r"[,;\s]+", (plz or "").strip()) if p]
            if not plzs:
                return _redirect(
                    "/zvg", err="Bitte mindestens eine PLZ angeben (z. B. '80331,86150')"
                )
            value = f"{land_name}:{','.join(plzs)}"

    value = value.strip()
    try:
        _parse_abo_value(kind, value)
    except ValueError as exc:
        return _redirect("/zvg", err=str(exc))
    with session_scope() as s:
        exists = s.execute(
            select(Subscription).where(Subscription.kind == kind, Subscription.value == value)
        ).scalar_one_or_none()
        if exists:
            return _redirect("/zvg", err="Abo existiert bereits")
        s.add(Subscription(kind=kind, value=value))
    return _redirect("/zvg", msg=f"Abo '{value}' angelegt")


@app.post("/zvg/subscriptions/{sub_id}/delete")
def zvg_subscription_delete(sub_id: int):
    with session_scope() as s:
        sub = s.get(Subscription, sub_id)
        if sub:
            s.delete(sub)
    return _redirect("/zvg", msg="Abo entfernt")


@app.post("/zvg/subscriptions/{sub_id}/crawl")
def zvg_subscription_crawl(sub_id: int):
    from app.services.zvg import sync_subscription

    with session_scope() as s:
        sub = s.get(Subscription, sub_id)
        sub_value = sub.value if sub else None
    if sub is None:
        return _redirect("/zvg", err="Abo nicht gefunden")
    try:
        stats = sync_subscription(sub)
        msg = f"Crawl '{sub_value}': {stats['found']} im Portal, {stats['new']} neu gespeichert"
        if stats.get("filtered"):
            msg += f", {stats['filtered']} passten nicht zum Gericht-Filter"
        return _redirect("/zvg", msg=msg)
    except Exception as exc:
        log.exception("Manueller Crawl fehlgeschlagen (Abo %s)", sub_id)
        return _redirect(
            "/zvg",
            err=f"Crawl-Fehler: {type(exc).__name__}: {exc} – Details im Log",
        )


@app.post("/zvg/crawl-all")
def zvg_crawl_all():
    from app import scheduler as sched

    sched.trigger_crawl_now()
    return _redirect("/zvg", msg="Crawl aller Abos im Hintergrund gestartet")


@app.post("/zvg/auctions/{auction_id}/to-object")
def auction_to_object(auction_id: int):
    """Bekanntmachung als Objekt übernehmen – der Kern-Workflow:
    Fund im Monitor -> Objekt mit Verkehrswert/AZ/Adresse -> Dossier."""
    from app.services.zvg import auction_to_object_fields

    with session_scope() as s:
        auction = s.get(Auction, auction_id)
        if auction is None:
            return _redirect("/zvg", err="Bekanntmachung nicht gefunden")
        if auction.object_id:
            return _redirect(
                f"/objects/{auction.object_id}",
                msg="Bekanntmachung wurde bereits als Objekt übernommen",
            )
        # Dedupe über Aktenzeichen: existiert schon ein Objekt damit, verknüpfen
        existing_obj = None
        if auction.aktenzeichen:
            existing_obj = s.execute(
                select(Object).where(Object.aktenzeichen == auction.aktenzeichen)
            ).scalars().first()
        if existing_obj is not None:
            auction.object_id = existing_obj.id
            return _redirect(
                f"/objects/{existing_obj.id}",
                msg="Bekanntmachung mit bestehendem Objekt verknüpft",
            )
        obj = Object(**auction_to_object_fields(auction))
        s.add(obj)
        s.flush()
        auction.object_id = obj.id
        obj_id = obj.id
    return _redirect(
        f"/objects/{obj_id}",
        msg="Objekt aus Bekanntmachung übernommen – bitte Stammdaten prüfen, dann „Dossier aktualisieren“",
    )


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------
@app.get("/import", response_class=HTMLResponse)
def import_page(request: Request):
    ctx = _common_ctx(request)
    return templates.TemplateResponse(request, "import.html", ctx)


@app.post("/import")
def import_post(request: Request, payload: str = Form(...)):
    from app.services.import_portal import create_objects_from_import, ImportError_

    try:
        with session_scope() as s:
            result = create_objects_from_import(s, payload)
        return _redirect(
            "/import", msg=f"{result['created']} Objekt(e) aus {result['kind'].upper()} importiert"
        )
    except ImportError_ as exc:
        # Payload erhalten: Nutzer korrigiert nur die fehlerhafte Stelle
        # statt alles neu einzufügen (Redirect hätte den Text gelöscht).
        ctx = _common_ctx(request)
        ctx.update(payload=payload, import_err=f"Import-Fehler: {exc}")
        return templates.TemplateResponse(request, "import.html", ctx)
    except Exception as exc:
        log.exception("Import fehlgeschlagen")
        ctx = _common_ctx(request)
        ctx.update(
            payload=payload,
            import_err=f"{type(exc).__name__}: {exc} – Details im Log (data/app.log)",
        )
        return templates.TemplateResponse(request, "import.html", ctx)


# --------------------------------------------------------------------------
# Einstellungen
# --------------------------------------------------------------------------
@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    ctx = _common_ctx(request)
    ctx["notify_urls"] = "\n".join(get_setting("notify_urls", []))
    ctx["crawl_interval_minutes"] = get_setting("crawl_interval_minutes", 30)
    ctx["enrich_enabled"] = get_setting("enrich_enabled", True)
    ctx["kaufnebenkosten_pct"] = get_setting("kaufnebenkosten_pct", 10.0)
    ctx["link_templates"] = "\n".join(
        f"{t['name']}|{t['url']}" for t in get_setting("link_templates", [])
    )
    return templates.TemplateResponse(request, "settings.html", ctx)


@app.post("/settings")
def settings_save(
    notify_urls: str = Form(""),
    crawl_interval_minutes: str = Form("30"),
    enrich_enabled: str = Form(""),
    kaufnebenkosten_pct: str = Form("10"),
    link_templates: str = Form(""),
):
    urls = [u.strip() for u in notify_urls.splitlines() if u.strip()]
    templates_list = []
    skipped = 0
    for line in link_templates.splitlines():
        if "|" not in line:
            if line.strip():
                skipped += 1
            continue
        name, url = line.split("|", 1)
        if not (name.strip() and url.strip()):
            continue
        if " " in url.strip() or not url.strip().startswith(("http://", "https://")):
            skipped += 1
            continue
        templates_list.append({"name": name.strip(), "url": url.strip()})

    # Erst ALLES validieren, dann speichern – sonst bleibt die DB bei einem
    # Fehler halb-aktualisiert (z. B. neue Notify-URLs trotz Intervall-Fehler).
    try:
        interval = int(crawl_interval_minutes)
    except ValueError:
        return _redirect("/settings", err=f"Ungültiges Intervall: {crawl_interval_minutes!r}")
    if not (5 <= interval <= 10080):
        return _redirect(
            "/settings", err="Crawl-Intervall muss zwischen 5 und 10.080 Minuten liegen"
        )
    try:
        nebenkosten = float(kaufnebenkosten_pct.replace(",", "."))
    except ValueError:
        return _redirect("/settings", err=f"Ungültige Nebenkosten: {kaufnebenkosten_pct!r}")
    if not (0.0 <= nebenkosten <= 50.0):
        return _redirect("/settings", err="Kaufnebenkosten müssen zwischen 0 und 50 % liegen")

    set_setting("notify_urls", urls)
    set_setting("link_templates", templates_list)
    set_setting("crawl_interval_minutes", interval)
    set_setting("enrich_enabled", bool(enrich_enabled))
    set_setting("kaufnebenkosten_pct", nebenkosten)

    from app import scheduler as sched

    sched.schedule_updated()
    msg = "Einstellungen gespeichert"
    if skipped:
        msg += f" – {skipped} ungültige Link-Zeile(n) übersprungen (Format: Name|URL, URL ohne Leerzeichen)"
    return _redirect("/settings", msg=msg)


@app.post("/settings/notify/flush")
def settings_notify_flush():
    """Wartende Alerts sofort als Digest versenden (statt bis 08:00 UTC zu warten)."""
    from app.services.notify import flush_alert_queue

    with session_scope() as s:
        pending = s.execute(
            select(func.count(AlertLog.id)).where(AlertLog.sent_at == None)  # noqa: E711
        ).scalar_one()
    if not pending:
        return _redirect("/settings", msg="Keine wartenden Alerts – nichts zu versenden")
    sent = flush_alert_queue()
    if sent:
        return _redirect("/settings", msg=f"Digest versendet: {sent} Alert(s)")
    return _redirect("/settings", err="Digest konnte nicht gesendet werden (Kanal/Netz prüfen, Details im Log)")


@app.post("/settings/notify/test")
def settings_notify_test():
    from app.services.notify import send

    ok, detail = send(
        "ImmoDossier Testbenachrichtigung",
        f"Test vom {__version__}-Dienst. Wenn du das liest, funktioniert der Kanal.",
    )
    if ok:
        return _redirect("/settings", msg=f"Test gesendet ({detail})")
    return _redirect("/settings", err=f"Test fehlgeschlagen: {detail}")


# --------------------------------------------------------------------------
# Quellen (Firecrawl / HTTP) – nutzerverantwortlich, siehe LEGAL.md
# --------------------------------------------------------------------------
@app.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request):
    ctx = _common_ctx(request)
    with session_scope() as s:
        ctx["sources"] = list(
            s.execute(select(Source).order_by(Source.created_at)).scalars().all()
        )
    return templates.TemplateResponse(request, "sources.html", ctx)


@app.post("/sources")
def sources_add(
    name: str = Form(...),
    kind: str = Form(...),
    url: str = Form(...),
    api_key: str = Form(""),
    interval_hours: str = Form("0"),
    confirm: str = Form(""),
):
    if confirm != "1":
        return _redirect(
            "/sources",
            err="Bitte bestätigen, dass du für die Rechtmäßigkeit der Abfragen verantwortlich bist",
        )
    name, url = name.strip(), url.strip()
    if kind not in ("firecrawl", "http"):
        return _redirect("/sources", err="Ungültiger Quellen-Typ")
    if not url.startswith(("http://", "https://")):
        return _redirect("/sources", err=f"Ungültige URL: {url!r}")
    if kind == "firecrawl" and not api_key.strip():
        return _redirect("/sources", err="Firecrawl-Quelle braucht einen API-Key")
    try:
        interval = max(0, min(168, int(interval_hours)))
    except ValueError:
        return _redirect("/sources", err=f"Ungültiges Intervall: {interval_hours!r}")

    with session_scope() as s:
        exists = s.execute(
            select(Source).where(Source.name == name)
        ).scalar_one_or_none()
        if exists:
            return _redirect("/sources", err=f"Quelle '{name}' existiert bereits")
        s.add(Source(
            name=name,
            kind=kind,
            url=url,
            api_key=api_key.strip() or None,
            interval_hours=interval,
        ))
    return _redirect("/sources", msg=f"Quelle '{name}' angelegt (noch nichts abgefragt)")


@app.post("/sources/{source_id}/scrape")
def sources_scrape(source_id: int):
    from app.services.sources import sync_source

    with session_scope() as s:
        source = s.get(Source, source_id)
        source_name = source.name if source else None
    if source is None:
        return _redirect("/sources", err="Quelle nicht gefunden")
    try:
        with session_scope() as s:
            source = s.get(Source, source_id)
            stats = sync_source(s, source)
        return _redirect(
            "/sources",
            msg=(
                f"Quelle '{source_name}': {stats['found']} gefunden, "
                f"{stats['new']} neu, {stats['skipped']} übersprungen"
            ),
        )
    except Exception as exc:
        log.exception("Quelle %s fehlgeschlagen", source_id)
        return _redirect(
            "/sources",
            err=f"Quelle '{source_name}': {type(exc).__name__}: {exc} – Details im Log",
        )


@app.post("/sources/{source_id}/delete")
def sources_delete(source_id: int):
    with session_scope() as s:
        source = s.get(Source, source_id)
        if source:
            s.delete(source)
    return _redirect("/sources", msg="Quelle entfernt")
