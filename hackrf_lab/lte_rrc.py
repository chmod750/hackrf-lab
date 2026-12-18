"""LTE : bandes, opérateurs et lecture des messages diffusés (MIB, SIB1).

Messages RRC (3GPP TS 36.331) codés en ASN.1 UPER : on lit bit à bit les
champs utiles du MIB et du début du SIB1 (opérateur, zone, identité de la
cellule, bande, planification des autres SIB). Le contenu des SIB 2 et suivants
demande la grammaire complète : pycrate (facultatif), voir decode_si.
"""
from __future__ import annotations

import re as _re
import threading as _threading

# Bandes descendantes (TS 36.101, tableau 5.7.3-1) : (bande, F_DL_bas MHz,
# N_offs_DL, plage EARFCN, mode, nom courant)
BANDS = [
    (1, 2110.0, 0, (0, 599), "FDD", "2100 MHz"),
    (3, 1805.0, 1200, (1200, 1949), "FDD", "1800 MHz"),
    (7, 2620.0, 2750, (2750, 3449), "FDD", "2600 MHz"),
    (8, 925.0, 3450, (3450, 3799), "FDD", "900 MHz"),
    (20, 791.0, 6150, (6150, 6449), "FDD", "800 MHz"),
    (28, 758.0, 9210, (9210, 9659), "FDD", "700 MHz"),
    (32, 1452.0, 9920, (9920, 10359), "SDL", "1500 MHz (L-band)"),
    (38, 2570.0, 37750, (37750, 38249), "TDD", "2600 MHz TDD"),
]

# Plages descendantes surveillées par le balayage « antennes relais » (MHz).
# n78 : 5G NR (3400–3800 MHz) ; seule la présence d'énergie est indiquée.
DL_RANGES = [
    (758, 788, "B28", "700 MHz"),
    (791, 821, "B20", "800 MHz"),
    (925, 960, "B8", "900 MHz"),
    (1805, 1880, "B3", "1800 MHz"),
    (2110, 2170, "B1", "2100 MHz"),
    (2620, 2690, "B7", "2600 MHz"),
    (3400, 3800, "n78", "3500 MHz (5G)"),
]

# MCC 208 = France (UIT-T E.212). Les autres pays : code affiché tel quel.
OPERATORS = {
    ("208", "01"): "Orange", ("208", "02"): "Orange",
    ("208", "10"): "SFR", ("208", "11"): "SFR", ("208", "13"): "SFR",
    ("208", "15"): "Free", ("208", "16"): "Free",
    ("208", "20"): "Bouygues Telecom", ("208", "21"): "Bouygues Telecom",
    ("208", "88"): "Bouygues Telecom",
    ("208", "26"): "NRJ Mobile", ("208", "27"): "Coriolis",
    ("208", "28"): "Airbus (réseau privé)",
}

BW_MHZ = {6: 1.4, 15: 3, 25: 5, 50: 10, 75: 15, 100: 20}


# Indicatifs de pays (MCC, UIT-T E.212) : la France et ses voisins, plus le code de test
MCC_COUNTRY = {"001": "réseau de test", "208": "France", "206": "Belgique", "212": "Monaco", "214": "Espagne",
               "222": "Italie", "228": "Suisse", "234": "Royaume-Uni", "262": "Allemagne", "270": "Luxembourg",
               "213": "Andorre", "340": "Antilles françaises", "647": "La Réunion"}


def operator_name(mcc: str, mnc: str) -> str | None:
    return OPERATORS.get((mcc, mnc))


def plmn_info(mcc: str | None, mnc: str) -> dict:
    """Identité d'un réseau mobile (PLMN = MCC + MNC) : code, pays, opérateur."""
    mcc = mcc or ""
    return {"mcc": mcc, "mnc": mnc, "plmn": f"{mcc}-{mnc}", "country": MCC_COUNTRY.get(mcc),
            "operator": operator_name(mcc, mnc)}


