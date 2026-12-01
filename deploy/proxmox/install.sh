#!/usr/bin/env bash
# Werdens FTP als Debian LXC op Proxmox VE, rechtstreeks vanaf GitHub.
#
# Op de Proxmox-host als root:
#   bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/werdens-ftp/refs/heads/main/deploy/proxmox/install.sh)
#
# Alleen ophalen en controleren, niets aanmaken:
#   FETCH_ONLY=1 bash <(curl -fsSL …/install.sh)
#
# Eigen nummer, vast adres of andere poorten:
#   CTID=140 STATIC_IP=192.168.1.140/24 GATEWAY=192.168.1.1 POORT=21 bash <(curl -fsSL …/install.sh)
set -euo pipefail
REPO="${REPO:-Theberas04/werdens-ftp}"
BRANCH="${BRANCH:-main}"
TARGET_DIR="${TARGET_DIR:-/root/werdens-ftp-proxmox}"
FETCH_ONLY="${FETCH_ONLY:-0}"
SHA="${SHA:-}"

log(){ printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn(){ printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
die(){ printf '\033[1;31m[fout]\033[0m %s\n' "$*" >&2; exit 1; }

# Vangt een vergeten bestand: main.py zegt zelf welke modules het importeert.
controleer_modules() {
  local map="$1" m
  [ -s "$map/main.py" ] || return 0
  for m in $(grep -oE '^from engine[a-z_.]* import|^from engine\.[a-z_]+ import' "$map/main.py" \
      | sed 's/^from //; s/ import.*//' | sort -u); do
    # `engine` is een pakket (map met __init__.py), `engine.opslag` een module.
    local basis="$map/${m//./\/}"
    if [ -f "$basis.py" ] || [ -f "$basis/__init__.py" ]; then continue; fi
    die "main.py importeert $m, maar $basis.py of $basis/__init__.py ontbreekt in de download."
  done
}

if [ "$FETCH_ONLY" != 1 ]; then
  [ "$(id -u)" -eq 0 ] || die "Draai dit als root op de Proxmox-host."
  command -v pct >/dev/null 2>&1 || die "pct niet gevonden: dit is geen Proxmox VE-host."
  [ -e /etc/pve ] || die "/etc/pve ontbreekt: dit is geen Proxmox VE-host."
fi
command -v curl >/dev/null 2>&1 || die "curl ontbreekt; installeer curl en probeer opnieuw."
command -v tar >/dev/null 2>&1 || die "tar ontbreekt; installeer tar en probeer opnieuw."

TMP="$(mktemp -d /tmp/werdens-ftp-install-XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

# Eén archief in plaats van losse bestanden: geen lijst die kan verouderen en
# geen halve installatie als er één bestand mist. De commit-sha komt uit de
# Atom-feed (geen api.github.com: 60 verzoeken per uur) en een tarball van die
# sha verandert nooit meer — dus geen last van CDN-cache.
log "Nieuwste versie bepalen ($REPO, $BRANCH)…"
if [ -z "$SHA" ]; then
  if curl -fsSL --retry 2 --max-time 30 "https://github.com/${REPO}/commits/${BRANCH}.atom" -o "$TMP/commits.atom" 2>/dev/null; then
    SHA="$(grep -oE '[0-9a-f]{40}' "$TMP/commits.atom" | head -1 || true)"
  fi
fi
if [ -n "$SHA" ]; then
  ARCHIEF="https://codeload.github.com/${REPO}/tar.gz/${SHA}"
  log "Ophalen: commit ${SHA:0:12}…"
else
  ARCHIEF="https://codeload.github.com/${REPO}/tar.gz/refs/heads/${BRANCH}"
  warn "Kon de commit niet bepalen; ik haal de tak $BRANCH op."
fi
curl -fsSL --retry 3 --max-time 180 "$ARCHIEF" -o "$TMP/bron.tar.gz" \
  || die "Downloaden mislukte. Is de repository openbaar?"
[ -s "$TMP/bron.tar.gz" ] || die "Leeg archief ontvangen."
tar -xzf "$TMP/bron.tar.gz" -C "$TMP" || die "Uitpakken mislukte."
BRON="$(find "$TMP" -maxdepth 1 -mindepth 1 -type d | head -1)"
[ -n "$BRON" ] && [ -f "$BRON/main.py" ] || die "Onverwachte inhoud in het archief."

# Wat de installatie nodig heeft; docs/ (met de video's en schermafbeeldingen) blijft thuis.
log "Klaarzetten in $TARGET_DIR…"
rm -rf "$TARGET_DIR"
mkdir -p "$TARGET_DIR"
for deel in main.py engine assets scripts deploy; do
  [ -e "$BRON/$deel" ] || die "$deel ontbreekt in het archief."
  cp -a "$BRON/$deel" "$TARGET_DIR/"
done

grep -q "Werdens FTP" "$TARGET_DIR/engine/web/index.html" || die "index.html lijkt geen Werdens FTP-dashboard."
grep -q 'class FTPServer' "$TARGET_DIR/engine/ftpserver.py" || die "engine/ftpserver.py lijkt onvolledig."
grep -q 'class Dashboard' "$TARGET_DIR/engine/dashboard.py" || die "engine/dashboard.py lijkt onvolledig."
grep -q 'pct create' "$TARGET_DIR/deploy/proxmox/create-werdens-ftp-lxc.sh" || die "LXC-script lijkt onvolledig."
grep -q 'Werdens FTP' "$TARGET_DIR/deploy/installeer.sh" || die "Installatiescript lijkt onvolledig."
controleer_modules "$TARGET_DIR"

python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" "$TARGET_DIR/main.py" \
  || die "main.py is geen geldige Python."

for f in "$TARGET_DIR"/deploy/proxmox/*.sh "$TARGET_DIR"/deploy/*.sh; do
  bash -n "$f" || die "Syntaxfout in $f"
done
chmod +x "$TARGET_DIR"/deploy/proxmox/*.sh "$TARGET_DIR"/deploy/*.sh

if [ "$FETCH_ONLY" = 1 ]; then
  log "FETCH_ONLY=1: de bestanden staan in $TARGET_DIR; er is niets geïnstalleerd."
  find "$TARGET_DIR" -maxdepth 2 | sort | head -30
  exit 0
fi
cd "$TARGET_DIR/deploy/proxmox"
exec ./create-werdens-ftp-lxc.sh