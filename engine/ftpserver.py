"""De FTP-server van Werdens FTP — volledig zelf geschreven op de standaardbibliotheek.

Er wordt geen bestaande FTP-implementatie gebruikt: het protocol (RFC 959 plus de
gebruikelijke uitbreidingen MLSD/UTF8/EPSV/AUTH TLS) is hier nagemaakt. Dat houdt de
installatie op één `python3` zonder pip, en het gedrag is op Windows en Linux gelijk.

Wat de server ondersteunt:

- gebruikers met eigen map en rechten (opvragen, uploaden, downloaden, verwijderen,
  hernoemen, mappen maken)
- anonieme toegang (optioneel)
- passieve en actieve gegevensverbinding, met een instelbare passieve poortrange
- FTPS (expliciet: AUTH TLS) met een zelfondertekend certificaat, desgewenst verplicht
- limieten: sessies, sessies per IP, inlogpogingen, snelheid, bestandsgrootte,
  ruimte per account, timeouts
- toegangsbeheer op IP/netwerk (allow- en deny-lijst) en een blokkeerlijst van
  bestandspatronen
- een logboek van verbindingen, logins en overdrachten
"""

from __future__ import annotations

import errno
import fnmatch
import os
import socket
import ssl
import stat as statmod
import threading
import time
from datetime import datetime

from . import opslag as O

__all__ = ["FTPServer", "veilig_pad", "vriendelijke_naam"]

MAX_REGEL = 8192
BLOK = 64 * 1024


def veilig_pad(home: str, virtueel: str) -> str | None:
    """Zet een virtueel FTP-pad om in een echt pad binnen `home`.

    Geeft None terug als het buiten de map van de gebruiker valt.
    """
    virtueel = (virtueel or "/").replace("\\", "/")
    delen = [d for d in virtueel.split("/") if d not in ("", ".")]
    if any(d == ".." for d in delen):
        return None
    echt = os.path.abspath(os.path.join(home, *delen))
    home = os.path.abspath(home)
    if echt != home and not echt.startswith(home + os.sep):
        return None
    return echt


def virtueel_pad(home: str, echt: str) -> str:
    home = os.path.abspath(home)
    echt = os.path.abspath(echt)
    if echt == home:
        return "/"
    return "/" + os.path.relpath(echt, home).replace(os.sep, "/")


def vriendelijke_naam(pad: str) -> str:
    return os.path.basename(pad.rstrip("/\\")) or pad


class Luisteraar:
    """Eén FTP-luisteraar: de hoofds erver of een extra (virtuele) server."""

    def __init__(self, naam: str, sok, config: dict):
        self.naam = naam
        self.sok = sok
        self.config = config
        self.thread = None


