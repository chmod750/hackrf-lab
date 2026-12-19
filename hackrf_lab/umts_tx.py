"""Émetteur 3G synthétique (tests) : P-SCH, CPICH et P-CCPCH portant un BCH (MIB et SIB codés avec pycrate).

Identités fictives (PLMN de test 001-01). Le S-SCH n'est pas émis : le récepteur s'en passe."""
from __future__ import annotations

import numpy as np

from . import umts as U


def _bits_int(data: bytes, n: int):
    v = int.from_bytes(data, "big") >> (8 * len(data) - n) if n else 0
    return v, n


def mib(mcc="001", mnc="01", sib19=True):
    """MIB (UPER) annonçant le SIB3 et, en extension, le SIB19."""
    import pycrate_asn1dir.RRC3G as R
    v = {"mib-ValueTag": 3,
         "plmn-Type": ("gsm-MAP", {"plmn-Identity": {"mcc": [int(c) for c in mcc], "mnc": [int(c) for c in mnc]}}),
         "sibSb-ReferenceList": [{"sibSb-Type": ("sysInfoType3", 4),
                                  "scheduling": {"scheduling": {"segCount": 1, "sib-Pos": ("rep8", 1)}}}]}
    if sib19:
        v["v690NonCriticalExtensions"] = {"masterInformationBlock-v690ext": {}, "v6b0NonCriticalExtensions": {
            "masterInformationBlock-v6b0ext": {}, "v860NonCriticalExtensions": {"masterInformationBlock-v860ext": {
                "extSIBTypeInfoSchedulingInfo-List": [{"extensionSIB-Type2": ("systemInfoType19", 0),
                                                       "schedulingInfo": {"scheduling": {"segCount": 1,
                                                                                         "sib-Pos": ("rep8", 2)}},
                                                       "valueTagInfo": ("cellValueTag", 3)}]}}}}
    m = R.InformationElements.MasterInformationBlock
    m.set_val(v)
    return m.to_uper()


def sib3(cell_identity=0x0ABC1234, barred=False):
    """SIB3 (UPER) : identité de cellule (28 bits), sélection de cellule, accès."""
    import pycrate_asn1dir.RRC3G as R
    t = R.InformationElements.SysInfoType3
    t.set_val({"sib4indicator": False, "cellIdentity": (cell_identity, 28),
               "cellSelectReselectInfo": {"cellSelectQualityMeasure": ("cpich-Ec-N0", {}),
                                          "modeSpecificInfo": ("fdd", {"q-QualMin": -18, "q-RxlevMin": -58}),
                                          "q-Hyst-l-S": 2, "t-Reselection-S": 1, "maxAllowedUL-TX-Power": 24},
               "cellAccessRestriction": {"cellBarred": ("barred", {"intraFreqCellReselectionInd": "allowed",
                                                                   "t-Barred": "s10"}) if barred else ("notBarred", 0),
                                         "cellReservedForOperatorUse": "notReserved",
                                         "cellReservationExtension": "notReserved"}})
    return t.to_uper()


def sib19(prio_3g=2, eutra=((1300, 7), (6300, 5)), gsm_prio=None):
    import pycrate_asn1dir.RRC3G as R
    v = {"utra-PriorityInfoList": {"utra-ServingCell": {"priority": prio_3g, "s-PrioritySearch1": 0,
                                                        "s-PrioritySearch2": 0, "threshServingLow": 8}},
         "eutra-FrequencyAndPriorityInfoList": [{"earfcn": e, "measurementBandwidth": "mbw50", "priority": p,
                                                 "qRxLevMinEUTRA": -65, "threshXhigh": 7, "threshXlow": 1,
                                                 "eutraDetection": True} for e, p in eutra]}
    if gsm_prio is not None:
        v["gsm-PriorityInfoList"] = [{"gsmCellGroup": {"startingARFCN": 600, "bandIndicator": "dcs1800",
                                                       "followingARFCNs": ("explicitListOfARFCNs", [])},
                                      "priority": gsm_prio, "qRxLevMinGSM": -55, "threshXhigh": 1, "threshXlow": 1}]
    m = R.InformationElements.SysInfoType19
    m.set_val(v)
    return m.to_uper()


