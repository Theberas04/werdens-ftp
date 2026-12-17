# Uw IP-adres verbergen met een Cloudflare Tunnel

Kort antwoord: **voor de inleverpagina werkt dat uitstekend, voor FTP zelf niet.**

## Waarom FTP niet door een gratis tunnel kan

Een Cloudflare Tunnel is een uitgaande verbinding van uw server naar Cloudflare.
Cloudflare zet daar een publieke naam tegenover. Voor **HTTP en HTTPS** is dat
klaar: een bezoeker opent de link en Cloudflare regelt de rest.

FTP is geen HTTP. Cloudflare Tunnel kan wel willekeurige TCP doorgeven, maar dan
moet de **bezoeker** óók `cloudflared` installeren en eerst inloggen voordat
FileZilla verbinding kan maken. Dat is niet werkbaar voor iemand die gewoon een
paar bestanden komt brengen. De enige andere route is Cloudflare **Spectrum**, dat
TCP publiek doorgeeft — dat zit in het Enterprise-abonnement en kost ongeveer een
dollar per gigabyte.

Daarom loopt het inleveren bij Werdens FTP via een **webpagina** in plaats van via
FTP. Die pagina heeft een eigen poort (standaard 8082) en biedt alleen uploaden
aan. Hang díe poort aan de tunnel:

- de bezoeker heeft geen FileZilla en geen `cloudflared` nodig;
- de bezoeker komt binnen met een persoonlijke link, of logt in met dezelfde naam en
  hetzelfde wachtwoord als bij FTP (rechten en mapregels gelden dan identiek);
- uw IP-adres staat nergens in de link en is niet te benaderen;
- de FTP-poort blijft dicht van buiten, en is alleen in uw eigen netwerk te
  gebruiken.

---

## Eenmalig instellen

### 1. Laat de inleverpagina alleen lokaal luisteren

In het dashboard onder **Instellingen → Inleverpagina en Cloudflare Tunnel**:

- **Poort van de inleverpagina**: `8082`
- **Luisteradres van de inleverpagina**: `127.0.0.1`
- **Inleverpagina aanbieden**: aan
- **Vertrouw CF-Connecting-IP**: aan (zodat het logboek het echte adres van de
  bezoeker toont in plaats van dat van Cloudflare)
- **Publieke adres (https)**: `https://inleveren.uwdomein.nl`

En onder **Netwerk** en **Beheerdashboard**: zet het luisteradres van het
dashboard op `127.0.0.1` als u het dashboard niet in uw eigen netwerk hoeft te
openen. Zet in ieder geval geen port-forward van 21, 8081 of 8082 in uw router.

### 2. Installeer cloudflared

Debian of in de LXC:

```bash
curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg \
  | gpg --dearmor -o /usr/share/keyrings/cloudflare-main.gpg
echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] \
  https://pkg.cloudflare.com/cloudflared any main" \
  > /etc/apt/sources.list.d/cloudflared.list
apt-get update && apt-get install -y cloudflared
```

Windows: download `cloudflared-windows-amd64.exe` van de
[releases-pagina](https://github.com/cloudflare/cloudflared/releases).

### 3. Tunnel aanmaken

```bash
cloudflared tunnel login          # kies uw domein in de browser
cloudflared tunnel create werdens-ftp
```

### 4. Configuratie

Pas `deploy/cloudflared/werdens-ftp.yml` aan (tunnel-id en hostnaam) en zet hem op
zijn plek:

```bash
mkdir -p /etc/cloudflared
cp deploy/cloudflared/werdens-ftp.yml /etc/cloudflared/config.yml
cloudflared service install
systemctl enable --now cloudflared
```

### 5. DNS

```bash
cloudflared tunnel route dns werdens-ftp inleveren.uwdomein.nl
```

### 6. Controle

Open `https://inleveren.uwdomein.nl/inleveren/<token>` met een token uit het
dashboard (**Accounts → Inleverlink**). Werkt dat, sleep dan een testbestand en
kijk of het in het logboek verschijnt met het adres van de bezoeker.

---

## Wat u hiermee wel en niet bereikt

| | Zichtbaar van buiten | Opmerking |
|---|---|---|
| Inleverpagina via de tunnel | alleen via de https-link | uw IP staat nergens |
| Beheerdashboard | nee, als u het op `127.0.0.1` zet | |
| FTP (poort 21/2121) | nee | alleen in uw eigen netwerk |
| Passieve poortrange | nee | hoeft niet meer open als u alleen via de webpagina inlevert |

Wilt u het dashboard tóch van buiten bereiken, hang dat dan aan een **tweede**
hostnaam met Cloudflare Access ervoor. Zet het niet zonder meer open: het is één
wachtwoord.

---

## Let op

- Cloudflare ziet het verkeer dat door de tunnel gaat. Bij een gratis tunnel wordt
  het niet op schijf opgeslagen, maar het is wel versleuteld tussen bezoeker en
  Cloudflare en tussen Cloudflare en u. Voor bedrijfsdocumenten van derden kan dat
  een punt zijn.
- Zet **Vertrouw CF-Connecting-IP** alleen aan als de inleverpagina écht achter de
  tunnel hangt. Staat de poort ook open in uw eigen netwerk, dan kan iemand daar
  zijn eigen adres in die header zetten.
- De limiet is 120 uploads per uur per account; daarboven antwoordt de pagina met een
  nette foutmelding.

Op de inlogpagina gaat een wachtwoord over de lijn. Zet daarom in Cloudflare
**Always Use HTTPS** aan (SSL/TLS → Edge Certificates). De app merkt zelf of een
verzoek via HTTPS binnenkomt en zet dan het `Secure`-vlag op het inlogkoekje; over
gewone HTTP blijft dat vlag weg, zodat het lokaal testen blijft werken.

Zonder HTTPS is de inlogpagina niet veiliger dan een briefje met een wachtwoord.