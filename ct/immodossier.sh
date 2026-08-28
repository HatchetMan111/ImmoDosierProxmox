#!/usr/bin/env bash
# ============================================================================
# ImmoDossier – In-Container-Installer
# ----------------------------------------------------------------------------
# Läuft im LXC (Debian 12) und installiert/aktualisiert die App komplett.
# Wird typischerweise von install/immodossier.sh (Proxmox-Host) aufgerufen,
# funktioniert aber auch manuell im Container.
#
# Idempotent: erneuter Lauf = sauberes Update (Daten in data/ bleiben).
#
# Umgebungsvariablen:
#   REPO=HatchetMan111/ImmoDosierProxmox   GitHub-Repo (Standard: siehe unten)
#   BRANCH=main              Branch/Tag
#   IMMO_LOCAL_TAR=/pfad.tar.gz  lokale Quell-TGZ statt Download (Dev/Test)
#   IMMO_PORT=8080           Web-UI-Port
#
# Debug:  bash -x ct/immodossier.sh 2>&1 | tee /tmp/immodossier-ct-debug.log
# ============================================================================
set -euo pipefail

APP="immodossier"
APP_LABEL="ImmoDossier"
INSTALL_DIR="/opt/${APP}"
APP_USER="${APP}"
DATA_DIR="${INSTALL_DIR}/data"
VENV_DIR="${INSTALL_DIR}/.venv"
SERVICE="immodossier.service"
UNIT_SRC="/opt/${APP}/contrib/${SERVICE}"
UNIT_DST="/etc/systemd/system/${SERVICE}"
PORT="${IMMO_PORT:-8080}"

REPO="${REPO:-HatchetMan111/ImmoDosierProxmox}"
BRANCH="${BRANCH:-main}"
LOCAL_TAR="${IMMO_LOCAL_TAR:-}"

LOG_FILE="/tmp/${APP}-install.log"

# Locale-Defaults (verhindert apt-listchanges/perl-Warnungen im minimalen LXC)
export LC_ALL="${LC_ALL:-C.UTF-8}"
export LANG="${LANG:-C.UTF-8}"

# --- Logging: Konsole + Datei (für vollständige Fehlerkette) ---------------
exec > >(tee -a "${LOG_FILE}") 2>&1

on_error() {
  local exit_code=$?
  local line_no=$1
  local cmd=$2
  echo
  echo "─────────────────────────── FEHLER ───────────────────────────"
  echo "Zeile:    ${line_no}"
  echo "Befehl:   ${cmd}"
  echo "Exit-Code: ${exit_code}"
  if systemctl is-active --quiet "${SERVICE}" 2>/dev/null; then :; else
    if systemctl list-unit-files "${SERVICE}" >/dev/null 2>&1; then
      echo "--- journalctl -u ${SERVICE} (letzte 50 Zeilen) ---"
      journalctl -u "${SERVICE}" -n 50 --no-pager || true
    fi
  fi
  echo "--- Log-Auszug (${LOG_FILE}, letzte 25 Zeilen) ---"
  tail -n 25 "${LOG_FILE}" | sed 's/^/    /' || true
  echo "───────────────────────────────────────────────────────────────"
  echo "Debug: bash -x $0 2>&1 | tee ${LOG_FILE}"
  exit "${exit_code}"
}
trap 'on_error $LINENO "$BASH_COMMAND"' ERR

info()    { echo "  ✔ $*"; }
step()    { echo; echo "▶ $*"; }
die()     { echo "  ✘ FEHLER: $*" >&2; exit 1; }

# --- 1. Voraussetzungen -----------------------------------------------------
step "Voraussetzungen prüfen"
[ "$(id -u)" -eq 0 ] || die "Als root ausführen (im LXC: pct exec CTID bash /tmp/...)"
. /etc/os-release
info "OS: ${PRETTY_NAME:-unbekannt}"

step "System-Abhängigkeiten installieren (apt)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip curl ca-certificates sqlite3 >/dev/null
info "apt-Pakete ok"

# --- 2. Quellcode holen ------------------------------------------------------
step "Quellcode beschaffen (${LOCAL_TAR:+lokale Quelle}${LOCAL_TAR:-${REPO}@${BRANCH}})"
mkdir -p "${INSTALL_DIR}"

if [ -n "${LOCAL_TAR}" ]; then
  [ -f "${LOCAL_TAR}" ] || die "Lokale Quelle nicht gefunden: ${LOCAL_TAR}"
  TAR_PATH="${LOCAL_TAR}"