def band_of(f_hz: float) -> dict | None:
    """Bande et EARFCN d'une fréquence descendante (raster de 100 kHz)."""
    f = f_hz / 1e6
    for band, flo, noffs, (n0, n1), mode, name in BANDS:
        n = round((f - flo) * 10) + noffs
        if n0 <= n <= n1:
            return {"band": band, "earfcn": n, "mode": mode, "name": name}
    return None


def range_of(f_hz: float) -> tuple | None:
    f = f_hz / 1e6
    for lo, hi, tag, name in DL_RANGES:
        if lo <= f <= hi:
            return (lo, hi, tag, name)
    return None


class _Bits:
    def __init__(self, bits):
        self.b = [int(x) for x in bits]
        self.i = 0

    def u(self, n: int) -> int:
        if self.i + n > len(self.b):
            raise ValueError("message tronqué")
        v = 0
        for x in self.b[self.i:self.i + n]:
            v = (v << 1) | x
        self.i += n
        return v


def parse_mib(bits) -> dict:
    """MIB (24 bits) : largeur de bande, PHICH, 8 bits de poids fort du SFN, LTE-M annoncé (SIB1-BR)."""
    r = _Bits(bits)
    bw = r.u(3)
    if bw > 5:
        raise ValueError("largeur de bande invalide")
    n_rb = (6, 15, 25, 50, 75, 100)[bw]
    duration = r.u(1)
    res = r.u(2)
    sfn_hi = r.u(8)
    out = {"n_rb": n_rb, "bw_mhz": BW_MHZ[n_rb],
           "phich_duration": "étendue" if duration else "normale",
           "phich_ng": (1 / 6, 1 / 2, 1, 2)[res], "phich_ng_txt": ("1/6", "1/2", "1", "2")[res],
           "sfn_hi": sfn_hi}
    try:
        # Release 13 : schedulingInfoSIB1-BR-r13 (5 bits, pris sur les bits de réserve) ; non nul → la cellule
        # diffuse un SIB1 pour les objets LTE-M (eMTC, catégorie M1)
        br = r.u(5)
        out["sib1_br"] = br
        out["lte_m"] = br != 0
    except (ValueError, IndexError):
        pass
    return out


SI_PERIODS = (8, 16, 32, 64, 128, 256, 512)
SI_WINDOWS = (1, 2, 5, 10, 15, 20, 40)


def parse_bcch_dlsch(data: bytes) -> dict:
    """Message BCCH-DL-SCH : SIB1 décodé (champs utiles), sinon type seul."""
    bits = []
    for byte in data:
        bits.extend((byte >> (7 - i)) & 1 for i in range(8))
    r = _Bits(bits)
    if r.u(1):
        return {"type": "extension"}
    if r.u(1) == 0:
        return {"type": "SystemInformation"}
    out: dict = {"type": "SIB1"}
    opt_pmax, opt_tdd, _opt_nce = r.u(1), r.u(1), r.u(1)
    # cellAccessRelatedInfo
    opt_csg = r.u(1)
    n_plmn = r.u(3) + 1
    plmns = []
    mcc = None
    for _ in range(n_plmn):
        has_mcc = r.u(1)
        if has_mcc:
            mcc = "".join(str(r.u(4)) for _ in range(3))
        n_mnc = 3 if r.u(1) else 2
        mnc = "".join(str(r.u(4)) for _ in range(n_mnc))
        reserved = r.u(1) == 0
        plmns.append(dict(plmn_info(mcc, mnc), reserved_for_operator=reserved))
    out["plmn"] = plmns
    out["tac"] = r.u(16)
    cid = r.u(28)
    out["cell_identity"] = cid
    out["enb_id"] = cid >> 8
    out["local_cell_id"] = cid & 0xFF
    out["barred"] = r.u(1) == 0
    out["intra_freq_reselection"] = r.u(1) == 0
    out["csg"] = bool(r.u(1))
    if opt_csg:
        r.u(27)
    # cellSelectionInfo
    opt_off = r.u(1)
    out["q_rxlevmin_dbm"] = (r.u(6) - 70) * 2
    if opt_off:
        r.u(3)
    if opt_pmax:
        out["p_max_dbm"] = r.u(6) - 30
    out["freq_band"] = r.u(6) + 1
    try:
        n_si = r.u(5) + 1
        sched = []
        for _ in range(n_si):
            per = SI_PERIODS[r.u(3)]
            n_sib = r.u(5)
            sibs = []
            for _ in range(n_sib):
                if r.u(1):          # valeur d'extension
                    sibs.append("?")
                    r.u(7)
                else:
                    sibs.append(r.u(4) + 3)
            sched.append({"period_frames": per, "sibs": [2] + sibs if not sched else sibs})
        out["scheduling"] = sched
        if opt_tdd:
            out["tdd_config"] = {"subframe_assignment": r.u(3), "special": r.u(4)}
        out["si_window_ms"] = SI_WINDOWS[r.u(3)]
        out["value_tag"] = r.u(5)
    except (ValueError, IndexError):
        pass
    return out


