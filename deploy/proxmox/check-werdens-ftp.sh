#!/usr/bin/env bash
# Controleert of Werdens FTP goed draait (in een container of op deze machine).
#
#   ./check-werdens-ftp.sh          op de machine zelf
#   ./check-werdens-ftp.sh 140      in LXC 140 op de Proxmox-host
set -uo pipefail
CTID="${1:-}"
DIENST="${DIENST:-werdens-ftp}"

groen(){ printf '\033[1;32m[ok]\033[0m %s\n' "$*"; }
rood(){ printf '\033[1;31m[fout]\033[0m %s\n' "$*"; }
warn(){ printf '\033[1;33m[!]\033[0m %s\n' "$*"; }

draai(){
  if [ -n "$CTID" ]; then pct exec "$CTID" -- bash -lc "$*"; else bash -lc "$*"; fi
}

FOUTEN=0
controleer(){
  if draai "$2" >/dev/null 2>&1; then groen "$1"; else rood "$1"; FOUTEN=$((FOUTEN+1)); fi
}

controleer "python3 aanwezig"        "command -v python3"
controleer "programma aanwezig"      "[ -f /opt/werdens-ftp/main.py ]"
controleer "dienst actief"           "systemctl is-active --quiet $DIENST"
controleer "proces luistert"         "ss -ltn | grep -q ':'"

POORT="$(draai "cd /opt/werdens-ftp && python3 -c \"import sys; sys.path.insert(0,'.'); from engine.opslag import Opslag; print(Opslag('/var/lib/werdens-ftp').instellingen()['poort'])\"" 2>/dev/null | tr -d '\r')"
BEHEER="$(draai "cd /opt/werdens-ftp && python3 -c \"import sys; sys.path.insert(0,'.'); from engine.opslag import Opslag; print(Opslag('/var/lib/werdens-ftp').instellingen()['beheer_poort'])\"" 2>/dev/null | tr -d '\r')"

if [ -n "$POORT" ]; then
  controleer "FTP-poort $POORT luistert"      "ss -ltn | grep -q ':$POORT '"
  controleer "dashboard-poort $BEHEER antwoordt" "curl -fsS -m 5 -o /dev/null http://127.0.0.1:$BEHEER/healthz || curl -fsS -m 5 -o /dev/null http://127.0.0.1:$BEHEER/"
else
  warn "Kon de poorten niet lezen; is de app al een keer gestart?"
fi

controleer "TLS-certificaat aanwezig" "[ -s /var/lib/werdens-ftp/certificaat.pem ]"
controleer "geen pip-afhankelijkheden nodig" "python3 -c 'import ssl, sqlite3, http.server'"

echo
if [ "$FOUTEN" -eq 0 ]; then
  groen "Alles in orde."
  exit 0
fi
rood "$FOUTEN controle(s) mislukt. Zie: journalctl -u $DIENST -n 50"
exit 1
