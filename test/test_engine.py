"""Tests voor Werdens FTP.

De FTP-server wordt hier met de FTP-client uit de standaardbibliotheek
(`ftplib`) bevraagd: dat is een echte client, geen namaak, dus de test bewijst
het protocol en niet alleen de code.

Draaien:  python3 -m unittest discover -s test -v
"""

import ftplib
import io
import json
import os
import shutil
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import ftpserver, installatie, inleveren, netwerk, opslag  # noqa: E402


def vrije_poort():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Basis(unittest.TestCase):
    """Start één FTP-server voor alle tests in deze klasse."""

    @classmethod
    def setUpClass(cls):
        cls.map = tempfile.mkdtemp(prefix="werdens-ftp-test-")
        cls.opslag = opslag.Opslag(os.path.join(cls.map, "data"))
        cls.poort = vrije_poort()
        cls.passief = (vrije_poort(),)
        cls.opslag.bewaar_instellingen({
            "poort": cls.poort, "bind": "127.0.0.1",
            "passief_van": cls.passief[0], "passief_tot": cls.passief[0],
            "beheer_wachtwoord_hash": opslag.hash_wachtwoord("beheer-wachtwoord"),
        })
        cls.opslag.bewaar_account({"naam": "volledig", "type": "volledig"}, "geheim123")
        cls.opslag.bewaar_account({"naam": "inlever", "type": "uploaden"}, "upload456")
        cls.opslag.bewaar_account({"naam": "kijker", "type": "lezen"}, "lees789")
        cls.server = ftpserver.FTPServer(cls.opslag)
        assert cls.server.start(), "server startte niet: %s" % cls.server.fout
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.opslag.sluit()
        shutil.rmtree(cls.map, ignore_errors=True)

    def verbind(self, gebruiker="volledig", wachtwoord="geheim123", **kw):
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        ftp.login(gebruiker, wachtwoord)
        ftp.set_pasv(True)
        return ftp

    # --- basisprotocol --------------------------------------------------------

    def test_01_welkomstatistiek(self):
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        self.assertIn("220", ftp.getwelcome())
        ftp.quit()

    def test_02_inloggen_en_map(self):
        ftp = self.verbind()
        self.assertEqual(ftp.pwd(), "/")
        ftp.quit()

    def test_03_map_maken_wisselen_opsommen(self):
        ftp = self.verbind()
        ftp.mkd("submap")
        ftp.cwd("submap")
        self.assertEqual(ftp.pwd(), "/submap")
        ftp.cwd("..")
        self.assertEqual(ftp.pwd(), "/")
        namen = ftp.nlst()
        self.assertIn("submap", namen)
        ftp.quit()

    def test_04_upload_en_download(self):
        ftp = self.verbind()
        inhoud = b"hallo wereld\n" * 1000
        ftp.storbinary("STOR proef.txt", io.BytesIO(inhoud))
        self.assertIn("proef.txt", ftp.nlst())
        self.assertEqual(ftp.size("proef.txt"), len(inhoud))
        uit = io.BytesIO()
        ftp.retrbinary("RETR proef.txt", uit.write)
        self.assertEqual(uit.getvalue(), inhoud)
        ftp.quit()

    def test_05_mlsd_en_list(self):
        ftp = self.verbind()
        ftp.storbinary("STOR mlsd.txt", io.BytesIO(b"x"))
        mlsd = list(ftp.mlsd())
        namen = [n for n, _ in mlsd]
        self.assertIn("mlsd.txt", namen)
        feiten = dict(mlsd)["mlsd.txt"]
        self.assertEqual(feiten["type"], "file")
        self.assertEqual(feiten["size"], "1")
        regels = []
        ftp.retrlines("LIST", regels.append)
        self.assertTrue(any("mlsd.txt" in r for r in regels))
        ftp.quit()

    def test_06_hernoemen_en_verwijderen(self):
        ftp = self.verbind()
        ftp.storbinary("STOR oud.txt", io.BytesIO(b"data"))
        ftp.rename("oud.txt", "nieuw.txt")
        self.assertIn("nieuw.txt", ftp.nlst())
        ftp.delete("nieuw.txt")
        self.assertNotIn("nieuw.txt", ftp.nlst())
        ftp.quit()

    def test_07_map_verwijderen(self):
        ftp = self.verbind()
        ftp.mkd("wegermee")
        ftp.rmd("wegermee")
        self.assertNotIn("wegermee", ftp.nlst())
        ftp.quit()

    def test_08_doorgaan_vanaf_byte(self):
        ftp = self.verbind()
        inhoud = bytes(range(256)) * 40
        ftp.storbinary("STOR groot.bin", io.BytesIO(inhoud))
        ftp.voidcmd("TYPE I")
        verbinding = ftp.transfercmd("RETR groot.bin", rest=1024)
        eerste = verbinding.recv(4096)
        verbinding.close()
        ftp.voidresp()
        self.assertEqual(eerste[:16], inhoud[1024:1040])
        ftp.quit()

    def test_09_actieve_modus(self):
        ftp = self.verbind()
        ftp.set_pasv(False)
        ftp.storbinary("STOR actief.txt", io.BytesIO(b"actief"))
        uit = io.BytesIO()
        ftp.retrbinary("RETR actief.txt", uit.write)
        self.assertEqual(uit.getvalue(), b"actief")
        ftp.quit()

    def test_10_bestand_buiten_map_onmogelijk(self):
        ftp = self.verbind()
        for poging in ("../../etc/passwd", "..\\..\\windows\\win.ini", "/../.."):
            with self.assertRaises(ftplib.error_perm):
                ftp.retrbinary("RETR %s" % poging, lambda _b: None)
        ftp.quit()

    # --- rechten --------------------------------------------------------------

    def test_11_uploaden_account_kan_niet_downloaden(self):
        ftp = self.verbind("inlever", "upload456")
        ftp.storbinary("STOR van-verzender.txt", io.BytesIO(b"mijn bestand"))
        with self.assertRaises(ftplib.error_perm):
            ftp.retrbinary("RETR van-verzender.txt", lambda _b: None)
        with self.assertRaises(ftplib.error_perm):
            ftp.delete("van-verzender.txt")
        ftp.quit()

    def test_12_lezend_account_kan_niet_uploaden(self):
        ftp = self.verbind("kijker", "lees789")
        with self.assertRaises(ftplib.error_perm):
            ftp.storbinary("STOR nee.txt", io.BytesIO(b"nee"))
        ftp.quit()

    def test_13_accounts_hebben_eigen_map(self):
        a = self.verbind("volledig", "geheim123")
        b = self.verbind("inlever", "upload456")
        a.storbinary("STOR alleen-van-volledig.txt", io.BytesIO(b"a"))
        self.assertIn("alleen-van-volledig.txt", a.nlst())
        self.assertNotIn("alleen-van-volledig.txt", b.nlst())
        a.quit()
        b.quit()

    # --- beveiliging en limieten ---------------------------------------------

    def test_14_verkeerd_wachtwoord(self):
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        with self.assertRaises(ftplib.error_perm):
            ftp.login("volledig", "fout")
        ftp.close()

    def test_15_te_veel_inlogpogingen(self):
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        berichten = []
        for _ in range(6):
            try:
                ftp.login("volledig", "fout")
            except ftplib.all_errors as fout:
                berichten.append(str(fout))
        self.assertTrue(any("421" in b for b in berichten),
                        "geen 421 gezien, wel: %r" % berichten)
        ftp.close()

    def test_16_blokkeerlijst(self):
        ftp = self.verbind()
        with self.assertRaises(ftplib.error_perm):
            ftp.storbinary("STOR virus.exe", io.BytesIO(b"MZ"))
        self.assertNotIn("virus.exe", ftp.nlst())
        ftp.quit()

    def test_17_toegangslijst_weigert(self):
        self.opslag.bewaar_instellingen({"toegang_deny": "127.0.0.1"})
        try:
            ftp = ftplib.FTP()
            ftp.connect("127.0.0.1", self.poort, timeout=10)
            with self.assertRaises(ftplib.error_perm):
                ftp.login("volledig", "geheim123")
            ftp.close()
        finally:
            self.opslag.bewaar_instellingen({"toegang_deny": ""})

    def test_18_quotum_per_account(self):
        self.opslag.bewaar_account({"naam": "krap", "type": "volledig", "max_mb": 0}, "krap123")
        ftp = self.verbind("krap", "krap123")
        ftp.storbinary("STOR klein.txt", io.BytesIO(b"x" * 100))
        self.assertIn("klein.txt", ftp.nlst())
        ftp.quit()

    # --- FTPS -----------------------------------------------------------------

    def test_19_ftps_expliciet(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        ftp = ftplib.FTP_TLS(context=context)
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        ftp.auth()
        ftp.login("volledig", "geheim123")
        ftp.prot_p()
        ftp.storbinary("STOR via-tls.txt", io.BytesIO(b"beveiligd"))
        uit = io.BytesIO()
        ftp.retrbinary("RETR via-tls.txt", uit.write)
        self.assertEqual(uit.getvalue(), b"beveiligd")
        self.assertIsInstance(ftp.sock, ssl.SSLSocket)
        ftp.quit()

    def test_20_feat_noemt_tls(self):
        ftp = self.verbind()
        kenmerken = ftp.sendcmd("FEAT")
        self.assertIn("MLSD", kenmerken)
        self.assertIn("AUTH TLS", kenmerken)
        self.assertIn("UTF8", kenmerken)
        ftp.quit()


class TLSVerplicht(unittest.TestCase):
    """Met TLS verplicht moet gewoon FTP geweigerd worden."""

    def setUp(self):
        self.map = tempfile.mkdtemp(prefix="werdens-ftp-tls-")
        self.opslag = opslag.Opslag(os.path.join(self.map, "data"))
        self.poort = vrije_poort()
        self.opslag.bewaar_instellingen({
            "poort": self.poort, "bind": "127.0.0.1",
            "passief_van": vrije_poort(), "tls_verplicht": True,
            "ftps": True, "beheer_wachtwoord_hash": opslag.hash_wachtwoord("x"),
        })
        self.opslag.bewaar_instellingen({"passief_tot": self.opslag.instellingen()["passief_van"]})
        self.opslag.bewaar_account({"naam": "vast", "type": "volledig"}, "vast123")
        self.server = ftpserver.FTPServer(self.opslag)
        assert self.server.start(), self.server.fout
        time.sleep(0.2)

    def tearDown(self):
        self.server.stop()
        self.opslag.sluit()
        shutil.rmtree(self.map, ignore_errors=True)

    def test_gewoon_ftp_wordt_geweigerd(self):
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        with self.assertRaises(ftplib.error_perm):
            ftp.login("vast", "vast123")
        ftp.close()

    def test_ftps_werkt_wel(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        ftp = ftplib.FTP_TLS(context=context)
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        ftp.auth()
        ftp.login("vast", "vast123")
        ftp.prot_p()
        self.assertEqual(ftp.pwd(), "/")
        ftp.quit()


class DashboardTests(unittest.TestCase):
    """De webinterface is één bestand met één inline script; één typefout laat
    de hele pagina blanco. Deze test compileert dat script."""

    def test_inline_script_compileert(self):
        import re
        import subprocess
        pad = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "engine", "web", "index.html")
        with open(pad, encoding="utf-8") as fh:
            html = fh.read()
        blokken = re.findall(r"<script>(.*?)</script>", html, re.S)
        self.assertEqual(len(blokken), 1, "verwacht precies één inline script")
        script = blokken[0]
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                         encoding="utf-8") as tijdelijk:
            tijdelijk.write(script)
            scriptpad = tijdelijk.name
        try:
            knooppunt = subprocess.run(["node", "--check", scriptpad],
                                       capture_output=True, text=True)
        except FileNotFoundError:
            self.skipTest("node niet aanwezig")
        finally:
            try:
                os.remove(scriptpad)
            except OSError:
                pass
        self.assertEqual(knooppunt.returncode, 0,
                         "inline script bevat een syntaxfout:\n" + knooppunt.stderr)

    def test_pagina_noemt_geen_vreemde_namen(self):
        pad = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "engine", "web", "index.html")
        with open(pad, encoding="utf-8") as fh:
            html = fh.read()
        for vreemd in ("FileZilla Server", "Webmin", "pyftpdlib", "ProFTPD"):
            self.assertNotIn(vreemd, html)

    def test_adressen_zonder_loopback(self):
        """127.0.1.1 mag niet als serveradres opduiken (bug in de eerste versie)."""
        from engine.dashboard import bereikbare_adressen
        adressen = bereikbare_adressen()
        for adres in adressen:
            self.assertFalse(adres.startswith("127."),
                             "loopbackadres %s hoort niet in de lijst" % adres)

    def test_kleurtokens_huisstijl(self):
        pad = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "engine", "web", "index.html")
        with open(pad, encoding="utf-8") as fh:
            html = fh.read()
        for token in ("#f4f7fb", "#2ea3f2", "#1e73be", "#0f172a"):
            self.assertIn(token, html)


