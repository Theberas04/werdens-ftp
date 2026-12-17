"""Het adres van het beheerdashboard, gekozen tijdens de installatie.

Het dashboard is de deur waardoor je binnenkomt; dat adres zet je één keer, bij de
installatie. De FTP-poort en de inleverpagina ken je daarna zelf toe in het
dashboard — die kunnen zonder gevolgen veranderen, het dashboard niet, want dan
sluit je jezelf buiten.
"""

from __future__ import annotations

from . import netwerk

ALLE = "0.0.0.0"


def keuzelijst(adressen: list) -> list:
    """De adressen als genummerde keuzes, met 'alle adressen' vooraan."""
    uit = [{"nummer": 1, "adres": ALLE, "uitleg": "alle netwerkkaarten"}]
    for rij in adressen:
        if rij["adres"] == ALLE:
            continue
        uit.append({"nummer": len(uit) + 1, "adres": rij["adres"], "uitleg": rij["naam"]})
    return uit


def kies(tekst: str, adressen: list) -> str:
    """Wat de gebruiker intypte omzetten in een adres. Leeg = ongeldig.

    Een nummer uit de lijst, of een zelf getypt adres dat op deze machine staat.
    """
    tekst = (tekst or "").strip()
    if not tekst:
        return ""
    keuzes = keuzelijst(adressen)
    if tekst.isdigit():
        for keuze in keuzes:
            if keuze["nummer"] == int(tekst):
                return keuze["adres"]
        return ""
    if not netwerk.adres_bestaat(tekst):
        return ""
    return tekst


def vraag_beheer_adres(opslag, invoer=input, uitvoer=print) -> str:
    """Vraagt één keer om het adres van het dashboard en bewaart het.

    Geeft het gekozen adres terug, of "" als de vraag is overgeslagen.
    """
    adressen = netwerk.lokale_adressen()
    keuzes = keuzelijst(adressen)
    uitvoer("")
    uitvoer("=== Eerste keer: waar komt het beheerdashboard? ===")
    uitvoer("")
    uitvoer("Het dashboard is de pagina waarop u alles beheert. Kies het adres waarop")
    uitvoer("u hem wilt openen. De FTP-poort en de inleverpagina stelt u daarna in")
    uitvoer("het dashboard zelf in (Instellingen -> Waar luistert wat).")
    uitvoer("")
    for keuze in keuzes:
        uitvoer("  %d) %-16s %s" % (keuze["nummer"], keuze["adres"], keuze["uitleg"]))
    uitvoer("")
    while True:
        try:
            antwoord = invoer("Keuze [1]: ").strip() or "1"
        except (EOFError, KeyboardInterrupt):
            uitvoer("")
            return ""
        gekozen = kies(antwoord, adressen)
        if gekozen:
            break
        uitvoer("  Dat is geen nummer uit de lijst en geen adres van deze computer.")
        uitvoer("  Beschikbaar: %s" % ", ".join(k["adres"] for k in keuzes))
    opslag.bewaar_instellingen({"beheer_bind": gekozen, "adressen_ingesteld": "1"})
    uitvoer("")
    uitvoer("Het dashboard luistert vanaf nu op %s." % gekozen)
    return gekozen
