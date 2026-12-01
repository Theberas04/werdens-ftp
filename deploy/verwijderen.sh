#!/usr/bin/env bash
# Werdens FTP verwijderen. De FTP-bestanden en het logboek blijven bewaard
# tenzij je JA=1 meegeeft.
#
#   ./verwijderen.sh              laat /var/lib/werdens-ftp staan
#   JA=1 ./verwijderen.sh         verwijdert ook alle bestanden en accounts
set -euo pipefail

MAP="${MAP:-/opt/werdens-ftp}"
DATAMAP="${DATAMAP:-/var/lib/werdens-ftp}"
DIENST="${DIENST:-werdens-ftp}"
GEBRUIKER="${GEBRUIKER:-werdens-ftp}"
JA="${JA:-0}"

log(){ printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die(){ printf '\033[1;31m[fout]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Draai dit als root."

if [ "$JA" != 1 ]; then
  printf 'Dit verwijdert de dienst en %s. Uw FTP-bestanden in %s blijven staan.\n' "$MAP" "$DATAMAP"
  printf 'Typ "verwijderen" om door te gaan: '
  read -r ANTWOORD
  [ "$ANTWOORD" = "verwijderen" ] || die "Afgebroken."
fi

systemctl stop "$DIENST" 2>/dev/null || true
systemctl disable "$DIENST" 2>/dev/null || true
rm -f "/etc/systemd/system/${DIENST}.service"
systemctl daemon-reload 2>/dev/null || true
rm -rf "$MAP"
log "Programmamap $MAP verwijderd."

if [ "$JA" = 1 ]; then
  rm -rf "$DATAMAP"
  log "Gegevensmap $DATAMAP verwijderd (inclusief bestanden en accounts)."
else
  log "Gegevensmap $DATAMAP bewaard. Handmatig opruimen kan met: rm -rf $DATAMAP"
fi
id "$GEBRUIKER" >/dev/null 2>&1 && userdel "$GEBRUIKER" 2>/dev/null || true
log "Klaar."