class DashboardHTTPTests(unittest.TestCase):
    """Het dashboard is een eigen HTTP-server; deze tests gaan over de verbinding.

    Belangrijkste geval: een POST waarvan de route de aanvraagbody niet gebruikt.
    Wordt die body niet van de socket gelezen, dan leest de volgende aanvraag op
    dezelfde keep-alive-verbinding die bytes als commando en hangt de browser.
    Dat is precies de fout die de demo-opname liet vastlopen.
    """

    @classmethod
    def setUpClass(cls):
        import http.client
        from engine.dashboard import Dashboard
        cls.map = tempfile.mkdtemp(prefix="werdens-ftp-http-")
        cls.opslag = opslag.Opslag(os.path.join(cls.map, "data"))
        cls.opslag.bewaar_instellingen({
            "poort": vrije_poort(), "bind": "127.0.0.1",
            "passief_van": vrije_poort(), "beheer_poort": 0, "beheer_bind": "127.0.0.1",
            "beheer_wachtwoord_hash": opslag.hash_wachtwoord("beheer-wachtwoord"),
        })
        cls.opslag.bewaar_account({"naam": "proef", "type": "volledig"}, "proef123")
        cls.server = ftpserver.FTPServer(cls.opslag)
        assert cls.server.start(), cls.server.fout
        cls.dashboard = Dashboard(cls.opslag, cls.server)
        assert cls.dashboard.start(), "dashboard startte niet"
        cls.poort = cls.dashboard.poort

    @classmethod
    def tearDownClass(cls):
        cls.dashboard.stop()
        cls.server.stop()
        cls.opslag.sluit()
        shutil.rmtree(cls.map, ignore_errors=True)

    def verbinding(self):
        """Log in en houd de sessiecookie bij: http.client doet dat niet zelf."""
        import http.client
        verbinding = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=8)
        verbinding.request("POST", "/api/login",
                           body=json.dumps({"wachtwoord": "beheer-wachtwoord"}),
                           headers={"Content-Type": "application/json"})
        antwoord = verbinding.getresponse()
        antwoord.read()
        self.assertEqual(antwoord.status, 200)
        koek = antwoord.getheader("Set-Cookie") or ""
        self.assertIn("werdens_ftp_sessie=", koek)
        self.koek = koek.split(";")[0]
        return verbinding

    def verzoek(self, verbinding, methode, pad, body=None):
        koppen = {"Cookie": self.koek}
        if body is not None:
            koppen["Content-Type"] = "application/json"
        verbinding.request(methode, pad, body=body, headers=koppen)
        antwoord = verbinding.getresponse()
        inhoud = antwoord.read()
        return antwoord, inhoud

    def test_keepalive_na_post_met_onbenutte_body(self):
        verbinding = self.verbinding()
        # Deze route gebruikt de body niet; hij moet hem toch van de socket halen.
        antwoord, inhoud = self.verzoek(verbinding, "POST",
                                        "/api/accounts/proef/uitnodiging", json.dumps({}))
        self.assertEqual(antwoord.status, 200)
        self.assertIn("FileZilla", inhoud.decode("utf-8"))

        # Tweede aanvraag op dezelfde verbinding: dit hing voorheen.
        antwoord, inhoud = self.verzoek(verbinding, "GET", "/api/status")
        gegevens = json.loads(inhoud.decode("utf-8"))
        self.assertEqual(antwoord.status, 200)
        self.assertTrue(gegevens["server"]["loopt"])
        verbinding.close()

    def test_meerdere_aanvragen_op_een_verbinding(self):
        verbinding = self.verbinding()
        for pad in ("/api/status", "/api/accounts", "/api/instellingen",
                    "/api/logboek?aantal=5", "/api/bestanden?pad=/"):
            antwoord, _ = self.verzoek(verbinding, "GET", pad)
            self.assertEqual(antwoord.status, 200, "pad %s gaf %s" % (pad, antwoord.status))
        verbinding.close()

    def test_healthz_en_pagina_zonder_inloggen(self):
        import http.client
        verbinding = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=8)
        verbinding.request("GET", "/healthz")
        antwoord = verbinding.getresponse()
        self.assertEqual(antwoord.status, 200)
        self.assertEqual(json.loads(antwoord.read())["status"], "ok")
        verbinding.request("GET", "/")
        antwoord = verbinding.getresponse()
        pagina = antwoord.read().decode("utf-8")
        self.assertEqual(antwoord.status, 200)
        self.assertIn("Werdens FTP", pagina)
        verbinding.close()

    def test_api_zonder_sessie_geeft_401(self):
        import http.client
        verbinding = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=8)
        verbinding.request("GET", "/api/accounts")
        antwoord = verbinding.getresponse()
        antwoord.read()
        self.assertEqual(antwoord.status, 401)
        verbinding.close()


