"""Opslag: instellingen, accounts en het logboek.

Alles wat Werdens FTP bewaart staat in één map (`BEWAARMAP`):

- `instellingen.json`  serverinstellingen (poorten, limieten, TLS, toegang)
- `accounts.json`      FTP-accounts met gehashte wachtwoorden
- `logboek.db`         SQLite met verbindingen, logins en overdrachten
- `certificaat.pem` / `sleutel.pem`   zelfondertekend TLS-certificaat

Er wordt geen externe bibliotheek gebruikt; alleen de standaardbibliotheek.
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone

# --- rechten ------------------------------------------------------------------
# Letters volgen de gebruikelijke FTP-rechten: e=map wisselen, l=opsommen,
# r=lezen/downloaden, a=bijvoegen, d=verwijderen, f=hernoemen, m=map maken,
# w=schrijven/uploaden.
RECHTEN = {
    "volledig": "elradfmw",
    "uploaden": "elw",
    "lezen": "elr",
}

RECHT_UITLEG = {
    "e": "van map wisselen",
    "l": "bestanden opsommen",
    "r": "downloaden",
    "a": "bestand bijvoegen",
    "d": "verwijderen",
    "f": "hernoemen",
    "m": "map maken en verwijderen",
    "w": "uploaden",
}

SOORTEN = ("verbinding", "login", "login_fout", "upload", "download",
           "verwijder", "map", "hernoem", "geweigerd", "verbinding_weg")

STANDAARD_INSTELLINGEN = {
    "poort": 2121,
    "bind": "0.0.0.0",
    "server_naam": "Werdens FTP",
    "welkom": "Welkom bij de FTP-server van Werdens Media.",
    "welkom_map": "",
    "afscheid": "Tot ziens.",
    "weiger_bericht": "Toegang geweigerd.",
    "max_sessies": 30,
    "max_per_ip": 5,
    "max_inlogpogingen": 4,
    "timeout_login": 120,
    "timeout_idle": 300,
    "timeout_data": 120,
    "passief_van": 60000,
    "passief_tot": 60010,
    "extern_adres": "",
    "ftps": True,
    "tls_verplicht": False,
    "tls_min": "TLSv1.2",
    "overschrijven": True,
    "verborgen_bestanden": True,
    "blokkeer_patronen": "*.exe\n*.bat\n*.cmd\n*.scr\n*.com\n*.msi\n*.dll",
    "toegang_allow": "",
    "toegang_deny": "",
    "snelheid_kbs": 0,
    "max_bestandsgrootte_mb": 0,
    "anoniem": False,
    "anoniem_map": "publiek",
    "anoniem_welkom": "Anonieme toegang. Plaats hier uw bestanden.",
    "beheer_poort": 8081,
    "beheer_bind": "0.0.0.0",
    # "1" zodra het dashboardadres één keer gekozen is (installatie of dashboard).
    "adressen_ingesteld": "",
    "beheer_wachtwoord_hash": "",
    # Publieke inleverpagina: een eigen poort die alleen uploaden aanbiedt, zodat
    # die poort (en niet het beheerdashboard) door een Cloudflare Tunnel kan.
    "publieke_poort": 8082,
    "publieke_bind": "0.0.0.0",
    "publieke_basis": "",
    "inleveren_aan": True,
    # Achter een tunnel staat het echte adres in CF-Connecting-IP. Alleen dan
    # vertrouwen we die header, anders kan iedereen zijn eigen adres verzinnen.
    "vertrouw_proxy": False,
    "https_only": False,
    # Per-map regels: "pad: rechten" per regel, pad relatief vanaf de FTP-map.
    # Een "-" betekent geen toegang. De langste regel die past wint.
    "mapregels": "",
    # Extra luisteraars (virtuele servers): "naam | poort | map | welkomsttekst".
    "extra_servers": "",
    "reverse_dns": False,
    "map": "",
}


def _nu() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def hash_wachtwoord(wachtwoord: str, zout: str | None = None) -> str:
    """PBKDF2-SHA256-afdruk in het formaat `pbkdf2_sha256$rondes$zout$afdruk`."""
    zout = zout or base64.b16encode(secrets.token_bytes(12)).decode("ascii").lower()
    rondes = 120_000
    afdruk = hashlib.pbkdf2_hmac(
        "sha256", wachtwoord.encode("utf-8"), zout.encode("ascii"), rondes)
    return "pbkdf2_sha256$%d$%s$%s" % (rondes, zout, base64.b64encode(afdruk).decode("ascii"))


def controleer_wachtwoord(wachtwoord: str, opgeslagen: str) -> bool:
    if not opgeslagen:
        return False
    try:
        soort, rondes, zout, afdruk = opgeslagen.split("$", 3)
    except ValueError:
        return False
    if soort != "pbkdf2_sha256":
        return False
    nieuw = hashlib.pbkdf2_hmac(
        "sha256", wachtwoord.encode("utf-8"), zout.encode("ascii"), int(rondes))
    return hmac.compare_digest(base64.b64encode(nieuw).decode("ascii"), afdruk)


class Opslag:
    """Leest en schrijft instellingen, accounts en het logboek."""

    def __init__(self, bewaarmap: str):
        self.bewaarmap = os.path.abspath(bewaarmap)
        os.makedirs(self.bewaarmap, exist_ok=True)
        self._vergrendeling = threading.RLock()
        self._gesloten = False
        self.instellingen_pad = os.path.join(self.bewaarmap, "instellingen.json")
        self.accounts_pad = os.path.join(self.bewaarmap, "accounts.json")
        self.logboek_pad = os.path.join(self.bewaarmap, "logboek.db")
        self._instellingen = self._lees_instellingen()
        self._db = sqlite3.connect(self.logboek_pad, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._maak_tabellen()

    # --- instellingen ---------------------------------------------------------

    def _lees_instellingen(self) -> dict:
        gegevens = dict(STANDAARD_INSTELLINGEN)
        if os.path.exists(self.instellingen_pad):
            try:
                with open(self.instellingen_pad, encoding="utf-8") as fh:
                    gegevens.update(json.load(fh))
            except (OSError, ValueError):
                pass
        return gegevens

    def instellingen(self) -> dict:
        with self._vergrendeling:
            return dict(self._instellingen)

    def bewaar_instellingen(self, wijzigingen: dict) -> dict:
        with self._vergrendeling:
            for sleutel, waarde in wijzigingen.items():
                if sleutel in STANDAARD_INSTELLINGEN and sleutel != "map":
                    self._instellingen[sleutel] = waarde
            tijdelijk = self.instellingen_pad + ".tmp"
            with open(tijdelijk, "w", encoding="utf-8") as fh:
                json.dump(self._instellingen, fh, indent=2, ensure_ascii=False)
            os.replace(tijdelijk, self.instellingen_pad)
            return dict(self._instellingen)

    # --- ftpmap ---------------------------------------------------------------

    def ftpmap(self) -> str:
        """De hoofdmap waaronder alle accounts hun eigen map hebben."""
        with self._vergrendeling:
            eigen = self._instellingen.get("map") or ""
        pad = eigen or os.path.join(self.bewaarmap, "ftpmap")
        try:
            os.makedirs(pad, exist_ok=True)
        except OSError:
            # Een onbereikbare NAS mag de app niet laten crashen: val terug op de
            # eigen map en laat de server melden dat de opslag ontbreekt.
            pad = os.path.join(self.bewaarmap, "ftpmap")
            os.makedirs(pad, exist_ok=True)
        return os.path.abspath(pad)

    def controleer_opslag(self, pad: str) -> dict:
        """Kan er in deze map geschreven worden, en hoeveel ruimte is er?"""
        pad = os.path.abspath(os.path.expanduser((pad or "").strip().strip('"') or "/"))
        uitslag = {"pad": pad, "bestaat": False, "schrijfbaar": False, "vrij": 0,
                   "bestanden": 0, "grootte": 0, "fout": ""}
        if not os.path.isdir(pad):
            uitslag["fout"] = "Deze map bestaat niet (of de NAS is niet gekoppeld)."
            return uitslag
        uitslag["bestaat"] = True
        try:
            proef = os.path.join(pad, ".werdens-ftp-schrijfproef")
            with open(proef, "wb") as fh:
                fh.write(b"x")
            os.remove(proef)
            uitslag["schrijfbaar"] = True
        except OSError as fout:
            uitslag["fout"] = "Geen schrijfrechten: %s" % fout
            return uitslag
        try:
            import shutil as _shutil
            uitslag["vrij"] = _shutil.disk_usage(pad).free
        except OSError:
            pass
        try:
            uitslag["bestanden"], uitslag["grootte"] = map_grootte(pad)
        except OSError:
            pass
        return uitslag

    def zet_ftpmap(self, pad: str, verplaats: bool = False) -> dict:
        """Kies een andere opslaglocatie (bijvoorbeeld een NAS).

        Weigert mappen die de gegevensmap bevatten of erboven liggen: dan zou de
        FTP-map ineens bij de instellingen en het logboek kunnen.
        """
        pad = os.path.abspath(os.path.expanduser((pad or "").strip().strip('"') or "/"))
        uitslag = self.controleer_opslag(pad)
        if not uitslag["schrijfbaar"]:
            raise ValueError(uitslag["fout"] or "Deze map is niet bruikbaar.")

        gegevens = os.path.abspath(self.bewaarmap)
        if pad == os.path.abspath(os.sep) or (
                os.name == "nt" and len(pad) <= 3):
            raise ValueError("Kies een map, niet de bovenste map van de schijf.")
        if gegevens == pad or gegevens.startswith(pad + os.sep):
            raise ValueError("Deze map bevat de gegevensmap van Werdens FTP; kies een andere map.")

        oud = self.ftpmap()
        verplaatst = 0
        if verplaats and os.path.isdir(oud) and os.path.abspath(oud) != pad:
            for account in self._lees_accounts():
                bron = os.path.join(oud, account.get("map") or account.get("naam", ""))
                doel = os.path.join(pad, account.get("map") or account.get("naam", ""))
                if not os.path.isdir(bron) or os.path.exists(doel):
                    continue
                try:
                    import shutil as _shutil
                    _shutil.move(bron, doel)
                    verplaatst += 1
                except OSError:
                    pass

        with self._vergrendeling:
            self._instellingen["map"] = pad
            tijdelijk = self.instellingen_pad + ".tmp"
            with open(tijdelijk, "w", encoding="utf-8") as fh:
                json.dump(self._instellingen, fh, indent=2, ensure_ascii=False)
            os.replace(tijdelijk, self.instellingen_pad)
        for account in self._lees_accounts():
            os.makedirs(self.home_van(account), exist_ok=True)
        uitslag["verplaatst"] = verplaatst
        return uitslag

    # --- inleverlinks ---------------------------------------------------------

    def token_van(self, naam: str) -> str:
        """Het publieke inlever-token van een account (wordt zo nodig aangemaakt)."""
        with self._vergrendeling:
            accounts = self._lees_accounts()
            for account in accounts:
                if account.get("naam", "").lower() == naam.lower():
                    if not account.get("token"):
                        account["token"] = secrets.token_urlsafe(18)
                        self._bewaar_accounts(accounts)
                    return account["token"]
        return ""

    def nieuw_token(self, naam: str) -> str:
        with self._vergrendeling:
            accounts = self._lees_accounts()
            for account in accounts:
                if account.get("naam", "").lower() == naam.lower():
                    account["token"] = secrets.token_urlsafe(18)
                    self._bewaar_accounts(accounts)
                    return account["token"]
        raise ValueError("Account niet gevonden.")

    def account_voor_token(self, token: str):
        token = (token or "").strip()
        if not token or len(token) < 10:
            return None
        with self._vergrendeling:
            for account in self._lees_accounts():
                if account.get("token") and hmac.compare_digest(account["token"], token):
                    return dict(account)
        return None

    # --- accounts -------------------------------------------------------------

    def _lees_accounts(self) -> list:
        if not os.path.exists(self.accounts_pad):
            return []
        try:
            with open(self.accounts_pad, encoding="utf-8") as fh:
                gegevens = json.load(fh)
            return gegevens if isinstance(gegevens, list) else []
        except (OSError, ValueError):
            return []

    def _bewaar_accounts(self, accounts: list) -> None:
        tijdelijk = self.accounts_pad + ".tmp"
        with open(tijdelijk, "w", encoding="utf-8") as fh:
            json.dump(accounts, fh, indent=2, ensure_ascii=False)
        os.replace(tijdelijk, self.accounts_pad)

    def accounts(self) -> list:
        with self._vergrendeling:
            return [dict(a) for a in self._lees_accounts()]

    def zoek_account(self, naam: str):
        with self._vergrendeling:
            for account in self._lees_accounts():
                if account.get("naam", "").lower() == naam.lower():
                    return dict(account)
        return None

    def bewaar_account(self, gegevens: dict, wachtwoord: str | None = None) -> dict:
        """Maakt of wijzigt een account. Zonder wachtwoord blijft het oude staan."""
        with self._vergrendeling:
            accounts = self._lees_accounts()
            naam = (gegevens.get("naam") or "").strip()
            if not naam:
                raise ValueError("Een account heeft een naam nodig.")
            if not naam.replace("-", "").replace("_", "").replace(".", "").isalnum():
                raise ValueError("Gebruik alleen letters, cijfers, punt, streepje of liggend streepje.")
            bestaand = next((a for a in accounts if a.get("naam", "").lower() == naam.lower()), None)

            soort = gegevens.get("type", "uploaden")
            if soort not in RECHTEN:
                soort = "uploaden"
            rechten = gegevens.get("rechten")
            if rechten is not None:
                rechten = "".join(sorted(set(c for c in str(rechten) if c in RECHTEN["volledig"])))
                if not rechten:
                    rechten = None

            mapnaam = (gegevens.get("map") or naam).strip().strip("/\\")
            if not mapnaam or ".." in mapnaam:
                raise ValueError("Ongeldige mapnaam.")

            record = {
                "naam": naam,
                "type": soort,
                "rechten": rechten,
                "map": mapnaam,
                "notitie": (gegevens.get("notitie") or "").strip(),
                "aan": bool(gegevens.get("aan", True)),
                "max_verbindingen": int(gegevens.get("max_verbindingen") or 0),
                "max_mb": int(gegevens.get("max_mb") or 0),
                "snelheid_kbs": int(gegevens.get("snelheid_kbs") or 0),
                "aangemaakt": (bestaand or {}).get("aangemaakt") or _nu(),
                "gewijzigd": _nu(),
                "laatste_login": (bestaand or {}).get("laatste_login"),
                "hash": (bestaand or {}).get("hash", ""),
            }
            if wachtwoord:
                record["hash"] = hash_wachtwoord(wachtwoord)
            if not record["hash"]:
                raise ValueError("Een nieuw account heeft een wachtwoord nodig.")

            os.makedirs(os.path.join(self.ftpmap(), mapnaam), exist_ok=True)
            if bestaand:
                accounts[accounts.index(bestaand)] = record
            else:
                accounts.append(record)
            self._bewaar_accounts(accounts)
            return dict(record)

    def verwijder_account(self, naam: str) -> bool:
        with self._vergrendeling:
            accounts = self._lees_accounts()
            over = [a for a in accounts if a.get("naam", "").lower() != naam.lower()]
            if len(over) == len(accounts):
                return False
            self._bewaar_accounts(over)
            return True

    def noteer_login(self, naam: str) -> None:
        with self._vergrendeling:
            accounts = self._lees_accounts()
            for account in accounts:
                if account.get("naam", "").lower() == naam.lower():
                    account["laatste_login"] = _nu()
                    self._bewaar_accounts(accounts)
                    return

    def controleer_login(self, naam: str, wachtwoord: str) -> tuple:
        """De enige plek waar een gebruikersnaam en wachtwoord worden gecontroleerd.

        FTP en de inleverpagina gebruiken allebei deze functie, zodat iemand met
        dezelfde naam en hetzelfde wachtwoord overal binnenkomt — en nergens
        anders. Geeft (account, reden); reden is "" als het klopt.
        """
        account = self.zoek_account(naam or "")
        opgeslagen = (account or {}).get("hash") or ""
        if not opgeslagen:
            # Onbekende naam: hetzelfde rekenwerk doen, zodat de reactietijd
            # niet verraadt of een account bestaat.
            controleer_wachtwoord(wachtwoord or "", hash_wachtwoord(secrets.token_hex(8)))
            return None, "naam"
        if not controleer_wachtwoord(wachtwoord or "", opgeslagen):
            return None, "wachtwoord"
        if not account.get("aan", True):
            return None, "uit"
        return account, ""

    def rechten_van(self, account: dict) -> str:
        return account.get("rechten") or RECHTEN.get(account.get("type", "uploaden"), "elw")

    def home_van(self, account: dict) -> str:
        return os.path.join(self.ftpmap(), account.get("map") or account.get("naam", ""))

    # --- logboek --------------------------------------------------------------

    def _maak_tabellen(self) -> None:
        with self._db:
            self._db.execute(
                """CREATE TABLE IF NOT EXISTS gebeurtenissen (
                       id INTEGER PRIMARY KEY AUTOINCREMENT,
                       tijd TEXT NOT NULL,
                       soort TEXT NOT NULL,
                       gebruiker TEXT,
                       ip TEXT,
                       pad TEXT,
                       bytes INTEGER DEFAULT 0,
                       bericht TEXT,
                       host TEXT
                   )""")
            kolommen = {rij[1] for rij in self._db.execute("PRAGMA table_info(gebeurtenissen)")}
            if "host" not in kolommen:
                # Migratie: een bestaand logboek van een eerdere versie.
                self._db.execute("ALTER TABLE gebeurtenissen ADD COLUMN host TEXT")
            self._db.execute("CREATE INDEX IF NOT EXISTS idx_tijd ON gebeurtenissen(tijd DESC)")

    def log(self, soort: str, gebruiker: str = "", ip: str = "", pad: str = "",
            bytes_=0, bericht: str = "", host: str = "") -> None:
        """Schrijf een gebeurtenis weg.

        Een sessie-thread kan hier binnenkomen terwijl de app aan het afsluiten
        is. Zonder de vlag en dezelfde vergrendeling als `sluit()` schrijft die
        thread in een al gesloten verbinding — dat laat het proces crashen.
        """
        try:
            with self._vergrendeling:
                if self._gesloten:
                    return
                with self._db:
                    self._db.execute(
                        "INSERT INTO gebeurtenissen (tijd, soort, gebruiker, ip, pad,"
                        " bytes, bericht, host) VALUES (?,?,?,?,?,?,?,?)",
                        (_nu(), soort, gebruiker, ip, pad, int(bytes_ or 0), bericht,
                         host or None))
        except sqlite3.Error:
            pass

    def logboek(self, aantal: int = 200, soort: str | None = None) -> list:
        with self._vergrendeling:
            vraag = ("SELECT tijd, soort, gebruiker, ip, pad, bytes, bericht, host"
                     " FROM gebeurtenissen")
            argumenten: list = []
            if soort:
                vraag += " WHERE soort = ?"
                argumenten.append(soort)
            vraag += " ORDER BY id DESC LIMIT ?"
            argumenten.append(int(aantal))
            rijen = self._db.execute(vraag, argumenten).fetchall()
        return [
            {"tijd": r[0], "soort": r[1], "gebruiker": r[2], "ip": r[3],
             "pad": r[4], "bytes": r[5], "bericht": r[6], "host": r[7]}
            for r in rijen
        ]

    def statistieken(self) -> dict:
        with self._vergrendeling:
            vandaag = datetime.now().strftime("%Y-%m-%d")
            een = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(bytes),0) FROM gebeurtenissen"
                " WHERE soort='upload'").fetchone()
            twee = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(bytes),0) FROM gebeurtenissen"
                " WHERE soort='upload' AND tijd LIKE ?", (vandaag + "%",)).fetchone()
            drie = self._db.execute(
                "SELECT COUNT(*) FROM gebeurtenissen WHERE soort='download'").fetchone()
            vier = self._db.execute(
                "SELECT COUNT(*) FROM gebeurtenissen WHERE soort='login_fout'").fetchone()
        return {
            "uploads_totaal": een[0], "upload_bytes_totaal": een[1],
            "uploads_vandaag": twee[0], "upload_bytes_vandaag": twee[1],
            "downloads_totaal": drie[0], "login_fouten": vier[0],
        }

    def wis_logboek(self) -> None:
        with self._vergrendeling, self._db:
            self._db.execute("DELETE FROM gebeurtenissen")

    def sluit(self) -> None:
        with self._vergrendeling:
            self._gesloten = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass


_dns_cache: dict = {}


def hostnaam_van(ip: str, seconden: int = 3600) -> str:
    """Reverse-DNS met een cache, zodat het logboek niet bij elk commando wacht."""
    if not ip:
        return ""
    nu = time.time()
    bekend = _dns_cache.get(ip)
    if bekend and nu - bekend[1] < seconden:
        return bekend[0]
    naam = ""
    try:
        import socket
        naam = socket.gethostbyaddr(ip)[0]
    except (OSError, ValueError):
        naam = ""
    _dns_cache[ip] = (naam, nu)
    return naam


def lees_mapregels(tekst: str) -> list:
    """Zet "pad: rechten"-regels om in een lijst, langste pad eerst."""
    uit = []
    for regel in (tekst or "").splitlines():
        regel = regel.split("#", 1)[0].strip()
        if not regel or ":" not in regel:
            continue
        pad, _, rechten = regel.partition(":")
        pad = pad.strip().strip("/")
        rechten = rechten.strip()
        if rechten == "-":
            rechten = ""
        rechten = "".join(sorted(set(c for c in rechten if c in RECHTEN["volledig"])))
        uit.append((pad, rechten))
    uit.sort(key=lambda r: len(r[0]), reverse=True)
    return uit


def rechten_voor_pad(pad: str, account_rechten: str, regels: list) -> str:
    """De rechten die gelden voor dit pad: de langste passende regel wint."""
    pad = (pad or "").strip("/")
    for regelpad, regelrechten in regels:
        if not regelpad:
            continue
        if pad == regelpad or pad.startswith(regelpad + "/"):
            if not regelrechten:
                return ""          # "-": deze map is dicht
            # Wie ergens iets mag, moet er ook in kunnen: 'e' hoort er altijd bij.
            toegestaan = regelrechten + "e"
            return "".join(c for c in account_rechten if c in toegestaan)
    return account_rechten


def lees_extra_servers(tekst: str) -> list:
    """Zet "naam | poort | map | welkomsttekst"-regels om in een lijst."""
    uit = []
    for regel in (tekst or "").splitlines():
        regel = regel.split("#", 1)[0].strip()
        if not regel:
            continue
        delen = [d.strip() for d in regel.split("|")]
        if len(delen) < 2:
            continue
        try:
            poort = int(delen[1])
        except ValueError:
            continue
        uit.append({
            "naam": delen[0] or ("poort-%d" % poort),
            "poort": poort,
            "map": delen[2] if len(delen) > 2 and delen[2] else "",
            "welkom": delen[3] if len(delen) > 3 else "",
        })
    return uit


def lees_patronen(tekst: str) -> list:
    """Zet een tekstblok met patronen om in een lijst (per regel, kommagescheiden)."""
    uit = []
    for regel in (tekst or "").replace(",", "\n").splitlines():
        regel = regel.strip().lower()
        if regel:
            uit.append(regel)
    return uit


def patroon_raakt(naam: str, patronen) -> str | None:
    laag = (naam or "").lower()
    for patroon in patronen:
        if fnmatch.fnmatch(laag, patroon) or laag == patroon:
            return patroon
    return None


def in_lijst(ip: str, lijst) -> bool:
    """Staat `ip` in een van de opgegeven adressen/netwerken?"""
    import ipaddress
    try:
        adres = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for deel in lijst:
        deel = deel.strip()
        if not deel:
            continue
        try:
            if "/" in deel:
                if adres in ipaddress.ip_network(deel, strict=False):
                    return True
            elif adres == ipaddress.ip_address(deel):
                return True
        except ValueError:
            continue
    return False


def lees_lijst(tekst: str) -> list:
    return [r.strip() for r in (tekst or "").replace(",", "\n").splitlines() if r.strip()]


def map_grootte(pad: str):
    """(aantal bestanden, aantal bytes) onder `pad`."""
    bestanden = 0
    grootte = 0
    for wortel, _mappen, namen in os.walk(pad):
        for naam in namen:
            try:
                grootte += os.path.getsize(os.path.join(wortel, naam))
                bestanden += 1
            except OSError:
                pass
    return bestanden, grootte


def leesbaar(aantal: float) -> str:
    for eenheid in ("B", "kB", "MB", "GB", "TB"):
        if aantal < 1024 or eenheid == "TB":
            return ("%d %s" if eenheid == "B" else "%.1f %s") % (aantal, eenheid)
        aantal /= 1024.0
    return "%d B" % aantal