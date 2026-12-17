"""De publieke inleverpagina.

Een aparte, kleine HTTP-server op zijn eigen poort die **alleen** uploaden
aanbiedt via een persoonlijke link per account. Die poort is bedoeld om door een
Cloudflare Tunnel (of een andere reverse proxy) naar buiten te hangen: dan is het
IP-adres van de server niet zichtbaar en hoeft de verzender geen FileZilla te
hebben.

Waarom een eigen poort en niet het dashboard: zo staat er publiek niets anders
open dan dit ene formulier. Het beheer blijft op zijn eigen poort.
"""

from __future__ import annotations

import http.cookies
import json
import mimetypes
import os
import secrets
import posixpath
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import netwerk as N
from . import opslag as O

WEBMAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MAX_LEEG = 8  # lege aanvragen per minuut per token

KOEKNAAM = "werdens_inlever"
SESSIE_SECONDEN = 3 * 3600      # na drie uur opnieuw inloggen
MAX_LOGINPOGINGEN = 8           # per IP per kwartier
POGING_VENSTER = 15 * 60


class InleverServer:
    """Serveert de inleverpagina en neemt uploads aan."""

    def __init__(self, opslag: O.Opslag, ftpserver=None, log=None):
        self.opslag = opslag
        self.ftpserver = ftpserver
        self._log = log or (lambda b: None)
        self.httpd = None
        self.poort = None
        self.fout = ""
        self._teller: dict[str, list] = {}
        self._vergrendeling = threading.Lock()
        self.sessies: dict[str, list] = {}   # sessietoken -> [accountnaam, laatste gebruik]
        self._pogingen: dict[str, list] = {}

    # --- starten --------------------------------------------------------------

    def start(self) -> bool:
        inst = self.opslag.instellingen()
        if not inst.get("inleveren_aan", True):
            return False
        poort = inst.get("publieke_poort")
        poort = 8082 if poort is None else int(poort)
        adres = (inst.get("publieke_bind") or "0.0.0.0", poort)
        try:
            self.httpd = ThreadingHTTPServer(adres, _maak_afhandelaar(self))
        except OSError as fout:
            melding = N.uitleg_bij_fout(adres[0], poort, fout)
            self._log("Inleverpagina kon niet starten: " + melding)
            self.fout = melding
            return False
        self.httpd.daemon_threads = True
        self.poort = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, name="inleveren", daemon=True).start()
        self._log("Inleverpagina luistert op %s:%s" % adres)
        return True

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    # --- sessies (inloggen op de inleverpagina) --------------------------------

    def nieuwe_sessie(self, naam: str) -> str:
        token = secrets.token_urlsafe(24)
        with self._vergrendeling:
            self.sessies[token] = [naam, time.time()]
        return token

    def sessie_account(self, token: str | None):
        """Het account achter een sessie, of None als de sessie niet (meer) geldt."""
        if not token:
            return None
        with self._vergrendeling:
            rij = self.sessies.get(token)
            if rij is None:
                return None
            if time.time() - rij[1] > SESSIE_SECONDEN:
                self.sessies.pop(token, None)
                return None
            rij[1] = time.time()
            naam = rij[0]
        # Rechten kunnen intussen zijn ingetrokken: elke keer opnieuw kijken.
        account = self.opslag.zoek_account(naam)
        if not account or not account.get("aan", True):
            return None
        if "w" not in self.rechten_in_home(account):
            return None
        return account

    def rechten_in_home(self, account: dict) -> str:
        """De rechten die gelden in de hoofdmap van dit account.

        Precies dezelfde berekening als bij FTP: het account zelf, ingeperkt
        door de regels per map, met het pad vanaf de FTP-mainmap.
        """
        basis = account.get("map") or account.get("naam", "")
        regels = O.lees_mapregels(self.opslag.instellingen().get("mapregels"))
        return O.rechten_voor_pad(basis, self.opslag.rechten_van(account), regels)

    def sluit_sessie(self, token: str | None) -> None:
        if token:
            with self._vergrendeling:
                self.sessies.pop(token, None)

    def mag_proberen(self, ip: str) -> bool:
        """Dezelfde grens als bij FTP: `max_inlogpogingen` per kwartier."""
        maximum = int(self.opslag.instellingen().get("max_inlogpogingen") or 4)
        nu = time.time()
        with self._vergrendeling:
            recent = [t for t in self._pogingen.get(ip, []) if nu - t < POGING_VENSTER]
            self._pogingen[ip] = recent
            return len(recent) < max(maximum, 1)

    def meld_poging(self, ip: str) -> None:
        with self._vergrendeling:
            self._pogingen.setdefault(ip, []).append(time.time())

    # --- misbruik afremmen ----------------------------------------------------

    def mag_uploaden(self, token: str) -> bool:
        """Hooguit 120 uploads per uur per account; ruim genoeg, maar geen oneindigheid."""
        nu = time.time()
        with self._vergrendeling:
            momenten = [t for t in self._teller.get(token, []) if nu - t < 3600]
            if len(momenten) >= 120:
                self._teller[token] = momenten
                return False
            momenten.append(nu)
            self._teller[token] = momenten
            return True

    def basis_url(self) -> str:
        inst = self.opslag.instellingen()
        basis = (inst.get("publieke_basis") or "").rstrip("/")
        if basis:
            return basis
        adressen = _adressen()
        adres = (inst.get("publieke_bind") or "").strip()
        if not adres or adres == "0.0.0.0":
            adres = adressen[0] if adressen else "127.0.0.1"
        return "http://%s:%s" % (adres, self.poort or inst.get("publieke_poort") or 8082)

    def link_van(self, account: dict) -> str:
        return "%s/inleveren/%s" % (self.basis_url(), self.opslag.token_van(account["naam"]))

    def login_link(self) -> str:
        """De pagina waar iemand met naam en wachtwoord kan inloggen."""
        return self.basis_url() + "/"


