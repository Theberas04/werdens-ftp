#!/usr/bin/env python3
"""Demo-gegevens voor de schermafbeeldingen en de video.

    python3 scripts/seed-demo.py /tmp/demo-ftp [wachtwoord]

Maakt accounts, bestanden en een gevuld logboek aan. Bedoeld om de opnames
opnieuw te kunnen maken; gebruikt geen echte namen of adressen.
"""

from __future__ import annotations

import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import opslag as O  # noqa: E402

ACCOUNTS = [
    ("studio-hilversum", "volledig", "Eigen werkstation",
     [("montage-opdracht-114.mp4", 1_450_000),
      ("logo-aanlevering.png", 240_000),
      ("notities.txt", 48)]),
    ("leverancier-jan", "uploaden", "Levert wekelijks aan",
     [("interview-ruw.mov", 2_100_000), ("reclamespot-bakkerij.mp4", 88_000)]),
    ("klant-bakkerij", "uploaden", "Bakkerij De Vries", []),
    ("archief", "lezen", "Alleen terugkijken", []),
]

GEBEURTENISSEN = [
    ("upload", "leverancier-jan", "84.31.220.9", "interview-ruw.mov", 2_100_000),
    ("download", "archief", "192.168.1.77", "logo-aanlevering.png", 240_000),
    ("upload", "klant-bakkerij", "86.92.14.203", "reclamespot-bakkerij.mp4", 88_000),
    ("login", "studio-hilversum", "192.168.1.42", "", 0),
    ("geweigerd", "leverancier-jan", "84.31.220.9", "", 0),
    ("login_fout", "onbekend", "45.155.204.11", "", 0),
    ("upload", "leverancier-jan", "84.31.220.9", "montage-opdracht-114.mp4", 1_450_000),
    ("login", "beheer", "192.168.1.16", "", 0),
]


def main() -> int:
    map_ = sys.argv[1] if len(sys.argv) > 1 else "/tmp/demo-ftp"
    wachtwoord = sys.argv[2] if len(sys.argv) > 2 else "demo-wachtwoord"

    opslag = O.Opslag(map_)
    opslag.bewaar_instellingen({
        "poort": 2121, "bind": "0.0.0.0", "beheer_poort": 8081,
        "publieke_poort": 8082, "inleveren_aan": True,
        # Demonstreert een eigen adres voor de webpagina: de inleverpagina staat
        # op het LAN-adres, de FTP-poort op alle adressen.
        "publieke_bind": ([r["adres"] for r in __import__("engine.netwerk", fromlist=["x"])
                           .lokale_adressen() if r["soort"] == "LAN"] or ["127.0.0.1"])[0],
        "beheer_wachtwoord_hash": O.hash_wachtwoord(wachtwoord),
        "ftps": True, "server_naam": "Werdens FTP",
        "reverse_dns": False,
        "mapregels": "leverancier-jan/intern: lr\narchief/vertrouwelijk: -",
    })

    for naam, soort, notitie, bestanden in ACCOUNTS:
        opslag.bewaar_account({"naam": naam, "type": soort, "notitie": notitie},
                              "wachtwoord-%s" % naam)
        home = opslag.home_van(opslag.zoek_account(naam))
        os.makedirs(home, exist_ok=True)
        for bestandsnaam, grootte in bestanden:
            with open(os.path.join(home, bestandsnaam), "wb") as fh:
                fh.write(b"x" * grootte)

    submap = os.path.join(opslag.home_van(opslag.zoek_account("studio-hilversum")),
                          "aanlevering-2026-12")
    os.makedirs(submap, exist_ok=True)

    opslag.wis_logboek()
    for index, (soort, gebruiker, ip, pad, bytes_) in enumerate(GEBEURTENISSEN):
        moment = (datetime.datetime.now() - datetime.timedelta(minutes=6 * index + 3))
        opslag.log(soort, gebruiker, ip, pad, bytes_, "")

    accounts = opslag.accounts()
    print("demo klaar in %s" % os.path.abspath(map_))
    print("  wachtwoord dashboard: %s" % wachtwoord)
    for account in accounts:
        print("  account %-18s type %-9s token %s"
              % (account["naam"], account["type"], opslag.token_van(account["naam"])))
    opslag.sluit()
    return 0


if __name__ == "__main__":
    sys.exit(main())