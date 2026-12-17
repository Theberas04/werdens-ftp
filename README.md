![Werdens FTP](docs/omslag.png)

# Werdens FTP

**Een eigen FTP-server met een Nederlandstalig beheerdashboard. Draait op Windows en in een Proxmox-LXC, en gebruikt alleen de standaardbibliotheek van Python — geen pip, geen node_modules.**

Gemaakt voor één concreet doel: mensen die FileZilla al hebben, laten inleveren op uw eigen server. U maakt een account aan, stuurt de klaar-te-kopiëren uitnodiging mee, en ziet de bestanden daarna in het dashboard binnenkomen.

[![Windows-pakket](https://github.com/Theberas04/werdens-ftp/actions/workflows/windows.yml/badge.svg)](https://github.com/Theberas04/werdens-ftp/actions/workflows/windows.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-1e73be)
![Afhankelijkheden](https://img.shields.io/badge/afhankelijkheden-geen-1a9d5f)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20LXC-2ea3f2)
![Taal](https://img.shields.io/badge/taal-Nederlands-5ff0e8)
![Licentie](https://img.shields.io/badge/licentie-alle%20rechten%20voorbehouden-5b6b83)

---

## Zo ziet het eruit

Het dashboard heeft vijf schermen: **Overzicht**, **Accounts**, **Bestanden**, **Logboek** en **Instellingen**.

| Overzicht | Accounts |
|---|---|
| ![Overzicht](docs/img/overzicht.png) | ![Accounts](docs/img/accounts.png) |

| Bestanden | Logboek |
|---|---|
| ![Bestanden](docs/img/bestanden-map.png) | ![Logboek](docs/img/logboek.png) |

| Instellingen | Inloggen |
|---|---|
| ![Instellingen](docs/img/instellingen.png) | ![Inloggen](docs/img/inloggen.png) |

De inleverpagina die u naar een leverancier stuurt — geen FileZilla nodig, en via een
Cloudflare Tunnel blijft uw IP-adres verborgen. Wie inlogt, gebruikt dezelfde naam en hetzelfde
wachtwoord als bij FTP:

| Inloggen | Na het inloggen |
|---|---|
| ![Inloggen](docs/img/inleveren-inloggen.png) | ![Ingelogd](docs/img/inleveren-ingelogd.png) |

Met een persoonlijke link hoeft er niet ingelogd te worden:

![Inleverpagina](docs/img/inleverpagina.png)

Op een telefoon of tablet werkt het ook:

<img src="docs/img/mobiel-overzicht.png" alt="Mobiele weergave" width="300">

### Video

Een opname van ongeveer een halve minuut die het hele dashboard langsloopt — inloggen, een account aanmaken, de uitnodiging opvragen, bestanden bekijken, logboek en instellingen:

**[docs/video/werdens-ftp-demo.mp4](docs/video/werdens-ftp-demo.mp4)**

[![Demo](docs/img/accounts.png)](docs/video/werdens-ftp-demo.mp4)

---

## Snel starten

### Op Windows

1. Download `WerdensFTP-Windows-1.0.0.zip` bij [Releases](../../releases) (of bouw hem zelf met `build_windows.bat`).
2. Uitpakken, bijvoorbeeld naar `C:\WerdensFTP`.
3. `Start Werdens FTP.bat` dubbelklikken.

Er is **geen Python nodig**: de ZIP bevat een kant-en-klaar `.exe`. Het dashboard opent vanzelf in de browser op `http://127.0.0.1:8081/`. De eerste keer kiest u daar een beheerderswachtwoord.

Uw gegevens staan in `%APPDATA%\WerdensFTP` — dat blijft staan als u de map met het programma vervangt door een nieuwe versie.

### In een Proxmox-LXC

Op de Proxmox-host, als root:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/werdens-ftp/refs/heads/main/deploy/proxmox/install.sh)
```

Het script kiest zelf een vrij container-nummer, haalt een Debian-sjabloon op, maakt een unprivileged LXC, zet Python klaar, installeert de dienst als systemd-unit en drukt aan het eind de adressen af.

Eerst kijken wat er gebeurt zonder iets aan te maken:

```bash
FETCH_ONLY=1 bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/werdens-ftp/refs/heads/main/deploy/proxmox/install.sh)
```

Eigen nummer, vast adres, of andere poorten:

```bash
CTID=140 STATIC_IP=192.168.1.140/24 GATEWAY=192.168.1.1 POORT=21 \
  bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/werdens-ftp/refs/heads/main/deploy/proxmox/install.sh)
```

Bijwerken en controleren:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/werdens-ftp/refs/heads/main/deploy/proxmox/update-from-github.sh) 140
pct exec 140 -- bash /root/werdens-ftp-bron/deploy/proxmox/check-werdens-ftp.sh
```

### Op een bestaande Debian-machine of LXC

```bash
git clone https://github.com/Theberas04/werdens-ftp.git
cd werdens-ftp
sudo ./deploy/installeer.sh
```

---

## Zo geeft u iemand toegang

Dit is het hele punt van de app. In het dashboard:

1. **Accounts → Nieuw account.**
2. Kies een gebruikersnaam en het type **uploaden**.
3. Klik op **Uitnodiging** bij dat account.

U krijgt dan een tekst die u zo kunt doorsturen:

```
FTP-gegevens om bestanden naar Werdens Media te sturen

Server:        192.168.1.100
Poort:         2121
Gebruikersnaam: leverancier-jan
Wachtwoord:    (het wachtwoord dat u heeft gekregen)
Versleuteling: FTPS (expliciet, AUTH TLS)

In FileZilla:
1. Open Bestand > Sitebeheer > Nieuwe site.
2. Kies als protocol FTP (of FTPS als hierboven vermeld).
3. Vul het adres, de poort, de gebruikersnaam en het wachtwoord in.
4. Klik op Verbinden en sleep uw bestanden naar het venster.

Uw bestanden komen in een eigen map; anderen zien ze niet.
```

### Accounttypen

| Type | Mag wel | Mag niet | Waarvoor |
|---|---|---|---|
| **volledig** | alles: uploaden, downloaden, verwijderen, hernoemen, mappen maken | — | uw eigen werkstation |
| **uploaden** | uploaden, eigen map zien | downloaden, verwijderen, hernoemen | iemand die komt inleveren |
| **lezen** | bekijken en downloaden | uploaden, verwijderen | iemand die iets komt ophalen |

Elk account krijgt automatisch **zijn eigen map**. De een ziet de bestanden van de ander niet. Wilt u echt niets laten zien, dan maakt u per verzender één account aan — dat is meteen het advies.

Wilt u fijnmaziger, dan kunt u per account de rechtenletters zelf zetten (`e` map wisselen, `l` opsommen, `r` downloaden, `w` uploaden, `a` bijvoegen, `d` verwijderen, `f` hernoemen, `m` map maken).

---

## Wat de server kan

Alles hieronder is zelf geschreven op de standaardbibliotheek. Het FTP-protocol is nagemaakt volgens RFC 959 met de gebruikelijke uitbreidingen: `MLSD`/`MLST` (wat moderne clients gebruiken voor de bestandslijst), `UTF8`, `EPSV`, `SIZE`, `MDTM`, `REST` (hervatten) en `AUTH TLS` voor FTPS.

### FTP en netwerk
- Gewone FTP en **FTPS** (expliciet, `AUTH TLS`); TLS is desgewenst **verplicht**
- **Zelfondertekend certificaat dat de app zelf maakt** — een echte X.509 met een ECDSA-sleutel op de P-256-kromme, in pure Python, zonder `openssl`. Elke installatie krijgt zijn eigen sleutel
- Passieve **en** actieve gegevensverbinding, met instelbare passieve poortrange
- Instelbaar masquerade-adres voor als de server achter een router of NAT staat
- Eigen poort en luisteradres; poort 21 werkt zonder root dankzij `CAP_NET_BIND_SERVICE`

### Accounts en rechten
- Eigen FTP-accounts met met **PBKDF2-SHA256** gehashte wachtwoorden (120 000 rondes, per account een eigen zout)
- Drie accounttypen plus zelf te zetten rechtenletters
- Elke account zit opgesloten in zijn eigen map (chroot); paden als `../../etc/passwd` worden geweigerd
- **Anonieme FTP** als u dat wilt, met een eigen map en welkomsttekst

### Limieten en toegangsbeheer
- Maximum aantal sessies in totaal en per IP-adres
- Maximum aantal inlogpogingen, daarna wordt de verbinding gesloten
- Time-outs voor inloggen, stilte en gegevensoverdracht
- **Toegangslijst op IP en netwerk**: alleen toestaan vanaf (bijv. `192.168.1.0/24`) en weigeren vanaf
- **Blokkeerlijst van bestandstypen** (`*.exe`, `*.bat` …) — die kunnen niet omhoog of omlaag
- Maximale bestandsgrootte, **ruimtelimiet per account in MB**, en een **snelheidslimiet in kB/s**
- **Rechten per map** (zie `docs/img/instellingen-rechten.png`): beperk per map wat er mag, ongeacht de rechten van het account
  (bijvoorbeeld een inkomende map die alleen-lezen wordt zodra u hem hebt verwerkt)
- **Extra servers**: een tweede of derde FTP-poort met een eigen hoofdmap en eigen
  welkomsttekst — bijvoorbeeld een aparte poort voor klanten
- **Een eigen IP-adres per dienst**: het dashboardadres kies je één keer bij de
  installatie; de FTP-poort en de inleverpagina ken je daarna zelf toe in het dashboard.
  Zo scherm je de webpagina los van de FTP-poort af (zie
  [docs/eigen-adressen.md](docs/eigen-adressen.md))
- Overschrijven van bestaande bestanden aan of uit
- Bestanden die met een punt beginnen wel of niet tonen

### Inleveren zonder FTP
- **Publieke inleverpagina**: een eigen poort waarop iemand in de browser bestanden sleept,
  met een persoonlijke link per account — geen FileZilla en geen installatie nodig
- **Inloggen met de FTP-gegevens**: dezelfde naam en hetzelfde wachtwoord als via FTP, en
  dezelfde rechten, toegangslijsten en regels per map — één accountsysteem, geen tweede
  aparte lijst met wachtwoorden
- Bedoeld om door een **Cloudflare Tunnel** naar buiten te hangen, zodat uw IP-adres
  verborgen blijft (zie [docs/cloudflare-tunnel.md](docs/cloudflare-tunnel.md))
- Per account maximaal 120 uploads per uur, dezelfde blokkade- en ruimtelimieten als via FTP,
  en na `max_inlogpogingen` mislukte pogingen per IP een kwartier wachten

### Beheer
- Nederlandstalig webdashboard op de standaardbibliotheek, met inlog met beheerderswachtwoord
- Accounts beheren, wachtwoorden laten genereren, accounts aan- en uitzetten
- Bestandsbeheer: bladeren, uploaden (ook slepen en neerzetten), downloaden, verwijderen, mappen maken
- **Logboek** van verbindingen, logins, mislukte logins, uploads, downloads, verwijderingen en
  weigeringen, met desgewenst de **hostnaam** van de bezoeker (reverse-DNS)
- **Rechten wijzigen** in de bestandsbrowser, zoals met `chmod` (eigenaar, groep, overige)
- Statistieken: wat er vandaag en in totaal is binnengekomen, schijfruimte, actieve verbindingen
- Server starten, stoppen en herstarten vanuit het dashboard
- Welkomstberichten instellen die de client te zien krijgt

### Vergeleken met de FTP-module van Webmin

Tom vroeg om te kijken wat Webmin's FTP-beheer (de ProFTPD-module) doet en dat na te bouwen waar het zin heeft. Alles hieronder is opnieuw geschreven; er is geen regel code overgenomen.

| Onderdeel van Webmin/ProFTPD | Hier | Toelichting |
|---|---|---|
| Poort en luisteradres | ja | |
| Servernaam en welkomstberichten | ja | |
| Max. clients en max. clients per host | ja | |
| Max. inlogpogingen | ja | |
| Time-outs (login, stilte, overdracht) | ja | |
| Passieve poortrange en masquerade-adres | ja | |
| Toegang toestaan/weigeren per host of netwerk | ja | allow- en deny-lijst, deny wint |
| Verborgen bestanden wel/niet tonen | ja | |
| TLS/SSL met certificaat | ja | certificaat maakt de app zelf |
| TLS verplicht stellen | ja | |
| Anonieme FTP | ja | |
| Limieten per gebruiker (verbindingen, ruimte) | ja | |
| Snelheidslimiet | ja | globaal en per account |
| Verboden bestandsnamen en -typen | ja | blokkeerlijst |
| Logboek van overdrachten en logins | ja | |
| Overschrijven toestaan | ja | |
| Rechten per commando | ja | accounttypen plus eigen rechtenletters |
| Eigen FTP-accounts in plaats van systeemgebruikers | ja | bewuste keuze: geen koppeling met OS-accounts |
| Virtual servers (extra servers op één machine) | ja | extra poort met eigen hoofdmap en welkomsttekst |
| Per-map instellingen (`.ftpaccess`) | ja | rechten per map, langste pad wint |
| Rechten (chmod) wijzigen in de bestandsbeheerder | ja | in de bestandsbrowser van het dashboard |
| Reverse-DNS-lookups in het logboek | ja | uitschakelbaar; namen worden gecachet |
| Upload/download-ratio's | nee | dit is een inleverpunt, geen distributieserver |
| FXP (server-naar-server) toegestaan | nee | bewust dicht: dat is een bekend beveiligingsrisico |
| Koppeling met PAM, LDAP of systeemgroepen | nee | de app beheert zijn eigen accounts |

---

## Beveiliging

- Wachtwoorden staan gehasht met PBKDF2-SHA256 (120 000 rondes), nooit leesbaar.
- Elke sessie zit vast in zijn eigen map; `..` en absolute paden buiten de map worden geweigerd. Daar is een test voor.
- FTPS met een zelfondertekend certificaat. FileZilla vraagt eenmalig om het certificaat te accepteren — dat is normaal bij een eigen server.
- Zet in de router naast de FTP-poort ook de **passieve poortrange** open, anders kunnen clients in passieve modus geen bestanden uitwisselen.
- Gewone FTP stuurt wachtwoorden onversleuteld over de lijn. Gaat u over internet, zet dan **TLS verplicht** aan.
- Het dashboard hoort niet rechtstreeks op internet. Zet het in uw eigen netwerk of achter een VPN.

---

## Hoe het in elkaar zit

```
main.py                    startpunt: leest de opties, start server en dashboard
engine/
  ftpserver.py             de FTP-server: commando's, rechten, limieten, TLS, logboek
  dashboard.py             de HTTP-server van het dashboard en alle routes
  opslag.py                instellingen, accounts (PBKDF2), logboek (SQLite)
  zelfcert.py              zelfondertekend X.509-certificaat, in pure Python
  zelfproef.py             proeft het gebouwde pakket van begin tot eind
  web/index.html           het hele dashboard: één bestand, Nederlands
deploy/
  installeer.sh            installeren op Debian of in een LXC
  bijwerken.sh             bijwerken vanaf GitHub
  verwijderen.sh           netjes opruimen
  proxmox/                 de one-liner, de LXC-maker, de controle
scripts/
  shoot.py                 schermafbeeldingen maken van het dashboard
  neem-demo-op.mjs         demo-video opnemen via het DevTools-protocol
test/test_engine.py        91 tests
```

Er is geen `package.json` en er is geen `requirements.txt` met inhoud. Dat is geen vergetelheid: de app draait op een kale `python3`.

### Verder lezen

- [docs/eigen-adressen.md](docs/eigen-adressen.md) — elke dienst op een eigen IP-adres (en waarom dat handig is)
- [docs/nas-koppelen.md](docs/nas-koppelen.md) — de opslag op een NAS zetten (Windows, Proxmox-LXC, NFS en SMB)
- [docs/cloudflare-tunnel.md](docs/cloudflare-tunnel.md) — uw IP-adres verbergen met een Cloudflare Tunnel

### Installeren

Bij de eerste start vraagt de app op welk adres het **beheerdashboard** moet luisteren
(op een dienst of in de CI wordt die vraag overgeslagen; dan geldt `0.0.0.0`). De
FTP-poort en de inleverpagina stel je daarna in het dashboard in.

```bash
python3 main.py                      # eerste keer: vraag om het dashboardadres
python3 main.py --beheer-bind 192.168.1.20   # of meteen meegegeven
```

Het dashboardadres later wijzigen kan in het dashboard zelf: bij het opslaan verhuist
de pagina meteen naar het nieuwe adres, en lukt dat niet (typefout, adres niet op deze
machine) dan blijft alles zoals het was.

### Poorten

| Poort | Waarvoor | Instelbaar in |
|---|---|---|
| 2121 | FTP (21 kan ook, vraagt anders beheerdersrechten) | Instellingen → Netwerk |
| 60000–60010 | passieve gegevensverbinding | Instellingen → Netwerk |
| 8081 | beheerdashboard | Instellingen → Beheerdashboard |
| 8082 | publieke inleverpagina | Instellingen → Inleverpagina |

Elke poort heeft ook een eigen **luisteradres**; zie
[docs/eigen-adressen.md](docs/eigen-adressen.md).

---

## Zelf testen

```bash
python3 -m unittest discover -s test -v
```

91 tests, waaronder: uploaden en downloaden over gewoon FTP, over FTPS, actieve modus, hervatten vanaf een byte, MLSD- en LIST-lijsten, rechten per accounttype, paden buiten de map, de blokkadelijst, de toegangslijst, te veel inlogpogingen, en of het dashboard-script wel compileert.

Daarnaast is er een **zelfproef** die het hele pakket van begin tot eind doorloopt — precies wat er in de Windows-CI gebeurt, zodat een groen CI-vinkje betekent dat het gebouwde `.exe` echt werkt:

```bash
python3 main.py --selftest rapport.txt
```

---

## Licentie

Alle rechten voorbehouden — zie [LICENSE](LICENSE). Dit is eigen werk; er is geen code van derden in gebruikt. De functionele inspiratie voor de beheerfuncties komt van de FTP-module van Webmin/ProFTPD, maar daar is niets uit overgenomen.