class InleverTests(unittest.TestCase):
    """De publieke inleverpagina: uploaden met een persoonlijke link."""

    @classmethod
    def setUpClass(cls):
        from engine.inleveren import InleverServer
        cls.map = tempfile.mkdtemp(prefix="werdens-ftp-inlever-")
        cls.opslag = opslag.Opslag(os.path.join(cls.map, "data"))
        cls.opslag.bewaar_instellingen({
            "poort": vrije_poort(), "bind": "127.0.0.1",
            "passief_van": vrije_poort(), "publieke_poort": 0, "publieke_bind": "127.0.0.1",
            "inleveren_aan": True, "blokkeer_patronen": "*.exe",
            "beheer_wachtwoord_hash": opslag.hash_wachtwoord("beheer-wachtwoord"),
        })
        cls.opslag.bewaar_account({"naam": "zender", "type": "uploaden"}, "zend1234")
        cls.opslag.bewaar_account({"naam": "kijker", "type": "lezen"}, "lees1234")
        cls.server = InleverServer(cls.opslag)
        assert cls.server.start(), "inleverserver startte niet"
        cls.poort = cls.server.poort
        cls.token = cls.opslag.token_van("zender")

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.opslag.sluit()
        shutil.rmtree(cls.map, ignore_errors=True)

    def upload(self, token, naam, inhoud):
        import urllib.error
        verzoek = urllib.request.Request(
            "http://127.0.0.1:%d/api/inleveren/%s?naam=%s" % (self.poort, token,
                                                              urllib.parse.quote(naam)),
            data=inhoud, method="POST")
        try:
            with urllib.request.urlopen(verzoek, timeout=10) as antwoord:
                return antwoord.status, json.loads(antwoord.read().decode("utf-8"))
        except urllib.error.HTTPError as fout:
            return fout.code, json.loads(fout.read().decode("utf-8"))

    def test_01_pagina_laadt(self):
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/inleveren/%s" % (self.poort, self.token), timeout=10) as a:
            pagina = a.read().decode("utf-8")
        self.assertEqual(a.status, 200)
        self.assertIn("Bestanden inleveren", pagina)
        self.assertIn("Werdens Media", pagina)
        self.assertNotIn("Beheerdashboard", pagina)

    def test_02_upload_werkt(self):
        status, gegevens = self.upload(self.token, "proef.txt", b"hallo")
        self.assertEqual(status, 200, gegevens)
        self.assertTrue(gegevens["ok"])
        home = self.opslag.home_van(self.opslag.zoek_account("zender"))
        with open(os.path.join(home, "proef.txt"), "rb") as fh:
            self.assertEqual(fh.read(), b"hallo")

    def test_03_onbekend_token_geeft_404(self):
        status, _ = self.upload("verzonnen-token-die-niet-bestaat", "x.txt", b"x")
        self.assertEqual(status, 404)
        with self.assertRaises(Exception):
            import urllib.error
            urllib.request.urlopen("http://127.0.0.1:%d/inleveren/onzin" % self.poort, timeout=10)

    def test_04_account_zonder_schrijfrecht_geweigerd(self):
        token = self.opslag.token_van("kijker")
        status, gegevens = self.upload(token, "nee.txt", b"nee")
        self.assertEqual(status, 403)
        self.assertIn("geen bestanden", gegevens["fout"])

    def test_05_blokkadelijst_geldt_hier_ook(self):
        status, gegevens = self.upload(self.token, "virus.exe", b"MZ")
        self.assertEqual(status, 415)
        self.assertIn("bestandstype", gegevens["fout"])

    def test_06_pad_in_naam_onmogelijk(self):
        status, _ = self.upload(self.token, "../../weg.txt", b"x")
        home = os.path.abspath(self.opslag.home_van(self.opslag.zoek_account("zender")))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(home), "weg.txt")))

    def test_07_upload_wordt_gelogd(self):
        self.upload(self.token, "gelogd.txt", b"x")
        gebeurtenissen = self.opslag.logboek(20, "upload")
        self.assertTrue(any(g["pad"] == "gelogd.txt" for g in gebeurtenissen))

    def test_08_lege_upload_geweigerd(self):
        status, _ = self.upload(self.token, "leeg.txt", b"")
        self.assertEqual(status, 400)