# sib-TypeAndInfo (TS 36.331) : sib2…sib11 dans la racine du CHOICE, les suivants en extension
SIB_EXT = ["12", "13", "14", "15", "16", "17", "18", "19", "20", "21", "24", "25", "26", "26a", "27", "28", "29",
           "30", "31", "32"]
SIB_ROLE = {
    2: "accès commun, porteuse montante, 5G NSA", 3: "resélection (même fréquence)", 4: "voisines même fréquence",
    5: "autres fréquences 4G", 6: "voisines 3G (UMTS)", 7: "voisines 2G (GSM)", 8: "CDMA2000", 9: "nom HeNB",
    10: "alerte ETWS", 11: "alerte ETWS", 12: "alerte CMAS (FR-Alert)", 13: "MBMS", 16: "heure du réseau (UTC)", 24: "fréquences 5G NR voisines",
}


def _length(r):
    if r.u(1) == 0:
        return r.u(7)
    if r.u(1) == 0:
        return r.u(14)
    raise ValueError("longueur fragmentée non gérée")


def parse_si(data: bytes) -> dict:
    """Message SI (BCCH-DL-SCH) : liste des SIB qu'il contient. Le contenu des SIB 2 à 11 n'est pas
    délimité (UPER) : sans décodeur ASN.1 complet, la liste s'arrête au premier d'entre eux."""
    bits = []
    for byte in data:
        bits.extend((byte >> (7 - i)) & 1 for i in range(8))
    r = _Bits(bits)
    if r.u(1):
        return {"type": "extension"}
    if r.u(1):
        return {"type": "SIB1"}
    if r.u(1):
        return {"type": "SystemInformation", "sibs": [], "note": "extension critique (format futur)"}
    r.u(1)                      # nonCriticalExtension présente ?
    n = r.u(5) + 1
    sibs, complete = [], True
    for _ in range(n):
        if r.u(1):              # alternative d'extension : numéro puis type ouvert (longueur + octets)
            if r.u(1):
                raise ValueError("numéro d'extension trop grand")
            idx = r.u(6)
            ln = _length(r)
            r.u(8 * ln) if ln else None
            name = SIB_EXT[idx] if idx < len(SIB_EXT) else f"?{idx}"
            sibs.append(int(name) if name.isdigit() else name)
        else:
            sibs.append(r.u(4) + 2)
            complete = n == len(sibs)
            break
    return {"type": "SystemInformation", "sibs": sibs, "n_sibs": n, "list_complete": complete,
            "roles": {str(x): SIB_ROLE.get(x if isinstance(x, int) else -1, "") for x in sibs}}



# ---------------------------------------------------------------- contenu des SIB (décodeur ASN.1 complet)
# Les SIB 2 et suivants ne sont pas délimités en UPER : il faut la grammaire entière de TS 36.331. On
# utilise pycrate (pur Python, LGPL) s'il est installé ; sinon on garde la liste partielle ci-dessus.
# Les identifiants physiques (PCI) des cellules voisines (SIB4, SIB5) ne sont jamais recopiés : seulement
# leur nombre (avec la fréquence, ils situeraient l'utilisateur).
_ASN = None
_ASN_LOCK = _threading.Lock()   # l'objet ASN.1 de pycrate garde son état : un décodage à la fois