class FTPServer:
    """Start en stop de FTP-luisteraars en houdt de sessies bij."""

    def __init__(self, opslag: O.Opslag, log=None):
        self.opslag = opslag
        self._log = log or (lambda bericht: None)
        self._luister = None          # de hoofdsocket (voor compatibiliteit)
        self.luisteraars: dict[str, "Luisteraar"] = {}
        self._thread = None
        self._stop = threading.Event()
        self._vergrendeling = threading.RLock()
        self.sessies: dict[int, "Sessie"] = {}
        self.teller = 0
        self.gestart = None
        self.tls_ctx = None
        self.fout = ""

    # --- levensloop -----------------------------------------------------------

    def _configs(self, inst: dict) -> list:
        """De hoofds erver plus elke extra server, elk met eigen effectieve instellingen."""
        hoofd = dict(inst)
        hoofd["_naam"] = "hoofd"
        hoofd["_root"] = self.opslag.ftpmap()
        uit = [("hoofd", hoofd)]
        for extra in O.lees_extra_servers(inst.get("extra_servers")):
            config = dict(inst)
            config["poort"] = extra["poort"]
            config["_naam"] = extra["naam"]
            if extra.get("welkom"):
                config["welkom"] = extra["welkom"]
            if extra.get("map"):
                config["_root"] = os.path.abspath(os.path.expanduser(extra["map"]))
            else:
                config["_root"] = os.path.join(self.opslag.ftpmap(),
                                               "server-%s" % extra["naam"])
            os.makedirs(config["_root"], exist_ok=True)
            uit.append((extra["naam"], config))
        return uit

    def start(self) -> bool:
        with self._vergrendeling:
            if self.luisteraars:
                return True
            inst = self.opslag.instellingen()
            try:
                self.tls_ctx = self._maak_tls_context(inst) if inst.get("ftps") else None
            except Exception as als_fout:  # een kapot certificaat mag FTP niet blokkeren
                self.fout = "TLS uitgeschakeld: %s" % als_fout
                self._log(self.fout)
                self.tls_ctx = None
            self._stop.clear()
            self.gestart = time.time()
            self.fout = ""
            gelukt = 0
            for naam, config in self._configs(inst):
                poort = config.get("poort")
                poort = 2121 if poort is None else int(poort)
                try:
                    luister = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    luister.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    luister.bind((config.get("bind") or "0.0.0.0", poort))
                    luister.listen(64)
                    luister.settimeout(1.0)
                except OSError as als_fout:
                    melding = "Kon niet luisteren op %s:%s — %s" % (
                        config.get("bind"), poort, als_fout)
                    self._log(melding)
                    if naam == "hoofd":
                        self.fout = melding
                        self.stop()
                        return False
                    continue
                luisteraar = Luisteraar(naam, luister, config)
                luisteraar.thread = threading.Thread(
                    target=self._lus, args=(luisteraar,),
                    name="ftp-luisteraar-%s" % naam, daemon=True)
                self.luisteraars[naam] = luisteraar
                if naam == "hoofd":
                    self._luister = luister
                luisteraar.thread.start()
                gelukt += 1
                self._log("FTP-server '%s' luistert op %s:%s (map %s)" % (
                    naam, config.get("bind"), poort, config.get("_root")))
            if not gelukt:
                return False
            return True

    def stop(self) -> None:
        with self._vergrendeling:
            self._stop.set()
            for luisteraar in list(self.luisteraars.values()):
                try:
                    luisteraar.sok.close()
                except OSError:
                    pass
            self.luisteraars.clear()
            self._luister = None
            sessies = list(self.sessies.values())
            for sessie in sessies:
                sessie.beëindig()
            # Kort wachten tot de sessies hun laatste regel hebben weggeschreven:
            # de aanroeper sluit daarna het logboek en dat mag niet meer gebruikt
            # worden.
            for sessie in sessies:
                if sessie.is_alive():
                    sessie.join(timeout=0.5)
            self.gestart = None

    def herstart(self) -> bool:
        self.stop()
        time.sleep(0.2)
        return self.start()

    def loopt(self) -> bool:
        return bool(self.luisteraars)

    def _maak_tls_context(self, inst):
        from . import zelfcert
        certpad, sleutelpad = zelfcert.zorg_voor_certificaat(self.opslag.bewaarmap)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certpad, sleutelpad)
        if inst.get("tls_min") == "TLSv1.3":
            context.minimum_version = ssl.TLSVersion.TLSv1_3
        else:
            context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.options |= ssl.OP_NO_COMPRESSION
        return context

    # --- luisteraar -----------------------------------------------------------

    def _lus(self, luisteraar: "Luisteraar") -> None:
        while not self._stop.is_set():
            try:
                verbinding, adres = luisteraar.sok.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            inst = self.opslag.instellingen()
            if len(self.sessies) >= int(inst.get("max_sessies") or 30):
                self._weiger(verbinding, "421 Te veel gelijktijdige verbindingen. Probeer het later.\r\n")
                continue
            if self._sessies_van_ip(adres[0]) >= int(inst.get("max_per_ip") or 5):
                self._weiger(verbinding, "421 Te veel verbindingen vanaf dit adres.\r\n")
                continue
            sessie = Sessie(self, verbinding, adres, luisteraar.config)
            with self._vergrendeling:
                self.teller += 1
                self.sessies[self.teller] = sessie
            sessie.start()

    @staticmethod
    def _weiger(verbinding, bericht: str) -> None:
        try:
            verbinding.sendall(bericht.encode("utf-8"))
        except OSError:
            pass
        finally:
            self._sluit_data(verbinding)

    def _sessies_van_ip(self, ip: str) -> int:
        with self._vergrendeling:
            return sum(1 for s in self.sessies.values() if s.ip == ip)

    def _sessies_van_gebruiker(self, naam: str) -> int:
        with self._vergrendeling:
            return sum(1 for s in self.sessies.values()
                       if s.gebruiker and s.gebruiker.lower() == naam.lower())

    def verwijder_sessie(self, nummer: int) -> None:
        with self._vergrendeling:
            self.sessies.pop(nummer, None)

    def sessieoverzicht(self) -> list:
        with self._vergrendeling:
            return [
                {
                    "ip": s.ip,
                    "gebruiker": s.gebruiker or "(niet ingelogd)",
                    "sinds": datetime.fromtimestamp(s.begon).strftime("%H:%M:%S"),
                    "seconden": int(time.time() - s.begon),
                    "pad": s.virtueel or "/",
                    "bezig": s.bezig,
                    "server": s.config.get("_naam", "hoofd"),
                }
                for s in self.sessies.values()
            ]

    def toestand(self) -> dict:
        inst = self.opslag.instellingen()
        return {
            "loopt": self.loopt(),
            "poort": inst.get("poort"),
            "bind": inst.get("bind"),
            "ftps": bool(inst.get("ftps")),
            "tls_actief": self.tls_ctx is not None,
            "tls_verplicht": bool(inst.get("tls_verplicht")),
            "extern_adres": inst.get("extern_adres") or "",
            "passief": "%s-%s" % (inst.get("passief_van"), inst.get("passief_tot")),
            "sessies": len(self.sessies),
            "max_sessies": inst.get("max_sessies"),
            "sinds": (datetime.fromtimestamp(self.gestart).strftime("%d-%m-%Y %H:%M")
                      if self.gestart else None),
            "fout": self.fout,
            "extra": [
                {"naam": l.naam, "poort": l.config.get("poort"),
                 "bind": l.config.get("bind"), "map": l.config.get("_root")}
                for naam, l in self.luisteraars.items() if naam != "hoofd"
            ],
        }


