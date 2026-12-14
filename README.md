# ImmoDossier

**Selbst gehostetes Objekt-Dossier & Zwangsversteigerungs-Monitor** –
local-first, ein LXC-Container auf Proxmox, ein Einzeiler-Installation.

---

## ⚠️ Rechtliches zuerst

> Dieses Repository liefert **nur technische Möglichkeiten**. Jede/r Nutzer:in
> nutzt die Software in **ausschließlich eigener Verantwortung** und haftet
> selbst für Abrufe, Datenverwendung und daraus abgeleitete Entscheidungen.
> **Keine Rechtsberatung.** Details: [LEGAL.md](LEGAL.md) – bitte vorher lesen.

Kurzgefasst:

- **ZVG** (amtliche Bekanntmachungen der Amtsgerichte): respektvoller Abruf –
  Rate-Limit (1,5 s), eigene User-Agent-Kennung, robots.txt, Deduplizierung.
- **Kommerzielle Portale (ImmoScout24 & Co.) werden NICHT gescraped.**
  Es gibt nur einen manuellen Import selbst gelieferter Daten (JSON/CSV).
- Open-Data-Dienste (Nominatim, Overpass) werden rate-limitiert; Deep-Links
  zu Risiko-/Geoportalen sind reine Links – es wird nichts abgerufen.
- Alle Daten bleiben lokal (SQLite im Container), keine Cloud, keine
  Übermittlung an den Betreiber dieses Repos.

---

## Was es tut

| Feature | Beschreibung |
|---|---|
| **ZVG-Monitor** | Suchen nativ im ZVG-Portal: **PLZ-Filter serverseitig** (`Bayern` + `97993, 80331`), Bundesländer oder Gerichte (`Bayern:AG München`); automatischer Crawl, Deduplizierung. **Robots-konform:** das Portal untersagt automatische Detail-Abrufe – der Crawler wertet daher nur die Suchergebnislisten aus (dort stehen Aktenzeichen, Objekt/Lage mit PLZ, Verkehrswert, Termin) |
| **Alerts** | Regelbasiert (neue Bekanntmachung u. a.), Versand als Digest via **ntfy** und/oder **E-Mail** (Apprise) |
| **Objekt-Dossier** | Geokodierung (Nominatim/OSM) → Umkreis-Analyse (Overpass: ÖPNV, Schulen, Einkauf …) → Deep-Links (Hochwasser, Lärm, Klima, Regionaldaten – verifizierte URLs) → Rechnung |
| **Quellen (optional)** | Eigene Immobilienportale selbst definieren – per **Firecrawl** (eigenes Konto/API-Key, Eingabemaske in der Web-UI) oder respektvollem Direkt-HTTP. Generischer Extraktor (JSON-LD/schema.org + Heuristik). **Kein Portal vorkonfiguriert, Rechtsverantwortung beim Nutzer** (Bestätigungspflicht beim Anlegen, LEGAL.md) |
| **Rechnung** | Mietrendite (inkl. Kaufnebenkosten), Mietmultiplikator, Abweichung Preis ↔ Verkehrswert |
| **Import** | Eigene Objektdaten als JSON oder CSV einfügen; Aktenzeichen verknüpft mit ZVG-Einträgen |
| **Web UI** | Dashboard, Objekte, ZVG-Monitor, Quellen, Import, Einstellungen – komplett lokal |

## Installation (Einzeiler auf dem Proxmox-Host)

```bash
bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/ImmoDosierProxmox/main/install/immodossier.sh)"
```

- Erstellt selbstständig einen **unprivilegierten LXC** (Debian 12,
  Standard: 2 vCPU / 2 GB RAM / 8 GB Disk, `onboot=1`, `nesting=1`).
- CTID und Ressourcen interaktiv wählbar; unbeaufsichtigt mit `HEADLESS=1`:

```bash
HEADLESS=1 CTID=110 bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/ImmoDosierProxmox/main/install/immodossier.sh)"
```

- **Idempotent:** erneuter Lauf = sauberes Update (Daten in `/opt/immodossier/data` bleiben).

Am Ende erscheint die finale URL, z. B.:

```
┌────────────────────────────────────────────────────────────────────┐
│  ImmoDossier installiert – CT 110 (immodossier)
│
│  Web UI : http://192.168.1.50:8080
│  Health : http://192.168.1.50:8080/healthz
└────────────────────────────────────────────────────────────────────┘
```

### Erste Schritte in der Web-UI

1. **ZVG-Monitor** → Abo anlegen. Empfohlen: **PLZ-Filter**, z. B.
   `Bayern:80331,86150` (nur Bekanntmachungen, in deren Text diese PLZ vorkommt).
   Alternativ `Bayern:AG München` (Gericht) oder `Bayern` (ganzes Bundesland).
2. **Einstellungen** → Notify-URL hinterlegen (z. B. `ntfy://server/topic`
   oder `mailto://user:pass@smtp/empfaenger@x.de`) → „Testbenachrichtigung senden".