# Bandes montantes (TS 36.101) : bande → (F_UL_bas MHz, N_offs_UL, plage EARFCN)
UL_BANDS = {1: (1920.0, 18000, (18000, 18599)), 3: (1710.0, 19200, (19200, 19949)),
            7: (2500.0, 20750, (20750, 21449)), 8: (880.0, 21450, (21450, 21799)),
            20: (832.0, 24150, (24150, 24449)), 28: (703.0, 27210, (27210, 27659)),
            38: (2570.0, 37750, (37750, 38249))}
_MBW = {"mbw6": 1.4, "mbw15": 3, "mbw25": 5, "mbw50": 10, "mbw75": 15, "mbw100": 20}


def pycrate_available() -> bool:
    return _asn() is not None


def _asn():
    global _ASN
    if _ASN is None:
        try:
            from pycrate_asn1dir import RRCLTE
            _ASN = RRCLTE.EUTRA_RRC_Definitions.BCCH_DL_SCH_Message
        except Exception:  # absent ou cassé : décodage partiel seulement
            _ASN = False
    return _ASN or None


def earfcn_dl(n: int) -> dict | None:
    """EARFCN descendant → fréquence (MHz) et bande."""
    for band, flo, noffs, (n0, n1), mode, name in BANDS:
        if n0 <= n <= n1:
            return {"f_mhz": round(flo + 0.1 * (n - noffs), 1), "band": band, "name": name}
    return None


def earfcn_ul(n: int) -> dict | None:
    for band, (flo, noffs, (n0, n1)) in UL_BANDS.items():
        if n0 <= n <= n1:
            return {"f_mhz": round(flo + 0.1 * (n - noffs), 1), "band": band}
    return None


def uarfcn_dl(u: int) -> dict | None:
    """UARFCN descendant UMTS FDD (TS 25.101) → fréquence (MHz), bandes I et VIII."""
    if 10562 <= u <= 10838:
        return {"f_mhz": round(u / 5, 1), "band": "I", "name": "3G 2100 MHz"}
    if 2937 <= u <= 3088:
        return {"f_mhz": round(u / 5 + 340, 1), "band": "VIII", "name": "3G 900 MHz"}
    return None


def arfcn_geran(n: int, indicator: str) -> float | None:
    """ARFCN GSM (TS 45.005) → fréquence descendante (MHz)."""
    if 512 <= n <= 885 and indicator == "dcs1800":
        return round(1805.2 + 0.2 * (n - 512), 1)
    if 1 <= n <= 124:
        return round(935 + 0.2 * n, 1)
    if 975 <= n <= 1023:
        return round(935 + 0.2 * (n - 1024), 1)
    return None


def nr_arfcn(n: int) -> float | None:
    """NR-ARFCN (TS 38.104) → fréquence (MHz)."""
    if n < 600000:
        return round(0.005 * n, 3)
    if n < 2016667:
        return round(3000 + 0.015 * (n - 600000), 3)
    return None


def _sib_number(name: str):
    m = _re.match(r"sib(\d+)([a-z]?)", name)
    if not m:
        return name
    return int(m.group(1)) if not m.group(2) else m.group(1) + m.group(2)


def _db2(v):
    return None if v is None else 2 * v


SI_DECODE_VERSION = 3   # à augmenter quand le résumé change : les recherches enregistrées sont redécodées

