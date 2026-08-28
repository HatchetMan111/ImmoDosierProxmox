#!/usr/bin/env bash
# ============================================================================
# ImmoDossier – Deinstallation (auf dem Proxmox-Host ausführen)
# ----------------------------------------------------------------------------
#   CTID=110 SCOPE=app  bash install/uninstall.sh   # nur App + Daten im CT
#   CTID=110 SCOPE=ct   bash install/uninstall.sh   # kompletten Container löschen
# ============================================================================
set -euo pipefail

APP="immodossier"
SCOPE="${SCOPE:-app}"

[ "$(id -u)" -eq 0 ] || { echo "Als root ausführen"; exit 1; }
command -v pct >/dev/null 2>&1 || { echo "Nur auf Proxmox-Host ausführen"; exit 1; }
[ -n "${CTID:-}" ] || { echo "CTID=... setzen"; exit 1; }
pct status "${CTID}" >/dev/null 2>&1 || { echo "CT ${CTID} existiert nicht"; exit 1; }

if [ "${SCOPE}" = "ct" ]; then
  echo "▶ Lösche kompletten Container ${CTID} (inkl. Daten!)"
  pct stop "${CTID}" 2>/dev/null || true
  pct destroy "${CTID}" --purge
  echo "  ✔ CT ${CTID} entfernt"
else
  echo "▶ Entferne ${APP} in CT ${CTID} (Container bleibt)"
  pct exec "${CTID}" -- systemctl disable --now "${APP}.service" 2>/dev/null || true
  pct exec "${CTID}" -- rm -f "/etc/systemd/system/${APP}.service"
  pct exec "${CTID}" -- systemctl daemon-reload
  pct exec "${CTID}" -- rm -rf "/opt/${APP}"
  echo "  ✔ App, Service und Daten unter /opt/${APP} entfernt"
fi
