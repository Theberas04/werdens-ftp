"""Het beheerdashboard van Werdens FTP.

Een eigen HTTP-server op de standaardbibliotheek (`http.server`) met een
Nederlandstalige webinterface. Eén beheerder logt in met een wachtwoord; de
sessie is een cookie. Er wordt geen webframework gebruikt.

Functies: serverstatus, accounts beheren (met een klaar-te-kopiëren uitnodiging
voor verzenders), bestanden bekijken en downloaden, het logboek en de
instellingen.
"""

from __future__ import annotations

import http.cookies
import json
import mimetypes
import os
import posixpath
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import netwerk as N
from . import opslag as O
from .ftpserver import veilig_pad, virtueel_pad, vriendelijke_naam

WEBMAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
SESSIE_SECONDEN = 12 * 3600


def bereikbare_adressen() -> list:
    """De adressen waarop deze server bereikbaar is, zonder loopback.

    Loopback moet er in zijn geheel uit: een machine die zijn eigen hostnaam op
    127.0.1.1 zet, leverde anders dat adres als "het" serveradres op — precies
    het adres dat een verzender niet kan gebruiken.
    """
    import ipaddress
    uit = []

    def voeg_toe(adres):
        try:
            ip = ipaddress.ip_address(adres)
        except ValueError:
            return
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or adres in uit:
            return
        uit.append(adres)

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            voeg_toe(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))
            voeg_toe(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    return uit


class Dashboard:
    def __init__(self, opslag: O.Opslag, server, inlever=None, log=None):
        self.opslag = opslag
        self.ftpserver = server
        self.inlever = inlever
        self._log = log or (lambda b: None)
        self.sessies: dict[str, float] = {}
        self._vergrendeling = threading.Lock()
        self.httpd = None
        self.poort = None
        self.fout = ""
        self._thread = None

    # --- sessies --------------------------------------------------------------

    def nieuwe_sessie(self) -> str:
        token = secrets.token_urlsafe(24)
        with self._vergrendeling:
            self.sessies[token] = time.time()
        return token

    def sessie_geldig(self, token: str | None) -> bool:
        if not token:
            return False
        with self._vergrendeling:
            begin = self.sessies.get(token)
            if begin is None:
                return False
            if time.time() - begin > SESSIE_SECONDEN:
                self.sessies.pop(token, None)
                return False
            self.sessies[token] = time.time()
            return True

    def sluit_sessie(self, token: str | None) -> None:
        if token:
            with self._vergrendeling:
                self.sessies.pop(token, None)

    # --- starten --------------------------------------------------------------

    def start(self) -> bool:
        inst = self.opslag.instellingen()
        # Niet `poort or 8081` gebruiken: poort 0 betekent "kies een vrije poort"
        # en zou dan stilzwijgend 8081 worden, met een botsing tot gevolg.
        poort = inst.get("beheer_poort")
        poort = 8081 if poort is None else int(poort)
        adres = (inst.get("beheer_bind") or "0.0.0.0", poort)
        afhandelaar = _maak_afhandelaar(self)
        try:
            self.httpd = ThreadingHTTPServer(adres, afhandelaar)
        except OSError as fout:
            melding = N.uitleg_bij_fout(adres[0], adres[1], fout)
            self._log("Dashboard kon niet starten: " + melding)
            self.fout = melding
            return False
        self.httpd.daemon_threads = True
        self.poort = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="dashboard", daemon=True)
        self._thread.start()
        self._log("Dashboard luistert op %s:%s" % adres)
        return True

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def verhuis(self, bind: str, poort) -> tuple:
        """Verhuist het dashboard naar een ander adres of een andere poort.

        Lukt het niet — een typefout, een adres dat niet op deze machine staat, een
        bezette poort — dan komt de oude luisteraar terug. Zo sluit je jezelf niet
        buiten en hoef je de app niet opnieuw te starten.
        """
        inst = self.opslag.instellingen()
        oud_bind = inst.get("beheer_bind")
        oud_poort = inst.get("beheer_poort")
        self.stop()
        self.opslag.bewaar_instellingen({"beheer_bind": bind, "beheer_poort": poort,
                                         "adressen_ingesteld": "1"})
        if self.start():
            return True, ""
        fout = self.fout
        self.stop()
        self.opslag.bewaar_instellingen({"beheer_bind": oud_bind, "beheer_poort": oud_poort})
        self.start()
        return False, fout


