# Elke dienst op een eigen IP-adres

Werdens FTP heeft drie luisteraars, en elk daarvan kan op een **eigen adres** staan:

| Dienst | Instelling | Standaard |
|---|---|---|
| FTP-poort | Instellingen → Netwerk → Luisteradres van de FTP-poort | `0.0.0.0` (alle adressen), poort 2121 |
| Beheerdashboard | Instellingen → Beheerdashboard | `0.0.0.0`, poort 8081 |
| Inleverpagina | Instellingen → Inleverpagina | `0.0.0.0`, poort 8082 |

## Waarom je dat zou willen

Zolang een dienst op `0.0.0.0` staat, luistert hij op **alle** adressen van de
computer. Je kunt hem dan niet met een firewallregel los afschermen: de regel ziet
alleen een poort, geen bestemming.

Zet je de inleverpagina op een eigen adres, dan geldt bijvoorbeeld:

- `192.168.1.20` — FTP en dashboard, alleen binnen het eigen netwerk bereikbaar;
- `192.168.1.21` — inleverpagina, de enige die via de Cloudflare Tunnel naar buiten gaat.

De FTP-poort is dan vanaf internet niet eens aantekbaar, ook niet als iemand het
adres raadt: op dat adres luistert niets.

## Stap 1: een tweede adres op de machine zetten

### Windows

```powershell
# Bekijk eerst de namen van de netwerkkaarten
Get-NetAdapter | Select-Object Name, InterfaceDescription

# Voeg een tweede adres toe aan dezelfde kaart
netsh interface ipv4 add address "Ethernet" 192.168.1.21 255.255.255.0
```

Het adres blijft na een herstart staan. Weghalen met `netsh interface ipv4 delete
address "Ethernet" 192.168.1.21`.

### Proxmox-LXC

In de container zelf:

```bash
ip addr add 192.168.1.21/24 dev eth0
```

Blijvend? Zet het in de netwerkinstellingen van de container. In een
`systemd-networkd`-container is dat een extra `Address=`-regel in het `.network`-bestand;
in een container met `/etc/network/interfaces` een extra `up ip addr add ...`-regel.

Vanaf de Proxmox-host kan het ook, maar dan moet het adres in de containerconfiguratie
staan (`/etc/pve/lxc/<id>.conf`, `net0: ...`). Het adres binnen de container zetten is
eenvoudiger en werkt altijd.

### Even controleren

Het dashboard doet dit zelf ook: **Instellingen → Waar luistert wat** toont de
adressen die de app ziet, en of elke dienst echt luistert. Een adres dat niet op de
computer staat wordt bij het opslaan geweigerd met de melding welke adressen er wél
zijn — je hoeft dus niet te raden waarom iets niet start.

## Stap 2: het dashboardadres kies je bij de installatie

Het dashboard is de deur waardoor je binnenkomt. Dat adres zet je **één keer**, bij de
installatie:

- **Los starten:** de app vraagt het zelf bij de eerste start.

  ```bash
  python3 main.py
  ```

- **Meteen meegeven** (handig in een script):

  ```bash
  python3 main.py --beheer-bind 192.168.1.20
  ```

- **Proxmox-LXC:** het installatiescript vraagt het, of je geeft het mee:

  ```bash
  BEHEER_BIND=192.168.1.20 bash <(curl -fsSL .../deploy/proxmox/install.sh)
  ```

Draait de app als dienst (systemd) of in de CI, dan is er geen toetsenbord en wordt de
vraag overgeslagen; het adres komt dan in de `ExecStart` van de dienst te staan, wat het
installatiescript voor je regelt.

Later wijzigen kan ook, in het dashboard zelf:

1. **Instellingen → Beheerdashboard → Luisteradres van dit dashboard**.
2. Opslaan. Het dashboard **verhuist meteen** naar het nieuwe adres en de pagina wordt
   doorgestuurd. Je hoeft de app niet opnieuw te starten.
3. Lukt het niet — een typefout, een adres dat niet op deze machine staat, een bezette
   poort — dan komt de oude luisteraar terug en krijg je de melding erbij. Je sluit jezelf
   dus niet buiten.

## Stap 3: de FTP-poort en de inleverpagina ken je zelf toe

Deze twee zijn van jou en kunnen zonder gevolgen veranderen:

1. **Instellingen → Waar luistert wat** toont de drie diensten met hun adres en status.
2. Kies bij *Luisteradres van de FTP-poort* het ene adres en bij *Luisteradres van de
   inleverpagina* het andere. De keuzelijst toont de adressen die de computer echt heeft;
   je mag ook zelf iets intypen.
3. **Instellingen opslaan.** De FTP-server en de inleverpagina herstarten alleen als hun
   eigen adres of poort is gewijzigd — een adres van de inleverpagina raakt de FTP-poort
   niet.

## Stap 4: afschermen

Met een eigen adres kun je gericht blokkeren. Voorbeelden:

```bash
# Alleen de inleverpagina van buiten bereikbaar, de rest niet
iptables -A INPUT -p tcp --dport 2121 -i eth0 -d 192.168.1.21 -j DROP
iptables -A INPUT -p tcp --dport 8081 -i eth0 -d 192.168.1.21 -j DROP
```

In de router of op de Proxmox-firewall werkt hetzelfde idee: de regel hoort bij het
paar (adres, poort), niet alleen bij de poort.

## Let op

- **Twee diensten op hetzelfde adres én dezelfde poort kan niet.** De tweede start
  niet, en het dashboard zegt dan dat de poort al in gebruik is.
- **`0.0.0.0` wint altijd van een uitzondering.** Staat de FTP-poort op `0.0.0.0`, dan
  is hij ook op het adres van de inleverpagina bereikbaar. Wil je echt scheiden, geef
  dan elke dienst een eigen adres.
- **De inleverlink in het dashboard gebruikt het adres van de inleverpagina.** Zet je
  de pagina op `192.168.1.21`, dan komen de links die je kopieert ook op dat adres uit.
  Gebruik je een publieke naam via de tunnel, vul dan bij *Publieke adres (https)* die
  naam in — dan staat die in de links in plaats van het IP-adres.