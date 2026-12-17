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

import json
import mimetypes
import os
import posixpath
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import opslag as O

WEBMAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MAX_LEEG = 8  # lege aanvragen per minuut per token


class InleverServer:
    """Serveert de inleverpagina en neemt uploads aan."""

    def __init__(self, opslag: O.Opslag, ftpserver=None, log=None):
        self.opslag = opslag
        self.ftpserver = ftpserver
        self._log = log or (lambda b: None)
        self.httpd = None
        self.poort = None
        self._teller: dict[str, list] = {}
        self._vergrendeling = threading.Lock()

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
            self._log("Inleverpagina kon niet starten op %s:%s — %s" % (adres[0], poort, fout))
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

    # --- misbruik afremmen ----------------------------------------------------

    def mag_uploaden(self, token: str) -> bool:
        """Hooguit 120 uploads per uur per link; ruim genoeg, maar geen oneindigheid."""
        nu = time.time()
        with self._vergrendeling:
            momenten = [t for t in self._teller.get(token, []) if nu - t < 3600]
            if len(momenten) >= 120:
                self._teller[token] = momenten
                return False
            momenten.append(nu)
            self._teller[token] = momenten
            return True

    def link_van(self, account: dict) -> str:
        inst = self.opslag.instellingen()
        basis = (inst.get("publieke_basis") or "").rstrip("/")
        if not basis:
            adressen = _adressen()
            basis = "http://%s:%s" % (adressen[0] if adressen else "127.0.0.1",
                                      self.poort or inst.get("publieke_poort") or 8082)
        return "%s/inleveren/%s" % (basis, self.opslag.token_van(account["naam"]))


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
            self._tekst(200, _foutpagina(
                "Werdens Media — bestanden inleveren",
                "Open de persoonlijke link die u heeft gekregen. Daar kunt u uw "
                "bestanden neerzetten."))

        def do_POST(self):
            pad = urllib.parse.urlparse(self.path).path
            if not pad.startswith("/api/inleveren/"):
                self._json({"fout": "Onbekend pad."}, 404)
                return
            token = pad.rstrip("/").split("/")[-1]
            account = server.opslag.account_voor_token(token)
            if not account or not account.get("aan", True):
                self._json({"fout": "Deze link werkt niet meer."}, 404)
                return
            rechten = server.opslag.rechten_van(account)
            if "w" not in rechten:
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

            if not server.mag_uploaden(token):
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