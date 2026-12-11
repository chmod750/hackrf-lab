"""Dissection champ par champ : champs contigus qui couvrent toute la trame, valeurs lues correctes."""
import pytest

from hackrf_lab import dissect, zigbee


def check_cover(blocks):
    for b in blocks:
        pos = [f for f in b["fields"] if f["b"] is not None]
        cur = 0
        for f in pos:
            assert f["b"] == cur, (b["title"], f["name"])
            cur += f["n"]
        assert cur == b["nbits"]
        assert sum(b["stats"].values()) == b["nbits"]
        assert all(f["cert"] in dissect.CERTS for f in b["fields"])


def field(blocks, name, k=0):
    return [f for b in blocks for f in b["fields"] if f["name"] == name][k]


def test_lorawan_descendant_avec_commande_mac():
    # Unconfirmed Data Down, DevAddr 1E289A2B, ADR + 5 octets de FOpts (LinkADRReq), FCnt 1359, sans FPort
    frame = bytes.fromhex("60" "2b9a281e" "85" "4f05" "0351070001" "deadbeef")
    bl = dissect.lora(dict(header_ok=True, length=len(frame), cr=1, has_crc=False, payload=frame.hex()), 0x34, "LoRaWAN")
    check_cover(bl)
    assert field(bl, "DevAddr")["value"] == "1E289A2B"
    assert field(bl, "FCnt")["value"] == "1359"
    assert field(bl, "FOptsLen")["value"] == "5"
    assert field(bl, "commande MAC : LinkADRReq")["raw"] == "03"
    p = field(bl, "paramètres LinkADRReq")["value"]
    assert "DR5 (SF7 / 125 kHz)" in p and "canaux 0,1,2" in p and "1 émission" in p
    assert field(bl, "MIC")["raw"] == "de ad be ef"
    assert bl[0]["stats"]["inconnu"] == 0


def test_lorawan_montant_chiffre_et_join_request():
    up = bytes.fromhex("40" "2b9a281e" "00" "0100" "02" "112233" "01020304")
    bl = dissect.lora(dict(header_ok=True, payload=up.hex()), 0x34)
    check_cover(bl)
    assert field(bl, "FPort")["value"] == "2"
    assert field(bl, "FRMPayload")["cert"] == "chiffré"
    jr = bytes([0]) + bytes(range(1, 23))
    bl = dissect.lora(dict(header_ok=True, payload=jr.hex()), 0x34)
    check_cover(bl)
    assert field(bl, "DevEUI")["value"] == bytes(range(9, 17))[::-1].hex().upper()


def test_lora_prive_et_tronque():
    bl = dissect.lora(dict(header_ok=True, payload="0200aabb", truncated=False), 0x12, "privé")
    check_cover(bl)
    assert field(bl, "données")["cert"] == "inconnu"
    bl = dissect.lora(dict(header_ok=True, length=18, payload="", truncated=True), 0x34)
    assert field(bl, "Données")["value"] == "salve tronquée"


@pytest.mark.parametrize("hexmsg,name,value", [
    ("8D4840D6202CC371C32CE0576098", "Adresse OACI", "4840D6"),
    ("8D40621D58C382D690C8AC2863A7", "Altitude", "38000 ft"),
])
def test_adsb_messages_de_reference(hexmsg, name, value):
    bl = dissect.adsb_msg(bytes.fromhex(hexmsg))
    check_cover(bl)
    assert field(bl, name)["value"] == value
    assert bl[0]["stats"]["norme"] == 112


def test_adsb_indicatif_caractere_par_caractere():
    bl = dissect.adsb_msg(bytes.fromhex("8D4840D6202CC371C32CE0576098"))
    chars = "".join(field(bl, f"Caractère {k}")["value"] for k in range(1, 9))
    assert chars.replace("␣", "") == "KLM1023"


def test_zigbee_rapport_de_temperature_en_clair():
    mac = bytes.fromhex("6188" "01" "b59f" "0000" "0240")
    nwk = bytes.fromhex("0800" "0000" "0240" "1e" "05")
    aps = bytes.fromhex("00" "01" "0204" "0401" "01" "10")
    zcl = bytes.fromhex("18" "07" "0a" "0000" "29" "6608")   # 0x0866 = 2150 → 21,5 °C
    psdu = zigbee.with_fcs(mac + nwk + aps + zcl)
    bl = dissect.zigbee(psdu, True, names={0x4002: "Capteur"})
    check_cover(bl)
    assert field(bl, "NWK : source")["value"] == "0x4002 Capteur"
    assert field(bl, "APS : cluster")["value"] == "0x0402 Température"
    assert field(bl, "ZCL : commande")["value"] == "0x0A = Rapport d'attributs"
    assert field(bl, "ZCL : valeur (Température)")["value"] == "21.5 °C"
    assert "✓" in field(bl, "FCS (CRC-16)")["value"]
    assert bl[0]["stats"]["inconnu"] == 0


