"""Dissection champ par champ des trames décodées (LoRa/LoRaWAN, Zigbee, ADS-B, Delta Dore X3D).

Chaque trame devient une liste de blocs {title, nbits, fields, stats}. Un champ :
  b, n    : position et longueur en bits (bit 0 = bit de poids fort du 1er octet), ou None hors des octets
  raw     : octets en hexadécimal (champ aligné sur l'octet) ou bits
  name    : nom du champ ; value : valeur lue ; info : explication
  cert    : « norme » (spécification publiée), « déduit » (nos observations répétées), « hypothèse »,
            « inconnu », « chiffré » (illisible sans la clé)
Les trous entre champs sont comblés automatiquement (« inconnu », ou « norme » pour un protocole entièrement
documenté), si bien que la bande d'octets montre d'un coup d'œil ce qu'on comprend et ce qu'on ignore.
"""
from . import adsb
from .zigbee_sec import ATTRS, CLUSTERS, GLOBAL, CLUSTER_CMDS, PROFILES, ZDO_CMDS, _value

CERTS = ("norme", "déduit", "hypothèse", "inconnu", "chiffré")


def F(b, n, name, value="", info="", cert="norme"):
    return dict(b=b, n=n, name=name, value="" if value is None else str(value), info=info, cert=cert)


def _bits(data, b, n):
    v = int.from_bytes(data, "big")
    return (v >> (len(data) * 8 - b - n)) & ((1 << n) - 1)


