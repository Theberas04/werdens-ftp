#!/usr/bin/env bash
# Werdens FTP bijwerken op een bestaande machine of LXC.
# Haalt de nieuwste versie van GitHub en herstart de dienst.
#
#   bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/werdens-ftp/refs/heads/main/deploy/bijwerken.sh)
set -euo pipefail

MAP="${MAP:-/opt/werdens-ftp}"
DIENST="${DIENST:-werdens-ftp}"
REPO="${REPO:-Theberas04/werdens-ftp}"
BRANCH="${BRANCH:-main}"

log(){ printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn(){ printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
die(){ printf '\033[1;31m[fout]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Draai dit als root."
command -v curl >/dev/null || die "curl ontbreekt."
[ -d "$MAP" ] || die "$MAP bestaat niet; installeer eerst met deploy/installeer.sh."

TMP="$(mktemp -d /tmp/werdens-ftp-update-XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

# De commit-sha uit de Atom-feed (geen api.github.com: 60 verzoeken per uur).
SHA=""
if curl -fsSL --retry 2 --max-time 30 "https://github.com/${REPO}/commits/${BRANCH}.atom" -o "$TMP/commits.atom" 2>/dev/null; then
  SHA="$(grep -oE '[0-9a-f]{40}' "$TMP/commits.atom" | head -1 || true)"
fi
if [ -n "$SHA" ]; then
  log "Nieuwste commit ${SHA:0:12} ophalen…"
  URL="https://codeload.github.com/${REPO}/tar.gz/${SHA}"
else
  warn "Kon de commit niet bepalen; ik haal de tak $BRANCH op."
  URL="https://codeload.github.com/${REPO}/tar.gz/refs/heads/${BRANCH}"
fi
curl -fsSL --retry 3 --max-time 180 "$URL" -o "$TMP/bron.tar.gz" || die "Downloaden mislukte."
tar -xzf "$TMP/bron.tar.gz" -C "$TMP" || die "Uitpakken mislukte."
BRON="$(find "$TMP" -maxdepth 1 -mindepth 1 -type d | head -1)"
[ -f "$BRON/main.py" ] || die "Onverwachte inhoud in het archief."

# De gegevensmap (accounts, instellingen, logboek, FTP-bestanden) blijft staan.
log "Bestanden vervangen in $MAP (gegevens blijven in /var/lib/werdens-ftp)…"
for deel in main.py engine assets scripts test; do
  [ -e "$BRON/$deel" ] || continue
  rm -rf "$MAP/$deel"
  cp -a "$BRON/$deel" "$MAP/"
done
chown -R root:root "$MAP"
find "$MAP" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true

systemctl restart "$DIENST"
sleep 2
if systemctl is-active --quiet "$DIENST"; then
  log "Bijgewerkt en herstart."
else
  journalctl -u "$DIENST" -n 30 --no-pager || true
  die "De dienst startte niet na de update."
fi
