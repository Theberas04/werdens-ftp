#!/usr/bin/env python3
"""Schermafbeeldingen van het Werdens FTP-dashboard maken.

Start zijn eigen Chromium (via de CDP-client in ~/tools/cdp.py), logt in op het
dashboard en legt elke tab vast — desktop én mobiel. Bedoeld om opnieuw te
draaien zodra de interface verandert:

    python3 scripts/shoot.py --basis http://127.0.0.1:8081 --uit docs/img

Het script eindigt met een niet-nul code als een tab niet geladen is of als de
pagina horizontaal overloopt; dan is de afbeelding geen bewijs.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, "/home/hermes/tools")
from cdp import CDP  # noqa: E402

CHROME = sorted(
    __import__("glob").glob(os.path.expanduser("~/.hermes/tools/chromium-*/chrome-linux64/chrome"))
)[-1]
LIBS = ":".join([
    os.path.expanduser("~/.local/lib"),
    os.path.expanduser("~/.local/chromelibs/usr/lib/x86_64-linux-gnu"),
])

TABS = ["overzicht", "accounts", "bestanden", "logboek", "instellingen"]


def start_chrome(profiel: str, breedte=1440, hoogte=900):
    os.makedirs(profiel, exist_ok=True)
    omgeving = dict(os.environ)
    omgeving["LD_LIBRARY_PATH"] = LIBS + ":" + omgeving.get("LD_LIBRARY_PATH", "")
    omgeving.setdefault("FONTCONFIG_FILE", os.path.expanduser("~/.local/fontconfig/fonts.conf"))
    proces = subprocess.Popen([
        CHROME, "--headless=new", "--remote-debugging-port=0",
        "--remote-allow-origins=*", f"--user-data-dir={profiel}",
        "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
        f"--window-size={breedte},{hoogte}", "--hide-scrollbars",
        "about:blank",
    ], env=omgeving, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    portbestand = os.path.join(profiel, "DevToolsActivePort")
    for _ in range(100):
        if os.path.exists(portbestand):
            with open(portbestand) as fh:
                poort = int(fh.readline().strip())
            return proces, poort
        if proces.poll() is not None:
            raise RuntimeError("Chromium startte niet (exit %s)" % proces.returncode)
        time.sleep(0.1)
    raise RuntimeError("Geen DevToolsActivePort gevonden")


def nieuwe_tab(poort: int) -> str:
    verzoek = urllib.request.Request(
        "http://127.0.0.1:%d/json/new?about:blank" % poort, method="PUT")
    with urllib.request.urlopen(verzoek, timeout=10) as antwoord:
        return json.load(antwoord)["webSocketDebuggerUrl"]


def main() -> int:
    ontleder = argparse.ArgumentParser()
    ontleder.add_argument("--basis", default="http://127.0.0.1:8081")
    ontleder.add_argument("--uit", default="docs/img")
    ontleder.add_argument("--wachtwoord", default=os.environ.get("DEMO_WACHTWOORD", "demo-wachtwoord"))
    argumenten = ontleder.parse_args()

    os.makedirs(argumenten.uit, exist_ok=True)
    profiel = "/tmp/werdens-ftp-shoot-profiel"
    subprocess.run(["rm", "-rf", profiel], check=False)
    proces, poort = start_chrome(profiel)
    problemen = []
    try:
        b = CDP(nieuwe_tab(poort))
        b.call("Page.enable")
        b.call("Runtime.enable")

        def login():
            b.js("document.getElementById('ww').value = %s" % json.dumps(argumenten.wachtwoord))
            b.js("document.getElementById('loginKnop').click()")
            for _ in range(20):
                b.wacht(0.3)
                if b.js("document.getElementById('app').style.display === 'block'"):
                    return True
            return False

        def stel_venster_in(breedte, hoogte, schaal, mobiel):
            b.call("Emulation.setDeviceMetricsOverride", width=breedte, height=hoogte,
                   deviceScaleFactor=schaal, mobile=mobiel)

        # --- inlogscherm ------------------------------------------------------
        stel_venster_in(1440, 900, 1, False)
        b.call("Page.navigate", url=argumenten.basis + "/")
        b.wacht(1.5)
        if b.js("document.getElementById('login').style.display === 'none'"):
            problemen.append("inlogscherm niet zichtbaar bij de eerste keer laden")
        b.schermafbeelding(os.path.join(argumenten.uit, "inloggen.png"))
        print("inloggen.png")

        if not login():
            problemen.append("inloggen via het formulier lukte niet")
        b.wacht(1.2)

        # --- elke tab op desktopbreedte ---------------------------------------
        for tab in TABS:
            b.js("document.querySelector('#tabs button[data-tab=\"%s\"]').click()" % tab)
            b.wacht(1.6)
            overflow = b.js("document.documentElement.scrollWidth - window.innerWidth")
            if overflow and overflow > 1:
                problemen.append("tab %s loopt %s px horizontaal over" % (tab, overflow))
            leeg = b.js("document.querySelectorAll('#inhoud > *').length")
            if not leeg:
                problemen.append("tab %s rendert niets" % tab)
            pad = os.path.join(argumenten.uit, "%s.png" % tab)
            b.schermafbeelding(pad)
            print("%s.png (overflow %s, blokken %s)" % (tab, overflow, leeg))

        # --- instellingen, doorgescrold naar opslag en tunnel ------------------
        b.js("document.querySelector('#tabs button[data-tab=\"instellingen\"]').click()")
        b.wacht(1.2)
        b.js("(() => { const k = Array.from(document.querySelectorAll('h2'))"
             ".find(h => h.textContent.includes('Opslaglocatie'));"
             " if (!k) return; const blok = k.closest('.blok') || k;"
             " window.scrollTo(0, blok.getBoundingClientRect().top + window.scrollY - 118); })()")
        b.wacht(0.8)
        b.schermafbeelding(os.path.join(argumenten.uit, "instellingen-opslag.png"))
        print("instellingen-opslag.png")
        b.js("(() => { const k = Array.from(document.querySelectorAll('h2'))"
             ".find(h => h.textContent.includes('Rechten per map'));"
             " if (!k) return; const blok = k.closest('.blok') || k;"
             " window.scrollTo(0, blok.getBoundingClientRect().top + window.scrollY - 118); })()")
        b.wacht(0.8)
        b.schermafbeelding(os.path.join(argumenten.uit, "instellingen-rechten.png"))
        print("instellingen-rechten.png")
        b.js("window.scrollTo(0,0)")

        # --- bestanden binnen een map met inhoud ------------------------------
        b.js("document.querySelector('#tabs button[data-tab=\"bestanden\"]').click()")
        b.wacht(1.2)
        b.js("(() => { const a = document.querySelector('[data-map=\"/studio-hilversum\"]');"
             " if (a) { a.click(); return true; } return false; })()")
        b.wacht(1.4)
        b.schermafbeelding(os.path.join(argumenten.uit, "bestanden-map.png"))
        print("bestanden-map.png")

        # --- de publieke inleverpagina ---------------------------------------
        gegevens = b.js("(async () => { const r = await api('/api/accounts');"
                        " const a = r.accounts.find(x => x.inleverlink);"
                        " return a ? {link: a.inleverlink, login: a.inleverlogin} : null; })()")
        if gegevens and gegevens.get("login"):
            b.call("Page.navigate", url=gegevens["login"].replace("https://", "http://")
                   if "://" in gegevens["login"] else gegevens["login"])
            b.wacht(1.6)
            b.schermafbeelding(os.path.join(argumenten.uit, "inleveren-inloggen.png"))
            print("inleveren-inloggen.png")
        link = (gegevens or {}).get("link")
        if link:
            lokaal = link.replace("https://", "http://") if "://" in link else link
            b.call("Page.navigate", url=lokaal)
            b.wacht(1.6)
            b.schermafbeelding(os.path.join(argumenten.uit, "inleverpagina.png"))
            print("inleverpagina.png (%s)" % lokaal)
            b.call("Page.navigate", url=argumenten.basis + "/")
            b.wacht(1.8)
        else:
            problemen.append("geen inleverlink gevonden voor de schermafbeelding")

        # --- mobiel -----------------------------------------------------------
        stel_venster_in(390, 844, 2, True)
        b.call("Page.navigate", url=argumenten.basis + "/")
        b.wacht(2.0)
        if not b.js("document.getElementById('app').style.display === 'block'"):
            problemen.append("op mobiel niet ingelogd (sessie niet bewaard)")
        b.js("document.querySelector('#tabs button[data-tab=\"accounts\"]').click()")
        b.wacht(1.5)
        overflow = b.js("document.documentElement.scrollWidth - window.innerWidth")
        if overflow and overflow > 1:
            problemen.append("mobiele accounts-tab loopt %s px over" % overflow)
        b.schermafbeelding(os.path.join(argumenten.uit, "mobiel-accounts.png"))
        print("mobiel-accounts.png")
        b.js("document.querySelector('#tabs button[data-tab=\"overzicht\"]').click()")
        b.wacht(1.5)
        b.schermafbeelding(os.path.join(argumenten.uit, "mobiel-overzicht.png"))
        print("mobiel-overzicht.png")
    finally:
        proces.terminate()
        try:
            proces.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proces.kill()

    if problemen:
        print("\nPROBLEMEN:")
        for probleem in problemen:
            print(" - " + probleem)
        return 1
    print("\nAlle schermen vastgelegd, geen overflow.")
    return 0


if __name__ == "__main__":
    sys.exit(main())