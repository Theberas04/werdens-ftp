"""Zelfondertekend TLS-certificaat maken zonder externe bibliotheken.

Werdens FTP heeft geen pip-afhankelijkheden: de server draait op een kale
python3. FTPS (FTP over TLS) heeft een certificaat nodig, en `openssl` staat
niet op elke Windows-machine. Daarom genereert deze module een echt
X.509-certificaat met een ECDSA-sleutel op de P-256-kromme, in pure Python.

Het resultaat is een PEM-certificaat plus een PEM-sleutel (PKCS#8) die
`ssl.SSLContext.load_cert_chain()` direct accepteert. Er wordt niets
gedeeld tussen installaties: elke machine maakt zijn eigen sleutel.
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import os
import secrets

# --- P-256 (secp256r1 / prime256v1) -------------------------------------------------

P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def _inv(a: int, m: int) -> int:
    return pow(a, -1, m)


def _optellen(p1, p2):
    """Puntoptelling op de P-256-kromme (affiene coördinaten)."""
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % P == 0:
        return None
    if p1 == p2:
        labda = (3 * x1 * x1 + A) * _inv(2 * y1 % P, P) % P
    else:
        labda = (y2 - y1) * _inv((x2 - x1) % P, P) % P
    x3 = (labda * labda - x1 - x2) % P
    y3 = (labda * (x1 - x3) - y1) % P
    return (x3, y3)


def _vermenigvuldigen(k: int, punt):
    """Scalaire vermenigvuldiging (dubbel-en-optellen)."""
    resultaat = None
    addend = punt
    while k:
        if k & 1:
            resultaat = _optellen(resultaat, addend)
        addend = _optellen(addend, addend)
        k >>= 1
    return resultaat


def _onderteken(sleutel: int, bericht: bytes):
    """ECDSA-handtekening (r, s) met SHA-256 en een lage s-waarde."""
    e = int.from_bytes(hashlib.sha256(bericht).digest(), "big")
    while True:
        k = secrets.randbelow(N - 1) + 1
        punt = _vermenigvuldigen(k, (GX, GY))
        r = punt[0] % N
        if r == 0:
            continue
        s = (_inv(k, N) * (e + r * sleutel)) % N
        if s == 0:
            continue
        if s > N // 2:  # laag-s normaliseren (RFC 6979-gebruik, TLS 1.3-eis)
            s = N - s
        return r, s


# --- DER-encoder -------------------------------------------------------------------

def _lengte(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    ruw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(ruw)]) + ruw


def _tlv(tag: int, inhoud: bytes) -> bytes:
    return bytes([tag]) + _lengte(len(inhoud)) + inhoud


def _int(waarde: int) -> bytes:
    if waarde == 0:
        return _tlv(0x02, b"\x00")
    ruw = waarde.to_bytes((waarde.bit_length() + 7) // 8, "big")
    if ruw[0] & 0x80:  # twee-complement: voorloopnul bij hoge bit
        ruw = b"\x00" + ruw
    return _tlv(0x02, ruw)


def _oid(tekst: str) -> bytes:
    delen = [int(x) for x in tekst.split(".")]
    inhoud = bytes([40 * delen[0] + delen[1]])
    for deel in delen[2:]:
        stuk = [deel & 0x7F]
        deel >>= 7
        while deel:
            stuk.append(0x80 | (deel & 0x7F))
            deel >>= 7
        inhoud += bytes(reversed(stuk))
    return _tlv(0x06, inhoud)


def _seq(*delen) -> bytes:
    return _tlv(0x30, b"".join(delen))


def _set(*delen) -> bytes:
    return _tlv(0x31, b"".join(delen))


def _bitstring(inhoud: bytes, ongebruikt: int = 0) -> bytes:
    return _tlv(0x03, bytes([ongebruikt]) + inhoud)


def _octetstring(inhoud: bytes) -> bytes:
    return _tlv(0x04, inhoud)


def _utf8(tekst: str) -> bytes:
    return _tlv(0x0C, tekst.encode("utf-8"))


def _ia5(tekst: str) -> bytes:
    return _tlv(0x16, tekst.encode("ascii"))


def _tijd(moment: _dt.datetime) -> bytes:
    if 1950 <= moment.year < 2050:
        return _tlv(0x17, moment.strftime("%y%m%d%H%M%SZ").encode("ascii"))
    return _tlv(0x18, moment.strftime("%Y%m%d%H%M%SZ").encode("ascii"))


OID_EC_PUBLICKEY = "1.2.840.10045.2.1"
OID_PRIME256V1 = "1.2.840.10045.3.1.7"
OID_ECDSA_SHA256 = "1.2.840.10045.4.3.2"


def _sleutel_algoritme() -> bytes:
    return _seq(_oid(OID_EC_PUBLICKEY), _oid(OID_PRIME256V1))


def _naam(cn: str, o: str) -> bytes:
    return _seq(
        _set(_seq(_oid("2.5.4.10"), _utf8(o))),   # O
        _set(_seq(_oid("2.5.4.3"), _utf8(cn))),   # CN
    )


def _sanificatie(hostnamen, adressen) -> bytes:
    """SubjectAltName: dNSName (tag 2) en iPAddress (tag 7)."""
    delen = [_tlv(0x82, h.encode("ascii")) for h in hostnamen]
    delen += [_tlv(0x87, bytes(int(x) for x in ip.split("."))) for ip in adressen]
    return _seq(*delen)


def _extensie(oid: str, kritiek: bool, inhoud: bytes) -> bytes:
    delen = [_oid(oid)]
    if kritiek:
        delen.append(_tlv(0x01, b"\xff"))
    delen.append(_octetstring(inhoud))
    return _seq(*delen)


def maak_certificaat(cn: str, hostnamen, adressen, dagen: int = 3650):
    """Geef (cert_pem, sleutel_pem) terug voor een zelfondertekend certificaat."""
    sleutel = secrets.randbelow(N - 1) + 1
    punt = _vermenigvuldigen(sleutel, (GX, GY))
    x, y = punt

    nu = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
    begin = nu - _dt.timedelta(days=1)
    eind = nu + _dt.timedelta(days=dagen)

    openbare_sleutel = _bitstring(b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big"))
    spki = _seq(_sleutel_algoritme(), openbare_sleutel)

    # Extensies: basisbeperkingen, sleutelgebruik, uitgebreid sleutelgebruik, SAN.
    basis = _extensie("2.5.29.19", True, _seq())
    gebruik = _extensie("2.5.29.15", True, _bitstring(bytes([0x80 | 0x20])))  # digitalSignature|keyEncipherment
    uitgebreid = _extensie(
        "2.5.29.37", False,
        _seq(_oid("1.3.6.1.5.5.7.3.1")),  # serverAuth
    )
    san = _extensie("2.5.29.17", False, _sanificatie(hostnamen, adressen))
    extensies = _tlv(0xA3, _seq(basis, gebruik, uitgebreid, san))

    tbs = _seq(
        _tlv(0xA0, _int(2)),                      # versie v3
        _int(secrets.randbits(63) | 1),           # serienummer
        _seq(_oid(OID_ECDSA_SHA256)),             # handtekeningalgoritme
        _naam(cn, "Werdens FTP"),                 # uitgever
        _seq(_tijd(begin), _tijd(eind)),          # geldigheid
        _naam(cn, "Werdens FTP"),                 # onderwerp
        spki,
        extensies,
    )

    r, s = _onderteken(sleutel, tbs)
    handtekening = _bitstring(_seq(_int(r), _int(s)))
    certificaat = _seq(tbs, _seq(_oid(OID_ECDSA_SHA256)), handtekening)

    cert_pem = _pem("CERTIFICATE", certificaat)
    sleutel_pem = _pem("PRIVATE KEY", _pkcs8(sleutel, x, y))
    return cert_pem, sleutel_pem


def _pkcs8(sleutel: int, x: int, y: int) -> bytes:
    sec1 = _seq(
        _int(1),
        _octetstring(sleutel.to_bytes(32, "big")),
        _tlv(0xA1, _bitstring(b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big"))),
    )
    return _seq(_int(0), _sleutel_algoritme(), _octetstring(sec1))


def _pem(label: str, der: bytes) -> str:
    b64 = base64.b64encode(der).decode("ascii")
    regels = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return "-----BEGIN %s-----\n%s\n-----END %s-----\n" % (label, "\n".join(regels), label)


def lokaal_adressen():
    """Alle IPv4-adressen van deze machine (voor de SAN-lijst)."""
    adressen = ["127.0.0.1"]
    try:
        import socket
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in adressen and not ip.startswith("127."):
                adressen.append(ip)
    except Exception:
        pass
    try:  # UDP-truc: levert het adres van de route naar buiten
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
            if ip not in adressen:
                adressen.append(ip)
        finally:
            s.close()
    except Exception:
        pass
    return adressen


def zorg_voor_certificaat(map_pad: str, cn: str | None = None):
    """Zorg dat er een cert+ sleutel in `map_pad` staat; geef (certpad, sleutelpad)."""
    os.makedirs(map_pad, exist_ok=True)
    certpad = os.path.join(map_pad, "certificaat.pem")
    sleutelpad = os.path.join(map_pad, "sleutel.pem")
    if os.path.exists(certpad) and os.path.exists(sleutelpad):
        return certpad, sleutelpad

    import socket
    naam = cn or socket.gethostname() or "werdens-ftp"
    hostnamen = ["localhost", naam]
    if "." in naam:
        hostnamen.append(naam.split(".")[0])
    cert_pem, sleutel_pem = maak_certificaat(naam, hostnamen, lokaal_adressen())
    with open(certpad, "w", encoding="ascii") as fh:
        fh.write(cert_pem)
    with open(sleutelpad, "w", encoding="ascii") as fh:
        fh.write(sleutel_pem)
    try:
        os.chmod(sleutelpad, 0o600)
    except OSError:
        pass
    return certpad, sleutelpad