# Paramètres d'accès et de temporisation du SIB2 (valeurs ASN.1 brutes) : peu liés au lieu, mais chaque
# constructeur et chaque logiciel de station de base a ses réglages ; sert à reconnaître les configurations
# par défaut de srsRAN et d'OpenAirInterface (vigie.SIGNATURES)
FP_SIB2 = {
    "numberOfRA-Preambles": ("radioResourceConfigCommon", "rach-ConfigCommon", "preambleInfo", "numberOfRA-Preambles"),
    "powerRampingStep": ("radioResourceConfigCommon", "rach-ConfigCommon", "powerRampingParameters", "powerRampingStep"),
    "preambleInitialReceivedTargetPower": ("radioResourceConfigCommon", "rach-ConfigCommon", "powerRampingParameters",
                                           "preambleInitialReceivedTargetPower"),
    "preambleTransMax": ("radioResourceConfigCommon", "rach-ConfigCommon", "ra-SupervisionInfo", "preambleTransMax"),
    "mac-ContentionResolutionTimer": ("radioResourceConfigCommon", "rach-ConfigCommon", "ra-SupervisionInfo",
                                      "mac-ContentionResolutionTimer"),
    "modificationPeriodCoeff": ("radioResourceConfigCommon", "bcch-Config", "modificationPeriodCoeff"),
    "defaultPagingCycle": ("radioResourceConfigCommon", "pcch-Config", "defaultPagingCycle"),
    "rootSequenceIndex": ("radioResourceConfigCommon", "prach-Config", "rootSequenceIndex"),
    "prach-ConfigIndex": ("radioResourceConfigCommon", "prach-Config", "prach-ConfigInfo", "prach-ConfigIndex"),
    "zeroCorrelationZoneConfig": ("radioResourceConfigCommon", "prach-Config", "prach-ConfigInfo", "zeroCorrelationZoneConfig"),
    "prach-FreqOffset": ("radioResourceConfigCommon", "prach-Config", "prach-ConfigInfo", "prach-FreqOffset"),
    "referenceSignalPower": ("radioResourceConfigCommon", "pdsch-ConfigCommon", "referenceSignalPower"),
    "nRB-CQI": ("radioResourceConfigCommon", "pucch-ConfigCommon", "nRB-CQI"),
    "n1PUCCH-AN": ("radioResourceConfigCommon", "pucch-ConfigCommon", "n1PUCCH-AN"),
    "p0-NominalPUSCH": ("radioResourceConfigCommon", "uplinkPowerControlCommon", "p0-NominalPUSCH"),
    "alpha": ("radioResourceConfigCommon", "uplinkPowerControlCommon", "alpha"),
    "p0-NominalPUCCH": ("radioResourceConfigCommon", "uplinkPowerControlCommon", "p0-NominalPUCCH"),
    "nB": ("radioResourceConfigCommon", "pcch-Config", "nB"),
    "t300": ("ue-TimersAndConstants", "t300"), "t301": ("ue-TimersAndConstants", "t301"),
    "t310": ("ue-TimersAndConstants", "t310"), "n310": ("ue-TimersAndConstants", "n310"),
}


def _path(v, keys):
    for k in keys:
        if not isinstance(v, dict) or k not in v:
            return None
        v = v[k]
    return v if isinstance(v, (int, str, bool)) else str(v)


NTP_EPOCH = 2208988800      # secondes du 1er janvier 1900 au 1er janvier 1970


def time_info(utc_10ms, leap=None, local_15min=None, dst=None) -> dict:
    """Heure diffusée par le réseau (SIB16 en 4G, SIB9 en 5G : TS 36.331 / 38.331) : temps UTC en
    centièmes de seconde depuis le 1er janvier 1900, à la limite de trame qui suit la fenêtre SI. → heure
    Unix, écart GPS−UTC (secondes intercalaires), décalage de l'heure locale (minutes), heure d'été."""
    if utc_10ms is None:
        return {"time": False}
    out = {"time": True, "utc_unix": round(utc_10ms / 100 - NTP_EPOCH, 2)}
    if leap is not None:
        out["leap_s"] = leap
    if local_15min is not None:
        out["local_offset_min"] = 15 * local_15min
    if isinstance(dst, tuple) and len(dst) == 2:
        out["dst"] = {0: "aucune", 1: "+1 h", 2: "+2 h"}.get(dst[0], "?")
    return out