else
  TAR_PATH="/tmp/${APP}-source.tar.gz"
  TAR_URLS=(
    "https://codeload.github.com/${REPO}/tar.gz/refs/heads/${BRANCH}"
    "https://github.com/${REPO}/archive/refs/heads/${BRANCH}.tar.gz"
  )
  TAR_OK=0
  for tar_url in "${TAR_URLS[@]}"; do
    echo "  ⮂ Download: ${tar_url}"
    if curl -fsSL --retry 3 --retry-delay 2 --retry-all-errors --max-time 180 \
         -o "${TAR_PATH}" "${tar_url}"; then
      TAR_OK=1
      break
    fi
  done
  if [ "${TAR_OK}" -ne 1 ]; then
    echo "--- /etc/resolv.conf ---"
    cat /etc/resolv.conf 2>/dev/null || true
    die "Download fehlgeschlagen (${REPO}@${BRANCH}). DNS prüfen – beim Host-Installer wird die Quelle automatisch auf dem Proxmox-Host geladen und in den CT gepusht."
  fi
fi

# Update-Modus: laufenden Dienst stoppen, alten Code entfernen (Daten bleiben)
if [ -d "${INSTALL_DIR}/app" ]; then
  echo "  ⮂ Bestehende Installation erkannt – Update-Modus"
  systemctl stop "${SERVICE}" 2>/dev/null || true
  rm -rf "${INSTALL_DIR}/app" "${INSTALL_DIR}/contrib" "${INSTALL_DIR}/install" \
         "${INSTALL_DIR}/tests" "${INSTALL_DIR}/requirements.txt" \
         "${INSTALL_DIR}/requirements-dev.txt"
fi

tar -xzf "${TAR_PATH}" -C "${INSTALL_DIR}" --strip-components=1
info "Quellcode nach ${INSTALL_DIR} entpackt"

# --- 3. Service-User + Verzeichnisse ----------------------------------------
step "Service-User und Verzeichnisse"
if ! id -u "${APP_USER}" >/dev/null 2>&1; then
  useradd --system --home-dir "${INSTALL_DIR}" --shell /usr/sbin/nologin "${APP_USER}"
  info "User ${APP_USER} angelegt"
else
  info "User ${APP_USER} existiert bereits"
fi
mkdir -p "${DATA_DIR}"
chown -R "${APP_USER}:${APP_USER}" "${INSTALL_DIR}"
info "Verzeichnisse ok (${DATA_DIR} bleibt bei Updates erhalten)"

# --- 4. Python-Umgebung ------------------------------------------------------
step "Python-Umgebung aufbauen (${VENV_DIR})"
rm -rf "${VENV_DIR}"
python3 -m venv "${VENV_DIR}"
"${VENV_DIR}/bin/pip" install --upgrade pip --quiet
"${VENV_DIR}/bin/pip" install --quiet -r "${INSTALL_DIR}/requirements.txt"
chown -R "${APP_USER}:${APP_USER}" "${VENV_DIR}"
info "Abhängigkeiten installiert"

# --- 5. systemd-Unit ---------------------------------------------------------
step "systemd-Unit installieren (${SERVICE})"
[ -f "${UNIT_SRC}" ] || die "Unit-Datei fehlt: ${UNIT_SRC}"
install -m 644 "${UNIT_SRC}" "${UNIT_DST}"
systemctl daemon-reload
systemctl enable "${SERVICE}" >/dev/null
systemctl restart "${SERVICE}"
info "Service aktiviert und gestartet"

# --- 6. Firewall (falls aktiv) ------------------------------------------------
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow "${PORT}/tcp" >/dev/null 2>&1 || true
  info "UFW: Port ${PORT} freigegeben"
fi

# --- 7. Verifikation ----------------------------------------------------------
step "Verifikation"
sleep 2
systemctl is-active --quiet "${SERVICE}" \
  || { journalctl -u "${SERVICE}" -n 50 --no-pager; die "Service läuft nicht"; }
info "systemd: ${SERVICE} läuft"

HEALTH_OK=0
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then HEALTH_OK=1; break; fi
  sleep 1
done
if [ "${HEALTH_OK}" -ne 1 ]; then
  journalctl -u "${SERVICE}" -n 50 --no-pager
  die "Web-UI antwortet nicht auf http://127.0.0.1:${PORT}/healthz"
fi
info "Web-UI antwortet (HTTP 200 auf localhost:${PORT})"

CT_IP=$(hostname -I 2>/dev/null | awk '{print $1}')

echo
echo "┌──────────────────────────────────────────────────────────────┐"
echo "│  ${APP_LABEL} installiert / aktualisiert"
echo "│                                                              │"
echo "│  Web UI : http://${CT_IP:-<container-ip>}:${PORT}                      "
echo "│  Health : http://${CT_IP:-<container-ip>}:${PORT}/healthz               "
echo "│  Daten  : ${DATA_DIR}"
echo "│  Logs   : journalctl -u ${SERVICE} -f"
echo "│                                                              │"
echo "│  Rechtliches: nutzerverantwortlich – siehe LEGAL.md im Repo. │"
echo "└──────────────────────────────────────────────────────────────┘"
