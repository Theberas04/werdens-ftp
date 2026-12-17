# De opslag op een NAS zetten

Werdens FTP bewaart alles onder één hoofdmap. Die map is te kiezen in het
dashboard onder **Instellingen → Opslaglocatie**. De app zelf koppelt geen
netwerkschijven: dat doet u op het systeem, en daarna wijst u de app naar die map.
Dat is bewust — een mount die bij het opstarten ontbreekt mag de FTP-server niet
laten crashen.

Wat er in de gekozen map komt:

```
<gekozen map>/
  studio-hilversum/        map per account
  leverancier-jan/
  klant-bakkerij/
```

De instellingen, de accounts en het logboek blijven in de gegevensmap
(`/var/lib/werdens-ftp` of `%APPDATA%\WerdensFTP`). Die verhuizen niet mee.

---

## Op Windows

De app draait als uw eigen gebruiker, dus een **gekoppelde netwerkschijf** werkt
alleen als die schijf in dezelfde sessie is verbonden. Na een herstart is dat vaak
niet zo. Een **UNC-pad** is betrouwbaarder.

### Optie A — UNC-pad (aanbevolen)

1. Verbind één keer met de share en vink *Verbinding maken bij het opnieuw
   aanmelden* aan, met de inloggegevens opgeslagen.
2. Vul in het dashboard het pad in:
   `\\NAS\werdens-ftp`
3. Klik **Controleren** → daarna **Deze map gebruiken**.

### Optie B — gekoppelde schijfletter

1. Koppel de schijf in Verkenner, bijvoorbeeld als `Z:`.
2. Vul `Z:\werdens-ftp` in.

Werkt alleen zolang die schijf in de sessie van de gebruiker is verbonden.

### De share klaarzetten op de NAS

- Maak een gedeelde map, bijvoorbeeld `werdens-ftp`.
- Geef de Windows-gebruiker waaronder de app draait lees- en schrijfrechten.
- Gebruik bij voorkeur SMB 2 of 3.

---

## In een Proxmox-LXC

Twee stappen: op de **host** koppelen, en die map in de **container** doorgeven.
Een unprivileged LXC mag zelf meestal geen NFS of CIFS mounten, en dit is ook
netter: één mount op de host, meerdere containers kunnen hem gebruiken.

### 1. Op de Proxmox-host koppelen

NFS:

```bash
apt-get install -y nfs-common
mkdir -p /mnt/nas/werdens-ftp
echo "192.168.1.10:/volume1/werdens-ftp /mnt/nas/werdens-ftp nfs4 \
  defaults,_netdev,noatime 0 0" >> /etc/fstab
mount -a
```

SMB/CIFS:

```bash
apt-get install -y cifs-utils
mkdir -p /mnt/nas/werdens-ftp
cat > /etc/werdens-ftp-nas.credentials <<'EOF'
username=ftpuser
password=GEHEIM
EOF
chmod 600 /etc/werdens-ftp-nas.credentials
echo "//192.168.1.10/werdens-ftp /mnt/nas/werdens-ftp cifs \
  credentials=/etc/werdens-ftp-nas.credentials,uid=0,gid=0,iocharset=utf8,_netdev 0 0" >> /etc/fstab
mount -a
```

`_netdev` zorgt dat het koppelen pas gebeurt als het netwerk er is.

### 2. De map in de container doorgeven

```bash
pct set 140 -mp0 /mnt/nas/werdens-ftp,mp=/mnt/nas/werdens-ftp
pct restart 140
```

### 3. In het dashboard kiezen

**Instellingen → Opslaglocatie** → `/mnt/nas/werdens-ftp` → **Controleren** →
**Deze map gebruiken**.

Wilt u de bestanden die er al staan meteen meeverhuizen, vink dan *bestaande
bestanden meeverhuizen* aan. Zonder vinkje blijven ze op de oude plek staan en
wijst de app alleen nieuwe uploads naar de NAS.

### Rechten

De dienst draait als de systeemgebruiker `werdens-ftp`. Die moet in de gekoppelde
map kunnen schrijven. Bij NFS regelt u dat met `uid`/`gid` of met de export-opties;
bij CIFS met `uid=` en `gid=` in de mount-opties (zoals hierboven: `uid=0,gid=0`,
omdat de map via de host als root is gekoppeld en de container dezelfde rechten
ziet).

---

## Als de NAS even weg is

De app valt dan terug op zijn eigen map (`/var/lib/werdens-ftp/ftpmap`) zodat de
FTP-server blijft draaien. In het dashboard ziet u bij **Overzicht** welke map op
dit moment echt in gebruik is. Komt de NAS terug, kies de map dan opnieuw — de
instelling blijft bewaard.

Controleer na het koppelen altijd even met **Controleren**: dat schrijft een
proefbestandje en leest het terug, dus een map die alleen-lezen is of waar de
rechten niet kloppen wordt meteen gemeld.
