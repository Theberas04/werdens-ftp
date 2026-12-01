#!/usr/bin/env bash
# Werdens FTP in een bestaande LXC bijwerken vanaf GitHub.
#
#   bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/werdens-ftp/refs/heads/main/deploy/proxmox/update-from-github.sh)
#   … 140            (met container-nummer)
set -euo pipefail
CTID="${1:-${CTID:-}}"
REPO="${REPO:-Theberas04/werdens-ftp}"
BRANCH="${BRANCH:-main}"
DOEL="/root/werdens-ftp-update"

log(){ printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn(){ printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
die(){ printf '\033[1;31[fout]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Draai dit als root op de Proxmox-host."
command -v pct >/dev/null || die "pct niet gevonden: dit is geen Proxmox VE-host."

if [ -z "$CTID" ]; then
  CTID="$(pct list 2>/dev/null | awk '$3=="running" {print $1}' | head -1 || true)"
  for kandidaat in $(pct list 2>/dev/null | awk 'NR>1 {print $1}'); do
    if pct config "$kandidaat" 2>/dev/null | grep -q '^hostname: werdens-ftp'; then
      CTID="$kandidaat"; break
    fi
  done
fi
[ -n "$CTID" ] || die "Geen container gevonden; geef het nummer mee: $0 <ctid>"
pct status "$CTID" >/dev/null 2>&1 || die "Container $CTID bestaat niet."
log "Bijwerken in container $CTID…"

SHA=""
if command -v curl >/dev/null; then
  SHA="$(curl -fsSL --retry 2 --max-time 30 "https://github.com/${REPO}/commits/${BRANCH}.atom" 2>/dev/null \
    | grep -oE '[0-9a-f]{40}' | head -1 || true)"
fi
if [ -n "$SHA" ]; then
  URL="https://codeload.github.com/${REPO}/tar.gz/${SHA}"
else
  warn "Kon de commit niet bepalen; ik haal de tak $BRANCH op."
  URL="https://codeload.github.com/${REPO}/tar.gz/refs/heads/${BRANCH}"
fi

pct exec "$CTID" -- bash -lc "set -e; rm -rf $DOEL; mkdir -p $DOEL; cd $DOEL; \
  curl -fsSL --retry 3 --max-time 180 '$URL' -o bron.tar.gz; \
  tar -xzf bron.tar.gz --strip-components=1; \
  BRON=\$PWD bash deploy/installeer.sh"
log "Klaar. De gegevens in /var/lib/werdens-ftp zijn niet aangeraakt."

IP="$(pct exec "$CTID" -- ip -4 -o addr show dev eth0 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1 || true)"
[ -n "$IP" ] && log "Dashboard: http://${IP}:$(pct exec "$CTID" -- bash -lc "cd /opt/werdens-ftp && python3 -c \"import sys; sys.path.insert(0,'.'); from engine.opslag import Opslag; print(Opslag('/var/lib/werdens-ftp').instellingen()['beheer_poort'])\"" 2>/dev/null || echo 8081)/"