def _sib_summary(num, v: dict) -> dict:
    """Champs utiles d'un SIB décodé (sans identifiant de cellule)."""
    if num == 2:
        rc = v.get("radioResourceConfigCommon", {})
        fi = v.get("freqInfo", {})
        ul = fi.get("ul-CarrierFreq")
        bw = fi.get("ul-Bandwidth")
        ab = v.get("ac-BarringInfo") or {}
        bar = {}
        if ab:
            bar["urgences"] = bool(ab.get("ac-BarringForEmergency"))
            for k, lab in (("ac-BarringForMO-Data", "données"), ("ac-BarringForMO-Signalling", "signalisation")):
                if ab.get(k):
                    bar[lab] = ab[k].get("ac-BarringFactor")
        plmn15 = v.get("plmn-InfoList-r15") or []
        return {
            "rs_power_dbm": rc.get("pdsch-ConfigCommon", {}).get("referenceSignalPower"),
            "ul": (earfcn_ul(ul) if ul is not None else None),
            "ul_bw_mhz": BW_MHZ.get(int(bw[1:])) if isinstance(bw, str) and bw[1:].isdigit() else None,
            "nr_nsa": any(str(p.get("upperLayerIndication-r15")) == "true" for p in plmn15) if plmn15 else False,
            "barring": bar or None,
            "volte_skip": "ac-BarringSkipForMMTELVoice-r12" in v,
            "mbsfn": bool(v.get("mbsfn-SubframeConfigList")),
            "fp": {k: _path(v, p) for k, p in FP_SIB2.items() if _path(v, p) is not None},
        }
    if num == 3:
        cr = v.get("cellReselectionServingFreqInfo", {})
        ia = v.get("intraFreqCellReselectionInfo", {})
        return {"fp": {"q-Hyst": _path(v, ("cellReselectionInfoCommon", "q-Hyst"))},
                "priority": cr.get("cellReselectionPriority"), "q_rxlevmin_dbm": _db2(ia.get("q-RxLevMin")),
                "s_intra_search_db": _db2(ia.get("s-IntraSearch")), "s_non_intra_search_db": _db2(cr.get("s-NonIntraSearch")),
                "thresh_serving_low_db": _db2(cr.get("threshServingLow")), "t_reselection_s": ia.get("t-ReselectionEUTRA")}
    if num == 4:
        return {"n_neighbors": len(v.get("intraFreqNeighCellList") or []),
                "n_excluded": len(v.get("intraFreqBlackCellList") or [])}
    if num == 5:
        out = []
        for x in v.get("interFreqCarrierFreqList") or []:
            n = x.get("dl-CarrierFreq")
            f = earfcn_dl(n) if n is not None else None
            out.append({"earfcn": n, "f_mhz": f and f["f_mhz"], "band": f and f["band"],
                        "meas_bw_mhz": _MBW.get(x.get("allowedMeasBandwidth")), "priority": x.get("cellReselectionPriority"),
                        "q_rxlevmin_dbm": _db2(x.get("q-RxLevMin")),
                        "n_neighbors": len(x.get("interFreqNeighCellList") or [])})
        return {"carriers": out}
    if num == 6:
        out = []
        for x in v.get("carrierFreqListUTRA-FDD") or []:
            f = uarfcn_dl(x["carrierFreq"])
            out.append({"uarfcn": x["carrierFreq"], "f_mhz": f and f["f_mhz"], "band": f and f["band"],
                        "name": f and f["name"], "priority": x.get("cellReselectionPriority")})
        return {"utra_fdd": out, "utra_tdd": len(v.get("carrierFreqListUTRA-TDD") or [])}
    if num == 7:
        out = []
        for x in v.get("carrierFreqsInfoList") or []:
            cf = x.get("carrierFreqs", {})
            ind = str(cf.get("bandIndicator", ""))
            f = cf.get("followingARFCNs") or ("", None)
            n_more = len(f[1]) if f[0] == "explicitListOfARFCNs" else (f[1].get("numberOfFollowingARFCNs")
                                                                         if f[0] == "equallySpacedARFCNs" else None)
            out.append({"arfcn": cf.get("startingARFCN"), "f_mhz": arfcn_geran(cf.get("startingARFCN", -1), ind),
                        "band": "1800" if ind == "dcs1800" else "900", "following": n_more,
                        "priority": x.get("commonInfo", {}).get("cellReselectionPriority")})
        return {"geran": out}
    if num == 12:
        return {"cmas": True, "segment": v.get("warningMessageSegmentNumber-r9"),
                "last": str(v.get("warningMessageSegmentType-r9")) == "lastSegment"}
    if num in (10, 11):
        return {"etws": True}
    if num == 16:
        return time_info((v.get("timeInfo-r11") or {}).get("timeInfoUTC-r11"),
                         leap=(v.get("timeInfo-r11") or {}).get("leapSeconds-r11"),
                         local_15min=(v.get("timeInfo-r11") or {}).get("localTimeOffset-r11"),
                         dst=(v.get("timeInfo-r11") or {}).get("dayLightSavingTime-r11"))
    if num == 24:
        out = []
        for x in v.get("carrierFreqListNR-r15") or []:
            out.append({"nr_arfcn": x.get("carrierFreq-r15"), "f_mhz": nr_arfcn(x.get("carrierFreq-r15", 0)),
                        "priority": x.get("cellReselectionPriority-r15")})
        return {"nr": out}
    return {}