def bch_block(sfn_prime, sibs):
    """Bloc BCH de 246 bits : SFN′ et une liste de SIB complets [(type, octets)]."""
    import pycrate_asn1dir.RRC3G as R
    m = R.Class_definitions.BCCH_BCH_Message
    lst = []
    for t, data in sibs:
        n = 8 * len(data)
        lst.append({"sib-Type": t, "sib-Data-variable": _bits_int(data, n)})
    m.set_val({"message": {"sfn-Prime": sfn_prime % 2048, "payload": ("completeSIB-List", lst)}})
    b = m.to_uper()
    bits = np.unpackbits(np.frombuffer(b, np.uint8))[:U.TB_BITS]
    return np.r_[bits, np.zeros(U.TB_BITS - len(bits), np.uint8)].astype(np.uint8)


def carrier(code, n_frames, blocks, sfn0=0, a_psc=0.6, a_cpich=0.5, a_pccpch=0.5):
    """Chips (1 par chip) de n_frames trames ; blocks : un bloc de 246 bits par TTI (répétés si trop peu)."""
    S = U.scrambling_code(code)
    c1 = U.ovsf(256, 1)
    psc = U.PSC * (1 + 1j)
    out = np.zeros(n_frames * U.FRAME, np.complex64)
    assert sfn0 % 2 == 0
    for t in range(n_frames // 2):
        tb = blocks[t % len(blocks)]
        for j, fbits in enumerate(U.bch_encode(tb)):
            fr = 2 * t + j
            sym = (1 - 2 * fbits[0::2].astype(np.float32)) + 1j * (1 - 2 * fbits[1::2].astype(np.float32))
            sym = sym.reshape(15, 9)
            chips = np.zeros(U.FRAME, np.complex64)
            for sl in range(15):
                seg = np.zeros(U.SLOT, np.complex64)
                seg[256:] = np.repeat(sym[sl], 256) * np.tile(c1, 9) * a_pccpch
                chips[sl * U.SLOT:(sl + 1) * U.SLOT] = seg
            chips += a_cpich * (1 + 1j)
            chips *= S
            for sl in range(15):
                chips[sl * U.SLOT:sl * U.SLOT + 256] += a_psc * psc
            out[fr * U.FRAME:(fr + 1) * U.FRAME] = chips
    return out


def to_capture(chips, fs, f_off=0.0, snr_db=10.0, clock_ppm=0.0, delay_chips=1000.3, seed=0):
    """Chips → capture à fs : rééchantillonnage (avec une erreur d'horloge de clock_ppm), retard fractionnaire,
    décalage de fréquence et bruit."""
    t_out = np.arange(int(len(chips) / U.CHIP * fs)) / fs
    t_chip = t_out * U.CHIP * (1 + clock_ppm * 1e-6) - delay_chips
    # interpolation en sinus cardinal tronqué (rapide : par blocs, 8 chips de part et d'autre)
    k0 = np.floor(t_chip).astype(np.int64)
    frac = t_chip - k0
    y = np.zeros(len(t_out), np.complex64)
    for m in range(-8, 9):
        idx = k0 + m
        ok = (idx >= 0) & (idx < len(chips))
        wgt = np.sinc(frac - m) * (0.5 + 0.5 * np.cos(np.pi * (frac - m) / 9))
        y[ok] += (chips[idx[ok]] * wgt[ok]).astype(np.complex64)
    y *= np.exp(2j * np.pi * f_off * t_out).astype(np.complex64)
    rng = np.random.default_rng(seed)
    p = np.mean(np.abs(y) ** 2)
    nv = p / 10 ** (snr_db / 10)
    return (y + np.sqrt(nv / 2) * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))).astype(np.complex64)
