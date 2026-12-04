"""Déchiffrement de la couche réseau Zigbee (NWK) et décodage APS / ZCL.

Usage légitime : déchiffrer SON PROPRE réseau, avec sa clé (Zigbee2MQTT : advanced.network_key).
La clé est lue dans la variable d'environnement ZIGBEE_NETWORK_KEY (fichier .env, jamais partagé).

Rappels de la norme Zigbee (sécurité NWK) :
- en-tête NWK, puis en-tête auxiliaire de sécurité : contrôle (1), compteur de trame (4),
  adresse source étendue (8, si « extended nonce »), numéro de clé (1) ;
- chiffrement AES-128-CCM*, niveau 5 (chiffré + code d'intégrité MIC de 4 octets) ;
- le niveau transmis vaut 0 : on le remplace par 5 dans le nonce et les données authentifiées ;
- nonce = adresse source (8) + compteur (4) + contrôle de sécurité (1).
"""
import json
import os
import struct
from pathlib import Path

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESCCM
except ImportError:  # pragma: no cover
    AESCCM = None

ROOT = Path(__file__).resolve().parent.parent


def load_key():
    hexkey = os.environ.get("ZIGBEE_NETWORK_KEY", "").strip().replace(" ", "").replace(":", "")
    if not hexkey:
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text().splitlines():
                if line.startswith("ZIGBEE_NETWORK_KEY="):
                    hexkey = line.split("=", 1)[1].strip()
    try:
        k = bytes.fromhex(hexkey)
        return k if len(k) == 16 else None
    except ValueError:
        return None


def load_devices():
    p = ROOT / "zigbee_devices.json"
    try:
        d = json.loads(p.read_text())
        return {k.lower(): v for k, v in d.items() if not k.startswith("_")}
    except Exception:
        return {}


# ------------------------------------------------------------------ NWK
def parse_nwk(p):
    """Découpe l'en-tête NWK. Renvoie un dict, avec 'hdr_len' et 'aux' si la trame est sécurisée."""
    if len(p) < 8:
        return None
    fc = p[0] | p[1] << 8
    out = dict(fc=fc, type=fc & 3, version=(fc >> 2) & 0xF, security=bool(fc & 0x0200),
               dst=p[2] | p[3] << 8, src=p[4] | p[5] << 8, radius=p[6], seq=p[7])
    i = 8
    if fc & 0x0800:  # adresse IEEE de destination
        out["dst_ieee"] = p[i : i + 8][::-1].hex()
        i += 8
    if fc & 0x1000:  # adresse IEEE source
        out["src_ieee"] = p[i : i + 8][::-1].hex()
        i += 8
    if fc & 0x0100:  # contrôle multicast
        i += 1
    if fc & 0x0400:  # sous-trame de routage par la source
        n = p[i]
        i += 2 + 2 * n
    if out["security"]:
        a = i
        sc = p[i]
        i += 1
        fcnt = struct.unpack_from("<I", p, i)[0]
        i += 4
        aux = dict(sec_ctrl=sc, frame_counter=fcnt, key_id=(sc >> 3) & 3, ext_nonce=bool(sc & 0x20), offset=a)
        if aux["ext_nonce"]:
            aux["src_addr_raw"] = bytes(p[i : i + 8])
            aux["src_ieee"] = p[i : i + 8][::-1].hex()
            i += 8
        if aux["key_id"] == 1:
            aux["key_seq"] = p[i]
            i += 1
        out["aux"] = aux
    out["hdr_len"] = i
    return out


def decrypt_nwk(nwk_payload, key, src_ieee_raw=None):
    """Déchiffre la charge utile NWK (MAC retirée, FCS retiré). Renvoie (nwk, clair) ou (nwk, None)."""
    n = parse_nwk(nwk_payload)
    if not n or not n["security"] or AESCCM is None:
        return n, None
    aux = n["aux"]
    src = aux.get("src_addr_raw") or src_ieee_raw
    if src is None:
        n["error"] = "adresse source étendue inconnue (nonce incomplet)"
        return n, None
    hdr = bytearray(nwk_payload[: n["hdr_len"]])
    sc5 = (aux["sec_ctrl"] & ~0x07) | 0x05  # niveau de sécurité 5 : ENC-MIC-32
    hdr[aux["offset"]] = sc5
    nonce = bytes(src) + struct.pack("<I", aux["frame_counter"]) + bytes([sc5])
    body = bytes(nwk_payload[n["hdr_len"] :])
    if len(body) < 4:
        return n, None
    try:
        clear = AESCCM(key, tag_length=4).decrypt(nonce, body, bytes(hdr))
        return n, clear
    except Exception:
        n["error"] = "MIC invalide (mauvaise clé ou trame abîmée)"
        return n, None