3. **Objekte** → Objekt anlegen → „Dossier aktualisieren".
4. Optional **Quellen**: eigene Portal-Abfragen per Firecrawl-API-Key oder
   Direkt-HTTP anlegen (Bestätigung zur Eigenverantwortung nötig; Resultate
   erscheinen als Objekte mit Status „quelle" + Rohdaten im Dossier).

## Update / Deinstallation / Verifikation

```bash
# Update (idempotent, Daten bleiben):
CTID=110 bash install/update.sh

# Verifikation inkl. Reboot-Test (Installation → reboot → Web UI wieder da):
CTID=110 bash install/verify.sh
CTID=110 bash install/verify.sh --reboot

# Deinstallation:
CTID=110 SCOPE=app bash install/uninstall.sh   # nur App + Daten im CT
CTID=110 SCOPE=ct  bash install/uninstall.sh   # kompletter Container
```

## Fehlerdiagnose (vollständige Fehlerkette)

- Install-Script: loggt alles nach `/tmp/immodossier-install.log` und gibt bei
  Fehlern **Zeile, Befehl, Exit-Code + Log-Auszug** aus.
  Verbose: `DEBUG=1` (bash -x).
- App-Logs im Container: `pct exec <CTID> journalctl -u immodossier.service -n 100 --no-pager`
- App-Datei-Log: `/opt/immodossier/data/app.log` (rotierend, mit Tracebacks)
- Enrichment-Fehler pro Schritt sichtbar als Dossier-Item vom Typ `error`.

### Häufige Installationsprobleme

| Symptom | Ursache | Fix |
|---|---|---|
| `Could not resolve host: codeload.github.com` im CT | DNS des Containers löst nicht alle Domains auf | Entweder `PCT_DNS=8.8.8.8` beim Einzeiler setzen oder einfach neu ausführen: der Installer lädt den Quellcode **auf dem Host** (hat meist Internet) und pusht ihn in den CT |
| apt-Pakete langsam/fehlerhaft | temporäres Spiegel-Problem | erneuter Lauf (idempotent) |
| `Web-UI vom Host nicht erreichbar` | Firewall/Netz | `pct exec <CTID> curl -v localhost:8080/healthz` im CT testen, dann vom Host auf die CT-IP |

Einzeiler mit erzwungenem DNS:

```bash
PCT_DNS=8.8.8.8 bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/ImmoDosierProxmox/main/install/immodossier.sh)"
```

## Architektur

```
install/immodossier.sh      Proxmox-Host: erstellt LXC (pct), pusht Installer
ct/immodossier.sh           im CT: apt, venv, systemd, Verify  (idempotent)
contrib/immodossier.service systemd: Restart=always, After=network-online.target
app/
  main.py                   FastAPI + Jinja2 (Web UI, /healthz)
  config.py                 IMMO_*-Env, Defaults
  database.py / models.py   SQLite (SQLAlchemy): objects, auctions,
                            dossier_items, subscriptions, alert_rules, ...
  scheduler.py              APScheduler: ZVG-Crawl (Intervall), Digest 08:00 UTC,
                            Quellen-Poll (interval_hours)
  services/
    http.py                 Rate-Limiter, UA, robots.txt-Cache
    zvg.py                  ZVG-Fetcher + Heuristik-Parser + DB-Sync
                            (Abos: bundesland / gericht / PLZ-Filter)
    sources.py              Nutzer-Quellen: Firecrawl/HTTP, generischer
                            Extraktor (JSON-LD + Heuristik) – ohne Vorgaben
    geocode.py              Nominatim (1 req/s, Cache am Objekt)
    enrich_radius.py        Overpass-Umkreisanalyse
    enrich_links.py         konfigurierbare Deep-Link-Vorlagen
    calc.py                 Rendite / Multiplikator / Abweichung
    import_portal.py        JSON/CSV-Nutzerimport (kein Scraping!)
    notify.py               Apprise (ntfy/SMTP), Alert-Queue
    enrichment.py           Orchestrator (Fehler pro Schritt dokumentiert)
tests/                      pytest: Parser-Fixtures, Calc, Import, Web-Smoke
```

**Datenquellen:** zvg-portal.de (amtliche Bekanntmachungen) · Nominatim/Overpass
(ODbL, © OpenStreetMap-Mitwirkende) · Deep-Links zu UBA, BfG, DWD & Co.
Alle optional konfigurierbar (`IMMO_NOMINATIM_BASE`, `IMMO_OVERPASS_URL`, …),
daher auch mit eigenen/self-hosted Instanzen nutzbar.

## Entwicklung

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
pytest -q                      # 60 Tests
bash -n install/*.sh ct/*.sh && shellcheck -S warning install/*.sh ct/*.sh
IMMO_PORT=8091 uvicorn app.main:app --reload   # Web UI lokal
```

CI (.github/workflows/ci.yml): pytest + bash -n + ShellCheck bei jedem Push.

### Grenzen (ehrlich)

- Das ZVG-Portal zeigt in der Ergebnisliste **keine Gerichtsnamen** (stehen
  nur auf Detailseiten, die laut robots.txt nicht automatisch abgerufen
  werden dürfen). Das Gericht-Abo matcht daher heuristisch über den Ort im
  Adresstext – für präzise Filter ist der **PLZ-Filter der empfohlene Weg**.
- Die ZVG-Landesportale ändern gelegentlich ihr HTML – der Parser arbeitet
  mit Heuristiken (Aktenzeichen-/Datums-/Verkehrswert-Muster) und Fehlern
  in `subscriptions.last_error`; neue Formate → Fixture + Parser ergänzen.

## Lizenz

MIT – siehe [LICENSE](LICENSE). Nutzung auf eigene Verantwortung, siehe
[LEGAL.md](LEGAL.md).