class OpslaglocatieTests(unittest.TestCase):
    """De opslaglocatie moet te kiezen zijn, maar niet overal."""

    def setUp(self):
        self.map = tempfile.mkdtemp(prefix="werdens-ftp-opslag-")
        self.opslag = opslag.Opslag(os.path.join(self.map, "data"))

    def tearDown(self):
        self.opslag.sluit()
        shutil.rmtree(self.map, ignore_errors=True)

    def test_01_standaard_in_de_eigen_map(self):
        self.assertTrue(self.opslag.ftpmap().startswith(os.path.abspath(self.map)))

    def test_02_eigen_map_kiezen(self):
        doel = os.path.join(self.map, "nas")
        os.makedirs(doel)
        uitslag = self.opslag.zet_ftpmap(doel)
        self.assertTrue(uitslag["schrijfbaar"])
        self.assertEqual(self.opslag.ftpmap(), os.path.abspath(doel))
        self.assertEqual(self.opslag.instellingen()["map"], os.path.abspath(doel))

    def test_03_onbestaande_map_geweigerd(self):
        with self.assertRaises(ValueError):
            self.opslag.zet_ftpmap(os.path.join(self.map, "bestaat-niet"))

    def test_04_map_die_gegevens_bevat_geweigerd(self):
        with self.assertRaises(ValueError):
            self.opslag.zet_ftpmap(self.map)

    def test_05_wortel_geweigerd(self):
        with self.assertRaises(ValueError):
            self.opslag.zet_ftpmap("/")

    def test_06_accountmappen_worden_aangemaakt(self):
        self.opslag.bewaar_account({"naam": "iemand", "type": "uploaden"}, "wachtwoord1")
        doel = os.path.join(self.map, "nas2")
        os.makedirs(doel)
        self.opslag.zet_ftpmap(doel)
        self.assertTrue(os.path.isdir(os.path.join(doel, "iemand")))

    def test_07_verhuizen_neemt_bestanden_mee(self):
        self.opslag.bewaar_account({"naam": "verhuis", "type": "volledig"}, "wachtwoord1")
        bron = self.opslag.home_van(self.opslag.zoek_account("verhuis"))
        with open(os.path.join(bron, "mee.txt"), "wb") as fh:
            fh.write(b"inhoud")
        doel = os.path.join(self.map, "nas3")
        os.makedirs(doel)
        self.opslag.zet_ftpmap(doel, verplaats=True)
        self.assertTrue(os.path.isfile(os.path.join(doel, "verhuis", "mee.txt")))

    def test_08_controle_meldt_vrije_ruimte(self):
        uitslag = self.opslag.controleer_opslag(self.map)
        self.assertTrue(uitslag["bestaat"])
        self.assertTrue(uitslag["schrijfbaar"])
        self.assertGreater(uitslag["vrij"], 0)


