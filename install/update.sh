#!/usr/bin/env bash
# ============================================================================
# ImmoDossier – Update (auf dem Proxmox-Host ausführen)
# ----------------------------------------------------------------------------
#   CTID=110 bash install/update.sh
# oder CTID weglassen: auto-Erkennung über Tag "immodossier"
#
# Das In-Container-Script ist idempotent – ein erneuter Lauf ist das Update.
# ============================================================================
set -euo pipefail

APP="immodossier"
REPO="${REPO:-HatchetMan111/ImmoDosierProxmox}"
BRANCH="${BRANCH:-main}"
PORT="${IMMO_PORT:-8080}"
RAW_BASE="https://raw.githubusercontent.com/${REPO}/${BRANCH}"

on_error() {
  local exit_code=$?
  echo "✘ FEHLER: Zeile $1 – '$2' (Exit ${exit_code})" >&2
  echo "  Diagnose: pct exec <CTID> journalctl -u ${APP}.service -n 100 --no-pager" >&2
  exit "${exit_code}"
}
trap 'on_error $LINENO "$BASH_COMMAND"' ERR

[ "$(id -u)" -eq 0 ] || { echo "Als root ausführen"; exit 1; }
command -v pct >/dev/null 2>&1 || { echo "Nur auf Proxmox-Host ausführen"; exit 1; }

if [ -z "${CTID:-}" ]; then
  CTID="$(for c in $(pct list | awk 'NR>1 {print $1}'); do
            pct config "$c" 2>/dev/null | grep -q "tags:.*${APP}" && echo "$c" && break
          done)"
  [ -n "${CTID}" ] || { echo "Kein ${APP}-CT gefunden (Tag '${APP}'). CTID=... setzen."; exit 1; }
fi

echo "▶ Update ${APP} in CT ${CTID}"
pct exec "${CTID}" -- test -d "/opt/${APP}" || { echo "CT ${CTID} hat keine ${APP}-Installation"; exit 1; }

pct exec "${CTID}" -- env REPO="${REPO}" BRANCH="${BRANCH}" bash "/tmp/${APP}-ct.sh" 2>/dev/null \
  || {
    echo "  ⮂ ct-Script fehlt im CT – lade neu und pushe"
    curl -fsSL --max-time 60 -o "/tmp/${APP}-ct.sh" "${RAW_BASE}/ct/${APP}.sh"
    pct push "${CTID}" "/tmp/${APP}-ct.sh" "/tmp/${APP}-ct.sh" --perms 755
    pct exec "${CTID}" -- env REPO="${REPO}" BRANCH="${BRANCH}" bash "/tmp/${APP}-ct.sh"
  }

CT_IP="$(pct exec "${CTID}" -- hostname -I | awk '{print $1}')"
echo "  ✔ Update abgeschlossen: http://${CT_IP}:${PORT}"
