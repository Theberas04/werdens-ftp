#!/usr/bin/env bash
# Richt een bestaande LXC in met Werdens FTP.
# Wordt gestart door create-werdens-ftp-lxc.sh; los:
#   ./provision-werdens-ftp.sh 140
set -euo pipefail
CTID="${1:-${CTID:-}}"
POORT="${POORT:-2121}"
BEHEER_POORT="${BEHEER_POORT:-8081}"
BEHEER_BIND="${BEHEER_BIND:-0.0.0.0}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
DOEL="/root/werdens-ftp-bron"

log(){ printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die(){ printf '\033[1;31[fout]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Draai dit als root op de Proxmox-host."
[ -n "$CTID" ] || die "Geef het container-nummer mee: $0 <ctid>"
pct status "$CTID" >/dev/null 2>&1 || die "Container $CTID bestaat niet."

log "Bestanden naar container $CTID kopiëren…"
pct exec "$CTID" -- mkdir -p "$DOEL" 2>/dev/null || true
# Alleen wat de app nodig heeft; docs/ en test/ blijven thuis.
tar -C "$APP_DIR" -cf - main.py engine assets deploy | pct exec "$CTID" -- tar -C "$DOEL" -xf -

log "Installeren in de container…"
pct exec "$CTID" -- bash -lc "cd $DOEL && BRON=$DOEL POORT='$POORT' BEHEER_POORT='$BEHEER_POORT' BEHEER_BIND='$BEHEER_BIND' bash deploy/installeer.sh"
log "Klaar."