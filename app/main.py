"""FastAPI-Anwendung: Web-UI + API für ImmoDossier."""
from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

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

app = FastAPI(title="ImmoDossier", version=__version__, docs_url="/api/docs")
BASE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")

_SCHEDULER_STARTED = False


@app.on_event("startup")
def startup() -> None:
    global _SCHEDULER_STARTED
    init_db()
    if not _SCHEDULER_STARTED:
        from app import scheduler as sched

        sched.start()
        _SCHEDULER_STARTED = True
    log.info("ImmoDossier %s gestartet auf %s:%s", __version__, config.HOST, config.PORT)


@app.on_event("shutdown")
def shutdown() -> None:
    from app import scheduler as sched

    sched.shutdown()


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------
def _redirect(url: str, msg: str | None = None, err: str | None = None):
    if msg:
        url += ("&" if "?" in url else "?") + "msg=" + msg
    if err:
        url += ("&" if "?" in url else "?") + "err=" + err
    return RedirectResponse(url, status_code=303)


def _common_ctx(request: Request) -> dict:
    with session_scope() as s:
        objects = s.execute(select(Object)).scalars().all()
        auctions = s.execute(select(Auction)).scalars().all()
        subs = s.execute(select(Subscription)).scalars().all()
        pending = s.execute(
            select(AlertLog).where(AlertLog.sent_at == None)  # noqa: E711
        ).scalars().all()
        return {
            "request": request,
            "version": __version__,
            "obj_count": len(objects),
            "auc_count": len(auctions),
            "sub_count": len(subs),
            "pending_alerts": len(pending),
        }


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    ctx = _common_ctx(request)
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
@app.get("/objects", response_class=HTMLResponse)
def objects_page(request: Request):
    ctx = _common_ctx(request)
    with session_scope() as s:
        ctx["objects"] = list(
            s.execute(select(Object).order_by(Object.created_at.desc())).scalars().all()
        )
    return templates.TemplateResponse(request, "objects.html", ctx)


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
    notes: str = Form(""),
):
    def _num(raw: str) -> float | None:
        raw = raw.strip().replace(".", "").replace(",", ".")
        try:
            return float(raw) if raw else None
        except ValueError:
            return None

    with session_scope() as s:
        obj = Object(
            title=title.strip(),
            address=address.strip() or None,
            street=street.strip() or None,
            zip_code=zip_code.strip() or None,
            city=city.strip() or None,
            property_type=property_type.strip() or None,
            price=_num(price),
            rent_monthly=_num(rent_monthly),
            traffic_value=_num(traffic_value),
            notes=notes.strip() or None,
        )
        s.add(obj)
        s.flush()
        obj_id = obj.id
    return _redirect(f"/objects/{obj_id}", msg=f"Objekt {obj_id} angelegt")


@app.get("/objects/{obj_id}", response_class=HTMLResponse)
def object_detail(request: Request, obj_id: int):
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
        ctx = {
            "request": request,
            "obj": obj,
            "items": items,
            "version": __version__,
        }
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
def zvg_page(request: Request):
    ctx = _common_ctx(request)
    from app.services.zvg import BUNDESLAENDER

    ctx["bundeslaender"] = BUNDESLAENDER
    with session_scope() as s:
        ctx["subs"] = list(
            s.execute(select(Subscription).order_by(Subscription.created_at)).scalars().all()
        )
        ctx["auctions"] = list(
            s.execute(
                select(Auction).order_by(Auction.first_seen.desc()).limit(50)
            ).scalars().all()
        )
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
    if sub is None:
        return _redirect("/zvg", err="Abo nicht gefunden")
    try:
        stats = sync_subscription(sub)
        return _redirect(
            "/zvg",
            msg=f"Crawl '{sub.value}': {stats['found']} gefunden, {stats['new']} neu",
        )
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


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------
@app.get("/import", response_class=HTMLResponse)
def import_page(request: Request):
    ctx = _common_ctx(request)
    return templates.TemplateResponse(request, "import.html", ctx)


@app.post("/import")
def import_post(payload: str = Form(...)):
    from app.services.import_portal import create_objects_from_import, ImportError_

    try:
        with session_scope() as s:
            result = create_objects_from_import(s, payload)
        return _redirect(
            "/import", msg=f"{result['created']} Objekt(e) aus {result['kind'].upper()} importiert"
        )
    except ImportError_ as exc:
        return _redirect("/import", err=f"Import-Fehler: {exc}")
    except Exception as exc:
        log.exception("Import fehlgeschlagen")
        return _redirect(
            "/import",
            err=f"{type(exc).__name__}: {exc} – vollständige Kette im Log (data/app.log)",
        )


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

    set_setting("notify_urls", urls)
    set_setting("link_templates", templates_list)
    try:
        interval = max(5, int(crawl_interval_minutes))
    except ValueError:
        return _redirect("/settings", err=f"Ungültiges Intervall: {crawl_interval_minutes!r}")
    set_setting("crawl_interval_minutes", interval)
    set_setting("enrich_enabled", bool(enrich_enabled))
    try:
        set_setting("kaufnebenkosten_pct", float(kaufnebenkosten_pct.replace(",", ".")))
    except ValueError:
        return _redirect("/settings", err=f"Ungültige Nebenkosten: {kaufnebenkosten_pct!r}")

    from app import scheduler as sched

    sched.schedule_updated()
    msg = "Einstellungen gespeichert"
    if skipped:
        msg += f" – {skipped} ungültige Link-Zeile(n) übersprungen (Format: Name|URL, URL ohne Leerzeichen)"
    return _redirect("/settings", msg=msg)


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
    if source is None:
        return _redirect("/sources", err="Quelle nicht gefunden")
    try:
        with session_scope() as s:
            source = s.get(Source, source_id)
            stats = sync_source(s, source)
        return _redirect(
            "/sources",
            msg=(
                f"Quelle '{source.name}': {stats['found']} gefunden, "
                f"{stats['new']} neu, {stats['skipped']} übersprungen"
            ),
        )
    except Exception as exc:
        log.exception("Quelle %s fehlgeschlagen", source_id)
        return _redirect(
            "/sources",
            err=f"Quelle '{source.name}': {type(exc).__name__}: {exc} – Details im Log",
        )


@app.post("/sources/{source_id}/delete")
def sources_delete(source_id: int):
    with session_scope() as s:
        source = s.get(Source, source_id)
        if source:
            s.delete(source)
    return _redirect("/sources", msg="Quelle entfernt")
