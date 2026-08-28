#!/usr/bin/env bash
# ============================================================================
# ImmoDossier – Proxmox-VE-Installer (Community-Scripts-Stil, self-contained)
# ----------------------------------------------------------------------------
# Einzeiler auf dem Proxmox-Host:
#   bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/ImmoDosierProxmox/main/install/immodossier.sh)"
#
# Erstellt selbstständig einen unprivilegierten LXC (Debian 12) und installiert
# ImmoDossier samt systemd-Service. Idempotent: erneut ausführen = Update.
#
# Umgebungsvariablen (Vorgaben, können interaktiv überschrieben werden):
#   CTID=auto                Container-ID (auto = nächste freie)
#   HN=immodossier           Hostname
#   PCT_DISK=8               Disk (GB)
#   PCT_CORES=2              vCPU
#   PCT_RAM=2048             RAM (MB)
#   PCT_SWAP=512             Swap (MB)
#   PCT_STORAGE=local-lvm    Storage für rootfs
#   PCT_TEMPLATE_STORAGE=local  Storage für Debian-Template
#   PCT_BRIDGE=vmbr0         Netzwerk-Bridge
#   PCT_NET=dhcp             IP (dhcp oder z. B. 192.168.1.50/24,gw=192.168.1.1)
#   REPO=HatchetMan111/ImmoDosierProxmox   GitHub-Repo
#   BRANCH=main              Branch
#   HEADLESS=1               keine Prompts (Defaults/Env), für Testläufe
#   DEBUG=1                  bash -x, vollständiges Log nach /tmp
# ============================================================================
set -euo pipefail

APP="immodossier"
APP_LABEL="ImmoDossier"
HN="${HN:-immodossier}"
PCT_DISK="${PCT_DISK:-8}"
PCT_CORES="${PCT_CORES:-2}"
PCT_RAM="${PCT_RAM:-2048}"
PCT_SWAP="${PCT_SWAP:-512}"
PCT_STORAGE="${PCT_STORAGE:-local-lvm}"
PCT_TEMPLATE_STORAGE="${PCT_TEMPLATE_STORAGE:-local}"
PCT_BRIDGE="${PCT_BRIDGE:-vmbr0}"
PCT_NET="${PCT_NET:-dhcp}"
PCT_DNS="${PCT_DNS:-}"                 # optional: DNS im CT erzwingen, z. B. 8.8.8.8
REPO="${REPO:-HatchetMan111/ImmoDosierProxmox}"
BRANCH="${BRANCH:-main}"
HEADLESS="${HEADLESS:-0}"
DEBUG="${DEBUG:-0}"
PORT="${IMMO_PORT:-8080}"

LOG_FILE="/tmp/${APP}-install.log"
RAW_BASE="https://raw.githubusercontent.com/${REPO}/${BRANCH}"
LOCAL_CT="${IMMO_LOCAL_CT:-}"        # Dev: lokale ct-Script-Datei
LOCAL_TAR="${IMMO_LOCAL_TAR:-}"      # Dev: lokale Quell-TGZ für den Container

# --- Log + Fehlerkette -------------------------------------------------------
exec > >(tee -a "${LOG_FILE}") 2>&1
if [ "${DEBUG}" = "1" ]; then
  set -x
  PS4='+ $(date +%H:%M:%S) [${BASH_SOURCE}:${LINENO}] '
fi

on_error() {
  local exit_code=$?
  echo
  echo "══════════════════════ FEHLER (vollständige Kette) ══════════════════════"
  echo "Zeile:     $1"
  echo "Befehl:    $2"
  echo "Exit-Code: ${exit_code}"
  echo "--- Log-Auszug (${LOG_FILE}, letzte 40 Zeilen) ---"
  tail -n 40 "${LOG_FILE}" | sed 's/^/    /' || true
  echo "─────────────────────────────────────────────────────────────────────────"
  echo "Fehlerdiagnose (Shell): DEBUG=1 bash install/immodossier.sh 2>&1 | tee /tmp/${APP}-debug.log"
  echo "Vollständiges Log: ${LOG_FILE}"
  echo "Container-Logs:  pct exec <CTID> journalctl -u ${APP} -n 100 --no-pager"
  exit "${exit_code}"
}
trap 'on_error $LINENO "$BASH_COMMAND"' ERR