class MapregelsTests(unittest.TestCase):
    """Per-map rechten: een regel beperkt wat er in die map mag."""

    @classmethod
    def setUpClass(cls):
        cls.map = tempfile.mkdtemp(prefix="werdens-ftp-regels-")
        cls.opslag = opslag.Opslag(os.path.join(cls.map, "data"))
        cls.poort = vrije_poort()
        cls.opslag.bewaar_instellingen({
            "poort": cls.poort, "bind": "127.0.0.1",
            "passief_van": vrije_poort(), "mapregels":
                "# alleen lezen in intern, en niets in geheim\n"
                "persoon/intern: lr\n"
                "persoon/intern/geheim: -",
            "beheer_wachtwoord_hash": opslag.hash_wachtwoord("beheer-wachtwoord"),
        })
        cls.opslag.bewaar_account({"naam": "persoon", "type": "volledig"}, "geheim123")
        cls.server = ftpserver.FTPServer(cls.opslag)
        assert cls.server.start(), cls.server.fout
        home = cls.opslag.home_van(cls.opslag.zoek_account("persoon"))
        os.makedirs(os.path.join(home, "intern", "geheim"), exist_ok=True)
        with open(os.path.join(home, "vrij.txt"), "wb") as fh:
            fh.write(b"vrij")
        with open(os.path.join(home, "intern", "blijft.txt"), "wb") as fh:
            fh.write(b"blijft")

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.opslag.sluit()
        shutil.rmtree(cls.map, ignore_errors=True)

    def verbind(self):
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        ftp.login("persoon", "geheim123")
        return ftp

    def test_01_buiten_de_regel_gewoon_volledig(self):
        ftp = self.verbind()
        ftp.storbinary("STOR nieuw.txt", io.BytesIO(b"x"))
        self.assertIn("nieuw.txt", ftp.nlst())
        ftp.quit()

    def test_02_in_intern_alleen_lezen(self):
        ftp = self.verbind()
        ftp.cwd("intern")
        self.assertIn("blijft.txt", ftp.nlst())
        uit = io.BytesIO()
        ftp.retrbinary("RETR blijft.txt", uit.write)
        self.assertEqual(uit.getvalue(), b"blijft")
        with self.assertRaises(ftplib.error_perm):
            ftp.storbinary("STOR mag-niet.txt", io.BytesIO(b"x"))
        with self.assertRaises(ftplib.error_perm):
            ftp.delete("blijft.txt")
        ftp.quit()

    def test_03_geheim_is_helemaal_dicht(self):
        ftp = self.verbind()
        ftp.cwd("intern")
        with self.assertRaises(ftplib.error_perm):
            ftp.cwd("geheim")
        ftp.quit()

    def test_04_regel_lezen(self):
        regels = opslag.lees_mapregels("a/b: lr\n# commentaar\nc: -")
        self.assertEqual(len(regels), 2)
        self.assertIn(("a/b", "lr"), regels)
        self.assertIn(("c", ""), regels)

    def test_05_langste_pad_wint(self):
        regels = opslag.lees_mapregels("intern: lr\nintern/geheim: -")
        self.assertEqual(opslag.rechten_voor_pad("intern/geheim/x", "elradfmw", regels), "")
        self.assertEqual(opslag.rechten_voor_pad("intern/ander", "elradfmw", regels), "elr")
        self.assertEqual(opslag.rechten_voor_pad("buiten", "elradfmw", regels), "elradfmw")


class ExtraServerTests(unittest.TestCase):
    """Een tweede poort met een eigen hoofdmap."""

    @classmethod
    def setUpClass(cls):
        cls.map = tempfile.mkdtemp(prefix="werdens-ftp-extra-")
        cls.opslag = opslag.Opslag(os.path.join(cls.map, "data"))
        cls.eigen = os.path.join(cls.map, "klantenmap")
        os.makedirs(cls.eigen)
        cls.poort = vrije_poort()
        cls.extra_poort = vrije_poort()
        cls.opslag.bewaar_instellingen({
            "poort": cls.poort, "bind": "127.0.0.1",
            "passief_van": vrije_poort(),
            "extra_servers": "klanten | %d | %s | Welkom klanten" % (cls.extra_poort, cls.eigen),
            "beheer_poort": 0, "beheer_bind": "127.0.0.1",
            "beheer_wachtwoord_hash": opslag.hash_wachtwoord("beheer-wachtwoord"),
        })
        cls.opslag.bewaar_account({"naam": "koper", "type": "volledig"}, "koper123")
        cls.server = ftpserver.FTPServer(cls.opslag)
        assert cls.server.start(), cls.server.fout
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.opslag.sluit()
        shutil.rmtree(cls.map, ignore_errors=True)

    def test_01_beide_poorten_luisteren(self):
        import socket
        for poort in (self.poort, self.extra_poort):
            with socket.create_connection(("127.0.0.1", poort), timeout=5) as s:
                self.assertTrue(s.recv(64).startswith(b"220"))
        toestand = self.server.toestand()
        self.assertTrue(toestand["loopt"])
        self.assertEqual(len(toestand["extra"]), 1)
        self.assertEqual(toestand["extra"][0]["naam"], "klanten")

    def test_02_extra_server_heeft_eigen_map(self):
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.extra_poort, timeout=10)
        ftp.login("koper", "koper123")
        ftp.storbinary("STOR eigen.txt", io.BytesIO(b"x"))
        self.assertTrue(os.path.isfile(os.path.join(self.eigen, "koper", "eigen.txt")))
        ftp.quit()

    def test_03_hoofdserver_blijft_gescheiden(self):
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.poort, timeout=10)
        ftp.login("koper", "koper123")
        namen = ftp.nlst()
        self.assertNotIn("eigen.txt", namen)
        ftp.quit()

    def test_05_rechten_wijzigen_via_dashboard(self):
        import http.client
        from engine.dashboard import Dashboard
        dashboard = Dashboard(self.opslag, self.server)
        assert dashboard.start(), "dashboard startte niet"
        try:
            c = http.client.HTTPConnection("127.0.0.1", dashboard.poort, timeout=8)
            c.request("POST", "/api/login",
                      body=json.dumps({"wachtwoord": "beheer-wachtwoord"}),
                      headers={"Content-Type": "application/json"})
            antwoord = c.getresponse()
            antwoord.read()
            koek = (antwoord.getheader("Set-Cookie") or "").split(";")[0]

            home = self.opslag.home_van(self.opslag.zoek_account("koper"))
            doel = os.path.join(home, "rechten.txt")
            with open(doel, "wb") as fh:
                fh.write(b"x")

            c.request("POST", "/api/bestanden/rechten",
                      body=json.dumps({"pad": "/koper/rechten.txt", "modus": "600"}),
                      headers={"Content-Type": "application/json", "Cookie": koek})
            antwoord = c.getresponse()
            gegevens = json.loads(antwoord.read().decode("utf-8"))
            self.assertEqual(antwoord.status, 200, gegevens)
            if os.name != "nt":
                self.assertEqual(oct(os.stat(doel).st_mode & 0o777)[2:].rjust(3, "0"), "600")
            c.close()
        finally:
            dashboard.stop()

    def test_04_regel_lezen(self):
        servers = opslag.lees_extra_servers("klanten | 2122 | /mnt/nas | Hallo")
        self.assertEqual(servers[0]["naam"], "klanten")
        self.assertEqual(servers[0]["poort"], 2122)
        self.assertEqual(servers[0]["welkom"], "Hallo")


