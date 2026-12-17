#!/usr/bin/env python3
"""Werdens FTP — startpunt.

Start de FTP-server en het beheerdashboard. Draait op Windows en Linux met
alleen de standaardbibliotheek; er is geen pip nodig.

    python3 main.py                 start de server met het dashboard
    python3 main.py --selftest R    doet een volledige proef en schrijft R
    python3 main.py --help          alle opties
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time

HIER = os.path.dirname(os.path.abspath(__file__))
if HIER not in sys.path:
    sys.path.insert(0, HIER)

from engine import installatie  # noqa: E402
from engine import versie  # noqa: E402
from engine.dashboard import Dashboard  # noqa: E402
from engine.ftpserver import FTPServer  # noqa: E402
from engine.inleveren import InleverServer  # noqa: E402
from engine.opslag import Opslag  # noqa: E402


def standaard_map() -> str:
    """Waar de gegevens staan: naast het programma of in de gebruikersmap."""
    eigen = os.environ.get("WERDENS_FTP_MAP")
    if eigen:
        return eigen
    if getattr(sys, "frozen", False):  # PyInstaller
        basis = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(basis, "WerdensFTP")
    for kandidaat in ("/var/lib/werdens-ftp", os.path.join(HIER, "data")):
        try:
            os.makedirs(kandidaat, exist_ok=True)
            proef = os.path.join(kandidaat, ".schrijfproef")
            with open(proef, "w") as fh:
                fh.write("x")
            os.remove(proef)
            return kandidaat
        except OSError:
            continue
    return os.path.join(os.path.expanduser("~"), ".werdens-ftp")


def maak_opslag(pad: str, ftp_poort=None, beheer_poort=None, adressen=None) -> Opslag:
    opslag = Opslag(pad)
    if not os.path.exists(opslag.instellingen_pad):
        opslag.bewaar_instellingen({})
    wijzigingen = {}
    if ftp_poort:
        wijzigingen["poort"] = int(ftp_poort)
    if beheer_poort is not None:
        wijzigingen["beheer_poort"] = int(beheer_poort)
    for sleutel, waarde in (adressen or {}).items():
        if waarde:
            wijzigingen[sleutel] = waarde
    if adressen and adressen.get("beheer_bind"):
        wijzigingen["adressen_ingesteld"] = "1"
    if wijzigingen:
        opslag.bewaar_instellingen(wijzigingen)
    return opslag


def start(pad: str, ftp_poort=None, beheer_poort=None, open_browser=True, log=print,
          adressen=None):
    opslag = maak_opslag(pad, ftp_poort, beheer_poort, adressen)
    server = FTPServer(opslag, log=lambda b: log("[ftp] " + b))
    inlever = InleverServer(opslag, server, log=lambda b: log("[inleveren] " + b))
    dashboard = Dashboard(opslag, server, inlever, log=lambda b: log("[dashboard] " + b))

    if not server.start():
        log("[ftp] %s" % (server.fout or "kon niet starten"))
    if inlever.start():
        log("Inleverpagina:   http://127.0.0.1:%s/  (publiek, alleen uploaden)"
            % inlever.poort)
    elif opslag.instellingen().get("inleveren_aan", True):
        log("[inleveren] kon niet starten op poort %s"
            % opslag.instellingen().get("publieke_poort"))
    else:
        log("Inleverpagina:   uitgeschakeld")
    if not dashboard.start():
        log("[dashboard] kon niet starten op poort %s"
            % opslag.instellingen().get("beheer_poort"))
        return opslag, server, dashboard, False

    adres = "http://127.0.0.1:%s/" % dashboard.poort
    log("Beheerdashboard: %s" % adres)
    log("Gegevensmap:     %s" % opslag.bewaarmap)
    log("Opslag FTP:      %s" % opslag.ftpmap())
    if open_browser:
        threading.Thread(target=lambda: (time.sleep(0.8), _open(adres)), daemon=True).start()
    return opslag, server, dashboard, True


def _open(adres: str) -> None:
    try:
        import webbrowser
        webbrowser.open(adres)
    except Exception:
        pass


def main(argv=None) -> int:
    ontleder = argparse.ArgumentParser(
        prog="werdens-ftp", description="Werdens FTP — eigen FTP-server met beheerdashboard.")
    ontleder.add_argument("--map", help="map voor instellingen, accounts, logboek en bestanden")
    ontleder.add_argument("--poort", type=int, help="FTP-poort (standaard 2121)")
    ontleder.add_argument("--beheer-poort", type=int, help="poort van het beheerdashboard")
    ontleder.add_argument("--beheer-bind", metavar="ADRES",
                          help="adres van het beheerdashboard (normaal één keer bij de installatie)")
    ontleder.add_argument("--bind", metavar="ADRES", help="adres van de FTP-poort")
    ontleder.add_argument("--publieke-bind", metavar="ADRES",
                          help="adres van de inleverpagina")
    ontleder.add_argument("--geen-vragen", action="store_true",
                          help="sla de vraag om het dashboardadres over")
    ontleder.add_argument("--geen-browser", action="store_true", help="open geen browser")
    ontleder.add_argument("--selftest", metavar="RAPPORT",
                          help="doe een volledige proef en schrijf het rapport naar dit bestand")
    ontleder.add_argument("--versie", action="store_true", help="toon de versie en stop")
    argumenten = ontleder.parse_args(argv)

    if argumenten.versie:
        print("Werdens FTP %s" % versie.VERSIE)
        return 0

    if argumenten.selftest:
        from engine.zelfproef import doe_zelftest
        return doe_zelftest(argumenten.selftest, argumenten.map)

    adressen = {"beheer_bind": argumenten.beheer_bind,
                "bind": argumenten.bind,
                "publieke_bind": argumenten.publieke_bind}

    # Eerste keer: het dashboardadres één keer vragen. Een dienst of de CI heeft
    # geen toetsenbord, dus daar slaan we het over.
    eerste = not argumenten.beheer_bind and not argumenten.geen_vragen
    if eerste and sys.stdin.isatty():
        bestaand = Opslag(argumenten.map or standaard_map())
        try:
            if not bestaand.instellingen().get("adressen_ingesteld"):
                installatie.vraag_beheer_adres(bestaand)
        finally:
            bestaand.sluit()

    opslag, server, dashboard, ok = start(
        argumenten.map or standaard_map(),
        argumenten.poort, argumenten.beheer_poort,
        open_browser=not argumenten.geen_browser, adressen=adressen)
    if not ok:
        return 1
    print("\nDruk op Ctrl+C om te stoppen.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStoppen…")
    finally:
        server.stop()
        dashboard.stop()
        # Het dashboard kent de inleverserver; zo hoeft start() er geen vijfde
        # waarde bij te krijgen.
        if getattr(dashboard, "inlever", None) is not None:
            dashboard.inlever.stop()
        opslag.sluit()
    return 0


if __name__ == "__main__":
    sys.exit(main())