# ------------------------------------------------------------------ APS / ZCL
PROFILES = {0x0104: "Home Automation", 0x0000: "ZDO", 0xC05E: "ZLL", 0xA1E0: "Green Power"}
CLUSTERS = {
    0x0000: "Basic", 0x0001: "Alimentation", 0x0003: "Identify", 0x0004: "Groupes", 0x0005: "Scènes",
    0x0006: "Marche/arrêt", 0x0008: "Niveau", 0x000A: "Heure", 0x0019: "Mise à jour (OTA)",
    0x0020: "Poll control", 0x0102: "Volet roulant", 0x0300: "Couleur", 0x0400: "Luminosité",
    0x0402: "Température", 0x0403: "Pression", 0x0405: "Humidité", 0x0406: "Présence",
    0x040D: "CO2", 0x042A: "PM2.5", 0x042E: "COV", 0x0500: "Zone IAS", 0x0702: "Compteur d'énergie",
    0x0B04: "Mesures électriques", 0x0B05: "Diagnostics", 0x1000: "Touchlink", 0xEF00: "Tuya (privé)",
    0xE000: "Tuya (privé)", 0xE001: "Tuya (privé)", 0xFC11: "Fabricant (privé)",
}
ZDO_CMDS = {0x0002: "Demande du descripteur de nœud", 0x8002: "Réponse descripteur de nœud",
            0x0004: "Demande du descripteur simple (clusters)", 0x8004: "Réponse descripteur simple",
            0x0021: "Demande de liaison (bind)", 0x8021: "Réponse liaison (bind)",
            0x0000: "Demande d'adresse réseau", 0x0001: "Demande d'adresse IEEE", 0x0005: "Demande des points d'accès",
            0x0013: "Annonce d'appareil", 0x0031: "Demande de table de voisins (LQI)", 0x0032: "Demande de table de routage",
            0x8031: "Réponse table de voisins (LQI)", 0x8032: "Réponse table de routage", 0x0038: "Mise à jour réseau",
            0x8000: "Réponse adresse réseau", 0x8001: "Réponse adresse IEEE", 0x8005: "Réponse points d'accès"}
GLOBAL = {0x00: "Lire attributs", 0x01: "Réponse lecture", 0x02: "Écrire attributs", 0x04: "Réponse écriture",
          0x06: "Configurer les rapports", 0x07: "Réponse configuration", 0x0A: "Rapport d'attributs",
          0x0B: "Réponse par défaut", 0x0C: "Découvrir attributs", 0x0D: "Réponse découverte"}
CLUSTER_CMDS = {0x0006: {0: "Éteindre", 1: "Allumer", 2: "Basculer"},
                0x0008: {0: "Aller au niveau", 1: "Varier", 2: "Pas", 3: "Stop", 4: "Aller au niveau (on/off)"},
                0x0102: {0: "Monter / ouvrir", 1: "Descendre / fermer", 2: "Stop", 5: "Aller à la position (%)"}}
ATTRS = {  # (cluster, attribut) -> (nom, échelle, unité)
    (0x0001, 0x0020): ("Tension pile", 0.1, "V"), (0x0001, 0x0021): ("Charge pile", 0.5, "%"),
    (0x0006, 0x0000): ("État", None, ""), (0x0008, 0x0000): ("Niveau", 1, ""),
    (0x0102, 0x0008): ("Position", 1, "%"),
    (0x0402, 0x0000): ("Température", 0.01, "°C"), (0x0405, 0x0000): ("Humidité", 0.01, "%"),
    (0x0403, 0x0000): ("Pression", 1, "hPa"), (0x040D, 0x0000): ("CO2", 1e6, "ppm"),
    (0x042A, 0x0000): ("PM2.5", 1, "µg/m³"), (0x042E, 0x0000): ("COV", 1, ""),
    (0x0702, 0x0000): ("Énergie cumulée", None, ""), (0x0B04, 0x0505): ("Tension", 1, "V"),
    (0x0B04, 0x0508): ("Courant", 0.001, "A"), (0x0B04, 0x050B): ("Puissance", 1, "W"),
    (0x0000, 0x0004): ("Fabricant", None, ""), (0x0000, 0x0005): ("Modèle", None, ""),
    (0x0000, 0x0000): ("Version ZCL", None, ""), (0x0000, 0x0001): ("Version application", None, ""),
    (0x0000, 0x0002): ("Version de la pile", None, ""), (0x0000, 0x0003): ("Version matérielle", None, ""),
    (0x0000, 0x0006): ("Date du logiciel", None, ""), (0x0000, 0x0007): ("Alimentation", None, ""),
    (0x0000, 0x4000): ("Version du logiciel", None, ""),
}
TYPE_SIZE = {0x10: 1, 0x18: 1, 0x19: 2, 0x20: 1, 0x21: 2, 0x22: 3, 0x23: 4, 0x24: 5, 0x25: 6, 0x26: 7, 0x27: 8,
             0x28: 1, 0x29: 2, 0x2A: 3, 0x2B: 4, 0x30: 1, 0x31: 2, 0x39: 4, 0x3A: 8, 0xE2: 4, 0xF0: 8}