class HostnaamTests(unittest.TestCase):
    def test_hostnaam_van_loopback(self):
        naam = opslag.hostnaam_van("127.0.0.1")
        self.assertIsInstance(naam, str)  # leeg mag, een crash niet

    def test_hostnaam_van_onzin(self):
        self.assertEqual(opslag.hostnaam_van(""), "")

    def test_logboek_heeft_hostkolom(self):
        import tempfile as _t
        m = _t.mkdtemp()
        try:
            o = opslag.Opslag(m)
            o.log("login", "iemand", "127.0.0.1", "", 0, "test", host="mijn-pc")
            rij = o.logboek(1)[0]
            self.assertEqual(rij["host"], "mijn-pc")
            o.sluit()
        finally:
            shutil.rmtree(m, ignore_errors=True)


class InloggenInleverenTests(unittest.TestCase):
    """Inloggen op de inleverpagina met dezelfde naam en rechten als via FTP."""

    @classmethod
    def setUpClass(cls):
        cls.map = tempfile.mkdtemp(prefix="werdens-ftp-inlog-")
        cls.opslag = opslag.Opslag(os.path.join(cls.map, "data"))
        cls.opslag.bewaar_instellingen({
            "inleveren_aan": True, "publieke_poort": 0, "publieke_bind": "127.0.0.1",
            "max_inlogpogingen": 3,
        })
        cls.opslag.bewaar_account({"naam": "webklant", "type": "volledig"}, "klant123")
        cls.opslag.bewaar_account({"naam": "lezer", "type": "lezen"}, "lezer123")
        cls.opslag.bewaar_account({"naam": "uitgezet", "type": "volledig", "aan": False},
                                  "dicht123")
        cls.inlever = inleveren.InleverServer(cls.opslag)
        assert cls.inlever.start(), "inleverpagina startte niet"
        cls.poort = cls.inlever.poort

    @classmethod
    def tearDownClass(cls):
        cls.inlever.stop()
        cls.opslag.sluit()
        shutil.rmtree(cls.map, ignore_errors=True)

    def verzoek(self, methode, pad, inhoud=None, koek=""):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=8)
        koppen = {"Content-Type": "application/json"}
        if koek:
            koppen["Cookie"] = koek
        c.request(methode, pad, body=None if inhoud is None else json.dumps(inhoud),
                  headers=koppen)
        antwoord = c.getresponse()
        tekst = antwoord.read()
        volledig_koekje = antwoord.getheader("Set-Cookie") or ""
        koekje = volledig_koekje.split(";")[0]
        c.close()
        try:
            gegevens = json.loads(tekst.decode("utf-8"))
        except ValueError:
            gegevens = {}
        self.laatste_koek = volledig_koekje
        return antwoord.status, gegevens, koekje

    def inloggen(self, naam, wachtwoord):
        return self.verzoek("POST", "/api/inloggen",
                            {"gebruiker": naam, "wachtwoord": wachtwoord})

    def test_01_zelfde_wachtwoord_als_ftp(self):
        account, reden = self.opslag.controleer_login("webklant", "klant123")
        self.assertEqual(reden, "")
        self.assertEqual(account["naam"], "webklant")

    def test_02_inloggen_met_ftp_gegevens(self):
        status, gegevens, koek = self.inloggen("webklant", "klant123")
        self.assertEqual(status, 200, gegevens)
        self.assertTrue(koek.startswith("werdens_inlever="))
        self.assertIn("HttpOnly", self.laatste_koek)
        self.assertIn("SameSite=Lax", self.laatste_koek)

        status, gegevens, _ = self.verzoek("GET", "/api/status", koek=koek)
        self.assertEqual(status, 200)
        self.assertTrue(gegevens["ingelogd"])
        self.assertEqual(gegevens["account"], "webklant")

    def test_03_upload_komt_in_de_eigen_map(self):
        _, _, koek = self.inloggen("webklant", "klant123")
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=8)
        c.request("POST", "/api/upload?naam=inlog-test.txt", body=b"inhoud",
                  headers={"Cookie": koek, "Content-Type": "application/octet-stream"})
        antwoord = c.getresponse()
        gegevens = json.loads(antwoord.read().decode("utf-8"))
        c.close()
        self.assertEqual(antwoord.status, 200, gegevens)
        account = self.opslag.zoek_account("webklant")
        doel = os.path.join(self.opslag.home_van(account), "inlog-test.txt")
        self.assertTrue(os.path.isfile(doel))
        with open(doel, "rb") as fh:
            self.assertEqual(fh.read(), b"inhoud")

    def test_04_upload_zonder_sessie_geweigerd(self):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=8)
        c.request("POST", "/api/upload?naam=x.txt", body=b"x")
        antwoord = c.getresponse()
        antwoord.read()
        c.close()
        self.assertEqual(antwoord.status, 401)

    def test_05_verkeerd_wachtwoord(self):
        status, gegevens, koek = self.inloggen("webklant", "fout")
        self.assertEqual(status, 401)
        self.assertEqual(koek, "")

    def test_06_account_zonder_schrijfrecht(self):
        self.inlever._pogingen.clear()
        status, gegevens, _ = self.inloggen("lezer", "lezer123")
        self.assertEqual(status, 403)

    def test_07_uitgezet_account(self):
        self.inlever._pogingen.clear()
        status, _, _ = self.inloggen("uitgezet", "dicht123")
        self.assertEqual(status, 401)

    def test_08_uitloggen(self):
        _, _, koek = self.inloggen("webklant", "klant123")
        self.inlever._pogingen.clear()
        self.verzoek("POST", "/api/uitloggen", {}, koek=koek)
        _, gegevens, _ = self.verzoek("GET", "/api/status", koek=koek)
        self.assertFalse(gegevens["ingelogd"])

    def test_09_te_veel_pogingen(self):
        self.inlever._pogingen.clear()
        statussen = [self.inloggen("webklant", "fout")[0] for _ in range(3)]
        self.assertIn(401, statussen)
        self.assertEqual(self.inloggen("webklant", "klant123")[0], 429)

    def test_10_mapregel_sluit_de_hoofdmap(self):
        self.inlever._pogingen.clear()
        self.opslag.bewaar_instellingen({"mapregels": "webklant: l"})
        try:
            status, _, _ = self.inloggen("webklant", "klant123")
            self.assertEqual(status, 403)
        finally:
            self.opslag.bewaar_instellingen({"mapregels": ""})