def test_zigbee_trame_chiffree_et_contenu_dechiffre():
    mac = bytes.fromhex("6188" "88" "b59f" "0240" "0000")
    nwk = bytes.fromhex("4802" "0240" "0000" "0f" "15" "28" "e5f75a00" "d540d432004b1200" "00")
    enc, mic = bytes(11), bytes.fromhex("683808f0")
    psdu = zigbee.with_fcs(mac + nwk + enc + mic)
    app = dict(decrypted=True, clear_hex="00 00 02 00 00 00 dc b6 02 40")
    bl = dissect.zigbee(psdu, True, app)
    check_cover(bl)
    assert field(bl, "Sécurité : compteur de trames")["value"] == str(0x005AF7E5)
    assert field(bl, "Charge chiffrée (APS + ZCL)")["cert"] == "chiffré"
    assert len(bl) == 2 and field(bl, "APS : profil")["value"] == "0x0000 ZDO"
    assert field(bl, "ZDO : paramètres")["value"] == "Demande du descripteur de nœud"


X3D = bytes.fromhex("02d32cfdbef110b172aa6e78acb7a77d19d3b72fa20360376d60bbe3cd35c6a9fa598d1618"
                    "5644905a14661" "6d9233680")


def test_delta_dore_commande_reelle():
    bl = dissect.x3d(X3D)
    check_cover(bl)
    assert bl[0]["nbits"] == 37 * 8   # le bruit après la trame est retiré
    assert field(bl, "Compteur")["value"] == str((0x10 ^ 0xF0) >> 1)
    assert "✓" in field(bl, "CRC-16")["value"]
    assert field(bl, "Commande")["value"] == "19 = descendre" and field(bl, "Commande")["cert"] == "déduit"
    assert field(bl, "Octets 32-33")["cert"] == "inconnu"
    bad = bytearray(X3D)
    bad[20] ^= 1
    assert "✗" in field(dissect.x3d(bytes(bad)), "CRC-16")["value"]


def test_delta_dore_erreurs_de_synchro_et_type_voisin():
    d = bytearray(bytes.fromhex("04d32cfd9778") + bytes(42))
    bl = dissect.x3d(bytes(d))
    check_cover(bl)
    assert "2 bit(s) faux" in field(bl, "Synchro")["value"]
    assert "proche de d7 78" in field(bl, "Type de trame")["value"]


# Trames réelles de la Tydom (11/12) : commande B2 F1 (42 octets) et interrogation AE F1 (44 octets)
X3D_B2F1 = bytes.fromhex("02d32cfdb2f132b177a0af19aeb7a7394eae2330534368376d70bb91ed77c68bfa58a63019955b3cbbfaae5fd0a92bb5")
X3D_AEF1 = bytes.fromhex("02d32cfdaef146b177a0af19aeb7a7395c8823645d4368376d5ebb61ed17c68bfa58a630199593f6926e74cf2c55ab4f")


def test_delta_dore_commande_tydom_et_dernier_bit():
    bl = dissect.x3d(X3D_B2F1)
    check_cover(bl)
    assert bl[0]["nbits"] == 42 * 8
    assert "Tydom" in field(bl, "Type de trame")["value"]
    assert "✓" in field(bl, "CRC-16")["value"]
    assert dissect.x3d_crc_ok(X3D_AEF1)
    # le dernier bit de la trame (mal reçu à la coupure) est ignoré, pas les autres
    for frame, L in ((X3D_B2F1, 42), (X3D_AEF1, 44)):
        d = bytearray(frame[:L])
        d[-1] ^= 1
        assert dissect.x3d_crc_ok(bytes(d))
        d[-1] ^= 2
        assert not dissect.x3d_crc_ok(bytes(d))
    d = bytearray(X3D[:37])
    d[35] ^= 1                          # en 37 octets, le CRC n'est pas en fin de trame : tous ses bits comptent
    assert not dissect.x3d_crc_ok(bytes(d))