def _adres_geweigerd(inst: dict, ip: str) -> bool:
    """Dezelfde toegangslijsten als bij FTP (Instellingen -> Toegang)."""
    verboden = O.lees_lijst(inst.get("toegang_deny"))
    if verboden and O.in_lijst(ip, verboden):
        return True
    toegestaan = O.lees_lijst(inst.get("toegang_allow"))
    return bool(toegestaan) and not O.in_lijst(ip, toegestaan)


def _adressen() -> list:
    import ipaddress
    import socket
    uit = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            adres = info[4][0]
            if ipaddress.ip_address(adres).is_loopback:
                continue
            if adres not in uit:
                uit.append(adres)
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))
            adres = s.getsockname()[0]
            if not ipaddress.ip_address(adres).is_loopback and adres not in uit:
                uit.append(adres)
        finally:
            s.close()
    except OSError:
        pass
    return uit


def _maak_afhandelaar(server: InleverServer):
    class Afhandelaar(BaseHTTPRequestHandler):
        server_version = "WerdensFTP-Inleveren"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        def handle_one_request(self):
            """Een bezoeker die de verbinding halverwege sluit is geen fout."""
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def log_message(self, formaat, *argumenten):
            return

        # --- hulpjes ----------------------------------------------------------

        def _cli_ent_ip(self) -> str:
            inst = server.opslag.instellingen()
            if inst.get("vertrouw_proxy"):
                for kop in ("CF-Connecting-IP", "X-Forwarded-For"):
                    waarde = (self.headers.get(kop) or "").split(",")[0].strip()
                    if waarde:
                        return waarde
            return self.client_address[0]

        def _https(self) -> bool:
            """Kwam dit verzoek via HTTPS binnen (reverse proxy of Cloudflare)?"""
            proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            if proto == "https":
                return True
            return "https" in (self.headers.get("CF-Visitor") or "").lower()

        def _koek_token(self):
            ruw = self.headers.get("Cookie")
            if not ruw:
                return None
            koek = http.cookies.SimpleCookie()
            try:
                koek.load(ruw)
            except http.cookies.CookieError:
                return None
            return koek[KOEKNAAM].value if KOEKNAAM in koek else None

        def _koppen(self, code: int, soort: str, lengte: int, extra=None):
            self.send_response(code)
            self.send_header("Content-Type", soort)
            self.send_header("Content-Length", str(lengte))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            for sleutel, waarde in (extra or {}).items():
                self.send_header(sleutel, waarde)
            self.end_headers()

        def _json(self, gegevens, code=200, extra=None):
            inhoud = json.dumps(gegevens, ensure_ascii=False).encode("utf-8")
            self._koppen(code, "application/json; charset=utf-8", len(inhoud), extra)
            self.wfile.write(inhoud)

        def _tekst(self, code, tekst):
            inhoud = tekst.encode("utf-8")
            self._koppen(code, "text/html; charset=utf-8", len(inhoud))
            self.wfile.write(inhoud)

        def _lichaam(self, maximum: int):
            lengte = int(self.headers.get("Content-Length") or 0)
            if lengte > maximum:
                raise ValueError("te groot")
            gelezen = 0
            brokken = []
            while gelezen < lengte:
                blok = self.rfile.read(min(65536, lengte - gelezen))
                if not blok:
                    break
                brokken.append(blok)
                gelezen += len(blok)
            return b"".join(brokken)

        # --- routes -----------------------------------------------------------

        def do_GET(self):
            pad = urllib.parse.urlparse(self.path).path
            if pad == "/healthz":
                self._json({"status": "ok"})
                return
            if pad.startswith("/assets/"):
                self._asset(pad)
                return
            if pad == "/api/status":
                account = server.sessie_account(self._koek_token())
                if not account:
                    self._json({"ingelogd": False})
                    return
                inst = server.opslag.instellingen()
                self._json({
                    "ingelogd": True,
                    "account": account.get("naam"),
                    "max_mb": int(inst.get("max_bestandsgrootte_mb") or 0),
                    "blokkeer": O.lees_patronen(inst.get("blokkeer_patronen") or ""),
                })
                return
            if pad.startswith("/api/inleveren/"):
                token = pad.rstrip("/").split("/")[-1]
                account = server.opslag.account_voor_token(token)
                if not account or not account.get("aan", True):
                    self._json({"fout": "Deze link werkt niet meer."}, 404)
                    return
                inst = server.opslag.instellingen()
                self._json({
                    "account": account.get("naam"),
                    "max_mb": int(inst.get("max_bestandsgrootte_mb") or 0),
                    "blokkeer": O.lees_patronen(inst.get("blokkeer_patronen") or ""),
                })
                return
            if pad.startswith("/inleveren/") or pad.startswith("/i/"):
                token = pad.rstrip("/").split("/")[-1]
                account = server.opslag.account_voor_token(token)
                if not account or not account.get("aan", True):
                    self._tekst(404, _foutpagina(
                        "Deze link werkt niet meer",
                        "De link is verlopen of het account is uitgezet. "
                        "Vraag een nieuwe link aan bij Werdens Media."))
                    return
                self._pagina()
                return
            if pad in ("", "/"):
                self._pagina()
                return
            self._tekst(404, _foutpagina(
                "Deze pagina bestaat niet",
                "Gebruik het adres dat u van Werdens Media heeft gekregen."))

        # --- inloggen en uitloggen --------------------------------------------

        def _inloggen(self):
            ip = self._cli_ent_ip()
            if not server.mag_proberen(ip):
                self._json({"fout": "Te veel inlogpogingen. Probeer het over een kwartier "
                                    "opnieuw."}, 429)
                return
            try:
                gegevens = json.loads((self._lichaam(4096) or b"{}").decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._json({"fout": "Ongeldige aanvraag."}, 400)
                return
            if not isinstance(gegevens, dict):
                self._json({"fout": "Ongeldige aanvraag."}, 400)
                return

            inst = server.opslag.instellingen()
            if _adres_geweigerd(inst, ip):
                server.opslag.log("geweigerd", "?", ip, "", 0,
                                  "adres niet toegestaan (inleverpagina)")
                self._json({"fout": inst.get("weiger_bericht") or "Toegang geweigerd."}, 403)
                return

            gebruiker = (gegevens.get("gebruiker") or "").strip()
            wachtwoord = gegevens.get("wachtwoord") or ""
            account, _reden = server.opslag.controleer_login(gebruiker, wachtwoord)

            if not account:
                server.meld_poging(ip)
                server.opslag.log("login_fout", gebruiker or "?", ip, "", 0,
                                  "inleverpagina")
                self._json({"fout": "Onjuiste naam of wachtwoord."}, 401)
                return
            if "w" not in server.rechten_in_home(account):
                server.meld_poging(ip)
                server.opslag.log("geweigerd", account["naam"], ip, "", 0,
                                  "geen schrijfrecht (inleverpagina)")
                self._json({"fout": "Dit account mag geen bestanden plaatsen."}, 403)
                return

            sessie = server.nieuwe_sessie(account["naam"])
            server.opslag.log("login", account["naam"], ip, "", 0, "via inleverpagina")
            koek = "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (
                KOEKNAAM, sessie, SESSIE_SECONDEN)
            if self._https():
                koek += "; Secure"
            self._json({"ok": True, "account": account.get("naam")},
                       extra={"Set-Cookie": koek})

        def _uitloggen(self):
            server.sluit_sessie(self._koek_token())
            self._json({"ok": True},
                       extra={"Set-Cookie": "%s=; Path=/; HttpOnly; Max-Age=0" % KOEKNAAM})

        # --- uploaden ---------------------------------------------------------

        def do_POST(self):
            pad = urllib.parse.urlparse(self.path).path
            if pad == "/api/inloggen":
                self._inloggen()
                return
            if pad == "/api/uitloggen":
                self._uitloggen()
                return
            if pad == "/api/upload":
                account = server.sessie_account(self._koek_token())
                if not account:
                    self._json({"fout": "U bent niet meer ingelogd. Ververs de pagina."}, 401)
                    return
                self._ontvang(account)
                return
            if pad.startswith("/api/inleveren/"):
                token = pad.rstrip("/").split("/")[-1]
                account = server.opslag.account_voor_token(token)
                if not account or not account.get("aan", True):
                    self._json({"fout": "Deze link werkt niet meer."}, 404)
                    return
                self._ontvang(account)
                return
            self._json({"fout": "Onbekend pad."}, 404)

        def _ontvang(self, account: dict):
            if "w" not in server.rechten_in_home(account):
                self._json({"fout": "Dit account mag geen bestanden plaatsen."}, 403)
                return

            inst = server.opslag.instellingen()
            grens_mb = int(inst.get("max_bestandsgrootte_mb") or 0)
            maximum = grens_mb * 1024 * 1024 if grens_mb else 1024 * 1024 * 1024
            try:
                inhoud = self._lichaam(maximum)
            except ValueError:
                self._json({"fout": "Het bestand is te groot (maximaal %s MB)." % grens_mb}, 413)
                return

            if not server.mag_uploaden(account["naam"]):
                self._json({"fout": "Te veel uploads in korte tijd. Probeer het later."}, 429)
                return

            vraag = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            naam = os.path.basename((vraag.get("naam", [""])[0] or "").replace("\\", "/").strip())
            if not naam or naam in (".", ".."):
                self._json({"fout": "Geen bestandsnaam opgegeven."}, 400)
                return
            if len(inhoud) == 0:
                self._json({"fout": "Het bestand is leeg."}, 400)
                return

            patroon = O.patroon_raakt(naam, O.lees_patronen(inst.get("blokkeer_patronen") or ""))
            if patroon:
                server.opslag.log("geweigerd", account["naam"], self._cli_ent_ip(), naam, 0,
                                  "geblokkeerd patroon %s (inleverpagina)" % patroon)
                self._json({"fout": "Dit bestandstype mag niet worden geplaatst (%s)." % patroon}, 415)
                return

            home = server.opslag.home_van(account)
            os.makedirs(home, exist_ok=True)
            doel = os.path.join(home, naam)

            quotum = int(account.get("max_mb") or 0)
            if quotum and O.map_grootte(home)[1] + len(inhoud) > quotum * 1024 * 1024:
                server.opslag.log("geweigerd", account["naam"], self._cli_ent_ip(), naam, 0,
                                  "ruimte vol (inleverpagina)")
                self._json({"fout": "Uw ruimte is vol."}, 507)
                return

            try:
                with open(doel, "wb") as fh:
                    fh.write(inhoud)
            except OSError as fout:
                self._json({"fout": "Opslaan mislukt: %s" % fout}, 500)
                return

            server.opslag.log("upload", account["naam"], self._cli_ent_ip(), naam, len(inhoud),
                              "via inleverpagina")
            self._json({"ok": True, "naam": naam, "bytes": len(inhoud)})

        def _pagina(self):
            with open(os.path.join(WEBMAP, "inleveren.html"), "rb") as fh:
                inhoud = fh.read()
            self._koppen(200, "text/html; charset=utf-8", len(inhoud))
            self.wfile.write(inhoud)

        def _asset(self, pad):
            naam = os.path.basename(pad)
            volledig = os.path.join(WEBMAP, naam)
            if not naam or not os.path.isfile(volledig):
                self._json({"fout": "Onbekend bestand."}, 404)
                return
            with open(volledig, "rb") as fh:
                inhoud = fh.read()
            soort = mimetypes.guess_type(naam)[0] or "application/octet-stream"
            self._koppen(200, soort, len(inhoud), {"Cache-Control": "public, max-age=3600"})
            self.wfile.write(inhoud)

        def do_PUT(self):
            self._json({"fout": "Niet ondersteund."}, 405)

        def do_DELETE(self):
            self._json({"fout": "Niet ondersteund."}, 405)

    return Afhandelaar


def _foutpagina(titel: str, tekst: str) -> str:
    return """<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<style>
 body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
      background:#f4f7fb;color:#0f172a;font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}
 .kaart{background:#fff;border:1px solid #e3eaf4;border-radius:18px;padding:36px;max-width:460px;
        box-shadow:0 1px 2px rgba(15,23,42,.05),0 10px 30px rgba(15,23,42,.07);text-align:center}
 img{height:44px;margin-bottom:18px}
 h1{font-size:19px;margin:0 0 10px}
 p{color:#5b6b83;margin:0}
</style></head><body><div class="kaart">
<img src="/assets/logo.png" alt="Werdens Media"><h1>%s</h1><p>%s</p></div></body></html>""" % (
        titel, titel, tekst)