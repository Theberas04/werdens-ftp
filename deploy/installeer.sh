#!/usr/bin/env bash
# Werdens FTP installeren op een Debian-machine of in een LXC.
# Draai dit vanuit de map met main.py, of met BRON=<pad> naar die map.
#
#   ./installeer.sh
#   POORT=21 BEHEER_POORT=8081 ./installeer.sh
set -euo pipefail

MAP="${MAP:-/opt/werdens-ftp}"
DIENST="${DIENST:-werdens-ftp}"
GEBRUIKER="${GEBRUIKER:-werdens-ftp}"
POORT="${POORT:-2121}"
BEHEER_POORT="${BEHEER_POORT:-8081}"
# Adres van het beheerdashboard. Leeg = één keer vragen (als er een toetsenbord is).
BEHEER_BIND="${BEHEER_BIND:-}"
PASSIEF_VAN="${PASSIEF_VAN:-60000}"
PASSIEF_TOT="${PASSIEF_TOT:-60010}"
BRON="${BRON:-$(pwd)}"
DATAMAP="${DATAMAP:-/var/lib/werdens-ftp}"

log(){ printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn(){ printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
die(){ printf '\033[1;31m[fout]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Draai dit als root."
[ -f "$BRON/main.py" ] || die "main.py niet gevonden in $BRON (zet BRON=…)."
[ -f "$BRON/engine/ftpserver.py" ] || die "engine/ftpserver.py ontbreekt; de bron is onvolledig."

# De standaard Debian-container heeft soms geen python3; die halen we eerst op.
if ! command -v python3 >/dev/null 2>&1; then
  log "Python 3 installeren…"
  apt-get update -qq 2>/dev/null || true
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 ca-certificates >/dev/null 2>&1 || true
fi
command -v python3 >/dev/null || die "python3 ontbreekt en kon niet geïnstalleerd worden (geen internet in de container?)."
PYVERSIE="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
log "Python $PYVERSIE"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
  || die "Python 3.9 of nieuwer is nodig; gevonden $PYVERSIE."

# Werdens FTP gebruikt alleen de standaardbibliotheek; er is geen pip nodig.
python3 -c "import ssl, sqlite3, http.server, socketserver" \
  || die "Deze Python mist ssl of sqlite3; installeer python3-full."

# ---------------------------------------------------------------- bestanden
if [ "$(readlink -f "$BRON")" != "$(readlink -f "$MAP" 2>/dev/null || echo "$MAP")" ]; then
  mkdir -p "$MAP"
  for deel in main.py engine assets scripts test; do
    [ -e "$BRON/$deel" ] || continue
    rm -rf "$MAP/$deel"
    cp -a "$BRON/$deel" "$MAP/"
  done
fi
mkdir -p "$DATAMAP"

id "$GEBRUIKER" >/dev/null 2>&1 || useradd --system --home "$DATAMAP" --shell /usr/sbin/nologin "$GEBRUIKER"
chown -R "$GEBRUIKER:$GEBRUIKER" "$DATAMAP"
chown -R root:root "$MAP"

# ------------------------------------------------- dashboardadres (één keer)
# Het dashboard is de deur waardoor je binnenkomt; dat adres zet je hier één keer.
# De FTP-poort en de inleverpagina ken je daarna zelf toe in het dashboard.
if [ -z "$BEHEER_BIND" ] && [ -t 0 ]; then
  BEHEER_BIND="$(PYTHONPATH="$MAP" python3 - "$DATAMAP" <<'PY'
import sys
sys.path.insert(0, "/opt/werdens-ftp")
from engine import installatie
from engine.opslag import Opslag
opslag = Opslag(sys.argv[1])
try:
    if not opslag.instellingen().get("adressen_ingesteld"):
        adres = installatie.vraag_beheer_adres(
            opslag, uitvoer=lambda regel: print(regel, file=sys.stderr))
    else:
        adres = opslag.instellingen().get("beheer_bind") or ""
finally:
    opslag.sluit()
print(adres)
PY
)"
  # Alleen het adres overhouden; de vraag zelf ging naar stderr.
  BEHEER_BIND="$(printf '%s' "$BEHEER_BIND" | tail -n1 | tr -d '[:space:]')"
fi
BEHEER_BIND="${BEHEER_BIND:-0.0.0.0}"
log "Dashboard luistert op ${BEHEER_BIND}:${BEHEER_POORT}"

# ---------------------------------------------------------------- systemd
# Poort 21 vraagt normaal root; met CAP_NET_BIND_SERVICE mag de dienst als
# gewone gebruiker op een lage poort luisteren.
cat > "/etc/systemd/system/${DIENST}.service" <<EOF
[Unit]
Description=Werdens FTP — eigen FTP-server met beheerdashboard
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${GEBRUIKER}
Environment=WERDENS_FTP_MAP=${DATAMAP}
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 ${MAP}/main.py --map ${DATAMAP} --poort ${POORT} --beheer-poort ${BEHEER_POORT} --beheer-bind ${BEHEER_BIND} --geen-browser --geen-vragen
Restart=always
RestartSec=3
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=${DATAMAP}

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload || warn "daemon-reload mislukte; herstart de dienst handmatig."
systemctl enable "$DIENST" >/dev/null 2>&1 || true
systemctl restart "$DIENST"
sleep 2

if systemctl is-active --quiet "$DIENST"; then
  log "Werdens FTP draait."
else
  journalctl -u "$DIENST" -n 30 --no-pager || true
  die "De dienst startte niet; zie de regels hierboven."
fi

# De poorten één keer instellen in de app zelf (de app bewaart ze in de datamap).
PYTHONPATH="$MAP" python3 - "$DATAMAP" "$POORT" "$BEHEER_POORT" "$PASSIEF_VAN" "$PASSIEF_TOT" "$BEHEER_BIND" <<'PY' || warn "Instellingen zetten mislukte; stel ze in via het dashboard."
import sys
sys.path.insert(0, "/opt/werdens-ftp")
from engine.opslag import Opslag
opslag = Opslag(sys.argv[1])
opslag.bewaar_instellingen({"poort": int(sys.argv[2]), "beheer_poort": int(sys.argv[3]),
                            "passief_van": int(sys.argv[4]), "passief_tot": int(sys.argv[5]),
                            "beheer_bind": sys.argv[6], "adressen_ingesteld": "1"})
opslag.sluit()
PY

IP="$(ip -4 -o addr show dev eth0 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1 || true)"
IP="${IP:-$(hostname -I 2>/dev/null | awk '{print $1}')}"
cat <<EOF

Werdens FTP staat klaar.

  FTP:          ftp://${IP:-<ip-van-deze-machine>}:${POORT}
  Dashboard:    http://${IP:-<ip-van-deze-machine>}:${BEHEER_POORT}/
  Gegevens:     ${DATAMAP}
  Beheer:       systemctl status ${DIENST}
  Logboek:      journalctl -u ${DIENST} -f
  Bijwerken:    bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/werdens-ftp/refs/heads/main/deploy/proxmox/update-from-github.sh)

Let op: zet in de router ook de FTP-poort (${POORT}) en de passieve reeks
(${PASSIEF_VAN}-${PASSIEF_TOT}) open, anders kunnen bezoekers in passieve modus
geen bestanden uitwisselen.
EOF