info() { echo "  ✔ $*"; }
step() { echo; echo "▶ $*"; }
die()  { echo "  ✘ FEHLER: $*" >&2; exit 1; }

header_info() {
  clear
  cat <<'EOF'
    __  ___ ____  ___ ____  ___  ____  __  __
   /  |/  _/ __ \/ _ `/ __ \/ _ \/ __ \/ / / /
  / /|_/ // /_/ / , _/ /_/ / , _/ /_/ / /_/ /
 /_/  /_/ \____/_/|_|\____/_/|_|\____/\____/
        ZVG-Monitor & Objekt-Dossier (self-hosted)
EOF
  echo
  echo "  Nische: Zwangsversteigerungen (ZVG) + Open-Data-Anreicherung."
  echo "  Rechtlich: nutzerverantwortlich – siehe LEGAL.md im Repo."
  echo
}

prompt_value() {
  local var_name="$1" prompt_text="$2" current="$3"
  if [ "${HEADLESS}" = "1" ]; then
    eval "${var_name}=\"\${${var_name}:-${current}}\""
    return
  fi
  read -rp "  ${prompt_text} [${current}]: " _input || true
  _input="${_input:-${current}}"
  eval "${var_name}=\${_input}"
}

# --- 1. Host-Checks ----------------------------------------------------------
step "Proxmox-Host prüfen"
[ "$(id -u)" -eq 0 ] || die "Als root auf dem Proxmox-Host ausführen"
command -v pct >/dev/null 2>&1 || die "pct nicht gefunden – nur auf Proxmox-VE-Host ausführen"
if systemd-detect-virt -c 2>/dev/null | grep -qi lxc; then
  die "Läuft bereits in einem Container – auf dem Proxmox-HOST ausführen"
fi
pvesm status >/dev/null 2>&1 || die "Kein funktionierender Storage sichtbar (pvesm status)"
info "Proxmox-Host ok"

step "Datenquelle prüfen"
if [ -z "${LOCAL_CT}" ]; then
  CT_SCRIPT="/tmp/${APP}-ct.sh"
  curl -fsSL --max-time 60 -o "${CT_SCRIPT}" "${RAW_BASE}/ct/${APP}.sh" \
    || die "ct-Script-Download fehlgeschlagen: ${RAW_BASE}/ct/${APP}.sh (REPO-Platzhalter gesetzt? Dann REPO=BENUTZER/REPO setzen)"
  info "ct-Script geladen: ${RAW_BASE}/ct/${APP}.sh"
else
  CT_SCRIPT="${LOCAL_CT}"
  [ -f "${CT_SCRIPT}" ] || die "Lokales ct-Script fehlt: ${CT_SCRIPT}"
  info "ct-Script (lokal): ${CT_SCRIPT}"
fi

# --- 2. Einstellungen --------------------------------------------------------
step "Einstellungen"
CTID="${CTID:-$(pvesh get /cluster/nextid 2>/dev/null || echo 999)}"
prompt_value CTID "Container-ID" "${CTID}"
prompt_value HN   "Hostname" "${HN}"
prompt_value PCT_DISK  "Disk (GB)" "${PCT_DISK}"
prompt_value PCT_CORES "vCPU" "${PCT_CORES}"
prompt_value PCT_RAM   "RAM (MB)" "${PCT_RAM}"
prompt_value PCT_NET   "Netz (dhcp | IP/PREFIX,gw=GW)" "${PCT_NET}"
echo "  → CTID=${CTID}  HN=${HN}  ${PCT_CORES} vCPU / ${PCT_RAM} MB / ${PCT_DISK} GB / ${PCT_NET}"

# --- 3. Debian-Template ------------------------------------------------------
step "Debian-12-Template sicherstellen"
pveam update >/dev/null 2>&1 || true
TEMPLATE="$(pveam available --section system 2>/dev/null | awk '/debian-12-standard/ {print $2}' | sort -V | tail -n1)"
[ -n "${TEMPLATE}" ] || die "Kein debian-12-standard-Template gefunden (pveam available leer?)"
if ! pveam list "${PCT_TEMPLATE_STORAGE}" 2>/dev/null | grep -q "${TEMPLATE}"; then
  pveam download "${PCT_TEMPLATE_STORAGE}" "${TEMPLATE}" >/dev/null
  info "Template heruntergeladen: ${TEMPLATE}"
else
  info "Template vorhanden: ${TEMPLATE}"
fi

# --- 4. Container anlegen / wiederverwenden ----------------------------------
step "Container ${CTID} anlegen oder wiederverwenden"
if pct status "${CTID}" >/dev/null 2>&1; then
  if pct config "${CTID}" 2>/dev/null | grep -q "tags:.*${APP}"; then
    echo "  ⮂ CT ${CTID} gehört zu ${APP_LABEL} – Update-Modus (bestehender Container)"
  else
    die "CT ${CTID} existiert bereits und gehört nicht zu ${APP_LABEL}. Andere CTID wählen."
  fi
else
  pct create "${CTID}" "${PCT_TEMPLATE_STORAGE}:vztmpl/${TEMPLATE}" \
    --hostname "${HN}" \
    --cores "${PCT_CORES}" \
    --memory "${PCT_RAM}" \
    --swap "${PCT_SWAP}" \
    --rootfs "${PCT_STORAGE}:${PCT_DISK}" \
    --net0 "name=eth0,bridge=${PCT_BRIDGE},ip=${PCT_NET},firewall=0" \
    --unprivileged 1 \
    --features nesting=1 \
    --onboot 1 \
    --start 1 \
    --tags "${APP}" \
    --description "${APP_LABEL} – ZVG-Monitor & Objekt-Dossier (self-hosted; nutzerverantwortlich, siehe LEGAL.md)" \
    >/dev/null
  info "LXC ${CTID} erstellt (unprivileged, onboot=1, nesting=1)"
fi

if [ "$(pct status "${CTID}" | awk '{print $2}')" != "running" ]; then
  pct start "${CTID}"
fi
if [ -n "${PCT_DNS}" ]; then
  pct set "${CTID}" --nameserver "${PCT_DNS}"
  info "DNS im CT erzwungen: ${PCT_DNS}"
fi
info "CT ${CTID} läuft"

# --- 5. Netz abwarten --------------------------------------------------------
step "Netzwerk im Container abwarten"
NET_OK=0
for _ in $(seq 1 30); do
  if pct exec "${CTID}" -- getent hosts deb.debian.org >/dev/null 2>&1; then NET_OK=1; break; fi
  sleep 2
done
if [ "${NET_OK}" -ne 1 ]; then
  echo "--- /etc/resolv.conf im CT ---"
  pct exec "${CTID}" -- cat /etc/resolv.conf 2>/dev/null || true
  die "Container hat kein Netz – Bridge/DHCP prüfen oder mit PCT_DNS=8.8.8.8 neu ausführen"
fi
info "DNS (debian) ok"

# PyPI für pip ebenfalls vorab prüfen (spart späte, kryptische pip-Fehler)
if ! pct exec "${CTID}" -- getent hosts pypi.org >/dev/null 2>&1; then
  echo "--- /etc/resolv.conf im CT ---"
  pct exec "${CTID}" -- cat /etc/resolv.conf 2>/dev/null || true
  die "DNS im CT löst pypi.org NICHT auf – pip würde scheitern. Fix: PCT_DNS=8.8.8.8 setzen und neu ausführen"
fi
info "DNS (pypi) ok"

# --- 6. Installer + Quellcode in den Container bringen, ausführen ------------
# Quellcode wird bewusst auf dem HOST geladen (der Host hat nachweislich
# Internet – er hat dieses Script gerade geladen) und per pct push in den CT
# gebracht. So ist der Install unabhängig vom DNS des Containers.
step "${APP_LABEL} im Container installieren"
pct push "${CTID}" "${CT_SCRIPT}" "/tmp/${APP}-ct.sh" --perms 755 >/dev/null

TAR_LOCAL="/tmp/${APP}-source.tar.gz"
if [ -n "${LOCAL_TAR}" ]; then
  cp "${LOCAL_TAR}" "${TAR_LOCAL}"
  info "Quell-TGZ (lokal): ${LOCAL_TAR}"
else
  TAR_URLS=(
    "https://codeload.github.com/${REPO}/tar.gz/refs/heads/${BRANCH}"
    "https://github.com/${REPO}/archive/refs/heads/${BRANCH}.tar.gz"
  )
  TAR_OK=0
  for url in "${TAR_URLS[@]}"; do
    echo "  ⮂ Download auf dem Host: ${url}"
    if curl -fsSL --retry 3 --retry-delay 2 --retry-all-errors --max-time 180 \
         -o "${TAR_LOCAL}" "${url}"; then
      TAR_OK=1
      break
    fi
  done
  if [ "${TAR_OK}" -ne 1 ]; then
    die "Quellcode-Download auf dem HOST fehlgeschlagen (codeload.github.com + github.com). Internet/DNS des Hosts prüfen – oder manuell: IMMO_LOCAL_TAR=/pfad/immo-dossier.tar.gz bash $0"
  fi
  info "Quell-TGZ geladen ($(du -h "${TAR_LOCAL}" | cut -f1))"
fi
pct push "${CTID}" "${TAR_LOCAL}" "/tmp/${APP}-source.tar.gz" >/dev/null

pct exec "${CTID}" -- env REPO="${REPO}" BRANCH="${BRANCH}" IMMO_PORT="${PORT}" \
  IMMO_LOCAL_TAR="/tmp/${APP}-source.tar.gz" bash "/tmp/${APP}-ct.sh"

# --- 7. Verifikation vom Host -------------------------------------------------
step "Verifikation vom Host"
pct exec "${CTID}" -- systemctl is-active --quiet "${APP}.service" \
  || die "Service im CT ${CTID} läuft nicht (pct exec ${CTID} journalctl -u ${APP}.service -n 50)"
info "Service läuft im Container"

CT_IP="$(pct exec "${CTID}" -- hostname -I | awk '{print $1}')"
[ -n "${CT_IP}" ] || die "Konnte Container-IP nicht ermitteln"
if curl -fsS --max-time 10 "http://${CT_IP}:${PORT}/healthz" >/dev/null 2>&1; then
  info "Web-UI erreichbar: http://${CT_IP}:${PORT}/healthz → HTTP 200"
else
  die "Web-UI vom Host nicht erreichbar: http://${CT_IP}:${PORT} (Firewall? Netz?)"
fi

echo
echo "┌────────────────────────────────────────────────────────────────────┐"
echo "│  ${APP_LABEL} installiert – CT ${CTID} (${HN})"
echo "│                                                                    │"
echo "│  Web UI : http://${CT_IP}:${PORT}"
echo "│  Health : http://${CT_IP}:${PORT}/healthz"
echo "│  CT-IP  : ${CT_IP}   ( DHCP: bei Änderung dynamisch )"
echo "│                                                                    │"
echo "│  Logs    : pct exec ${CTID} journalctl -u ${APP}.service -f"
echo "│  Update  : dieses Script erneut ausführen (idempotent)"
echo "│  Reboot  : pct reboot ${CTID}  – Service startet automatisch (onboot=1)"
echo "│                                                                    │"
echo "│  Rechtliches: nur Möglichkeiten, jede/r Nutzer:in haftet selbst    │"
echo "│  (LEGAL.md im Repo). Keine Rechtsberatung.                        │"
echo "└────────────────────────────────────────────────────────────────────┘"