def _netwerk_overzicht(dashboard: Dashboard) -> dict:
    """Welke dienst luistert waar — en of dat gelukt is."""
    inst = dashboard.opslag.instellingen()
    diensten = []

    def voeg(naam, adres, poort, loopt, fout="", vast=""):
        diensten.append({"naam": naam, "adres": adres or "0.0.0.0",
                         "poort": poort, "loopt": bool(loopt),
                         "fout": fout or "", "poort_vast": vast})

    server = dashboard.ftpserver
    voeg("FTP", inst.get("bind"), inst.get("poort"),
         bool(server and server.loopt()), getattr(server, "fout", ""),
         inst.get("poort"))
    voeg("Dashboard", inst.get("beheer_bind"),
         dashboard.poort or inst.get("beheer_poort"),
         dashboard.httpd is not None, dashboard.fout, inst.get("beheer_poort"))
    if dashboard.inlever:
        voeg("Inleverpagina", inst.get("publieke_bind"),
             dashboard.inlever.poort or inst.get("publieke_poort"),
             dashboard.inlever.httpd is not None, dashboard.inlever.fout,
             inst.get("publieke_poort"))
    return {"adressen": N.lokale_adressen(), "diensten": diensten}


def _maak_afhandelaar(dashboard: Dashboard):
    class Afhandelaar(BaseHTTPRequestHandler):
        server_version = "WerdensFTP"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        # --- hulpjes ----------------------------------------------------------

        def handle_one_request(self):
            """Een bezoeker die de verbinding halverwege sluit is geen fout."""
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def log_message(self, formaat, *argumenten):
            return  # het dashboard houdt zijn eigen logboek bij

        def _cli_ent_ip(self) -> str:
            if dashboard.opslag.instellingen().get("vertrouw_proxy"):
                for kop in ("CF-Connecting-IP", "X-Forwarded-For"):
                    waarde = (self.headers.get(kop) or "").split(",")[0].strip()
                    if waarde:
                        return waarde
            return self.client_address[0]

        def _cookie_token(self):
            ruw = self.headers.get("Cookie")
            if not ruw:
                return None
            koek = http.cookies.SimpleCookie()
            try:
                koek.load(ruw)
            except http.cookies.CookieError:
                return None
            return koek["werdens_ftp_sessie"].value if "werdens_ftp_sessie" in koek else None

        def _ingelogd(self) -> bool:
            return dashboard.sessie_geldig(self._cookie_token())

        def _json(self, gegevens, code=200, extra_headers=None):
            inhoud = json.dumps(gegevens, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(inhoud)))
            self.send_header("Cache-Control", "no-store")
            for sleutel, waarde in (extra_headers or {}).items():
                self.send_header(sleutel, waarde)
            self.end_headers()
            self.wfile.write(inhoud)

        def _fout(self, code, tekst):
            self._json({"fout": tekst}, code)

        def _bestand(self, pad, naam=None, download=True):
            try:
                grootte = os.path.getsize(pad)
                bron = open(pad, "rb")
            except OSError:
                self._fout(404, "Bestand niet gevonden.")
                return
            soort = mimetypes.guess_type(naam or pad)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", soort)
            self.send_header("Content-Length", str(grootte))
            if download:
                self.send_header(
                    "Content-Disposition",
                    "attachment; filename*=UTF-8''%s" % urllib.parse.quote(naam or os.path.basename(pad)))
            self.end_headers()
            with bron:
                while True:
                    blok = bron.read(64 * 1024)
                    if not blok:
                        break
                    self.wfile.write(blok)

        def _lichaam(self, maximum=200 * 1024 * 1024):
            """De aanvraagbody, één keer ingelezen.

            De body moet altijd volledig van de socket gelezen worden, ook als de
            route hem niet gebruikt. Blijft hij staan, dan leest de volgende
            aanvraag op dezelfde keep-alive-verbinding die bytes als commando en
            hangt de browser."""
            if getattr(self, "_ruw", None) is not None:
                return self._ruw
            lengte = int(self.headers.get("Content-Length") or 0)
            if lengte > maximum:
                raise ValueError("Te groot")
            self._ruw = self.rfile.read(lengte) if lengte else b""
            return self._ruw

        def _vraag(self):
            return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)

        def _jsonlichaam(self):
            try:
                return json.loads(self._lichaam(1024 * 1024).decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                return {}

        # --- routes -----------------------------------------------------------

        def do_GET(self):
            pad = urllib.parse.urlparse(self.path).path
            if pad == "/healthz":
                self._json({"status": "ok", "versie": self._versie()})
                return
            if pad in ("/", "/index.html"):
                self._pagina()
                return
            if pad.startswith("/assets/"):
                self._asset(pad)
                return
            if pad.startswith("/api/"):
                if not self._ingelogd():
                    self._fout(401, "Niet ingelogd.")
                    return
                self._api_get(pad)
                return
            self._fout(404, "Onbekend pad.")

        def handle_one_request(self):
            """Zet de bodycache per aanvraag terug.

            De afhandelaar blijft bij HTTP/1.1 staan voor de hele verbinding, dus
            zonder deze regel houdt de tweede aanvraag de body van de eerste vast.
            """
            self._ruw = None
            super().handle_one_request()

        def _lees_aanvraag(self) -> bool:
            """Lees de body vast in; False als hij te groot is."""
            try:
                self._lichaam()
            except ValueError:
                self._fout(413, "Aanvraag te groot.")
                return False
            return True

        def do_POST(self):
            if not self._lees_aanvraag():
                return
            pad = urllib.parse.urlparse(self.path).path
            if pad == "/api/login":
                self._login()
                return
            if pad == "/api/wachtwoord/instellen":
                self._wachtwoord_instellen()
                return
            if pad == "/api/logout":
                dashboard.sluit_sessie(self._cookie_token())
                self._json({"ok": True}, extra_headers={
                    "Set-Cookie": "werdens_ftp_sessie=; Path=/; Max-Age=0"})
                return
            if not self._ingelogd():
                self._fout(401, "Niet ingelogd.")
                return
            self._api_post(pad)

        def do_PUT(self):
            if not self._lees_aanvraag():
                return
            if not self._ingelogd():
                self._fout(401, "Niet ingelogd.")
                return
            self._api_post(urllib.parse.urlparse(self.path).path, methode="PUT")

        def do_DELETE(self):
            if not self._lees_aanvraag():
                return
            if not self._ingelogd():
                self._fout(401, "Niet ingelogd.")
                return
            self._api_post(urllib.parse.urlparse(self.path).path, methode="DELETE")

        # --- pagina's ---------------------------------------------------------

        @staticmethod
        def _versie():
            try:
                from .versie import VERSIE
                return VERSIE
            except Exception:
                return "?"

        def _pagina(self):
            with open(os.path.join(WEBMAP, "index.html"), "rb") as fh:
                inhoud = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(inhoud)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(inhoud)

        def _asset(self, pad):
            naam = os.path.basename(pad)
            volledig = os.path.join(WEBMAP, naam)
            if not naam or not os.path.isfile(volledig):
                self._fout(404, "Onbekend bestand.")
                return
            with open(volledig, "rb") as fh:
                inhoud = fh.read()
            soort = mimetypes.guess_type(naam)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", soort)
            self.send_header("Content-Length", str(len(inhoud)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(inhoud)

        # --- inloggen ---------------------------------------------------------

        def _login(self):
            gegevens = self._jsonlichaam()
            inst = dashboard.opslag.instellingen()
            opgeslagen = inst.get("beheer_wachtwoord_hash") or ""
            if not opgeslagen:
                self._fout(409, "Er is nog geen beheerderswachtwoord ingesteld.")
                return
            if not O.controleer_wachtwoord(gegevens.get("wachtwoord", ""), opgeslagen):
                dashboard.opslag.log("login_fout", gebruiker="beheer",
                                     ip=self._cli_ent_ip(), bericht="dashboard")
                self._fout(401, "Onjuist wachtwoord.")
                return
            token = dashboard.nieuwe_sessie()
            dashboard.opslag.log("login", gebruiker="beheer", ip=self._cli_ent_ip(),
                                 bericht="dashboard")
            self._json({"ok": True}, extra_headers={
                "Set-Cookie": "werdens_ftp_sessie=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d"
                              % (token, SESSIE_SECONDEN)})

        def _wachtwoord_instellen(self):
            inst = dashboard.opslag.instellingen()
            if inst.get("beheer_wachtwoord_hash"):
                self._fout(409, "Er is al een wachtwoord ingesteld.")
                return
            gegevens = self._jsonlichaam()
            wachtwoord = gegevens.get("wachtwoord", "")
            if len(wachtwoord) < 8:
                self._fout(400, "Kies een wachtwoord van minstens 8 tekens.")
                return
            dashboard.opslag.bewaar_instellingen(
                {"beheer_wachtwoord_hash": O.hash_wachtwoord(wachtwoord)})
            token = dashboard.nieuwe_sessie()
            self._json({"ok": True}, extra_headers={
                "Set-Cookie": "werdens_ftp_sessie=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d"
                              % (token, SESSIE_SECONDEN)})

        # --- API --------------------------------------------------------------

        def _api_get(self, pad):
            if pad == "/api/status":
                self._json(self._status())
            elif pad == "/api/accounts":
                self._json({"accounts": self._accounts()})
            elif pad == "/api/bestanden":
                self._bestanden()
            elif pad == "/api/bestanden/download":
                self._download()
            elif pad == "/api/logboek":
                vraag = self._vraag()
                self._json({"gebeurtenissen": dashboard.opslag.logboek(
                    int(vraag.get("aantal", ["200"])[0]),
                    (vraag.get("soort", [""])[0] or None))})
            elif pad == "/api/instellingen":
                inst = dashboard.opslag.instellingen()
                veilig = {k: v for k, v in inst.items() if k != "beheer_wachtwoord_hash"}
                veilig["wachtwoord_ingesteld"] = bool(inst.get("beheer_wachtwoord_hash"))
                veilig["map"] = dashboard.opslag.ftpmap()
                veilig["adressen"] = self._adressen()
                self._json(veilig)
            elif pad == "/api/opslag":
                vraag = self._vraag()
                if vraag.get("pad"):
                    uitslag = dashboard.opslag.controleer_opslag(vraag["pad"][0])
                    uitslag["vrij_tekst"] = O.leesbaar(uitslag["vrij"])
                    uitslag["grootte_tekst"] = O.leesbaar(uitslag["grootte"])
                    self._json(uitslag)
                else:
                    self._json({"huidig": dashboard.opslag.ftpmap(),
                                "standaard": os.path.join(dashboard.opslag.bewaarmap, "ftpmap")})
            elif pad == "/api/netwerk":
                self._json(_netwerk_overzicht(dashboard))
            elif pad == "/api/sessies":
                self._json({"sessies": dashboard.ftpserver.sessieoverzicht()})
            else:
                self._fout(404, "Onbekende route.")

        def _api_post(self, pad, methode=None):
            methode = methode or "POST"
            if pad == "/api/accounts":
                self._account_bewaren()
            elif pad.startswith("/api/accounts/"):
                self._account_actie(pad, methode)
            elif pad == "/api/bestanden/upload":
                self._upload()
            elif pad == "/api/bestanden/map":
                self._map_maken()
            elif pad == "/api/bestanden/rechten":
                self._rechten_zetten()
            elif pad == "/api/bestanden":
                self._verwijder()
            elif pad == "/api/instellingen":
                self._instellingen_bewaren()
            elif pad == "/api/server/start":
                self._json({"ok": dashboard.ftpserver.start(),
                            "fout": dashboard.ftpserver.fout, "status": self._status()})
            elif pad == "/api/server/stop":
                dashboard.ftpserver.stop()
                self._json({"ok": True, "status": self._status()})
            elif pad == "/api/server/herstart":
                ok = dashboard.ftpserver.herstart()
                self._json({"ok": ok, "fout": dashboard.ftpserver.fout, "status": self._status()})
            elif pad == "/api/opslag":
                self._opslag_zetten()
            elif pad == "/api/logboek":
                dashboard.opslag.wis_logboek()
                self._json({"ok": True})
            else:
                self._fout(404, "Onbekende route.")

        # --- gegevens ---------------------------------------------------------

        @staticmethod
        def _adressen():
            return bereikbare_adressen()

        def _status(self):
            opslag = dashboard.opslag
            ftpmap = opslag.ftpmap()
            bestanden, grootte = O.map_grootte(ftpmap)
            import shutil as _shutil
            try:
                vrij = _shutil.disk_usage(ftpmap).free
            except OSError:
                vrij = 0
            inst = opslag.instellingen()
            return {
                "server": dashboard.ftpserver.toestand(),
                "sessies": dashboard.ftpserver.sessieoverzicht(),
                "statistieken": opslag.statistieken(),
                "accounts": len(opslag.accounts()),
                "bestanden": bestanden,
                "grootte": grootte,
                "grootte_tekst": O.leesbaar(grootte),
                "vrij": vrij,
                "vrij_tekst": O.leesbaar(vrij),
                "map": ftpmap,
                "adressen": self._adressen(),
                "anoniem": bool(inst.get("anoniem")),
                "wachtwoord_ingesteld": bool(inst.get("beheer_wachtwoord_hash")),
                "opslag": inst.get("map") or ftpmap,
                "eigen_opslag": bool(inst.get("map")),
                "inleveren_aan": bool(inst.get("inleveren_aan", True)),
                "publieke_poort": inst.get("publieke_poort"),
                "publieke_basis": inst.get("publieke_basis") or "",
                "vertrouw_proxy": bool(inst.get("vertrouw_proxy")),
            }

        def _accounts(self):
            uit = []
            for account in dashboard.opslag.accounts():
                account.pop("hash", None)
                account["rechten_effectief"] = dashboard.opslag.rechten_van(account)
                gebruikt, bytes_ = O.map_grootte(dashboard.opslag.home_van(account))
                account["bestanden"] = gebruikt
                account["grootte"] = O.leesbaar(bytes_)
                account["inleverlink"] = (dashboard.inlever.link_van(account)
                                          if dashboard.inlever else "")
                account["inleverlogin"] = (dashboard.inlever.login_link()
                                           if dashboard.inlever else "")
                uit.append(account)
            return uit

        def _account_bewaren(self):
            gegevens = self._jsonlichaam()
            try:
                record = dashboard.opslag.bewaar_account(
                    gegevens, gegevens.get("wachtwoord") or None)
            except ValueError as fout:
                self._fout(400, str(fout))
                return
            record.pop("hash", None)
            dashboard.opslag.log("map", gebruiker="beheer", ip=self._cli_ent_ip(),
                                 bericht="account %s opgeslagen" % record["naam"])
            self._json({"ok": True, "account": record}, 201)

        def _account_actie(self, pad, methode):
            delen = [d for d in pad.split("/") if d]
            if len(delen) < 3:
                self._fout(400, "Onvolledige route.")
                return
            naam = urllib.parse.unquote(delen[2])
            if methode == "DELETE":
                if dashboard.opslag.verwijder_account(naam):
                    dashboard.opslag.log("map", gebruiker="beheer", ip=self._cli_ent_ip(),
                                         bericht="account %s verwijderd" % naam)
                    self._json({"ok": True})
                else:
                    self._fout(404, "Account niet gevonden.")
                return
            if len(delen) >= 4 and delen[3] == "wachtwoord":
                nieuw = secrets.token_urlsafe(9)
                account = dashboard.opslag.zoek_account(naam)
                if not account:
                    self._fout(404, "Account niet gevonden.")
                    return
                dashboard.opslag.bewaar_account(account, nieuw)
                self._json({"ok": True, "wachtwoord": nieuw})
                return
            if len(delen) >= 4 and delen[3] == "token":
                try:
                    token = dashboard.opslag.nieuw_token(naam)
                except ValueError:
                    self._fout(404, "Account niet gevonden.")
                    return
                self._json({"ok": True, "token": token})
                return
            if len(delen) >= 4 and delen[3] == "uitnodiging":
                self._json({"tekst": self._uitnodiging(naam)})
                return
            self._fout(404, "Onbekende actie.")

        def _uitnodiging(self, naam):
            account = dashboard.opslag.zoek_account(naam)
            if not account:
                return "Account niet gevonden."
            inst = dashboard.opslag.instellingen()
            adressen = self._adressen()
            adres = inst.get("extern_adres") or (adressen[0] if adressen else "uw-serveradres")
            regels = [
                "FTP-gegevens om bestanden naar Werdens Media te sturen",
                "",
                "Server:        %s" % adres,
                "Poort:         %s" % inst.get("poort"),
                "Gebruikersnaam: %s" % account["naam"],
                "Wachtwoord:    (het wachtwoord dat u heeft gekregen)",
                "Versleuteling: %s" % ("FTPS (expliciet, AUTH TLS)"
                                       if inst.get("ftps") else "geen"),
                "",
                "In FileZilla:",
                "1. Open Bestand > Sitebeheer > Nieuwe site.",
                "2. Kies als protocol FTP (of FTPS als hierboven vermeld).",
                "3. Vul het adres, de poort, de gebruikersnaam en het wachtwoord in.",
                "4. Klik op Verbinden en sleep uw bestanden naar het venster.",
                "",
                "Uw bestanden komen in een eigen map; anderen zien ze niet.",
            ]
            return "\n".join(regels)

        # --- bestanden --------------------------------------------------------

        def _veilig(self, pad):
            return veilig_pad(dashboard.opslag.ftpmap(), pad)

        def _bestanden(self):
            vraag = self._vraag()
            virtueel = vraag.get("pad", ["/"])[0]
            echt = self._veilig(virtueel)
            if echt is None or not os.path.isdir(echt):
                self._fout(404, "Map niet gevonden.")
                return
            rijen = []
            try:
                for naam in sorted(os.listdir(echt), key=str.lower):
                    volledig = os.path.join(echt, naam)
                    try:
                        st = os.stat(volledig)
                    except OSError:
                        continue
                    rijen.append({
                        "naam": naam,
                        "map": os.path.isdir(volledig),
                        "grootte": 0 if os.path.isdir(volledig) else st.st_size,
                        "grootte_tekst": "" if os.path.isdir(volledig) else O.leesbaar(st.st_size),
                        "gewijzigd": time.strftime("%d-%m-%Y %H:%M", time.localtime(st.st_mtime)),
                        "rechten": oct(st.st_mode & 0o777)[2:].rjust(3, "0"),
                        "pad": posixpath.join(virtueel.rstrip("/") or "/", naam).replace("//", "/"),
                    })
            except OSError:
                self._fout(500, "Map kon niet gelezen worden.")
                return
            self._json({"pad": virtueel, "rijen": rijen})

        def _download(self):
            vraag = self._vraag()
            echt = self._veilig(vraag.get("pad", [""])[0])
            if echt is None or not os.path.isfile(echt):
                self._fout(404, "Bestand niet gevonden.")
                return
            self._bestand(echt, vriendelijke_naam(echt))

        def _upload(self):
            vraag = self._vraag()
            pad = vraag.get("pad", ["/"])[0]
            naam = os.path.basename(vraag.get("naam", [""])[0] or "")
            if not naam:
                self._fout(400, "Bestandsnaam ontbreekt.")
                return
            echt = self._veilig(posixpath.join(pad, naam))
            if echt is None:
                self._fout(400, "Ongeldig pad.")
                return
            try:
                gegevens = self._lichaam()
            except ValueError:
                self._fout(413, "Bestand te groot.")
                return
            os.makedirs(os.path.dirname(echt), exist_ok=True)
            with open(echt, "wb") as fh:
                fh.write(gegevens)
            dashboard.opslag.log("upload", gebruiker="beheer", ip=self._cli_ent_ip(),
                                 pad=posixpath.join(pad, naam), bytes_=len(gegevens),
                                 bericht="via dashboard")
            self._json({"ok": True, "bytes": len(gegevens)})

        def _map_maken(self):
            gegevens = self._jsonlichaam()
            naam = os.path.basename(gegevens.get("naam", "").strip())
            echt = self._veilig(posixpath.join(gegevens.get("pad", "/"), naam))
            if not naam or echt is None:
                self._fout(400, "Ongeldige mapnaam.")
                return
            try:
                os.makedirs(echt, exist_ok=True)
            except OSError as fout:
                self._fout(500, "Map maken mislukt: %s" % fout)
                return
            self._json({"ok": True})

        def _rechten_zetten(self):
            gegevens = self._jsonlichaam()
            virtueel = gegevens.get("pad") or ""
            modus = str(gegevens.get("modus") or "").strip()
            if len(modus) not in (3, 4) or any(c not in "01234567" for c in modus):
                self._fout(400, "Gebruik drie cijfers, bijvoorbeeld 644 of 755.")
                return
            echt = self._veilig(virtueel)
            if echt is None or not os.path.exists(echt):
                self._fout(404, "Bestaat niet.")
                return
            try:
                os.chmod(echt, int(modus, 8))
            except (OSError, NotImplementedError) as fout:
                self._fout(500, "Rechten wijzigen mislukt: %s" % fout)
                return
            werkelijk = oct(os.stat(echt).st_mode & 0o777)[2:].rjust(3, "0")
            dashboard.opslag.log("map", gebruiker="beheer", ip=self._cli_ent_ip(),
                                 pad=virtueel, bericht="rechten naar %s" % werkelijk)
            self._json({"ok": True, "rechten": werkelijk})

        def _verwijder(self):
            vraag = self._vraag()
            virtueel = vraag.get("pad", [""])[0]
            echt = self._veilig(virtueel)
            if echt is None or echt == dashboard.opslag.ftpmap():
                self._fout(400, "Ongeldig pad.")
                return
            try:
                if os.path.isdir(echt):
                    if os.listdir(echt):
                        self._fout(409, "De map is niet leeg.")
                        return
                    os.rmdir(echt)
                else:
                    os.remove(echt)
            except OSError as fout:
                self._fout(500, "Verwijderen mislukt: %s" % fout)
                return
            dashboard.opslag.log("verwijder", gebruiker="beheer", ip=self._cli_ent_ip(),
                                 pad=virtueel, bericht="via dashboard")
            self._json({"ok": True})

        # --- opslaglocatie ----------------------------------------------------

        def _opslag_zetten(self):
            gegevens = self._jsonlichaam()
            pad = (gegevens.get("pad") or "").strip()
            if not pad:
                self._fout(400, "Geef een map op.")
                return
            try:
                uitslag = dashboard.opslag.zet_ftpmap(pad, bool(gegevens.get("verplaats")))
            except (ValueError, OSError) as fout:
                self._fout(400, str(fout))
                return
            dashboard.opslag.log("map", gebruiker="beheer", ip=self._cli_ent_ip(),
                                 bericht="opslaglocatie gewijzigd naar %s" % uitslag["pad"])
            uitslag["vrij_tekst"] = O.leesbaar(uitslag["vrij"])
            uitslag["grootte_tekst"] = O.leesbaar(uitslag["grootte"])
            self._json({"ok": True, **uitslag})

        # --- instellingen -----------------------------------------------------

        def _instellingen_bewaren(self):
            gegevens = self._jsonlichaam()
            wijzigingen = {}
            for sleutel, waarde in gegevens.items():
                if sleutel not in O.STANDAARD_INSTELLINGEN or sleutel == "map":
                    continue
                standaard = O.STANDAARD_INSTELLINGEN[sleutel]
                if isinstance(standaard, bool):
                    wijzigingen[sleutel] = bool(waarde)
                elif isinstance(standaard, int):
                    try:
                        wijzigingen[sleutel] = int(waarde)
                    except (TypeError, ValueError):
                        continue
                else:
                    wijzigingen[sleutel] = str(waarde)
            nieuw_wachtwoord = gegevens.get("nieuw_wachtwoord") or ""
            if nieuw_wachtwoord:
                if len(nieuw_wachtwoord) < 8:
                    self._fout(400, "Kies een wachtwoord van minstens 8 tekens.")
                    return
                wijzigingen["beheer_wachtwoord_hash"] = O.hash_wachtwoord(nieuw_wachtwoord)
            oude = dashboard.opslag.instellingen()
            dashboard.opslag.bewaar_instellingen(wijzigingen)
            nieuw = dashboard.opslag.instellingen()
            # De FTP-server en de inleverpagina zijn aparte luisteraars: een
            # adres van de één herstart de ander niet.
            herstart_ftp = any(
                oude.get(s) != nieuw.get(s)
                for s in ("poort", "bind", "ftps", "tls_min", "passief_van",
                          "passief_tot", "extern_adres", "extra_servers"))
            herstart_inlever = any(
                oude.get(s) != nieuw.get(s)
                for s in ("publieke_poort", "publieke_bind", "inleveren_aan"))
            if herstart_ftp and dashboard.ftpserver.loopt():
                dashboard.ftpserver.herstart()
            if herstart_inlever and dashboard.inlever:
                dashboard.inlever.stop()
                dashboard.inlever.start()
            herstart = herstart_ftp
            dashboard.opslag.log("map", gebruiker="beheer", ip=self._cli_ent_ip(),
                                 bericht="instellingen opgeslagen")

            # Het dashboard zelf verhuizen gaat als laatste: dat kost de verbinding
            # van deze pagina, dus alles hierboven moet al klaar zijn.
            verhuisd = None
            if (oude.get("beheer_bind") != nieuw.get("beheer_bind")
                    or oude.get("beheer_poort") != nieuw.get("beheer_poort")):
                gelukt, fout = dashboard.verhuis(nieuw.get("beheer_bind"),
                                                 nieuw.get("beheer_poort"))
                if not gelukt:
                    self._fout(400, "Het dashboard kon daar niet luisteren: " + fout)
                    return
                verhuisd = {"adres": nieuw.get("beheer_bind") or "0.0.0.0",
                            "poort": dashboard.poort}

            self._json({"ok": True, "server_herstart": herstart,
                        "inlever_herstart": bool(herstart_inlever),
                        "dashboard_verhuisd": verhuisd})

    return Afhandelaar