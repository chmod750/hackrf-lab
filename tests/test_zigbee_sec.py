"""Déchiffrement NWK Zigbee (AES-128-CCM*) et décodage APS/ZCL, avec une clé de TEST."""
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESCCM

from hackrf_lab import zigbee as Z
from hackrf_lab import zigbee_sec as ZS

KEY = bytes(range(16))  # clé de test, sans rapport avec un vrai réseau
IEEE = 0xF84477FFFEF8AF79


def build(aps, key=KEY, counter=1234):
    """Construit une trame MAC 802.15.4 contenant une trame NWK chiffrée (selon la norme Zigbee)."""
    src_raw = IEEE.to_bytes(8, "little")
    hdr = struct.pack("<HHHBB", 0x0208, 0x0000, 0x4002, 30, 5) + bytes([0x28]) + struct.pack("<I", counter) + src_raw + bytes([0])
    aad = bytearray(hdr)
    aad[8] = 0x2D  # niveau de sécurité 5 dans les données authentifiées
    nonce = src_raw + struct.pack("<I", counter) + bytes([0x2D])
    enc = AESCCM(key, tag_length=4).encrypt(nonce, aps, bytes(aad))
    mac = struct.pack("<HBHHH", 0x8861, 0x11, 0x9FB5, 0x0000, 0x4002)
    return Z.with_fcs(mac + hdr + enc)


def aps_zcl(cluster, zcl):
    return bytes([0x40, 1]) + struct.pack("<HH", cluster, 0x0104) + bytes([1, 7]) + zcl


def test_rapport_de_temperature_dechiffre():
    zcl = bytes([0x18, 9, 0x0A]) + struct.pack("<HBh", 0x0000, 0x29, 2134)
    r = ZS.decode_frame(build(aps_zcl(0x0402, zcl)), KEY, {f"0x{IEEE:016x}": "Bathroom air quality"})
    assert r["decrypted"]
    assert r["sender_name"] == "Bathroom air quality"
    assert r["aps"]["cluster_name"] == "Température"
    assert r["aps"]["zcl"]["values"] == ["Température = 21.34 °C"]
    assert "Rapport d'attributs" in ZS.summarize(r)


def test_commande_allumer():
    r = ZS.decode_frame(build(aps_zcl(0x0006, bytes([0x11, 3, 0x01]))), KEY)
    assert r["aps"]["zcl"]["command"] == "Allumer"


def test_mauvaise_cle_refusee_par_le_mic():
    r = ZS.decode_frame(build(aps_zcl(0x0006, bytes([0x11, 3, 0x01]))), bytes(16))
    assert not r["decrypted"] and "MIC" in r["error"]


def test_cle_lue_dans_l_environnement(monkeypatch):
    monkeypatch.setenv("ZIGBEE_NETWORK_KEY", KEY.hex())
    assert ZS.load_key() == KEY