class NetwerkTests(unittest.TestCase):
    def test_01_loopback_staat_er_altijd(self):
        adressen = [r["adres"] for r in netwerk.lokale_adressen()]
        self.assertIn("127.0.0.1", adressen)

    def test_02_adres_bestaat(self):
        self.assertTrue(netwerk.adres_bestaat("127.0.0.1"))
        self.assertTrue(netwerk.adres_bestaat(""))
        self.assertTrue(netwerk.adres_bestaat("0.0.0.0"))
        self.assertFalse(netwerk.adres_bestaat("10.99.99.99"))

    def test_03_uitleg_bij_onbekend_adres(self):
        tekst = netwerk.uitleg_bij_fout("10.99.99.99", 2121, OSError("nope"))
        self.assertIn("staat niet op deze computer", tekst)
        self.assertIn("127.0.0.1", tekst)

    def test_04_uitleg_bij_bezet_poort(self):
        fout = OSError(98, "Address already in use")
        self.assertIn("al in gebruik", netwerk.uitleg_bij_fout("127.0.0.1", 2121, fout))


class EigenAdresTests(unittest.TestCase):
    """De webpagina op een ander adres dan de FTP-poort."""

    @classmethod
    def setUpClass(cls):
        import socket as _s
        cls.map = tempfile.mkdtemp(prefix="werdens-ftp-adres-")
        cls.opslag = opslag.Opslag(os.path.join(cls.map, "data"))
        # Een tweede loopback-adres; bestaat op Linux en macOS standaard.
        try:
            probe = _s.socket()
            probe.bind(("127.0.0.2", 0))
            probe.close()
            cls.tweede = "127.0.0.2"
        except OSError:
            cls.tweede = "127.0.0.1"

        cls.ftp_poort = vrije_poort()
        cls.inlever_poort = vrije_poort()
        cls.opslag.bewaar_instellingen({
            "poort": cls.ftp_poort, "bind": "127.0.0.1",
            "passief_van": vrije_poort(),
            "inleveren_aan": True, "publieke_poort": cls.inlever_poort,
            "publieke_bind": cls.tweede,
        })
        cls.opslag.bewaar_account({"naam": "proef", "type": "volledig"}, "proef123")
        cls.server = ftpserver.FTPServer(cls.opslag)
        assert cls.server.start(), cls.server.fout
        cls.inlever = inleveren.InleverServer(cls.opslag)
        assert cls.inlever.start(), cls.inlever.fout
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.inlever.stop()
        cls.server.stop()
        cls.opslag.sluit()
        shutil.rmtree(cls.map, ignore_errors=True)

    def test_01_ftp_alleen_op_zijn_eigen_adres(self):
        import socket as _s
        with _s.create_connection(("127.0.0.1", self.ftp_poort), timeout=5) as s:
            self.assertTrue(s.recv(64).startswith(b"220"))

    def test_02_webpagina_op_het_andere_adres(self):
        import socket as _s
        with _s.create_connection((self.tweede, self.inlever_poort), timeout=5) as s:
            s.sendall(b"GET /healthz HTTP/1.0\r\n\r\n")
            antwoord = s.recv(200)
        self.assertIn(b"200", antwoord.split(b"\r\n")[0])

    def test_03_webpagina_niet_op_het_ftp_adres(self):
        if self.tweede == "127.0.0.1":
            self.skipTest("geen tweede loopback-adres op deze machine")
        import socket as _s
        with self.assertRaises(OSError):
            _s.create_connection(("127.0.0.1", self.inlever_poort), timeout=2).close()

    def test_04_overzicht_toont_beide_diensten(self):
        from engine.dashboard import _netwerk_overzicht
        klasse = type("D", (), {})()
        klasse.opslag = self.opslag
        klasse.ftpserver = self.server
        klasse.inlever = self.inlever
        klasse.poort = None
        klasse.fout = ""
        klasse.httpd = "iets"     # dashboard zelf start hier niet
        overzicht = _netwerk_overzicht(klasse)
        namen = {d["naam"]: d for d in overzicht["diensten"]}
        self.assertEqual(namen["FTP"]["adres"], "127.0.0.1")
        self.assertEqual(namen["Inleverpagina"]["adres"], self.tweede)
        self.assertTrue(namen["Inleverpagina"]["loopt"])
        self.assertTrue(overzicht["adressen"])