def decode_si(data: bytes) -> dict | None:
    """Message SystemInformation complet (pycrate) → {sibs, content}. None si pycrate manque ou échoue."""
    m = _asn()
    if m is None:
        return None
    try:
        with _ASN_LOCK:
            m.from_uper(bytes(data))
            v = m.get_val()
        c1 = v["message"][1]
        if c1[0] != "systemInformation":
            return None
        ce = c1[1]["criticalExtensions"]
        if ce[0] != "systemInformation-r8":
            return None
        sibs, content = [], {}
        for name, val in ce[1]["sib-TypeAndInfo"]:
            num = _sib_number(name)
            sibs.append(num)
            content[str(num)] = _sib_summary(num, val)
        return {"sibs": sibs, "content": content}
    except Exception:
        return None


def parse_paging(data: bytes) -> dict | None:
    """Message Paging (PCCH) → comptes seulement : appels par identité temporaire (S-TMSI), par IMSI, autres ;
    indicateurs de changement des SIB et d'alerte. Aucune identité n'est gardée."""
    try:
        from pycrate_asn1dir import RRCLTE
    except Exception:
        return None
    m = RRCLTE.EUTRA_RRC_Definitions.PCCH_Message
    try:
        with _ASN_LOCK:
            m.from_uper(bytes(data))
            v = m.get_val()
        p = v["message"][1][1]
    except Exception:
        return None
    out = {"records": 0, "s_tmsi": 0, "imsi": 0, "other": 0, "cs": 0,
           "si_modification": "systemInfoModification" in p, "etws": "etws-Indication" in p}
    for r in p.get("pagingRecordList") or []:
        out["records"] += 1
        kind = r.get("ue-Identity", ("?",))[0]
        out["s_tmsi" if kind == "s-TMSI" else "imsi" if kind == "imsi" else "other"] += 1
        out["cs"] += str(r.get("cn-Domain")) == "cs"
    return out


def parse_si_full(data: bytes) -> dict:
    """parse_si, complété par le contenu des SIB quand pycrate est là."""
    out = parse_si(data)
    full = decode_si(data)
    if full and out.get("type") == "SystemInformation":
        out.update(sibs=full["sibs"], n_sibs=len(full["sibs"]), list_complete=True, content=full["content"],
                   v=SI_DECODE_VERSION,
                   roles={str(x): SIB_ROLE.get(x if isinstance(x, int) else -1, "") for x in full["sibs"]})
    return out
