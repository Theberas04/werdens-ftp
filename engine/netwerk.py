"""Kennis over de netwerkadressen van deze computer.

Werdens FTP kan drie dingen op verschillende adressen zetten: de FTP-poort, het
dashboard en de inleverpagina. Daarvoor moet de app weten welke adressen deze
computer heeft, en of een ingevuld adres er echt bij zit — anders start een
luisteraar niet en snapt niemand waarom.

Alles met de standaardbibliotheek: geen `ifconfig`, geen `ip`, geen extra pakket.
"""

from __future__ import annotations

import ipaddress
import socket


WAARDEVOL = ("LAN", "loopback", "ander")


def _voeg_toe(uit: list, adres: str, naam: str = "") -> None:
    """Onthoudt een adres één keer, en noemt loopback ook zo."""
    try:
        ip = ipaddress.ip_address(adres)
    except ValueError:
        return
    if ip.version != 4:          # de app luistert op IPv4; IPv6 zou verwarren
        return
    tekst = str(ip)
    if any(rij["adres"] == tekst for rij in uit):
        return
    if ip.is_loopback:
        if tekst != "127.0.0.1":
            return               # 127.0.1.1 en 127.0.0.0 voegen niets toe
        soort = "loopback"
    elif ip.is_unspecified:
        soort = "alles"
    else:
        soort = "LAN"
    uit.append({"adres": tekst, "naam": naam or ("alleen deze computer" if ip.is_loopback
                                                  else "netwerkkaart"), "soort": soort})


def _uit_hostnaam(uit: list) -> None:
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            _voeg_toe(uit, str(info[4][0]), socket.gethostname())
    except OSError:
        pass


def _uit_route(uit: list) -> None:
    """Het adres van de kaart die de standaardroute zou gebruiken."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))     # TEST-NET-1: er wordt niets verstuurd
        _voeg_toe(uit, s.getsockname()[0], "standaardroute")
    except OSError:
        pass
    finally:
        s.close()


def _uit_fib_trie(uit: list) -> None:
    """Op Linux staan alle lokale adressen in /proc/net/fib_trie."""
    try:
        with open("/proc/net/fib_trie", encoding="utf-8", errors="replace") as fh:
            regels = fh.readlines()
    except OSError:
        return
    for i, regel in enumerate(regels[:-1]):
        if "|--" not in regel:
            continue
        volgende = regels[i + 1].strip()
        # Alleen /32 host LOCAL is een adres van deze computer; een /24 of /30
        # is het netwerk zelf en daar kun je niet op luisteren.
        if not volgende.startswith("/32 host LOCAL"):
            continue
        _voeg_toe(uit, regel.split("|--", 1)[1].strip().split("/")[0])


def lokale_adressen() -> list:
    """Alle IPv4-adressen van deze computer, loopback vooraan.

    Geeft een lijst met {adres, naam, soort}; `soort` is LAN, loopback of alles.
    """
    uit: list = []
    _voeg_toe(uit, "127.0.0.1", "alleen deze computer")
    _uit_hostnaam(uit)
    _uit_route(uit)
    _uit_fib_trie(uit)
    uit.sort(key=lambda rij: (rij["soort"] != "loopback", rij["adres"]))
    return uit


def adres_bestaat(adres: str) -> bool:
    """Staat dit adres op deze computer (of is het 'alle adressen')?"""
    adres = (adres or "").strip()
    if adres in ("", "0.0.0.0"):
        return True
    return any(rij["adres"] == adres for rij in lokale_adressen())


def uitleg_bij_fout(adres: str, poort, fout) -> str:
    """Een melding waar iemand iets mee kan, in plaats van een kale OSError."""
    bekend = ", ".join(rij["adres"] for rij in lokale_adressen()) or "geen"
    if not adres_bestaat(adres):
        return ("Het adres %s staat niet op deze computer. Beschikbaar: %s. "
                "Zet het adres eerst op een netwerkkaart, of kies een adres uit de lijst."
                % (adres or "0.0.0.0", bekend))
    if getattr(fout, "errno", None) in (98, 48, 10048):   # EADDRINUSE
        return ("Poort %s is op %s al in gebruik door een ander programma. "
                "Kies een andere poort." % (poort, adres or "0.0.0.0"))
    return "Kon niet luisteren op %s:%s — %s (beschikbaar: %s)" % (
        adres or "0.0.0.0", poort, fout, bekend)