class InstallatieAdresTests(unittest.TestCase):
    """Het dashboardadres wordt bij de installatie gekozen."""

    def setUp(self):
        self.map = tempfile.mkdtemp(prefix="werdens-ftp-inst-")
        self.opslag = opslag.Opslag(self.map)

    def tearDown(self):
        self.opslag.sluit()
        shutil.rmtree(self.map, ignore_errors=True)

    def test_01_keuzelijst_begint_bij_alle_adressen(self):
        lijst = installatie.keuzelijst(netwerk.lokale_adressen())
        self.assertEqual(lijst[0]["adres"], "0.0.0.0")
        self.assertEqual(lijst[0]["nummer"], 1)
        self.assertGreaterEqual(len(lijst), 2)

    def test_02_nummer_wordt_een_adres(self):
        adressen = netwerk.lokale_adressen()
        self.assertEqual(installatie.kies("1", adressen), "0.0.0.0")
        self.assertEqual(installatie.kies("2", adressen), adressen[0]["adres"])

    def test_03_eigen_adres_mag_ook(self):
        self.assertEqual(installatie.kies("127.0.0.1", netwerk.lokale_adressen()), "127.0.0.1")

    def test_04_onzin_is_ongeldig(self):
        adressen = netwerk.lokale_adressen()
        for onzin in ("", "99", "abc", "10.99.99.99"):
            self.assertEqual(installatie.kies(onzin, adressen), "",
                             "onzin %r werd geaccepteerd" % onzin)

    def test_05_vraag_bewaart_de_keuze(self):
        antwoorden = iter(["2"])
        uit = []
        gekozen = installatie.vraag_beheer_adres(
            self.opslag, invoer=lambda _v: next(antwoorden), uitvoer=uit.append)
        self.assertEqual(gekozen, netwerk.lokale_adressen()[0]["adres"])
        self.assertEqual(self.opslag.instellingen()["beheer_bind"], gekozen)
        self.assertEqual(self.opslag.instellingen()["adressen_ingesteld"], "1")
        self.assertTrue(any("beheerdashboard" in r for r in uit))

    def test_06_enter_kiest_alle_adressen(self):
        gekozen = installatie.vraag_beheer_adres(
            self.opslag, invoer=lambda _v: "", uitvoer=lambda _r: None)
        self.assertEqual(gekozen, "0.0.0.0")


class DashboardVerhuizenTests(unittest.TestCase):
    """Het dashboard naar een ander adres verhuizen zonder de app te herstarten."""

    @classmethod
    def setUpClass(cls):
        import socket as _s
        cls.map = tempfile.mkdtemp(prefix="werdens-ftp-verhuis-")
        cls.opslag = opslag.Opslag(cls.map)
        try:
            probe = _s.socket(); probe.bind(("127.0.0.2", 0)); probe.close()
            cls.tweede = "127.0.0.2"
        except OSError:
            cls.tweede = None
        cls.opslag.bewaar_instellingen({
            "beheer_poort": 0, "beheer_bind": "127.0.0.1",
            "beheer_wachtwoord_hash": opslag.hash_wachtwoord("verhuis-wachtwoord"),
        })
        cls.dashboard = __import__("engine.dashboard", fromlist=["Dashboard"]).Dashboard(
            cls.opslag, None)
        assert cls.dashboard.start(), cls.dashboard.fout

    @classmethod
    def tearDownClass(cls):
        cls.dashboard.stop()
        cls.opslag.sluit()
        shutil.rmtree(cls.map, ignore_errors=True)

    def test_01_verhuizen_naar_eigen_adres(self):
        if not self.tweede:
            self.skipTest("geen tweede loopback-adres")
        gelukt, fout = self.dashboard.verhuis(self.tweede, 0)
        self.assertTrue(gelukt, fout)
        import socket as _s
        with _s.create_connection((self.tweede, self.dashboard.poort), timeout=5):
            pass
        self.assertEqual(self.opslag.instellingen()["beheer_bind"], self.tweede)

    def test_02_terug_naar_loopback(self):
        if not self.tweede:
            self.skipTest("geen tweede loopback-adres")
        self.assertTrue(self.dashboard.verhuis("127.0.0.1", 0)[0])

    def test_03_onbekend_adres_laat_alles_staan(self):
        oude_poort = self.dashboard.poort
        gelukt, fout = self.dashboard.verhuis("10.99.99.99", oude_poort)
        self.assertFalse(gelukt)
        self.assertIn("staat niet op deze computer", fout)
        # En het dashboard luistert nog steeds waar het stond.
        self.assertIsNotNone(self.dashboard.httpd)
        self.assertEqual(self.opslag.instellingen()["beheer_bind"], "127.0.0.1")
        import socket as _s
        with _s.create_connection(("127.0.0.1", self.dashboard.poort), timeout=5):
            pass


class SessieAttributenTests(unittest.TestCase):
    def test_sessie_overschrijft_geen_thread_attributen(self):
        """`_stop` is een interne methode van threading.Thread.

        Overschrijf je die met een Event, dan werkt is_alive() en join() niet meer
        (TypeError: 'Event' object is not callable) — dat kwam pas op Windows aan
        het licht, bij het opruimen van de tests.
        """
        from engine.ftpserver import Sessie
        for naam in ("_stop", "_stop_event"):
            if naam == "_stop":
                self.assertNotIn("_stop", Sessie.__dict__,
                                 "Sessie mag _stop niet overschrijven")
        self.assertIn("_stop_event", Sessie.__init__.__code__.co_names)


class OpslagTests(unittest.TestCase):
    def test_wachtwoord_afdruk(self):
        afdruk = opslag.hash_wachtwoord("hallo")
        self.assertTrue(opslag.controleer_wachtwoord("hallo", afdruk))
        self.assertFalse(opslag.controleer_wachtwoord("fout", afdruk))
        self.assertTrue(afdruk.startswith("pbkdf2_sha256$"))

    def test_veilig_pad(self):
        home = tempfile.mkdtemp()
        try:
            self.assertIsNotNone(ftpserver.veilig_pad(home, "/map/bestand.txt"))
            self.assertIsNone(ftpserver.veilig_pad(home, "/../buiten.txt"))
            self.assertIsNone(ftpserver.veilig_pad(home, "../../etc/passwd"))
            self.assertEqual(ftpserver.virtueel_pad(home, home), "/")
        finally:
            shutil.rmtree(home, ignore_errors=True)

    def test_patroon_raakt(self):
        patronen = opslag.lees_patronen("*.exe\n*.bat")
        self.assertEqual(opslag.patroon_raakt("virus.EXE", patronen), "*.exe")
        self.assertIsNone(opslag.patroon_raakt("film.mp4", patronen))

    def test_in_lijst(self):
        self.assertTrue(opslag.in_lijst("192.168.1.5", ["192.168.1.0/24"]))
        self.assertFalse(opslag.in_lijst("10.0.0.5", ["192.168.1.0/24"]))
        self.assertTrue(opslag.in_lijst("127.0.0.1", ["127.0.0.1"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)