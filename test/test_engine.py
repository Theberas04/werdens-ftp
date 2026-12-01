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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import ftpserver, opslag  # noqa: E402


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