class Sessie(threading.Thread):
    """Eén FTP-verbinding, van verbinding tot QUIT."""

    def __init__(self, server: FTPServer, verbinding, adres, config=None):
        super().__init__(name="ftp-sessie", daemon=True)
        self.server = server
        self.opslag = server.opslag
        self.config = config or server.opslag.instellingen()
        self.verbinding = verbinding
        self.ip = adres[0]
        self.begon = time.time()
        self.nummer = server.teller
        self.gebruiker = ""
        self.account = None
        self.home = ""
        self.virtueel = "/"
        self.rechten = ""
        self.type = "I"
        self.tls_actief = False
        self.prot_p = False
        self.bezig = ""
        self._rest = 0
        self._hernoem_vanaf = None
        self._passieve_socket = None
        self._actief_adres = None
        self._stop_event = threading.Event()
        self._pogingen = 0
        self._overdracht_bytes = 0
        self._start = None

    # --- hulpmiddelen ---------------------------------------------------------

    def _inst(self):
        """Instellingen zoals ze nu gelden.

        Alleen de dingen die bij deze luisteraar horen (hoofdmap, welkomsttekst)
        komen uit de momentopname van het starten; al het andere (toegangslijsten,
        blokkadelijst, limieten) moet meteen werken als je het in het dashboard
        aanpast.
        """
        basis = self.opslag.instellingen()
        if self.config and self.config.get("_naam") not in (None, "hoofd"):
            if self.config.get("welkom"):
                basis["welkom"] = self.config["welkom"]
        return basis

    def _stuur(self, regel: str) -> None:
        # Rechtstreeks op de socket: een makefile()-buffer overleeft de wissel
        # naar TLS niet en laat het proces crashen.
        try:
            self.verbinding.sendall((regel + "\r\n").encode("utf-8"))
        except (OSError, ValueError):
            self._stop_event.set()

    def _meer(self, code: str, regels) -> None:
        regels = list(regels)
        if not regels:
            self._stuur("%s " % code)
            return
        for index, regel in enumerate(regels):
            scheiding = " " if index == len(regels) - 1 else "-"
            self._stuur("%s%s%s" % (code, scheiding, regel))

    def _lees_regel(self):
        """Leest één regel, byte voor byte, zodat TLS-wissel niets kwijtraakt."""
        gegevens = bytearray()
        while True:
            try:
                teken = self.verbinding.recv(1)
            except (OSError, ValueError):
                return None
            if not teken:
                return None
            if teken == b"\n":
                return gegevens.decode("utf-8", "replace").rstrip("\r")
            if teken != b"\r":
                gegevens += teken
            if len(gegevens) > MAX_REGEL:
                return None

    def beëindig(self) -> None:
        self._stop_event.set()
        self._sluit_passief()
        try:
            self.verbinding.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _sluit_passief(self) -> None:
        if self._passieve_socket is not None:
            try:
                self._passieve_socket.close()
            except OSError:
                pass
            self._passieve_socket = None

    @staticmethod
    def _sluit_data(verbinding) -> None:
        """Sluit een gegevensverbinding netjes af.

        Een beveiligde verbinding moet eerst de TLS-afsluiting (close_notify)
        uitwisselen: sluit je hem hard, dan leest de client een EOF midden in het
        protocol en meldt hij een SSL-fout terwijl de overdracht geslaagd was.
        """
        if verbinding is None:
            return
        if isinstance(verbinding, ssl.SSLSocket):
            try:
                verbinding.settimeout(5.0)
                verbinding.unwrap()
            except (OSError, ValueError, ssl.SSLError):
                pass
        try:
            verbinding.close()
        except OSError:
            pass

    def _meld(self, soort, pad="", bytes_=0, bericht="") -> None:
        host = ""
        if self._inst().get("reverse_dns"):
            host = O.hostnaam_van(self.ip)
        self.opslag.log(soort, self.gebruiker, self.ip, pad, bytes_, bericht, host)

    # --- hoofdlus -------------------------------------------------------------

    def run(self) -> None:
        inst = self._inst()
        self.verbinding.settimeout(int(inst.get("timeout_login") or 120))
        self._meld("verbinding")
        self._stuur("220 %s" % (inst.get("server_naam") or "Werdens FTP"))
        try:
            while not self._stop_event.is_set():
                if not self.gebruiker:
                    self.verbinding.settimeout(int(inst.get("timeout_login") or 120))
                else:
                    self.verbinding.settimeout(int(inst.get("timeout_idle") or 300))
                regel = self._lees_regel()
                if regel is None:
                    break
                self._verwerk(regel)
        except socket.timeout:
            self._stuur("421 Timeout. Verbinding verbroken.")
        except (OSError, ValueError):
            pass
        finally:
            self._sluit_passief()
            try:
                self.verbinding.close()
            except OSError:
                pass
            if self.gebruiker:
                self._meld("verbinding_weg", bericht="verbinding gesloten")
            self.server.verwijder_sessie(self.nummer)

    def _verwerk(self, regel: str) -> None:
        regel = regel.strip()
        if not regel:
            self._stuur("500 Leeg commando.")
            return
        delen = regel.split(" ", 1)
        commando = delen[0].upper()
        argument = delen[1].strip() if len(delen) > 1 else ""
        self.bezig = commando

        open_commando = {"USER", "PASS", "QUIT", "NOOP", "FEAT", "SYST", "HELP",
                         "AUTH", "OPTS", "PBSZ", "PROT", "ACCT"}
        if not self.gebruiker and commando not in open_commando:
            self._stuur("530 Eerst inloggen met USER en PASS.")
            return
        if commando == "USER":
            self._cmd_user(argument)
        elif commando == "PASS":
            self._cmd_pass(argument)
        elif commando == "ACCT":
            self._stuur("202 Accountcommando niet nodig.")
        elif commando == "QUIT":
            self._stuur("221 %s" % (self._inst().get("afscheid") or "Tot ziens."))
            self._stop_event.set()
        elif commando == "NOOP":
            self._stuur("200 Ok.")
        elif commando == "SYST":
            self._stuur("215 UNIX Type: L8")
        elif commando == "FEAT":
            self._cmd_feat()
        elif commando == "HELP":
            self._meer("214", ["Werdens FTP", "USER PASS PWD CWD CDUP TYPE PASV EPSV",
                               "PORT EPRT LIST NLST MLSD RETR STOR APPE DELE MKD RMD",
                               "RNFR RNTO SIZE MDTM REST NOOP QUIT AUTH PBSZ PROT FEAT"])
        elif commando == "OPTS":
            if argument.upper().startswith("UTF8"):
                self._stuur("200 UTF-8 ingeschakeld.")
            else:
                self._stuur("501 Onbekende optie.")
        elif commando == "AUTH":
            self._cmd_auth(argument)
        elif commando == "PBSZ":
            self._stuur("200 PBSZ=0")
        elif commando == "PROT":
            self._cmd_prot(argument)
        elif commando == "TYPE":
            self._cmd_type(argument)
        elif commando in ("MODE", "STRU"):
            self._stuur("200 Ok.")
        elif commando == "ALLO":
            self._stuur("202 ALLO niet nodig.")
        elif commando == "PWD":
            self._stuur('257 "%s" is de huidige map.' % self.virtueel)
        elif commando in ("CWD", "XCWD"):
            self._cmd_cwd(argument)
        elif commando in ("CDUP", "XCUP"):
            self._cmd_cwd("..")
        elif commando in ("PASV", "EPSV"):
            self._cmd_passief(commando)
        elif commando in ("PORT", "EPRT"):
            self._cmd_actief(commando, argument)
        elif commando in ("LIST", "NLST"):
            self._cmd_lijst(commando, argument)
        elif commando in ("MLSD", "MLST"):
            self._cmd_mls(commando, argument)
        elif commando == "SIZE":
            self._cmd_size(argument)
        elif commando == "MDTM":
            self._cmd_mdtm(argument)
        elif commando == "REST":
            self._cmd_rest(argument)
        elif commando == "RETR":
            self._cmd_retr(argument)
        elif commando in ("STOR", "STOU", "APPE"):
            self._cmd_stor(commando, argument)
        elif commando == "DELE":
            self._cmd_dele(argument)
        elif commando in ("MKD", "XMKD"):
            self._cmd_mkd(argument)
        elif commando in ("RMD", "XRMD"):
            self._cmd_rmd(argument)
        elif commando == "RNFR":
            self._cmd_rnfr(argument)
        elif commando == "RNTO":
            self._cmd_rnto(argument)
        elif commando == "ABOR":
            self._stuur("226 Afgebroken.")
        elif commando == "STAT":
            self._stuur("211 %s — %d sessies" % (
                self._inst().get("server_naam"), len(self.server.sessies)))
        else:
            self._stuur("502 Onbekend of niet-ondersteund commando.")

    # --- inloggen -------------------------------------------------------------

    def _cmd_user(self, naam: str) -> None:
        naam = naam.strip()
        if not naam:
            self._stuur("501 Gebruikersnaam ontbreekt.")
            return
        self.gebruiker = naam
        self._stuur("331 Wachtwoord nodig voor %s." % naam)

    def _cmd_pass(self, wachtwoord: str) -> None:
        if not self.gebruiker:
            self._stuur("503 Eerst USER.")
            return
        inst = self._inst()
        if inst.get("tls_verplicht") and not self.tls_actief:
            self._stuur("530 TLS is verplicht. Verbind met FTPS (AUTH TLS).")
            return

        if self._toegang_geweigerd():
            self._meld("geweigerd", bericht="adres niet toegestaan")
            self._stuur("530 %s" % (inst.get("weiger_bericht") or "Toegang geweigerd."))
            return

        if inst.get("anoniem") and self.gebruiker.lower() in ("anonymous", "ftp", "anoniem"):
            self._login_anoniem()
            return

        account = self.opslag.zoek_account(self.gebruiker)
        if not account or not account.get("aan", True) or not O.controleer_wachtwoord(wachtwoord, account.get("hash", "")):
            self._pogingen += 1
            self._meld("login_fout", bericht="poging %d" % self._pogingen)
            maximum = int(inst.get("max_inlogpogingen") or 4)
            if self._pogingen >= maximum:
                self._stuur("421 Te veel mislukte pogingen. Verbinding verbroken.")
                self._stop_event.set()
            else:
                self._stuur("530 Inloggen mislukt. Controleer gebruikersnaam en wachtwoord.")
            return

        root = self._root_van()
        if root == self.opslag.ftpmap():
            thuis = self.opslag.home_van(account)
        else:
            thuis = os.path.join(root, account.get("map") or account.get("naam", ""))
        self._start_sessie(account, thuis)
        self.opslag.noteer_login(account["naam"])
        self._meld("login", bericht="ingelogd als %s (%s)" % (account["naam"], account.get("type")))
        regels = [r for r in (inst.get("welkom") or "").splitlines() if r.strip()]
        regels.append("Ingelogd als %s." % account["naam"])
        self._meer("230", regels)

    def _login_anoniem(self) -> None:
        inst = self._inst()
        home = os.path.join(self._root_van(), inst.get("anoniem_map") or "publiek")
        os.makedirs(home, exist_ok=True)
        self._start_sessie({"naam": "anonymous", "type": "uploaden", "rechten": "elw",
                            "map": inst.get("anoniem_map") or "publiek"}, home)
        self._meld("login", bericht="anonieme toegang")
        regels = [r for r in (inst.get("anoniem_welkom") or "").splitlines() if r.strip()]
        regels.append("Anonieme toegang toegestaan.")
        self._meer("230", regels)

    def _root_van(self) -> str:
        return (self.config or {}).get("_root") or self.opslag.ftpmap()

    def _start_sessie(self, account: dict, home: str) -> None:
        self.account = account
        self.home = os.path.abspath(home)
        os.makedirs(self.home, exist_ok=True)
        self.rechten = self.opslag.rechten_van(account)
        self.virtueel = "/"
        self._rest = 0

    def _toegang_geweigerd(self) -> bool:
        inst = self._inst()
        verboden = O.lees_lijst(inst.get("toegang_deny"))
        if verboden and O.in_lijst(self.ip, verboden):
            return True
        toegestaan = O.lees_lijst(inst.get("toegang_allow"))
        if toegestaan and not O.in_lijst(self.ip, toegestaan):
            return True
        return False

    def _regel_pad(self, virtueel: str | None = None) -> str:
        """Het pad vanaf de FTP-mainmap, zoals de per-map regels het kennen."""
        basis = (self.account or {}).get("map") or ""
        pad = self.virtueel if virtueel is None else virtueel
        return (basis + "/" + (pad or "").strip("/")).strip("/")

    def _rechten_voor(self, pad: str | None = None) -> str:
        regels = O.lees_mapregels(self._inst().get("mapregels"))
        return O.rechten_voor_pad(self._regel_pad(pad), self.rechten, regels)

    def _mag(self, letter: str, pad: str | None = None) -> bool:
        return letter in self._rechten_voor(pad)

    # --- TLS ------------------------------------------------------------------

    def _cmd_auth(self, argument: str) -> None:
        if argument.upper() not in ("TLS", "TLS-C", "SSL"):
            self._stuur("504 Alleen AUTH TLS wordt ondersteund.")
            return
        context = self.server.tls_ctx
        if context is None:
            self._stuur("534 TLS is niet ingeschakeld op deze server.")
            return
        self._stuur("234 TLS-onderhandeling gestart.")
        try:
            self.verbinding = context.wrap_socket(self.verbinding, server_side=True)
            self.tls_actief = True
        except (ssl.SSLError, OSError) as fout:
            self._meld("geweigerd", bericht="TLS-onderhandeling mislukt: %s" % fout)
            self._stop_event.set()

    def _cmd_prot(self, argument: str) -> None:
        argument = argument.upper()
        if argument == "P":
            if not self.tls_actief:
                self._stuur("503 Eerst AUTH TLS.")
                return
            self.prot_p = True
            self._stuur("200 Gegevensverbinding beveiligd (PROT P).")
        elif argument == "C":
            self.prot_p = False
            self._stuur("200 Gegevensverbinding onbeveiligd (PROT C).")
        else:
            self._stuur("504 Onbekende PROT-waarde.")

    def _cmd_feat(self) -> None:
        regels = ["UTF8", "MLST type*;size*;modify*;perm*;unique*;", "MLSD", "SIZE",
                  "MDTM", "REST STREAM", "TVFS", "EPSV", "EPRT"]
        if self.server.tls_ctx is not None:
            regels += ["AUTH TLS", "PBSZ", "PROT"]
        self._meer("211", regels + ["Einde"])

    # --- mappen en paden ------------------------------------------------------

    def _cmd_type(self, argument: str) -> None:
        letter = argument.upper()[:1]
        if letter in ("A", "I", "L"):
            self.type = "A" if letter == "A" else "I"
            self._stuur("200 Type %s." % self.type)
        else:
            self._stuur("504 Onbekend TYPE.")

    def _cmd_cwd(self, argument: str) -> None:
        doel = argument or "/"
        if doel == "..":
            ouder = os.path.dirname(self.virtueel.rstrip("/")) or "/"
            doel = ouder or "/"
        elif not doel.startswith("/"):
            doel = (self.virtueel.rstrip("/") + "/" + doel)
        if not self._mag("e", doel):
            self._stuur("550 Geen recht om van map te wisselen.")
            return
        echt = veilig_pad(self.home, doel)
        if echt is None:
            self._stuur("550 Ongeldig pad.")
            return
        if not os.path.isdir(echt):
            self._stuur("550 Map bestaat niet.")
            return
        self.virtueel = virtueel_pad(self.home, echt)
        regels = ["Map gewijzigd naar %s." % self.virtueel]
        regels += [r for r in (self._inst().get("welkom_map") or "").splitlines() if r.strip()]
        self._meer("250", regels)

    # --- gegevensverbinding ---------------------------------------------------

    def _cmd_passief(self, commando: str) -> None:
        self._sluit_passief()
        inst = self._inst()
        van = int(inst.get("passief_van") or 60000)
        tot = int(inst.get("passief_tot") or 60010)
        luister = None
        poort = 0
        for poging in range(van, max(tot, van) + 1):
            try:
                luister = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                luister.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                luister.bind((inst.get("bind") or "0.0.0.0", poging))
                luister.listen(1)
                poort = poging
                break
            except OSError:
                if luister is not None:
                    luister.close()
                luister = None
                continue
        if luister is None:
            self._stuur("425 Geen vrije passieve poort beschikbaar.")
            return
        luister.settimeout(int(inst.get("timeout_data") or 120))
        self._passieve_socket = luister
        if commando == "EPSV":
            self._stuur("229 Ga naar poort %d (|||%d|)." % (poort, poort))
            return
        adres = inst.get("extern_adres") or self.verbinding.getsockname()[0]
        delen = adres.split(".")
        if len(delen) != 4:
            adres = self.verbinding.getsockname()[0]
            delen = adres.split(".")
        self._stuur("227 Ga naar %s (%s,%s,%s)." % (
            adres, ",".join(delen), poort // 256, poort % 256))

    def _cmd_actief(self, commando: str, argument: str) -> None:
        try:
            if commando == "PORT":
                getallen = [int(x) for x in argument.split(",")]
                if len(getallen) != 6:
                    raise ValueError
                adres = "%d.%d.%d.%d" % tuple(getallen[:4])
                poort = getallen[4] * 256 + getallen[5]
            else:
                delen = argument.split("|")
                adres = delen[2]
                poort = int(delen[3])
        except (ValueError, IndexError):
            self._stuur("501 Ongeldige adresopgave.")
            return
        if poort < 1024 or poort > 65535:
            self._stuur("501 Poort buiten bereik.")
            return
        self._sluit_passief()
        self._actief_adres = (adres, poort)
        self._stuur("200 Actieve modus ingesteld.")

    def _datakanaal(self):
        inst = self._inst()
        if self._passieve_socket is not None:
            luister = self._passieve_socket
            try:
                verbinding, _adres = luister.accept()
            finally:
                self._sluit_passief()
        elif self._actief_adres is not None:
            verbinding = socket.create_connection(
                self._actief_adres, timeout=int(inst.get("timeout_data") or 120))
        else:
            self._stuur("425 Eerst PASV, EPSV of PORT.")
            return None
        verbinding.settimeout(int(inst.get("timeout_data") or 120))
        if self.prot_p and self.server.tls_ctx is not None:
            verbinding = self.server.tls_ctx.wrap_socket(verbinding, server_side=True)
        return verbinding

    # --- opsommen -------------------------------------------------------------

    def _cmd_lijst(self, commando: str, argument: str) -> None:
        if not self._mag("l", self._doel_pad(self._schoon_argument(argument))):
            self._stuur("550 Geen recht om bestanden op te sommen.")
            return
        argument = self._schoon_argument(argument)
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None or not os.path.exists(echt):
            self._stuur("550 Bestaat niet.")
            return
        self._stuur("150 Overdracht van de lijst gestart.")
        verbinding = self._datakanaal()
        if verbinding is None:
            return
        regels = []
        try:
            if os.path.isdir(echt):
                for naam in sorted(os.listdir(echt)):
                    if not self._inst().get("verborgen_bestanden", True) and naam.startswith("."):
                        continue
                    regels.append(self._lijstregel(os.path.join(echt, naam), naam))
            else:
                regels.append(self._lijstregel(echt, os.path.basename(echt)))
            if commando == "NLST":
                inhoud = "".join(self._nlstregel(os.path.join(echt, n)) for n in
                                 (sorted(os.listdir(echt)) if os.path.isdir(echt)
                                  else [os.path.basename(echt)]))
            else:
                inhoud = "".join(r + "\r\n" for r in regels)
            verbinding.sendall(inhoud.encode("utf-8", "replace"))
        except (OSError, ValueError) as fout:
            self._meld("geweigerd", bericht="lijst mislukt: %s" % fout)
            self._stuur("426 Overdracht mislukt.")
            return
        finally:
            self._sluit_data(verbinding)
        self._stuur("226 Klaar.")

    def _nlstregel(self, pad: str) -> str:
        return os.path.basename(pad) + "\r\n"

    def _schoon_argument(self, argument: str) -> str:
        argument = (argument or "").strip()
        for vlag in ("-la", "-al", "-l", "-a", "-1", "-F"):
            if argument.startswith(vlag):
                argument = argument[len(vlag):].strip()
        return argument

    def _doel_pad(self, argument: str) -> str:
        argument = (argument or "").strip().strip('"')
        if not argument or argument == ".":
            return self.virtueel
        if argument.startswith("/"):
            return argument
        return (self.virtueel.rstrip("/") + "/" + argument)

    def _lijstregel(self, pad: str, naam: str) -> str:
        try:
            st = os.stat(pad)
        except OSError:
            st = None
        if st is None:
            return "---------- 1 eigenaar groep 0 Jan 1 00:00 %s" % naam
        is_map = os.path.isdir(pad)
        rechten = statmod.filemode(st.st_mode)[1:]
        moment = datetime.fromtimestamp(st.st_mtime).strftime("%b %d %H:%M")
        grootte = 0 if is_map else st.st_size
        return "%s 1 eigenaar groep %12d %s %s" % (rechten, grootte, moment, naam)

    def _cmd_mls(self, commando: str, argument: str) -> None:
        if not self._mag("l", self._doel_pad(self._schoon_argument(argument))):
            self._stuur("550 Geen recht om bestanden op te sommen.")
            return
        argument = self._schoon_argument(argument)
        if commando == "MLST":
            echt = veilig_pad(self.home, self._doel_pad(argument or "."))
            if echt is None or not os.path.exists(echt):
                self._stuur("550 Bestaat niet.")
                return
            self._meer("250", ["Bestand:", " " + self._mlsregel(echt, os.path.basename(echt))])
            return
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None or not os.path.isdir(echt):
            self._stuur("550 Geen geldige map.")
            return
        self._stuur("150 Overdracht van de lijst gestart.")
        verbinding = self._datakanaal()
        if verbinding is None:
            return
        try:
            stukken = []
            for naam in sorted(os.listdir(echt)):
                if not self._inst().get("verborgen_bestanden", True) and naam.startswith("."):
                    continue
                stukken.append(self._mlsregel(os.path.join(echt, naam), naam) + "\r\n")
            verbinding.sendall("".join(stukken).encode("utf-8", "replace"))
        except (OSError, ValueError) as fout:
            self._meld("geweigerd", bericht="MLSD mislukt: %s" % fout)
            self._stuur("426 Overdracht mislukt.")
            return
        finally:
            self._sluit_data(verbinding)
        self._stuur("226 Klaar.")

    def _mlsregel(self, pad: str, naam: str) -> str:
        try:
            st = os.stat(pad)
        except OSError:
            return "type=file; naam"
        is_map = os.path.isdir(pad)
        gewijzigd = datetime.fromtimestamp(st.st_mtime).strftime("%Y%m%d%H%M%S")
        # Het virtuele pad (vanaf de eigen map) bepaalt welke per-map regel geldt.
        virtueel = virtueel_pad(self.home, pad)
        if is_map:
            rechten = ""
            for letter, mag in (("e", "e"), ("l", "l"), ("c", "w"), ("m", "m"),
                                ("p", "d"), ("f", "f"), ("d", "d")):
                if self._mag(mag, virtueel):
                    rechten += letter
            return "type=dir;modify=%s;perm=%s; %s" % (gewijzigd, rechten, naam)
        rechten = ""
        for letter, mag in (("r", "r"), ("w", "w"), ("a", "a"), ("d", "d"), ("f", "f")):
            if self._mag(mag, virtueel):
                rechten += letter
        return "type=file;size=%d;modify=%s;perm=%s; %s" % (
            st.st_size, gewijzigd, rechten, naam)

    # --- downloaden -----------------------------------------------------------

    def _cmd_size(self, argument: str) -> None:
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None or not os.path.isfile(echt):
            self._stuur("550 Bestaat niet of is geen bestand.")
            return
        self._stuur("213 %d" % os.path.getsize(echt))

    def _cmd_mdtm(self, argument: str) -> None:
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None or not os.path.exists(echt):
            self._stuur("550 Bestaat niet.")
            return
        moment = datetime.fromtimestamp(os.path.getmtime(echt)).strftime("%Y%m%d%H%M%S")
        self._stuur("213 %s" % moment)

    def _cmd_rest(self, argument: str) -> None:
        try:
            self._rest = int(argument)
        except ValueError:
            self._stuur("501 Ongeldige positie.")
            return
        self._stuur("350 Doorgaan vanaf byte %d." % self._rest)

    def _cmd_retr(self, argument: str) -> None:
        if not self._mag("r", self._doel_pad(argument)):
            self._stuur("550 Geen recht om te downloaden.")
            return
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None or not os.path.isfile(echt):
            self._stuur("550 Bestand bestaat niet.")
            return
        patroon = O.patroon_raakt(os.path.basename(echt), O.lees_patronen(self._inst().get("blokkeer_patronen")))
        if patroon:
            self._meld("geweigerd", pad=argument, bericht="geblokkeerd patroon %s" % patroon)
            self._stuur("550 Dit bestandstype mag niet worden gedownload.")
            return
        try:
            bron = open(echt, "rb")
        except OSError:
            self._stuur("550 Kan bestand niet openen.")
            return
        if self._rest:
            try:
                bron.seek(self._rest)
            except OSError:
                self._rest = 0
        self._stuur("150 Overdracht gestart (%d bytes)." % os.path.getsize(echt))
        self._start = time.time()
        verbinding = self._datakanaal()
        if verbinding is None:
            bron.close()
            self._rest = 0
            return
        verzonden = 0
        try:
            while True:
                blok = bron.read(BLOK)
                if not blok:
                    break
                verbinding.sendall(blok)
                verzonden += len(blok)
                self._rem(verzonden)
        except (OSError, ValueError) as fout:
            self._meld("geweigerd", pad=argument, bericht="download mislukt: %s" % fout)
            self._stuur("426 Overdracht mislukt.")
        else:
            self._meld("download", pad=argument, bytes_=verzonden)
            self._stuur("226 Overdracht klaar (%d bytes)." % verzonden)
        finally:
            bron.close()
            self._sluit_data(verbinding)
            self._rest = 0

    # --- uploaden -------------------------------------------------------------

    def _cmd_stor(self, commando: str, argument: str) -> None:
        letter = "a" if commando == "APPE" else "w"
        argument = argument.strip()
        if commando == "STOU":
            argument = "upload-%s" % datetime.now().strftime("%Y%m%d-%H%M%S")
        if not argument:
            self._stuur("501 Bestandsnaam ontbreekt.")
            return
        if not self._mag(letter, self._doel_pad(argument)):
            self._stuur("550 Geen recht om te uploaden.")
            return
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None:
            self._stuur("550 Ongeldig pad.")
            return
        if os.path.isdir(echt):
            self._stuur("550 Dat is een map.")
            return
        if not os.path.isdir(os.path.dirname(echt)):
            self._stuur("550 De bovenliggende map bestaat niet.")
            return
        inst = self._inst()

        patroon = O.patroon_raakt(os.path.basename(echt), O.lees_patronen(inst.get("blokkeer_patronen")))
        if patroon:
            self._meld("geweigerd", pad=argument, bericht="geblokkeerd patroon %s" % patroon)
            self._stuur("550 Dit bestandstype mag niet worden geupload.")
            return
        if os.path.exists(echt) and not inst.get("overschrijven", True):
            self._stuur("550 Overschrijven is uitgeschakeld op deze server.")
            return

        grens = int(inst.get("max_bestandsgrootte_mb") or 0)
        if grens and os.path.exists(echt) and os.path.getsize(echt) > grens * 1024 * 1024:
            self._stuur("552 Bestand te groot (maximaal %d MB)." % grens)
            return
        quotum = int((self.account or {}).get("max_mb") or 0)
        if quotum:
            gebruikt = O.map_grootte(self.home)[1]
            if gebruikt >= quotum * 1024 * 1024:
                self._meld("geweigerd", pad=argument, bericht="ruimte vol")
                self._stuur("552 Uw ruimte is vol (maximaal %d MB)." % quotum)
                return

        bijvoegen = commando == "APPE" and os.path.exists(echt)
        try:
            doel = open(echt, "ab" if bijvoegen else "wb")
        except OSError as fout:
            self._stuur("550 Kan niet schrijven: %s" % fout)
            return
        begin = os.path.getsize(echt) if bijvoegen else 0
        self._stuur("150 Overdracht gestart.")
        self._start = time.time()
        verbinding = self._datakanaal()
        if verbinding is None:
            doel.close()
            return
        ontvangen = 0
        mislukt = False
        try:
            while True:
                blok = verbinding.recv(BLOK)
                if not blok:
                    break
                doel.write(blok)
                ontvangen += len(blok)
                if grens and (begin + ontvangen) > grens * 1024 * 1024:
                    mislukt = True
                    self._meld("geweigerd", pad=argument, bericht="te groot")
                    self._stuur("552 Bestand te groot (maximaal %d MB)." % grens)
                    break
                self._rem(ontvangen)
        except (OSError, ValueError) as fout:
            mislukt = True
            self._meld("geweigerd", pad=argument, bericht="upload mislukt: %s" % fout)
            self._stuur("426 Overdracht mislukt.")
        finally:
            doel.close()
            self._sluit_data(verbinding)
        if mislukt:
            try:
                os.remove(echt)
            except OSError:
                pass
            return
        self._meld("upload", pad=argument, bytes_=ontvangen)
        self._stuur("226 Bestand ontvangen (%d bytes)." % ontvangen)

    def _rem(self, aantal: int) -> None:
        """Snelheidslimiet: pauzeer als de sessie of het account te snel gaat."""
        limiet = int((self.account or {}).get("snelheid_kbs") or 0) or \
            int(self._inst().get("snelheid_kbs") or 0)
        if not limiet:
            return
        if self._start is None:
            self._start = time.time()
        verwacht = aantal / float(limiet * 1024)
        werkelijk = time.time() - self._start
        te_snel = verwacht - werkelijk
        if te_snel > 0:
            time.sleep(min(te_snel, 2.0))

    # --- wijzigen -------------------------------------------------------------

    def _cmd_dele(self, argument: str) -> None:
        if not self._mag("d", self._doel_pad(argument)):
            self._stuur("550 Geen recht om te verwijderen.")
            return
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None or not os.path.isfile(echt):
            self._stuur("550 Bestand bestaat niet.")
            return
        try:
            os.remove(echt)
        except OSError as fout:
            self._stuur("550 Verwijderen mislukt: %s" % fout)
            return
        self._meld("verwijder", pad=argument)
        self._stuur("250 Bestand verwijderd.")

    def _cmd_mkd(self, argument: str) -> None:
        if not self._mag("m", self._doel_pad(argument)):
            self._stuur("550 Geen recht om mappen te maken.")
            return
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None:
            self._stuur("550 Ongeldig pad.")
            return
        try:
            os.makedirs(echt, exist_ok=True)
        except OSError as fout:
            self._stuur("550 Map maken mislukt: %s" % fout)
            return
        self._meld("map", pad=argument, bericht="gemaakt")
        self._stuur('257 "%s" gemaakt.' % virtueel_pad(self.home, echt))

    def _cmd_rmd(self, argument: str) -> None:
        if not self._mag("m", self._doel_pad(argument)):
            self._stuur("550 Geen recht om mappen te verwijderen.")
            return
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None or not os.path.isdir(echt):
            self._stuur("550 Map bestaat niet.")
            return
        try:
            os.rmdir(echt)
        except OSError as fout:
            self._stuur("550 Map verwijderen mislukt (nog inhoud?): %s" % fout)
            return
        self._meld("map", pad=argument, bericht="verwijderd")
        self._stuur("250 Map verwijderd.")

    def _cmd_rnfr(self, argument: str) -> None:
        if not self._mag("f", self._doel_pad(argument)):
            self._stuur("550 Geen recht om te hernoemen.")
            return
        echt = veilig_pad(self.home, self._doel_pad(argument))
        if echt is None or not os.path.exists(echt):
            self._stuur("550 Bestaat niet.")
            return
        self._hernoem_vanaf = echt
        self._stuur("350 Klaar voor de nieuwe naam.")

    def _cmd_rnto(self, argument: str) -> None:
        if not self._hernoem_vanaf:
            self._stuur("503 Eerst RNFR.")
            return
        if not self._mag("f", self._doel_pad(argument)):
            self._stuur("550 Geen recht om hier te hernoemen.")
            return
        doel = veilig_pad(self.home, self._doel_pad(argument))
        if doel is None:
            self._stuur("550 Ongeldig pad.")
            return
        try:
            os.replace(self._hernoem_vanaf, doel)
        except OSError as fout:
            self._stuur("550 Hernoemen mislukt: %s" % fout)
            return
        self._meld("hernoem", pad=argument, bericht="van %s" % vriendelijke_naam(self._hernoem_vanaf))
        self._hernoem_vanaf = None
        self._stuur("250 Hernoemd.")