def block(title, data, fields, gap_cert="inconnu", gap_name="non interprété", extra=None):
    """Trie les champs, comble les trous, calcule le brut et la part de chaque certitude."""
    data = bytes(data)
    nb = len(data) * 8
    pos = sorted((f for f in fields if f["b"] is not None and f["n"] > 0 and f["b"] < nb), key=lambda f: f["b"])
    out, cur = [], 0
    for f in pos:
        if f["b"] < cur:          # chevauchement : on garde le premier
            continue
        if f["b"] > cur:
            out.append(F(cur, f["b"] - cur, gap_name, cert=gap_cert))
        f["n"] = min(f["n"], nb - f["b"])
        out.append(f)
        cur = f["b"] + f["n"]
    if cur < nb:
        out.append(F(cur, nb - cur, gap_name, cert=gap_cert))
    stats = {c: 0 for c in CERTS}
    for f in out:
        if f["b"] % 8 == 0 and f["n"] % 8 == 0:
            f["raw"] = data[f["b"] // 8:(f["b"] + f["n"]) // 8].hex(" ")
        else:
            f["raw"] = format(_bits(data, f["b"], f["n"]), f"0{f['n']}b")
        stats[f["cert"]] = stats.get(f["cert"], 0) + f["n"]
    extra = [dict(f, raw="") for f in (extra or [])]
    return dict(title=title, nbits=nb, fields=extra + out, stats=stats)


def crc16(data, init=0, poly=0x1021):
    """CRC-16 sans réflexion (même calcul que packets.crc16, copié pour éviter une importation circulaire)."""
    r = init
    for b in data:
        r ^= b << 8
        for _ in range(8):
            r = ((r << 1) ^ poly) & 0xFFFF if r & 0x8000 else (r << 1) & 0xFFFF
    return r


def _le(data, a, n):
    return int.from_bytes(data[a:a + n], "little")


def _flags(names, v, width):
    """Bits nommés (poids fort d'abord) d'un octet → texte « ADR, ACK »."""
    return ", ".join(nm for i, nm in enumerate(names) if nm and (v >> (width - 1 - i)) & 1) or "aucun"


# ================================================================ LoRa / LoRaWAN
EU868_DR = {0: "SF12 / 125 kHz", 1: "SF11 / 125 kHz", 2: "SF10 / 125 kHz", 3: "SF9 / 125 kHz", 4: "SF8 / 125 kHz",
            5: "SF7 / 125 kHz", 6: "SF7 / 250 kHz", 7: "FSK 50 kbit/s"}
# CID → (nom, longueur) ; dans le sens descendant (réseau → objet) et montant (objet → réseau). LoRaWAN 1.0.x
MAC_DOWN = {0x02: ("LinkCheckAns", 2), 0x03: ("LinkADRReq", 4), 0x04: ("DutyCycleReq", 1), 0x05: ("RXParamSetupReq", 4),
            0x06: ("DevStatusReq", 0), 0x07: ("NewChannelReq", 5), 0x08: ("RXTimingSetupReq", 1),
            0x09: ("TxParamSetupReq", 1), 0x0A: ("DlChannelReq", 4), 0x0D: ("DeviceTimeAns", 5)}
MAC_UP = {0x02: ("LinkCheckReq", 0), 0x03: ("LinkADRAns", 1), 0x04: ("DutyCycleAns", 0), 0x05: ("RXParamSetupAns", 1),
          0x06: ("DevStatusAns", 2), 0x07: ("NewChannelAns", 1), 0x08: ("RXTimingSetupAns", 0),
          0x09: ("TxParamSetupAns", 0), 0x0A: ("DlChannelAns", 1), 0x0D: ("DeviceTimeReq", 0)}
MAC_INFO = {
    "LinkCheckAns": "réponse au test de liaison : marge (dB au-dessus de la sensibilité) et nombre de passerelles",
    "LinkADRReq": "le réseau impose débit, puissance et canaux (débit adaptatif, ADR)",
    "DutyCycleReq": "limite du rapport cyclique d'émission", "RXParamSetupReq": "réglage des fenêtres de réception",
    "DevStatusReq": "le réseau demande l'état de l'objet (pile, marge radio)",
    "NewChannelReq": "ajout ou modification d'un canal", "RXTimingSetupReq": "délai avant la 1re fenêtre de réception",
    "TxParamSetupReq": "temps d'occupation et puissance max", "DlChannelReq": "fréquence descendante d'un canal",
    "DeviceTimeAns": "heure du réseau (secondes GPS)", "LinkCheckReq": "l'objet demande un test de liaison",
    "LinkADRAns": "l'objet accepte ou refuse le réglage ADR", "DutyCycleAns": "accusé du rapport cyclique",
    "RXParamSetupAns": "accusé du réglage de réception", "DevStatusAns": "état de l'objet : pile et marge radio",
    "NewChannelAns": "accusé de canal", "RXTimingSetupAns": "accusé du délai", "TxParamSetupAns": "accusé",
    "DlChannelAns": "accusé de fréquence descendante", "DeviceTimeReq": "l'objet demande l'heure",
}


def _mac_params(name, p):
    """Valeur lisible des paramètres d'une commande MAC (octets p)."""
    if name == "LinkADRReq":
        dr, pw = p[0] >> 4, p[0] & 0xF
        mask = _le(p, 1, 2)
        red = p[3]
        chans = [str(i) for i in range(16) if mask >> i & 1]
        return (f"débit DR{dr} ({EU868_DR.get(dr, '?')}), puissance n°{pw} (max − {2 * pw} dB), "
                f"canaux {','.join(chans) or 'aucun'}, ChMaskCntl {red >> 4 & 7}, {red & 0xF or 1} émission(s)")
    if name == "LinkADRAns":
        return _flags([None, None, None, None, None, "puissance OK", "débit OK", "canaux OK"], p[0], 8)
    if name == "DevStatusAns":
        bat = {0: "alimentation externe", 255: "inconnue"}.get(p[0], f"{round(p[0] / 254 * 100)} %")
        m = p[1] & 0x3F
        m = m - 64 if m & 0x20 else m
        return f"pile {bat}, marge {m} dB"
    if name == "LinkCheckAns":
        return f"marge {p[0]} dB, {p[1]} passerelle(s)"
    if name == "DutyCycleReq":
        return f"au plus 1/{2 ** (p[0] & 0xF)} du temps"
    if name in ("RXParamSetupReq", "NewChannelReq", "DlChannelReq"):
        i = 1
        txt = ""
        if name == "RXParamSetupReq":
            txt = f"décalage RX1 {p[0] >> 4 & 7}, RX2 en DR{p[0] & 0xF} ({EU868_DR.get(p[0] & 0xF, '?')}), "
        else:
            txt = f"canal {p[0]}, "
        f = _le(p, i, 3) * 100
        txt += f"{f / 1e6:.3f} MHz"
        if name == "NewChannelReq":
            txt += f", DR{p[4] & 0xF} à DR{p[4] >> 4}"
        return txt
    if name == "RXTimingSetupReq":
        return f"{(p[0] & 0xF) or 1} s"
    if name == "DeviceTimeAns":
        return f"{_le(p, 0, 4)} s GPS + {p[4]}/256 s"
    if name in ("RXParamSetupAns", "NewChannelAns", "DlChannelAns"):
        return f"statut {p[0]:08b}"
    return p.hex(" ") if p else ""


def _mac_commands(data, start, end, down, encrypted_hint=""):
    """Champs des commandes MAC entre les octets start et end."""
    table = MAC_DOWN if down else MAC_UP
    out, i = [], start
    while i < end:
        cid = data[i]
        if cid not in table:
            out.append(F(i * 8, (end - i) * 8, "commandes MAC (non reconnues)", info="identifiant de commande inconnu : "
                         "suite non interprétée" + encrypted_hint, cert="inconnu"))
            break
        name, ln = table[cid]
        p = data[i + 1:i + 1 + ln]
        out.append(F(i * 8, 8, f"commande MAC : {name}", f"CID 0x{cid:02X}", MAC_INFO.get(name, "")))
        if ln:
            out.append(F((i + 1) * 8, min(ln, end - i - 1) * 8, f"paramètres {name}",
                         _mac_params(name, p) if len(p) == ln else "tronqué"))
        i += 1 + ln
    return out


def lorawan_fields(p):
    """Champs d'une trame PHY LoRaWAN (octets p)."""
    p = bytes(p)
    fs = []
    if not p:
        return fs
    mhdr = p[0]
    mtype, major = mhdr >> 5, mhdr & 3
    from .lorawan import MTYPES
    fs.append(F(0, 3, "MType (type de message)", f"{mtype} = {MTYPES[mtype]}",
                "les 3 bits de poids fort de l'en-tête MAC (MHDR)"))
    fs.append(F(3, 3, "RFU (réservé)", mhdr >> 2 & 7, "toujours 0 en LoRaWAN"))
    fs.append(F(6, 2, "Major (version)", major, "0 = LoRaWAN R1 ; autre valeur = pas du LoRaWAN"))
    if major != 0:
        fs.append(F(8, (len(p) - 1) * 8, "données d'un protocole privé", "",
                    "bits Major non nuls : protocole propriétaire sur la synchro publique 0x34, format inconnu",
                    "hypothèse"))
        return fs
    if mtype == 0 and len(p) == 23:
        fs += [F(8, 64, "JoinEUI (AppEUI)", p[8:0:-1].hex().upper(), "identifiant du serveur de rattachement (octets à l'envers)"),
               F(72, 64, "DevEUI", p[16:8:-1].hex().upper(), "identifiant unique de l'objet ; les 3 premiers octets désignent souvent le fabricant"),
               F(136, 16, "DevNonce", _le(p, 17, 2), "nombre à usage unique, contre le rejeu des demandes"),
               F(152, 32, "MIC", p[19:23].hex(), "code d'intégrité AES-CMAC avec la clé de l'objet : invérifiable sans elle")]
        return fs
    if mtype == 1:
        fs.append(F(8, (len(p) - 1) * 8, "Join Accept chiffré", f"{len(p) - 1} octets",
                    "AppNonce, NetID, DevAddr, réglages, (liste de canaux) et MIC, chiffrés avec la clé de l'objet", "chiffré"))
        return fs
    if mtype in (2, 3, 4, 5) and len(p) >= 12:
        down = mtype in (3, 5)
        da = _le(p, 1, 4)
        from .lorawan import NWKID
        nw = NWKID.get(da >> 25, "")
        fs.append(F(8, 32, "DevAddr", f"{da:08X}",
                    f"adresse de session de l'objet (octets à l'envers) ; NwkID = 7 bits de poids fort = 0x{da >> 25:02X}"
                    + (f" ({nw})" if nw else " (réseau non identifié)")))
        fc = p[5]
        fs.append(F(40, 1, "ADR", fc >> 7 & 1, "débit adaptatif : le réseau choisit débit et puissance"))
        if down:
            fs += [F(41, 1, "RFU", fc >> 6 & 1, "réservé"),
                   F(42, 1, "ACK", fc >> 5 & 1, "accusé de la dernière trame confirmée de l'objet"),
                   F(43, 1, "FPending", fc >> 4 & 1, "le réseau a encore des données en attente pour l'objet")]
        else:
            fs += [F(41, 1, "ADRACKReq", fc >> 6 & 1, "l'objet demande une réponse pour vérifier la liaison"),
                   F(42, 1, "ACK", fc >> 5 & 1, "accusé de la dernière trame confirmée du réseau"),
                   F(43, 1, "ClassB", fc >> 4 & 1, "l'objet écoute aussi aux instants de balise (classe B)")]
        nopt = fc & 0xF
        fs.append(F(44, 4, "FOptsLen", nopt, "longueur des commandes MAC glissées dans l'en-tête"))
        fs.append(F(48, 16, "FCnt", _le(p, 6, 2), "compteur de trames (16 bits de poids faible), un par sens ; "
                    "il ne recule jamais : sert contre le rejeu"))
        end_fopts = min(8 + nopt, len(p) - 4)
        if nopt:
            fs += _mac_commands(p, 8, end_fopts, down, " (en LoRaWAN 1.1, FOpts est chiffré)")
        rest = len(p) - 4 - end_fopts
        if rest > 0:
            port = p[end_fopts]
            fs.append(F(end_fopts * 8, 8, "FPort", port, "0 = commandes MAC dans les données ; 1-223 = application "
                        "(sens choisi par le fabricant) ; 224 = tests"))
            if rest > 1:
                fs.append(F((end_fopts + 1) * 8, (rest - 1) * 8, "FRMPayload",
                            f"{rest - 1} octets", ("commandes MAC chiffrées (clé réseau)" if port == 0 else
                                                   "données de l'application, chiffrées AES-128 (clé de l'application)"),
                            "chiffré"))
        fs.append(F((len(p) - 4) * 8, 32, "MIC", p[-4:].hex(), "code d'intégrité AES-CMAC (clé réseau) : invérifiable sans elle"))
    return fs


def lora(packet, sync=None, sync_name=""):
    """Blocs d'une salve LoRa : en-tête physique (hors octets) + données (LoRaWAN si synchro 0x34)."""
    pk = packet or {}
    extra = []
    if pk.get("header_ok") is not None:
        extra = [
            F(None, 0, "Synchro", f"0x{sync:02X} ({sync_name})" if sync is not None else "",
              "mot de synchro, codé dans 2 symboles après le préambule : sépare les réseaux (0x34 = LoRaWAN public)"),
            F(None, 0, "En-tête LoRa : somme de contrôle", "valide" if pk.get("header_ok") else "invalide",
              "l'en-tête explicite (8 symboles à SF−2 bits, CR 4/8) porte longueur, taux de codage et présence du CRC"),
        ]
        if pk.get("header_ok"):
            extra += [F(None, 0, "Longueur", f"{pk.get('length')} octets", "longueur des données"),
                      F(None, 0, "Taux de codage", f"CR 4/{4 + pk.get('cr', 0)}", "redondance Hamming des données"),
                      F(None, 0, "CRC des données", ("présent, " + ("correct" if pk.get("crc_ok") else "faux")) if pk.get("has_crc") else "absent",
                        "CRC-16 après les données : les objets LoRaWAN en mettent un, les passerelles (descendant) non")]
            if pk.get("truncated"):
                extra.append(F(None, 0, "Données", "salve tronquée", "la capture s'arrête avant la fin de la salve : données illisibles", "inconnu"))
            if pk.get("corrected"):
                extra.append(F(None, 0, "Correction", f"{pk['corrected']} bit(s) corrigé(s)", "par le code de Hamming", "déduit"))
    data = bytes.fromhex(pk.get("payload") or "")
    if not data:
        return [block("LoRa", b"", [], extra=extra)] if extra else []
    if sync == 0x34:
        return [block("LoRaWAN", data, lorawan_fields(data), extra=extra)]
    return [block(f"LoRa, synchro 0x{sync:02X}" if sync is not None else "LoRa", data,
                  [F(0, len(data) * 8, "données", f"{len(data)} octets",
                     "synchro non LoRaWAN : format propre au réseau (Meshtastic, MeshCore…), non interprété ici", "inconnu")],
                  extra=extra)]


# ================================================================ Zigbee / IEEE 802.15.4
MAC_FT = {0: "balise", 1: "données", 2: "accusé (ACK)", 3: "commande MAC"}
ADDR_MODE = {0: "aucune", 2: "courte (16 bits)", 3: "étendue (64 bits)"}
ZCL_TYPES = {0x10: "booléen", 0x18: "bitmap 8", 0x19: "bitmap 16", 0x20: "entier 8 bits", 0x21: "entier 16 bits",
             0x22: "entier 24 bits", 0x23: "entier 32 bits", 0x28: "entier signé 8 bits", 0x29: "entier signé 16 bits",
             0x2B: "entier signé 32 bits", 0x30: "énumération 8", 0x31: "énumération 16", 0x39: "réel 32 bits",
             0x41: "octets", 0x42: "chaîne", 0xE2: "heure UTC", 0xF0: "adresse IEEE"}


def _addr_txt(raw):
    return f"0x{int.from_bytes(raw, 'little'):04X}" if len(raw) == 2 else ":".join(f"{x:02X}" for x in reversed(raw))


def _nwk_fields(p, a, names):
    """En-tête NWK Zigbee à partir de l'octet a de p. → (champs, fin de l'en-tête, sécurisé)."""
    fs = []
    fc = _le(p, a, 2)
    t = fc & 3
    fs.append(F(a * 8, 16, "NWK : contrôle de trame",
                f"{({0: 'données', 1: 'commande NWK', 3: 'inter-PAN'}).get(t, t)}, version {fc >> 2 & 0xF}"
                + (", sécurisé" if fc & 0x0200 else "") + (", IEEE dest." if fc & 0x0800 else "")
                + (", IEEE source" if fc & 0x1000 else "") + (", routage par la source" if fc & 0x0400 else ""),
                "couche réseau Zigbee (16 bits, ordre petit-boutiste) : type, version 2 = Zigbee PRO, drapeaux"))
    dst, src = _le(p, a + 2, 2), _le(p, a + 4, 2)
    fs += [F((a + 2) * 8, 16, "NWK : destination", f"0x{dst:04X}" + (" (diffusion)" if dst >= 0xFFFC else "")
             + (" (coordinateur)" if dst == 0 else ""), "adresse réseau finale (peut passer par des routeurs)"),
           F((a + 4) * 8, 16, "NWK : source", f"0x{src:04X}" + (" " + names.get(src, "") if names.get(src) else ""),
             "adresse réseau de l'émetteur d'origine"),
           F((a + 6) * 8, 8, "NWK : rayon", p[a + 6], "nombre de sauts restants"),
           F((a + 7) * 8, 8, "NWK : numéro de séquence", p[a + 7], "")]
    i = a + 8
    if fc & 0x0800:
        fs.append(F(i * 8, 64, "NWK : IEEE destination", _addr_txt(p[i:i + 8]), "adresse matérielle"))
        i += 8
    if fc & 0x1000:
        fs.append(F(i * 8, 64, "NWK : IEEE source", _addr_txt(p[i:i + 8]), "adresse matérielle (unique, gravée en usine)"))
        i += 8
    if fc & 0x0100:
        fs.append(F(i * 8, 8, "NWK : contrôle multicast", p[i]))
        i += 1
    if fc & 0x0400 and i < len(p):
        n = p[i]
        fs.append(F(i * 8, (2 + 2 * n) * 8, "NWK : route imposée", f"{n} relais", "liste des routeurs à traverser"))
        i += 2 + 2 * n
    sec = bool(fc & 0x0200)
    if sec and i + 5 <= len(p):
        sc = p[i]
        key_id, ext = sc >> 3 & 3, bool(sc & 0x20)
        fs.append(F(i * 8, 8, "Sécurité : contrôle", f"clé {['de données', 'réseau', 'de transport', 'de chargement'][key_id]}"
                    + (", adresse source incluse" if ext else ""), "en-tête auxiliaire de sécurité (le niveau 5 y est mis à 0 à l'émission)"))
        fs.append(F((i + 1) * 8, 32, "Sécurité : compteur de trames", _le(p, i + 1, 4),
                    "augmente à chaque trame chiffrée de l'émetteur : sert au nonce et contre le rejeu"))
        i += 5
        if ext:
            fs.append(F(i * 8, 64, "Sécurité : adresse source", _addr_txt(p[i:i + 8]), "adresse IEEE de l'émetteur (entre dans le nonce)"))
            i += 8
        if key_id == 1:
            fs.append(F(i * 8, 8, "Sécurité : numéro de clé", p[i], "quelle clé réseau est en service"))
            i += 1
    return fs, i, sec


def _aps_fields(p, a, names=None):
    """APS + ZCL/ZDO en clair à partir de l'octet a."""
    fs = []
    if a >= len(p):
        return fs
    fc = p[a]
    ft, mode = fc & 3, fc >> 2 & 3
    fs.append(F(a * 8, 8, "APS : contrôle de trame",
                f"{({0: 'données', 1: 'commande APS', 2: 'accusé APS', 3: 'inter-PAN'})[ft]}, "
                f"{({0: 'unicast', 2: 'diffusion', 3: 'groupe'}).get(mode, '?')}"
                + (", chiffré APS" if fc & 0x20 else "") + (", accusé demandé" if fc & 0x40 else ""),
                "couche application (APS) : type et mode de livraison"))
    i = a + 1
    cluster = profile = None
    if ft in (0, 2) and not (ft == 2 and fc & 0x10):
        if mode == 3:
            fs.append(F(i * 8, 16, "APS : groupe", f"0x{_le(p, i, 2):04X}"))
            i += 2
        else:
            fs.append(F(i * 8, 8, "APS : point d'accès destination", p[i], "« endpoint » : sous-appareil visé"))
            i += 1
        cluster, profile = _le(p, i, 2), _le(p, i + 2, 2)
        cname = ZDO_CMDS.get(cluster, "") if profile == 0 else CLUSTERS.get(cluster, "")
        fs += [F(i * 8, 16, "APS : cluster", f"0x{cluster:04X} {cname}".strip(),
                 "requête de gestion du réseau (ZDO)" if profile == 0 else "famille de fonctions (marche/arrêt, température…)"),
               F((i + 2) * 8, 16, "APS : profil", f"0x{profile:04X} {PROFILES.get(profile, '')}".strip(), ""),
               F((i + 4) * 8, 8, "APS : point d'accès source", p[i + 4], "")]
        i += 5
    if i < len(p):
        fs.append(F(i * 8, 8, "APS : compteur", p[i], "numéro de la trame APS (détecte les doublons)"))
        i += 1
    if fc & 0x80 and i < len(p):
        fs.append(F(i * 8, 8, "APS : en-tête étendu", p[i], "fragmentation"))
        i += 1
    if i >= len(p):
        return fs
    if fc & 0x20:
        fs.append(F(i * 8, (len(p) - i) * 8, "APS : charge chiffrée", "", "chiffrée avec une clé de lien (APS), non déchiffrée", "chiffré"))
    elif ft == 0 and profile == 0:
        fs.append(F(i * 8, 8, "ZDO : numéro de transaction", p[i], ""))
        if i + 1 < len(p):
            fs.append(F((i + 1) * 8, (len(p) - i - 1) * 8, "ZDO : paramètres", ZDO_CMDS.get(cluster, f"ZDO 0x{cluster:04X}"),
                        "gestion du réseau (description des appareils, liaisons, tables)"))
    elif ft == 0 and cluster is not None:
        fs += _zcl_fields(p, i, cluster)
    return fs


def _zcl_fields(p, a, cluster):
    fs = []
    if a + 3 > len(p):
        return fs
    fc = p[a]
    ftype, manuf, to_client = fc & 3, bool(fc & 4), bool(fc & 8)
    fs.append(F(a * 8, 8, "ZCL : contrôle", ("commande globale" if ftype == 0 else "commande du cluster")
                + (", appareil → contrôleur" if to_client else ", contrôleur → appareil")
                + (", code fabricant" if manuf else "") + (", sans réponse par défaut" if fc & 0x10 else ""),
                "Zigbee Cluster Library : la couche qui porte les mesures et les ordres"))
    i = a + 1
    if manuf:
        fs.append(F(i * 8, 16, "ZCL : code fabricant", f"0x{_le(p, i, 2):04X}", "commande propre à un fabricant"))
        i += 2
    fs.append(F(i * 8, 8, "ZCL : numéro de transaction", p[i], "relie une réponse à sa demande"))
    cmd = p[i + 1]
    name = GLOBAL.get(cmd, f"commande globale 0x{cmd:02X}") if ftype == 0 else CLUSTER_CMDS.get(cluster, {}).get(cmd, f"commande 0x{cmd:02X}")
    fs.append(F((i + 1) * 8, 8, "ZCL : commande", f"0x{cmd:02X} = {name}", ""))
    j = i + 2
    if ftype == 0 and cmd in (0x0A, 0x01):
        while j + 3 <= len(p):
            attr = _le(p, j, 2)
            aname, scale, unit = ATTRS.get((cluster, attr), (f"attribut 0x{attr:04X}", None, ""))
            fs.append(F(j * 8, 16, f"ZCL : attribut", f"0x{attr:04X} = {aname}", ""))
            j += 2
            if cmd == 0x01:
                st = p[j]
                fs.append(F(j * 8, 8, "ZCL : statut", "OK" if st == 0 else f"0x{st:02X}", ""))
                j += 1
                if st != 0:
                    continue
            t = p[j]
            fs.append(F(j * 8, 8, "ZCL : type", f"0x{t:02X} = {ZCL_TYPES.get(t, '?')}", ""))
            j += 1
            v, n = _value(t, p[j:])
            if v is None:
                break
            if isinstance(v, (int, float)) and scale:
                v = f"{round(v * scale, 3)} {unit}".strip()
            elif isinstance(v, int) and (cluster, attr) == (0x0006, 0x0000):
                v = "allumé" if v else "éteint"
            fs.append(F(j * 8, n * 8, f"ZCL : valeur ({aname})", v, "valeur brute en petit-boutiste, multipliée par l'échelle du ZCL"))
            j += n
    elif j < len(p):
        fs.append(F(j * 8, (len(p) - j) * 8, "ZCL : paramètres", p[j:].hex(" "), "paramètres de la commande"))
    return fs


def zigbee(psdu, fcs_ok=None, app=None, names=None):
    """Blocs d'une trame 802.15.4 : trame reçue (MAC, NWK, sécurité) et, si déchiffrée, son contenu (APS, ZCL)."""
    p = bytes(psdu)
    names = names or {}
    fs = []
    if len(p) < 5:
        return [block("IEEE 802.15.4", p, [])]
    fc = _le(p, 0, 2)
    ft = fc & 7
    dmode, smode, panc = fc >> 10 & 3, fc >> 14 & 3, bool(fc & 64)
    fs.append(F(0, 16, "MAC : contrôle de trame",
                f"{MAC_FT.get(ft, ft)}" + (", sécurité MAC" if fc & 8 else "") + (", données en attente" if fc & 16 else "")
                + (", ACK demandé" if fc & 32 else "") + (", PAN compressé" if panc else "")
                + f", dest. {ADDR_MODE.get(dmode, '?')}, source {ADDR_MODE.get(smode, '?')}, version {fc >> 12 & 3}",
                "IEEE 802.15.4 (16 bits, petit-boutiste) : type de trame et format des adresses"))
    fs.append(F(16, 8, "MAC : numéro de séquence", p[2], "un ACK reprend le numéro de la trame qu'il confirme"))
    i = 3
    if dmode:
        fs.append(F(i * 8, 16, "MAC : PAN destination", f"0x{_le(p, i, 2):04X}", "identifiant du réseau personnel (PAN)"))
        i += 2
        n = 2 if dmode == 2 else 8
        fs.append(F(i * 8, n * 8, "MAC : destination", _addr_txt(p[i:i + n]), "voisin direct visé (0xFFFF = tous)"))
        i += n
    if smode:
        if not panc or not dmode:
            fs.append(F(i * 8, 16, "MAC : PAN source", f"0x{_le(p, i, 2):04X}", ""))
            i += 2
        n = 2 if smode == 2 else 8
        fs.append(F(i * 8, n * 8, "MAC : source", _addr_txt(p[i:i + n]), "voisin direct qui a émis la trame"))
        i += n
    end = len(p) - 2
    blocks = []
    if ft == 3 and i < end:
        from .zigbee import MAC_CMDS
        fs.append(F(i * 8, 8, "MAC : commande", MAC_CMDS.get(p[i], f"0x{p[i]:02X}"), ""))
        if i + 1 < end:
            fs.append(F((i + 1) * 8, (end - i - 1) * 8, "MAC : paramètres", "", ""))
    elif ft == 0 and i < end:
        fs.append(F(i * 8, (end - i) * 8, "Balise : contenu", "", "superframe, GTS, adresses en attente, charge Zigbee (non détaillés)"))
    elif ft == 1 and i < end:
        if 0x60 <= p[i] <= 0x7F and not fc & 8:
            fs.append(F(i * 8, (end - i) * 8, "6LoWPAN (Thread / Matter)", "IPv6 compressé",
                        "pas du Zigbee : réseau Thread (non détaillé ici)"))
        else:
            nf, j, sec = _nwk_fields(p[:end], i, names)
            fs += nf
            if sec and j < end:
                if end - j > 4:
                    fs.append(F(j * 8, (end - j - 4) * 8, "Charge chiffrée (APS + ZCL)", f"{end - j - 4} octets",
                                "AES-128 CCM avec la clé réseau" + (" : déchiffrée ci-dessous" if app and app.get("decrypted") else ""),
                                "chiffré"))
                fs.append(F((end - 4) * 8, 32, "MIC (sécurité NWK)", p[end - 4:end].hex(),
                            "code d'intégrité : " + ("vérifié" if app and app.get("decrypted") else "non vérifié sans la clé")))
            elif j < end:
                fs += _aps_fields(p[:end], j, names)
    fs.append(F(end * 8, 16, "FCS (CRC-16)", f"{_le(p, end, 2):04X} " + ("✓ correct" if fcs_ok else "✗ faux" if fcs_ok is False else ""),
                "somme de contrôle de toute la trame : la trame est-elle intacte ?"))
    blocks.append(block("Trame reçue (IEEE 802.15.4 + Zigbee NWK)", p, fs))
    if app and app.get("decrypted") and app.get("clear_hex"):
        clear = bytes.fromhex(app["clear_hex"].replace(" ", ""))
        if app.get("nwk_command"):
            blocks.append(block("Contenu déchiffré (commande NWK)", clear,
                                [F(0, 8, "Commande NWK", app["nwk_command"], "gestion du réseau"),
                                 F(8, max(0, len(clear) - 1) * 8, "paramètres", "", "")], gap_cert="norme"))
        else:
            blocks.append(block("Contenu déchiffré (APS + ZCL)", clear, _aps_fields(clear, 0, names)))
    return blocks


# ================================================================ ADS-B / Mode S
def adsb_fields(msg, parsed=None):
    m = bytes(msg)
    g = lambda b, n: adsb._get(m, b, n)  # noqa: E731
    df = g(0, 5)
    par = parsed or adsb.parse(m)
    fs = [F(0, 5, "DF (format)", f"{df} = {adsb.DF_NAMES.get(df, '?')}", "type de message Mode S")]
    last = len(m) * 8 - 24
    if df in (17, 18):
        fs += [F(5, 3, "CA (capacité)", g(5, 3), "niveau du transpondeur (5 = en vol, 4 = au sol, 6 = l'un ou l'autre)"),
               F(8, 24, "Adresse OACI", f"{g(8, 24):06X}", "adresse unique de l'avion, attribuée par le pays d'immatriculation")]
        tc = g(32, 5)
        fs.append(F(32, 5, "TC (type de contenu)", f"{tc} = {par.get('type', '?')}", "ce que porte le message ADS-B"))
        if 1 <= tc <= 4:
            fs.append(F(37, 3, "Catégorie", f"{g(37, 3)}" + (f" = {par['category']}" if par.get("category") else ""), ""))
            for k in range(8):
                c = adsb.CHARSET[g(40 + 6 * k, 6)]
                fs.append(F(40 + 6 * k, 6, f"Caractère {k + 1}", "␣" if c == " " else c, "indicatif codé sur 6 bits (A=1 … Z=26, chiffres 48-57)"))
        elif 9 <= tc <= 18 or 20 <= tc <= 22:
            fs += [F(37, 2, "Surveillance", g(37, 2), "alerte (squawk changé, urgence, SPI)"),
                   F(39, 1, "NIC-B / antenne", g(39, 1), ""),
                   F(40, 12, "Altitude", f"{par['alt_ft']} ft" if par.get("alt_ft") is not None else "inconnue",
                     "barométrique par pas de 25 ft (bit Q = 1)" if tc <= 18 else "hauteur GNSS"),
                   F(52, 1, "T (synchro UTC)", g(52, 1), ""),
                   F(53, 1, "F (trame paire / impaire)", "impaire" if g(53, 1) else "paire",
                     "la position CPR alterne entre deux grilles ; il faut une paire et une impaire pour la 1re position"),
                   F(54, 17, "Latitude CPR", g(54, 17), "position codée en CPR (fraction de case de la grille)"),
                   F(71, 17, "Longitude CPR", g(71, 17), "idem pour la longitude")]
        elif tc == 19:
            st = g(37, 3)
            fs += [F(37, 3, "Sous-type", st, "1-2 : vitesse sol ; 3-4 : vitesse air (2 et 4 : supersonique)"),
                   F(40, 1, "Changement d'intention", g(40, 1), ""), F(41, 1, "IFR", g(41, 1), ""),
                   F(42, 3, "Précision (NUC)", g(42, 3), "")]
            if st in (1, 2):
                fs += [F(45, 1, "Sens est-ouest", "vers l'ouest" if g(45, 1) else "vers l'est", ""),
                       F(46, 10, "Vitesse est-ouest", f"{max(0, g(46, 10) - 1) * (4 if st == 2 else 1)} kt", "valeur − 1"),
                       F(56, 1, "Sens nord-sud", "vers le sud" if g(56, 1) else "vers le nord", ""),
                       F(57, 10, "Vitesse nord-sud", f"{max(0, g(57, 10) - 1) * (4 if st == 2 else 1)} kt", "valeur − 1 ; "
                         + (f"→ {par['speed_kt']:.0f} kt, route {par['track_deg']:.0f}°" if "speed_kt" in par else ""))]
            elif st in (3, 4):
                fs += [F(45, 1, "Cap disponible", g(45, 1), ""), F(46, 10, "Cap", f"{g(46, 10) * 360 / 1024:.1f}°", ""),
                       F(56, 1, "Type de vitesse", "TAS" if g(56, 1) else "IAS", "vraie / indiquée"),
                       F(57, 10, "Vitesse air", f"{max(0, g(57, 10) - 1) * (4 if st == 4 else 1)} kt", "valeur − 1")]
            fs += [F(67, 1, "Source vitesse verticale", "GNSS" if g(67, 1) == 0 else "baro", ""),
                   F(68, 1, "Sens vertical", "descente" if g(68, 1) else "montée", ""),
                   F(69, 9, "Vitesse verticale", f"{par['vrate_fpm']:+d} ft/min" if "vrate_fpm" in par else "inconnue", "(valeur − 1) × 64 ft/min"),
                   F(78, 2, "Réservé", g(78, 2), ""),
                   F(80, 1, "Signe écart GNSS-baro", g(80, 1), ""), F(81, 7, "Écart GNSS-baro", g(81, 7), "(valeur − 1) × 25 ft")]
        elif tc == 28 and g(37, 3) == 1:
            fs += [F(37, 3, "Sous-type", 1, "état d'urgence et squawk"),
                   F(40, 3, "Urgence", par.get("emergency") or "aucune", ""),
                   F(43, 13, "Squawk", par.get("squawk", ""), "code transpondeur à 4 chiffres octaux, bits entrelacés"),
                   F(56, 32, "Réservé", "", "")]
        fs.append(F(last, 24, "PI (CRC-24)", f"{g(last, 24):06X}", "contrôle de parité sur tout le message : correct, sinon il serait écarté"))
        return fs
    if df == 11:
        fs += [F(5, 3, "CA (capacité)", g(5, 3), ""),
               F(8, 24, "Adresse OACI", f"{g(8, 24):06X}", "adresse unique de l'avion"),
               F(32, 24, "PI (parité + interrogateur)", f"code {par.get('iid', 0)}",
                 "CRC-24 mélangé (XOR) au code du radar qui a interrogé")]
        return fs
    if df in (0, 4, 5, 16, 20, 21):
        if df in (4, 5, 20, 21):
            fs += [F(5, 3, "FS (état de vol)", g(5, 3), "0 = en vol, 1 = au sol, 2-5 = alerte / SPI"),
                   F(8, 5, "DR (demande)", g(8, 5), "l'avion signale qu'il a des données à transmettre"),
                   F(13, 6, "UM (message utilitaire)", g(13, 6), "")]
        if df in (0, 4, 16, 20):
            fs.append(F(19, 13, "AC (altitude)", f"{par['alt_ft']} ft" if par.get("alt_ft") is not None else "inconnue", "altitude codée (bit M, bit Q)"))
        else:
            fs.append(F(19, 13, "ID (squawk)", par.get("squawk", ""), "code transpondeur, bits entrelacés"))
        if df in (16, 20, 21):
            sub = "registre BDS 2,0 : indicatif " + par["callsign"] if par.get("callsign") else "registre Comm-B (contenu non détaillé)"
            fs.append(F(32, 56, "MB / MV (données)", sub, "données demandées par le radar ou l'ACAS"))
        fs.append(F(last, 24, "AP (adresse + parité)", f"adresse {par.get('icao', '?')}",
                    "CRC-24 mélangé à l'adresse de l'avion : on retrouve l'adresse en recalculant le CRC"))
    return fs


def adsb_msg(msg, parsed=None):
    return [block("Mode S", msg, adsb_fields(msg, parsed), gap_cert="norme", gap_name="non détaillé")]


# ================================================================ Delta Dore X3D (rétro-ingénierie)
def _hamming(a, b):
    return sum(bin(x ^ y).count("1") for x, y in zip(a, b))


X3D_SYNC = bytes.fromhex("02d32cfd")
# Types vus (octets 4-5). Le type ne dit pas qui émet : le 11/12, la télécommande a envoyé BE F0, qu'elle
# n'envoyait pas avant (BE F1). L'émetteur se reconnaît à son identifiant (octets 7-14).
X3D_TYPES = {"bef1": "commande (37 octets)", "bef0": "commande (37 octets)",
             "b2f1": "commande de la Tydom (42 octets)",
             "aef0": "interrogation de la Tydom (44 octets)", "aef1": "interrogation de la Tydom (44 octets)",
             "df78": "réponse du récepteur du volet (après une commande)",
             "d978": "réponse du récepteur du volet (après une commande)",
             "d778": "réponse du récepteur (après une interrogation)"}
X3D_LEN = {"bef0": 37, "bef1": 37, "b2f1": 42, "aef0": 44, "aef1": 44}
# (position du CRC, constante) : crc16(octets avant le CRC, init 0) XOR CRC lu = constante, pour chaque longueur.
# Quand le CRC termine la trame (42 et 44 octets), son dernier bit est mal reçu à la coupure de l'émission
# (0x2244 au lieu de 0x2245 sur 185 interrogations sur 205 le 11/12) : on l'ignore.
X3D_CRC = {37: (34, 0x83A6), 42: (40, 0xD637), 44: (42, 0x2245)}
# Octet 16 des commandes de 37 octets (télécommande, 11/12 : 19 appuis dont l'ordre était connu, 0 exception)
X3D_COMMANDS = {0x1F: "monter", 0x15: "stop", 0x19: "descendre"}


def x3d_crc_ok(data):
    """CRC d'une trame X3D de type connu : True / False, None si le type ou la longueur ne le permet pas."""
    d = bytes(data)
    L = X3D_LEN.get(d[4:6].hex()) if len(d) >= 6 else None
    if not L or len(d) < L:
        return None
    pos, const = X3D_CRC[L]
    mask = 0xFFFE if pos + 2 == L else 0xFFFF   # CRC en fin de trame : son dernier bit est ignoré
    return ((crc16(d[:pos], 0) ^ (d[pos] << 8 | d[pos + 1]) ^ const) & mask) == 0


def x3d(data):
    """Champs connus d'une trame Delta Dore X3D (nos observations)."""
    d = bytes(data)
    t = d[4:6].hex() if len(d) >= 6 else ""
    L = X3D_LEN.get(t)
    if L and len(d) > L:
        d = d[:L]   # la suite est du bruit démodulé après la fin de la trame
    nerr = _hamming(d[:4], X3D_SYNC)
    fs = [F(0, 32, "Synchro", d[:4].hex(" ") + (f" ({nerr} bit(s) faux)" if nerr else ""),
            "mot de synchro 02 D3 2C FD, après un préambule 1010… (40 kbit/s, FSK ±82 kHz)"
            + (" ; reçu avec des erreurs : le reste de la trame en a sans doute aussi" if nerr else ""), "déduit")]
    if len(d) >= 6:
        near = None if t in X3D_TYPES else min(X3D_TYPES, key=lambda k: _hamming(bytes.fromhex(k), d[4:6]))
        if near and _hamming(bytes.fromhex(near), d[4:6]) > 2:
            near = None
        fs.append(F(32, 16, "Type de trame", d[4:6].hex(" ") + (f" = {X3D_TYPES[t]}" if t in X3D_TYPES else
                    f" : proche de {near[:2]} {near[2:]} ({X3D_TYPES[near]}), erreur de réception probable" if near else ""),
                    "distingue émetteurs et rôles (vu sur des dizaines de trames)", "déduit" if t in X3D_TYPES else "hypothèse"))
    if L is None:
        if t in ("df78", "d978", "d778") or (len(d) >= 6 and near in ("df78", "d978", "d778")):
            fs.append(F(48, (len(d) - 6) * 8, "contenu de la réponse", "", "signal faible ici, erreurs de bits fréquentes : "
                        "octets 7-8 (2c 5d) répétés, octets 9 et 12 variables", "inconnu"))
        return [block("Delta Dore X3D", d, fs)]
    if len(d) > 6:
        fs.append(F(48, 8, "Compteur", (d[6] ^ 0xF0) >> 1, "(octet XOR 0xF0) ÷ 2 : +1 à chaque appui ou action, "
                    "un seul compteur par émetteur, sur 7 bits (repasse de 127 à 0)", "déduit"))
    if len(d) >= 15:
        fs.append(F(56, 64, "Identifiant de l'émetteur", d[7:15].hex(" "), "identique dans toutes les trames d'un même émetteur "
                    "(octets 7-8 servent au regroupement) : c'est lui, et non le type, qui dit qui émet", "déduit"))
    rep = 22 if L == 37 else 20
    if L == 37 and len(d) >= 22:
        fs.append(F(120, 8, "Octet 15", f"{d[15]:02x}", "le même à chaque appui d'un même émetteur", "hypothèse"))
        cmd = X3D_COMMANDS.get(d[16])
        fs.append(F(128, 8, "Commande", f"{d[16]:02x}" + (f" = {cmd}" if cmd else " : valeur inconnue"),
                    "1f monter, 15 stop, 19 descendre : vu sur 19 appuis de la télécommande dont l'ordre était connu ; "
                    "lisible, mais la trame est signée par les octets suivants", "déduit" if cmd else "hypothèse"))
        fs.append(F(136, 40, "Champ d'aspect aléatoire", d[17:22].hex(" "),
                    "change à chaque appui, même pour un bouton identique : authentification ou anti-rejeu probable "
                    "(une trame copiée puis réémise serait sans doute refusée)", "hypothèse"))
    if len(d) > rep:
        fs.append(F(rep * 8, 8, "Compteur de répétition", f"{d[rep]:02x}", "décroît d'une copie à l'autre d'un même envoi "
                    "(60, 6E, 6C, 6A, 68 pour les 5 copies d'une commande)", "déduit"))
    if L == 37 and len(d) >= 34:
        fs.append(F(31 * 8, 8, "Octet 31", f"{d[31]:02x}", "a9 sur la télécommande, 8b sur la Tydom : lié à l'émetteur ?", "hypothèse"))
        fs.append(F(32 * 8, 16, "Octets 32-33", d[32:34].hex(" "),
                    "changent sans lien avec la commande (fa 58 ou fa 59 pour un même bouton de la télécommande)", "inconnu"))
    if L == 44 and len(d) >= 42:
        fs.append(F(41 * 8, 8, "Octet 41", f"{d[41]:02x}", "alterne entre les copies d'un même envoi", "hypothèse"))
    pos, const = X3D_CRC[L]
    if len(d) >= pos + 2:
        ok = x3d_crc_ok(d)
        suite = ("vérifié sur toutes les trames intactes" if pos + 2 < L else
                 "vérifié sur toutes les trames intactes, dernier bit ignoré (mal reçu à la coupure de l'émission)" if L != 42 else
                 "vu sur 4 copies sur 5 de chaque envoi, la 1re s'en écarte (non expliqué) ; dernier bit ignoré")
        fs.append(F(pos * 8, 16, "CRC-16", d[pos:pos + 2].hex(" ") + (" ✓ correct" if ok else " ✗ faux"),
                    f"CRC-16 polynôme 0x1021 sur les octets 0 à {pos - 1}, valeur initiale propre au protocole ; {suite}",
                    "déduit" if L != 42 else "hypothèse"))
    if L == 37 and len(d) >= 37:
        fs.append(F(36 * 8, 8, "Fin de trame", f"{d[36]:02x}", "toujours 18", "déduit"))
    return [block(f"Delta Dore X3D ({L} octets)", d, fs)]
