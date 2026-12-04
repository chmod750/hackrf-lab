"""En-têtes LoRaWAN (couche MAC, en clair). Le contenu (FRMPayload, Join Accept) est chiffré : on ne
le déchiffre pas (clés des opérateurs et des appareils, pas les nôtres)."""

MTYPES = {
    0: "Join Request", 1: "Join Accept", 2: "Unconfirmed Data Up", 3: "Unconfirmed Data Down",
    4: "Confirmed Data Up", 5: "Confirmed Data Down", 6: "Rejoin Request", 7: "Proprietary",
}

# NwkID (type 0 : 7 bits de poids fort de DevAddr) → réseau, seulement les attributions sûres.
NWKID = {0x00: "expérimental / privé", 0x01: "expérimental / privé", 0x13: "The Things Network"}


def parse(payload: bytes):
    """Trame PHY LoRaWAN → dict (lorawan=False si les bits Major ne sont pas nuls). None si trop courte."""
    p = bytes(payload)
    if len(p) < 5:
        return None
    mhdr = p[0]
    mtype, major = mhdr >> 5, mhdr & 3
    out = dict(mtype=mtype, type=MTYPES[mtype], major=major, mic=p[-4:].hex())
    if major != 0:   # bits « Major » non nuls : ce n'est pas du LoRaWAN (protocole privé sur la synchro publique)
        return dict(mtype=None, type=f"pas du LoRaWAN (MHDR 0x{mhdr:02X})", major=major, lorawan=False)
    if mtype == 0 and len(p) == 23:
        out.update(join_eui=p[8:0:-1].hex(), dev_eui=p[16:8:-1].hex(), dev_nonce=int.from_bytes(p[17:19], "little"))
    elif mtype == 1:
        out.update(encrypted_len=len(p) - 1, cflist=len(p) == 33)
    elif mtype in (2, 3, 4, 5) and len(p) >= 12:
        devaddr = int.from_bytes(p[1:5], "little")
        fctrl = p[5]
        fopts_len = fctrl & 0xF
        down = mtype in (3, 5)
        out.update(
            dev_addr=f"{devaddr:08X}", nwk_id=devaddr >> 25,
            network=NWKID.get(devaddr >> 25, ""),
            direction="descendant" if down else "montant",
            adr=bool(fctrl & 0x80), ack=bool(fctrl & 0x20),
            fpending=bool(fctrl & 0x10) if down else None,
            adr_ack_req=bool(fctrl & 0x40) if not down else None,
            fcnt=int.from_bytes(p[6:8], "little"),
            fopts=p[8: 8 + fopts_len].hex(),
        )
        rest = p[8 + fopts_len: -4]
        if rest:
            out["fport"] = rest[0]
            out["frm_len"] = len(rest) - 1
            out["note"] = "commandes MAC chiffrées (FPort 0)" if rest[0] == 0 else "données applicatives chiffrées"
        else:
            out["fport"] = None
            out["frm_len"] = 0
    else:
        out["warning"] = out.get("warning", "") or "longueur inattendue pour ce type"
    return out


def summary(d):
    if not d:
        return ""
    s = d["type"]
    if "dev_addr" in d:
        s += f" · DevAddr {d['dev_addr']}" + (f" ({d['network']})" if d["network"] else "")
        s += f" · FCnt {d['fcnt']}"
        if d.get("ack"):
            s += " · ACK"
        if d.get("fopts"):
            s += f" · FOpts {d['fopts']}"
        if d.get("fport") is not None:
            s += f" · FPort {d['fport']} ({d['frm_len']} o)"
    if "dev_eui" in d:
        s += f" · DevEUI {d['dev_eui']} · JoinEUI {d['join_eui']}"
    if d.get("warning"):
        s += f" · {d['warning']}"
    return s
