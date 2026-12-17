"""Zelfproef: bewijst dat het gebouwde pakket echt werkt.

Deze proef start de FTP-server én het dashboard, doet een echte FTP-overdracht
met de FTP-client uit de standaardbibliotheek (gewoon en over TLS), logt in op
het dashboard en loopt de belangrijkste routes langs. Elke stap wordt **direct**
naar het rapportbestand geschreven, zodat een crash de laatste stap aanwijst in
plaats van een leeg bestand achter te laten.

Draait in CI op Windows nadat het .exe-bestand is gebouwd: dat is het enige
bewijs dat het pakket zelf werkt en niet alleen de broncode.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import socket
import ssl
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
import ftplib

HIER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HIER not in sys.path:
    sys.path.insert(0, HIER)


def _vrije_poort() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Rapport:
    def __init__(self, pad: str):
        self.pad = pad
        self.regels = []
        self.stap = "start"
        try:
            with open(pad, "w", encoding="utf-8") as fh:
                fh.write("Werdens FTP — zelfproef\n")
        except OSError:
            pass

    def schrijf(self, regel: str, naar_console: bool = True) -> None:
        self.regels.append(regel)
        try:
            with open(self.pad, "a", encoding="utf-8") as fh:
                fh.write(regel + "\n")
        except OSError:
            pass
        if naar_console:
            try:
                print(regel, flush=True)
            except (AttributeError, ValueError, OSError):
                pass

    def markeer(self, stap: str) -> None:
        """Schrijf de stap vóór de uitvoering, zodat een crash hem aanwijst."""
        self.stap = stap
        self.schrijf("-> " + stap)


def doe_zelftest(rapportpad: str, gegeven_map: str | None = None) -> int:
    from engine import opslag as O
    from engine.dashboard import Dashboard
    from engine.ftpserver import FTPServer
    from engine.inleveren import InleverServer
    from engine import versie

    rapport = Rapport(rapportpad)
    rapport.schrijf("Versie: %s" % versie.VERSIE)
    rapport.schrijf("Python: %s" % sys.version.split()[0])
    rapport.schrijf("Bevroren: %s" % bool(getattr(sys, "frozen", False)))

    werkmap = gegeven_map or tempfile.mkdtemp(prefix="werdens-ftp-proef-")
    opslag = dashboard = inlever = None
    fouten = []
    try:
        rapport.markeer("opslag en instellingen aanmaken")
        opslag = O.Opslag(werkmap)
        ftp_poort = _vrije_poort()
        passief = _vrije_poort()
        opslag.bewaar_instellingen({
            "poort": ftp_poort, "bind": "127.0.0.1",
            "passief_van": passief, "passief_tot": passief,
            "beheer_poort": 0, "beheer_bind": "127.0.0.1",
            "publieke_poort": 0, "publieke_bind": "127.0.0.1", "inleveren_aan": True,
            "beheer_wachtwoord_hash": O.hash_wachtwoord("proef-wachtwoord"),
        })
        opslag.bewaar_account({"naam": "proef", "type": "volledig"}, "proef123")

        rapport.markeer("FTP-server starten")
        server = FTPServer(opslag)
        if not server.start():
            raise RuntimeError("FTP-server startte niet: %s" % server.fout)
        time.sleep(0.3)

        rapport.markeer("gewoon FTP: inloggen, uploaden, downloaden")
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", ftp_poort, timeout=15)
        ftp.login("proef", "proef123")
        inhoud = (b"Werdens FTP proefregel\n" * 500)
        ftp.storbinary("STOR proef.txt", io.BytesIO(inhoud))
        terug = io.BytesIO()
        ftp.retrbinary("RETR proef.txt", terug.write)
        if terug.getvalue() != inhoud:
            raise AssertionError("teruggelezen bestand wijkt af (%d vs %d bytes)"
                                 % (len(terug.getvalue()), len(inhoud)))
        namen = ftp.nlst()
        if "proef.txt" not in namen:
            raise AssertionError("bestand niet in de lijst: %r" % namen)
        rapport.schrijf("   FTP-overdracht ok (%d bytes)" % len(inhoud))
        ftp.quit()

        rapport.markeer("FTPS: AUTH TLS, uploaden en downloaden")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        beveiligd = ftplib.FTP_TLS(context=context)
        beveiligd.connect("127.0.0.1", ftp_poort, timeout=15)
        beveiligd.auth()
        beveiligd.login("proef", "proef123")
        beveiligd.prot_p()
        beveiligd.storbinary("STOR via-tls.txt", io.BytesIO(b"beveiligd"))
        uit = io.BytesIO()
        beveiligd.retrbinary("RETR via-tls.txt", uit.write)
        if uit.getvalue() != b"beveiligd":
            raise AssertionError("FTPS-overdracht klopt niet: %r" % uit.getvalue())
        rapport.schrijf("   FTPS-overdracht ok (%s)" % beveiligd.sock.version())
        beveiligd.quit()

        rapport.markeer("inleverpagina starten")
        inlever = InleverServer(opslag)
        if not inlever.start():
            raise RuntimeError("inleverpagina startte niet")
        token = opslag.token_van("proef")
        basis_inlever = "http://127.0.0.1:%d" % inlever.poort

        rapport.markeer("inleverpagina: uploaden via de persoonlijke link")
        with urllib.request.urlopen(basis_inlever + "/inleveren/" + token, timeout=10) as antwoord:
            pagina = antwoord.read().decode("utf-8")
        if "Bestanden inleveren" not in pagina:
            raise AssertionError("inleverpagina toont niet wat er verwacht wordt")
        verzoek = urllib.request.Request(
            basis_inlever + "/api/inleveren/" + token + "?naam=via-inlever.txt",
            data=b"ingeleverd via de webpagina", method="POST")
        with urllib.request.urlopen(verzoek, timeout=10) as antwoord:
            uitslag = json.loads(antwoord.read().decode("utf-8"))
        if not uitslag.get("ok"):
            raise AssertionError("upload via inleverpagina mislukte: %r" % uitslag)
        if not os.path.isfile(os.path.join(opslag.home_van(opslag.zoek_account("proef")),
                                           "via-inlever.txt")):
            raise AssertionError("bestand van de inleverpagina staat niet in de map")
        rapport.schrijf("   inleverpagina ok (bestand ontvangen en opgeslagen)")

        rapport.markeer("inleverpagina: inloggen met de FTP-gegevens")
        with urllib.request.urlopen(basis_inlever + "/", timeout=10) as antwoord:
            pagina = antwoord.read().decode("utf-8")
        if "Inloggen" not in pagina:
            raise AssertionError("inlogpagina toont geen inlogformulier")
        login = urllib.request.Request(
            basis_inlever + "/api/inloggen",
            data=json.dumps({"gebruiker": "proef", "wachtwoord": "proef123"}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(login, timeout=10) as antwoord:
            uitslag = json.loads(antwoord.read().decode("utf-8"))
            koek = (antwoord.getheader("Set-Cookie") or "").split(";")[0]
        if not uitslag.get("ok") or not koek:
            raise AssertionError("inloggen op de inleverpagina mislukte: %r" % uitslag)

        upload = urllib.request.Request(
            basis_inlever + "/api/upload?naam=via-login.txt",
            data=b"ingeleverd na inloggen", method="POST",
            headers={"Cookie": koek})
        with urllib.request.urlopen(upload, timeout=10) as antwoord:
            uitslag = json.loads(antwoord.read().decode("utf-8"))
        if not uitslag.get("ok"):
            raise AssertionError("upload na inloggen mislukte: %r" % uitslag)
        if not os.path.isfile(os.path.join(opslag.home_van(opslag.zoek_account("proef")),
                                           "via-login.txt")):
            raise AssertionError("bestand na inloggen staat niet in de eigen map")

        fout = urllib.request.Request(
            basis_inlever + "/api/inloggen",
            data=json.dumps({"gebruiker": "proef", "wachtwoord": "fout"}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(fout, timeout=10)
            raise AssertionError("een verkeerd wachtwoord werd geaccepteerd")
        except urllib.error.HTTPError as f:
            if f.code != 401:
                raise AssertionError("verkeerd wachtwoord gaf %s in plaats van 401" % f.code)
        rapport.schrijf("   inloggen ok (zelfde gegevens als FTP, fout wachtwoord geweigerd)")

        rapport.markeer("opslaglocatie controleren en wijzigen")
        nieuwe_opslag = os.path.join(werkmap, "nas-proef")
        os.makedirs(nieuwe_opslag, exist_ok=True)
        uitslag = opslag.controleer_opslag(nieuwe_opslag)
        if not uitslag["schrijfbaar"]:
            raise AssertionError("opslagcontrole keurde een bestaande map af")
        opslag.zet_ftpmap(nieuwe_opslag)
        if not os.path.isdir(os.path.join(nieuwe_opslag, "proef")):
            raise AssertionError("accountmap niet aangemaakt op de nieuwe opslag")
        rapport.schrijf("   opslaglocatie ok (%s)" % nieuwe_opslag)

        rapport.markeer("dashboard starten")
        dashboard = Dashboard(opslag, server, inlever)
        if not dashboard.start():
            raise RuntimeError("dashboard startte niet")
        basis = "http://127.0.0.1:%d" % dashboard.poort

        rapport.markeer("dashboard: gezondheidsroute")
        with urllib.request.urlopen(basis + "/healthz", timeout=10) as antwoord:
            gegevens = json.loads(antwoord.read().decode("utf-8"))
        if gegevens.get("status") != "ok":
            raise AssertionError("healthz gaf %r" % gegevens)

        rapport.markeer("dashboard: pagina bevat de verwachte kenmerken")
        with urllib.request.urlopen(basis + "/", timeout=10) as antwoord:
            pagina = antwoord.read().decode("utf-8")
        for kenmerk in ("Werdens FTP", "Beheerdashboard", "/api/status", "uitnodiging"):
            if kenmerk not in pagina:
                raise AssertionError("kenmerk %r ontbreekt in de pagina" % kenmerk)
        for oud in ("FileZilla Server", "Webmin", "pyftpdlib"):
            if oud in pagina:
                raise AssertionError("vreemde naam %r staat in de pagina" % oud)
        rapport.schrijf("   pagina ok (%d tekens)" % len(pagina))

        rapport.markeer("dashboard: inloggen en API")
        koker = urllib.request.HTTPCookieProcessor()
        opener = urllib.request.build_opener(koker)

        def post(pad, gegevens, methode="POST"):
            verzoek = urllib.request.Request(
                basis + pad, data=json.dumps(gegevens).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method=methode)
            with opener.open(verzoek, timeout=10) as antwoord:
                return json.loads(antwoord.read().decode("utf-8"))

        def haal(pad):
            with opener.open(basis + pad, timeout=10) as antwoord:
                return json.loads(antwoord.read().decode("utf-8"))

        post("/api/login", {"wachtwoord": "proef-wachtwoord"})
        status = haal("/api/status")
        if not status.get("server", {}).get("loopt"):
            raise AssertionError("status zegt dat de server niet loopt")
        if status.get("accounts") != 1:
            raise AssertionError("verwachtte 1 account, kreeg %r" % status.get("accounts"))
        rapport.schrijf("   status ok (poort %s, %s sessies)"
                        % (status["server"]["poort"], status["server"]["sessies"]))

        rapport.markeer("dashboard: account aanmaken en uitnodiging opvragen")
        post("/api/accounts", {"naam": "verzender", "type": "uploaden",
                               "wachtwoord": "zend1234", "notitie": "proef"})
        accounts = haal("/api/accounts")["accounts"]
        if not any(a["naam"] == "verzender" for a in accounts):
            raise AssertionError("nieuw account niet terug te vinden")
        uitnodiging = post("/api/accounts/verzender/uitnodiging", {})["tekst"]
        if "FileZilla" not in uitnodiging or "verzender" not in uitnodiging:
            raise AssertionError("uitnodiging klopt niet")
        rapport.schrijf("   account en uitnodiging ok")

        rapport.markeer("dashboard: bestanden bekijken en uploaden")
        rijen = haal("/api/bestanden?pad=/")["rijen"]
        if not any(r["naam"] == "proef" for r in rijen):
            raise AssertionError("eigen map van account niet zichtbaar: %r" % rijen)
        verzoek = urllib.request.Request(
            basis + "/api/bestanden/upload?pad=/proef&naam=via-dashboard.txt",
            data=b"vanuit het dashboard", method="POST")
        with opener.open(verzoek, timeout=10) as antwoord:
            json.loads(antwoord.read().decode("utf-8"))
        rijen = haal("/api/bestanden?pad=/proef")["rijen"]
        if not any(r["naam"] == "via-dashboard.txt" for r in rijen):
            raise AssertionError("upload via dashboard niet terug te vinden")
        rapport.schrijf("   bestandsbeheer ok")

        rapport.markeer("dashboard: rechten wijzigen")
        uitslag = post("/api/bestanden/rechten",
                       {"pad": "/proef/via-dashboard.txt", "modus": "600"})
        if not uitslag.get("ok"):
            raise AssertionError("rechten wijzigen mislukte: %r" % uitslag)
        rapport.schrijf("   rechten ok (nu %s)" % uitslag.get("rechten"))

        rapport.markeer("netwerk: eigen adressen per dienst")
        netwerk_overzicht = haal("/api/netwerk")
        diensten = {d["naam"]: d for d in (netwerk_overzicht.get("diensten") or [])}
        for naam in ("FTP", "Dashboard", "Inleverpagina"):
            if naam not in diensten:
                raise AssertionError("dienst %s ontbreekt in het netwerkoverzicht" % naam)
        if not diensten["Inleverpagina"]["loopt"]:
            raise AssertionError("de inleverpagina luistert volgens het overzicht niet")
        if not netwerk_overzicht.get("adressen"):
            raise AssertionError("geen netwerkadressen gevonden")
        rapport.schrijf("   netwerk ok (%d adressen, %d diensten)" % (
            len(netwerk_overzicht["adressen"]), len(diensten)))

        rapport.markeer("per-map regels en extra servers")
        opslag.bewaar_instellingen({"mapregels": "proef/afgesloten: -",
                                    "extra_servers": ""})
        regels = O.lees_mapregels(opslag.instellingen()["mapregels"])
        if O.rechten_voor_pad("proef/afgesloten/x", "elradfmw", regels) != "":
            raise AssertionError("per-map regel werkt niet")
        rapport.schrijf("   per-map regels ok")

        rapport.markeer("dashboard: logboek en instellingen")
        gebeurtenissen = haal("/api/logboek?aantal=50")["gebeurtenissen"]
        soorten = {g["soort"] for g in gebeurtenissen}
        if "upload" not in soorten or "login" not in soorten:
            raise AssertionError("logboek mist upload of login: %r" % soorten)
        instellingen = haal("/api/instellingen")
        if instellingen.get("poort") != ftp_poort:
            raise AssertionError("instellingen geven een andere poort terug")
        post("/api/instellingen", {"snelheid_kbs": 512}, "PUT")
        if haal("/api/instellingen")["snelheid_kbs"] != 512:
            raise AssertionError("instelling niet opgeslagen")
        rapport.schrijf("   logboek en instellingen ok")

        rapport.markeer("klaar")
        rapport.schrijf("")
        rapport.schrijf("RESULTAAT: geslaagd")
        return 0
    except Exception as fout:  # noqa: BLE001 — de proef moet alles melden
        fouten.append(fout)
        rapport.schrijf("")
        rapport.schrijf("FOUT in stap: %s" % rapport.stap)
        rapport.schrijf("%s: %s" % (type(fout).__name__, fout))
        rapport.schrijf(traceback.format_exc())
        rapport.schrijf("")
        rapport.schrijf("RESULTAAT: mislukt")
        return 1
    finally:
        try:
            if dashboard is not None:
                dashboard.stop()
            if inlever is not None:
                inlever.stop()
            if opslag is not None:
                opslag.sluit()
        except Exception:
            pass
        if gegeven_map is None:
            shutil.rmtree(werkmap, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(doe_zelftest(sys.argv[1] if len(sys.argv) > 1 else "zelftest.txt"))