def _value(t, b):
    if t in (0x42, 0x41):  # chaîne
        n = b[0]
        return b[1 : 1 + n].decode(errors="replace"), 1 + n
    sz = TYPE_SIZE.get(t)
    if sz is None or len(b) < sz:
        return None, len(b)
    raw = b[:sz]
    if t == 0x39:
        return struct.unpack("<f", raw)[0], sz
    if t == 0x3A:
        return struct.unpack("<d", raw)[0], sz
    signed = 0x28 <= t <= 0x2F
    return int.from_bytes(raw, "little", signed=signed), sz


def parse_zcl(cluster, b):
    if len(b) < 3:
        return dict(error="ZCL trop court")
    fc = b[0]
    ftype, manuf, to_client = fc & 3, bool(fc & 4), bool(fc & 8)
    i = 1
    out = dict(direction="appareil → contrôleur" if to_client else "contrôleur → appareil")
    if manuf:
        out["manufacturer"] = f"0x{b[1] | b[2] << 8:04X}"
        i += 2
    out["zcl_seq"] = b[i]
    cmd = b[i + 1]
    i += 2
    pl = b[i:]
    if ftype == 0:
        out["command"] = GLOBAL.get(cmd, f"commande globale 0x{cmd:02X}")
        if cmd in (0x0A, 0x01):  # rapport / réponse de lecture
            vals, j = [], 0
            while j + 3 <= len(pl):
                attr = pl[j] | pl[j + 1] << 8
                j += 2
                if cmd == 0x01:
                    status = pl[j]
                    j += 1
                    if status != 0:
                        continue
                t = pl[j]
                j += 1
                v, n = _value(t, pl[j:])
                j += n
                name, scale, unit = ATTRS.get((cluster, attr), (f"attribut 0x{attr:04X}", None, ""))
                if isinstance(v, (int, float)) and scale:
                    v = round(v * scale, 3)
                if (cluster, attr) == (0x0006, 0x0000) and isinstance(v, int):
                    v = "allumé" if v else "éteint"
                if (cluster, attr) == (0x0000, 0x0007) and isinstance(v, int):
                    v = {0: "inconnue", 1: "secteur", 3: "pile", 4: "courant continu"}.get(v & 0x7F, v)
                vals.append(f"{name} = {v}{(' ' + unit) if unit else ''}")
            out["values"] = vals
        elif cmd == 0x0B and len(pl) >= 2:
            out["values"] = [f"réponse à la commande 0x{pl[0]:02X}, statut {'OK' if pl[1] == 0 else hex(pl[1])}"]
    else:
        out["command"] = CLUSTER_CMDS.get(cluster, {}).get(cmd, f"commande 0x{cmd:02X}")
        if cluster == 0xEF00 and len(pl) >= 6:  # Tuya : points de données
            vals, j = [], 2
            while j + 4 <= len(pl):
                dp, dtype, ln = pl[j], pl[j + 1], pl[j + 2] << 8 | pl[j + 3]
                raw = pl[j + 4 : j + 4 + ln]
                v = int.from_bytes(raw, "big") if dtype in (1, 2, 4) else raw.hex()
                vals.append(f"point Tuya {dp} = {v}")
                j += 4 + ln
            out["values"] = vals
        elif pl:
            out["values"] = [f"paramètres {pl.hex(' ')}"]
    return out


def parse_aps(b):
    if not b:
        return None
    fc = b[0]
    ftype, mode = fc & 3, (fc >> 2) & 3
    out = dict(type={0: "données", 1: "commande APS", 2: "accusé APS", 3: "inter-PAN"}[ftype],
               delivery={0: "unicast", 2: "diffusion", 3: "groupe"}.get(mode, "?"),
               aps_security=bool(fc & 0x20), ack_request=bool(fc & 0x40))
    i = 1
    if ftype in (0, 2) and not (ftype == 2 and fc & 0x10):
        if mode == 3:
            out["group"] = f"0x{b[i] | b[i + 1] << 8:04X}"
            i += 2
        else:
            out["dst_ep"] = b[i]
            i += 1
        cl = b[i] | b[i + 1] << 8
        pr = b[i + 2] | b[i + 3] << 8
        out.update(cluster=cl, cluster_name=CLUSTERS.get(cl, f"0x{cl:04X}"), profile=PROFILES.get(pr, f"0x{pr:04X}"),
                   src_ep=b[i + 4])
        i += 5
    if len(b) > i:
        out["aps_counter"] = b[i]
        i += 1
    if fc & 0x80 and len(b) > i:  # en-tête étendu (fragmentation)
        i += 1
    payload = b[i:]
    if out["aps_security"]:
        out["note"] = "chiffré au niveau APS (clé de lien), non déchiffré"
    elif ftype == 0 and out.get("profile") == "ZDO":
        out["zdo"] = ZDO_CMDS.get(out["cluster"], f"ZDO 0x{out['cluster']:04X}")
    elif ftype == 0 and "cluster" in out:
        out["zcl"] = parse_zcl(out["cluster"], payload)
    out["payload_hex"] = payload.hex(" ")
    return out


