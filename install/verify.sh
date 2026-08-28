#!/usr/bin/env bash
# ============================================================================
# ImmoDossier – Verifikation (auf dem Proxmox-Host ausführen)
# ----------------------------------------------------------------------------
#   CTID=110 bash install/verify.sh            # Service + Web UI prüfen
#   CTID=110 bash install/verify.sh --reboot   # Reboot-Test: reboot → wieder prüfen
#
# Liefert den Beleg für: Installation → Reboot des LXC → Web UI wieder
# erreichbar (mit Logausgabe).
# ============================================================================
set -euo pipefail

APP="immodossier"
PORT="${IMMO_PORT:-8080}"
REBOOT=0
[ "${1:-}" = "--reboot" ] && REBOOT=1

on_error() {
  local exit_code=$?
  echo "✘ FEHLER: Zeile $1 – '$2' (Exit ${exit_code})" >&2
  echo "--- journalctl (letzte 30 Zeilen) ---" >&2
  pct exec "${CTID}" -- journalctl -u "${APP}.service" -n 30 --no-pager 2>/dev/null | sed 's/^/    /' >&2 || true
  exit "${exit_code}"
}
trap 'on_error $LINENO "$BASH_COMMAND"' ERR

[ "$(id -u)" -eq 0 ] || { echo "Als root ausführen"; exit 1; }
[ -n "${CTID:-}" ] || { echo "CTID=... setzen (z. B. CTID=110 bash install/verify.sh --reboot)"; exit 1; }

verify() {
  echo "▶ Verifikation CT ${CTID}"
  pct exec "${CTID}" -- systemctl is-active --quiet "${APP}.service" \
    || { echo "✘ Service läuft nicht"; return 1; }
  echo "  ✔ systemctl is-active: ${APP}.service läuft"

  CT_IP="$(pct exec "${CTID}" -- hostname -I | awk '{print $1}')"
  HTTP_CODE="$(pct exec "${CTID}" -- curl -sS -o /dev/null -w '%{http_code}' \
    "http://127.0.0.1:${PORT}/healthz" 2>/dev/null || echo "000")"
  [ "${HTTP_CODE}" = "200" ] || { echo "✘ Health-Check im CT: HTTP ${HTTP_CODE}"; return 1; }
  echo "  ✔ Health-Check im CT: HTTP 200"

  HOST_CODE="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 \
    "http://${CT_IP}:${PORT}/healthz" 2>/dev/null || echo "000")"
  [ "${HOST_CODE}" = "200" ] || { echo "✘ Web-UI vom Host nicht erreichbar: HTTP ${HOST_CODE}"; return 1; }
  echo "  ✔ Web-UI vom Host erreichbar: http://${CT_IP}:${PORT} → HTTP 200"
  echo "  CT-IP: ${CT_IP}"
  return 0
}

if [ "${REBOOT}" -eq 1 ]; then
  echo "▶ Reboot-Test: CT ${CTID} wird neu gestartet"
  pct reboot "${CTID}"
  echo "  ⏳ warte auf Container + Service ..."
  for _ in $(seq 1 45); do
    if verify >/dev/null 2>&1; then break; fi
    sleep 2
  done
  verify   # Endgültiger Lauf mit voller Ausgabe (oder ERR-Trap mit Logs)
  echo
  echo "✅ Reboot-Test bestanden: Service + Web UI nach Neustart wieder erreichbar"
else
  verify
  echo
  echo "✅ Verifikation bestanden"
fi