def decode_frame(psdu, key, devices=None, ieee_by_short=None):
    """Déchiffre une trame MAC 802.15.4 complète (FCS inclus). Renvoie un dict ou None."""
    if len(psdu) < 12 or (psdu[0] & 7) != 1 or psdu[0] & 0x08:
        return None
    fc = psdu[0] | psdu[1] << 8
    dmode, smode, panc = (fc >> 10) & 3, (fc >> 14) & 3, bool(fc & 64)
    i = 3
    if dmode:
        i += 2 + (2 if dmode == 2 else 8)
    if smode:
        if not panc or not dmode:
            i += 2
        i += 2 if smode == 2 else 8
    nwk_bytes = psdu[i:-2]
    if not nwk_bytes or 0x60 <= nwk_bytes[0] <= 0x7F:  # 6LoWPAN (Thread) : pas du Zigbee
        return None
    n, clear = decrypt_nwk(nwk_bytes, key)
    if n is None:
        return None
    devices = devices or {}
    res = dict(nwk_src=f"0x{n['src']:04X}", nwk_dst=f"0x{n['dst']:04X}", nwk_seq=n["seq"],
               frame_counter=n.get("aux", {}).get("frame_counter"))
    ieee = n.get("aux", {}).get("src_ieee") or n.get("src_ieee")
    if ieee:
        res["sender_ieee"] = "0x" + ieee
        res["sender_name"] = devices.get("0x" + ieee, "coordinateur" if n["src"] == 0 else None)
        if ieee_by_short is not None:
            ieee_by_short[n["src"]] = "0x" + ieee
    if clear is None:
        res["decrypted"] = False
        res["error"] = n.get("error", "non chiffré" if not n["security"] else "échec")
        return res
    res["decrypted"] = True
    if n["type"] == 1:
        res["nwk_command"] = f"commande NWK 0x{clear[0]:02X}" if clear else "commande NWK"
        res["nwk_command"] = {0x01: "Demande de route", 0x02: "Réponse de route", 0x08: "État des liens (link status)",
                              0x04: "Départ du réseau", 0x06: "Demande de rejoindre", 0x07: "Réponse rejoindre"}.get(
                                  clear[0], res["nwk_command"]) if clear else res["nwk_command"]
    else:
        res["aps"] = parse_aps(clear)
    res["clear_hex"] = clear.hex(" ")
    return res


def summarize(r):
    """Résumé lisible d'une trame déchiffrée (une ligne)."""
    if not r:
        return None
    if not r.get("decrypted"):
        return "🔒 " + r.get("error", "non déchiffré")
    if r.get("nwk_command"):
        return r["nwk_command"]
    a = r.get("aps") or {}
    if a.get("type") != "données":
        return a.get("type", "?").capitalize()
    if a.get("zdo"):
        return a["zdo"]
    if a.get("note"):
        return a["note"]
    z = a.get("zcl") or {}
    txt = f"{a.get('cluster_name')} : {z.get('command', '?')}"
    if z.get("values"):
        txt += " → " + ", ".join(z["values"])
    return txt


class Decryptor:
    """Déchiffre les trames d'une analyse (garde la correspondance adresse courte → adresse IEEE)."""

    def __init__(self):
        self.key = load_key()
        self.devices = load_devices()
        self.ieee = {}
        self.ok = self.fail = 0

    def __bool__(self):
        return self.key is not None and AESCCM is not None

    def name_of(self, short_hex):
        ieee = self.ieee.get(int(short_hex, 16)) if short_hex else None
        if short_hex == "0x0000":
            return "coordinateur"
        return self.devices.get(ieee, ieee) if ieee else None

    def frame(self, psdu):
        r = decode_frame(psdu, self.key, self.devices, self.ieee)
        if r is None:
            return None
        if r.get("decrypted"):
            self.ok += 1
        else:
            self.fail += 1
        return dict(text=summarize(r), decrypted=r.get("decrypted", False), sender=r.get("sender_name") or r.get("sender_ieee"),
                    nwk_src=r.get("nwk_src"), nwk_dst=r.get("nwk_dst"), frame_counter=r.get("frame_counter"),
                    clear_hex=r.get("clear_hex"), nwk_command=r.get("nwk_command"))
