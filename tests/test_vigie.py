"""Vigie (fausses antennes relais) et détecteur de balises GSM, sur des données synthétiques.

Identités inventées (TAC, ECI, PCI) ; les codes opérateurs (208-xx) sont publics. Fréquences quelconques."""
import json
import time
from pathlib import Path

import numpy as np

from hackrf_lab import cells, gsm, lte as L, lte_rrc, lte_tx as T, vigie
from tests.test_lte import to_capture

FS = 20e6


# ------------------------------------------------------------------ détecteur GSM (FCCH)

def test_fcch_found_in_noise_and_lte_like_signal():
    fc = 942.5e6
    x = gsm.synth_bcch(FS, 0.25, 943.0e6 - fc, snr_db=10)
    rng = np.random.default_rng(1)
    n = len(x)
    t = np.arange(n) / FS
    y = 0.05 * x + 0.02 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))     # balise faible
    y += 0.05 * np.exp(2j * np.pi * (951.2e6 + gsm.TONE_HZ - fc) * t)               # raie permanente : écartée
    r = gsm.detect_fcch(y.astype(np.complex64), FS, fc)
    assert [(g["arfcn"], g["f_mhz"], g["band"]) for g in r] == [(40, 943.0, "GSM 900")]
    assert r[0]["hits"] >= 4


def test_fcch_rejects_noise_and_random_tone_bursts():
    rng = np.random.default_rng(2)
    n = int(FS * 0.25)
    t = np.arange(n) / FS
    y = 0.02 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    assert gsm.detect_fcch(y.astype(np.complex64), FS, 942.5e6) == []
    # salves de ton à la bonne fréquence mais à des instants quelconques (pas le rythme de la multitrame)
    for t0 in rng.uniform(0.0, 0.24, 8):
        a, b = int(t0 * FS), int((t0 + 0.577e-3) * FS)
        y[a:b] += 0.5 * np.exp(2j * np.pi * (943.0e6 + gsm.TONE_HZ - 942.5e6) * t[a:b])
    assert gsm.detect_fcch(y.astype(np.complex64), FS, 942.5e6) == []


def test_gsm_channels():
    ch = {a: f for a, f, _ in gsm.channels(925e6, 960e6)}
    assert ch[975] == 925.2 and ch[1] == 935.2 and ch[124] == 959.8
    assert {a: f for a, f, _ in gsm.channels(1805e6, 1880e6)}[512] == 1805.2


# ------------------------------------------------------------------ règles de la vigie

def _cell(f, pci, mnc="15", tac=100, eci=None, ports=2, bw=10, snr=8.0, prio=5, sib5=(), sib7=False, nsa=True,
          sched=(3, 5), band="B3"):
    content = {"2": {"nr_nsa": nsa, "volte_skip": True}, "3": {"priority": prio},
               "5": {"carriers": [{"f_mhz": a, "priority": p} for a, p in sib5]}}
    if sib7:
        content["7"] = {"geran": [{"f_mhz": 935.2, "arfcn": 1, "priority": None if sib7 is True else sib7}]}
    return {"f_dl_hz": f * 1e6, "pci": pci, "confirmed": True, "snr_db": snr, "band_tag": band,
            "mib": {"ports": ports, "bw_mhz": bw},
            "sib1": {"plmn": [{"mcc": "208", "mnc": mnc}], "tac": tac, "cell_identity": eci if eci is not None else pci * 7,
                     "q_rxlevmin_dbm": -126, "scheduling": [{"sibs": [2]}, {"sibs": list(sched)}]},
            "si": [{"status": "lu", "message": {"content": content}}]}


def _normal(fsx=(1810.0, 1830.0, 1850.0)):
    """Trois cellules Free ordinaires, qui s'annoncent les unes les autres (SIB5)."""
    out = []
    for i, f in enumerate(fsx):
        out.append(_cell(f, 10 + i, sib5=[(g, 5) for g in fsx if g != f]))
    out.append(_cell(1860.0, 40, mnc="10", tac=900))           # une cellule SFR
    return out


def _search(i, cells_, gsm_carriers=None, bands=("B3", "B8")):
    r = {"id": f"2026010{i}-120000", "created": 1000.0 + i, "params": {"bands": list(bands)}, "cells": cells_}
    if gsm_carriers is not None:
        r["gsm"] = {"bands": ["B8"], "carriers": [{"arfcn": a, "f_mhz": 935 + 0.2 * a, "band": "GSM 900", "hits": 5,
                                                  "snr_db": 20.0} for a in gsm_carriers]}
    return r


def test_vigie_quiet_on_known_network():
    hist = [_search(i, _normal(), gsm_carriers=[40]) for i in range(3)]
    cur = _search(5, _normal(), gsm_carriers=[40])
    a = vigie.analyse(cur, hist + [cur])
    assert a["reference"]["n_searches"] == 3
    assert [c for c in a["cells"] if c["verdict"] != "info"] == []
    assert {g["code"] for g in a["global_findings"]} == {"gsm_connue"}


def test_vigie_nsa_compared_within_band():
    """Une cellule 800 MHz sans 5G NSA, quand l'opérateur ne l'annonce qu'en 1800 MHz : normal (pas d'ancre NSA
    sur cette bande). Sans NSA au milieu de cellules NSA de la même bande : signe faible."""
    hist = [_search(i, _normal(), gsm_carriers=[40], bands=("B3", "B8", "B20")) for i in range(3)]
    low = _cell(806.0, 77, nsa=False, band="B20", sib5=[(1810.0, 5)])
    cur = _search(5, _normal() + [low], gsm_carriers=[40], bands=("B3", "B8", "B20"))
    a = vigie.analyse(cur, hist + [cur])
    assert not any(x["code"] == "signature_nsa" for c in a["cells"] for x in c["findings"])
    odd = _cell(1830.0, 78, nsa=False, sib5=[(1810.0, 5)])
    cur = _search(6, _normal() + [odd], gsm_carriers=[40])
    a = vigie.analyse(cur, hist + [cur])
    (fc,) = [c for c in a["cells"] if c["pci"] == 78]
    assert "signature_nsa" in {x["code"] for x in fc["findings"]}


def test_vigie_flags_fake_cell():
    hist = [_search(i, _normal(), gsm_carriers=[40]) for i in range(3)]
    fake = _cell(1875.0, 99, tac=4242, ports=1, bw=5, snr=25.0, prio=5, sib7=7, nsa=False, sched=(3,))
    cur = _search(5, _normal() + [fake], gsm_carriers=[40, 60])
    a = vigie.analyse(cur, hist + [cur])
    assert a["verdict"] == "fort"
    (fc,) = [c for c in a["cells"] if c["pci"] == 99]
    codes = {x["code"] for x in fc["findings"]}
    assert {"retrogradation", "tac", "ports", "freq_inconnue", "bw", "sib_minimal", "signature_nsa", "fort_signal",
            "nouvelle"} <= codes
    assert fc["verdict"] == "fort"
    assert {g["code"] for g in a["global_findings"]} == {"gsm_connue", "gsm_nouvelle"}
    # textes sans identifiant de zone ni de cellule
    assert "4242" not in json.dumps(a)
    # les cellules ordinaires restent calmes
    assert all(c["verdict"] == "info" for c in a["cells"] if c["pci"] != 99)


def test_vigie_priority_and_other_operator_frequency():
    hist = [_search(i, _normal()) for i in range(2)]
    odd = _cell(1830.0, 11, prio=7, sib5=[(1810.0, 5), (1850.0, 5)])           # se met en tête
    thief = _cell(1860.0, 77, mnc="15", tac=100)                                # Free sur une porteuse SFR
    cur = _search(5, [c for c in _normal() if c["pci"] != 11] + [odd, thief])
    a = vigie.analyse(cur, hist + [cur])
    by = {c["pci"]: {x["code"] for x in c["findings"]} for c in a["cells"]}
    assert "priorite" in by[11]
    assert "freq_autre" in by[77]


def test_vigie_downgrade_by_priority_and_incomplete_sib1():
    """2G/3G annoncées sous la 4G : information ; au-dessus : signe fort (Rayhunter v2). SIB1 qui ne programme
    qu'un message SI : signe faible (Rayhunter « Incomplete SIB »)."""
    low = vigie.downgrade_findings({"3": {"priority": 6}, "7": {"geran": [{"priority": 2}]},
                                    "6": {"utra_fdd": [{"priority": 3}]}}, geran_seen=False)
    assert [(f["code"], f["level"]) for f in low] == [("sib7", "info")]
    high = vigie.downgrade_findings({"3": {"priority": 4}, "5": {"carriers": [{"priority": 5}]},
                                     "6": {"utra_fdd": [{"priority": 6}]}}, geran_seen=True)
    assert [(f["code"], f["level"]) for f in high] == [("retrogradation", "fort")]
    assert "3G" in high[0]["text"] and high[0]["rule"]["v"] == 2
    blind = vigie.downgrade_findings({"7": {"geran": [{"priority": 7}]}}, geran_seen=False)
    assert [(f["code"], f["level"]) for f in blind] == [("retrogradation", "moyen")]
    assert vigie.downgrade_findings({"3": {"priority": 6}}, geran_seen=False) == []

    lone = _cell(1830.0, 5)
    lone["sib1"]["scheduling"] = [{"sibs": [2]}]
    a = vigie.analyse(_search(1, [lone]), [])
    assert ("sib_incomplet", "faible") in {(x["code"], x["level"]) for x in a["cells"][0]["findings"]}
    a = vigie.analyse(_search(1, [_cell(1830.0, 5)]), [])
    assert not any(x["code"] == "sib_incomplet" for c in a["cells"] for x in c["findings"])


def test_vigie_test_plmn_without_reference():
    c = _cell(1830.0, 5)
    c["sib1"]["plmn"] = [{"mcc": "001", "mnc": "01"}]
    a = vigie.analyse(_search(1, [c]), [])
    assert a["verdict"] == "fort" and a["reference"]["n_searches"] == 0
    assert a["cells"][0]["findings"][0]["code"] == "plmn_test"
    assert {g["code"] for g in a["global_findings"]} == {"gsm_non_verifie"}


def test_vigie_on_decoded_synthetic_fake_cell():
    """Fausse cellule synthétique (1 antenne, PLMN de test 001-01), décodée par le récepteur LTE."""
    enb = T.Enb(cell=321, n_rb=25, ports=1, sib1=T.sib1_bytes(mcc="001", mnc="01", tac=0x0101, cid=0x0ABCDEF, band=3))
    x = to_capture(enb.frames(5, 4), 25, 10e6, 1.5e6, snr_db=18)
    res = L.scan(x, 10e6, 1840e6)
    for c in res["cells"]:
        c["band_tag"] = "B3"
    a = vigie.analyse({"id": "x", "created": 1.0, "params": {"bands": ["B3"]}, "cells": res["cells"]}, [])
    (c,) = a["cells"]
    assert c["pci"] == 321 and c["verdict"] == "fort"
    assert "plmn_test" in {x["code"] for x in c["findings"]}


# ------------------------------------------------------------------ recherche : balises GSM relevées en passant

def test_survey_records_gsm_beacons(tmp_path, monkeypatch):
    fc_seen = []

    def fake_capture(self, path, fc, seconds, gain, amp):
        fc_seen.append(fc)
        x = gsm.synth_bcch(FS, 0.25, 943.0e6 - fc, snr_db=15) * 0.3
        raw = np.empty(2 * len(x), np.int8)
        raw[0::2] = np.clip(np.round(x.real * 127), -127, 127)
        raw[1::2] = np.clip(np.round(x.imag * 127), -127, 127)
        return raw, dict(lna=0, vga=0)

    monkeypatch.setattr(cells.CellSurvey, "_capture_auto", fake_capture)
    monkeypatch.setattr(L, "scan", lambda *a, **k: {"cells": [], "ppm": None})

    class Hub:
        def json(self, **kw):
            pass

    s = cells.CellSurvey(Hub(), tmp_path)
    s.start(["B8"], nr=False)
    s.thread.join(timeout=60)
    assert s.state["error"] is None
    d = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert d["gsm"]["bands"] == ["B8"]
    assert [g["arfcn"] for g in d["gsm"]["carriers"]] == [40]


# ------------------------------------------------------------------ horloge des émetteurs (sans référence ni PLMN)

def test_fine_cfo_resolves_large_coarse_error():
    enb = T.Enb(cell=101, n_rb=25, ports=2, sib1=T.sib1_bytes(mcc="001", mnc="01"))
    x = to_capture(enb.frames(0, 12), 25, 10e6, 1.5e6, cfo=-1234.5, snr_db=10)
    c = [c for c in L.scan(x[:500000], 10e6, 1840e6, x_full=x)["cells"] if c["confirmed"]][0]
    for err in (0.0, 1500.0, -4000.0, 6000.0):     # estimation grossière fausse (cellules superposées)
        d = dict(c, cfo_hz=c["cfo_hz"] + err, _sync=dict(c["_sync"], f_shift=c["_sync"]["f_shift"] + err))
        r = L.fine_cfo(x, 10e6, d)
        assert abs(d["cfo_hz"] + r["resid_hz"] - (-1234.5)) < 1.0


def test_clock_outlier_found_in_one_capture():
    """Trois cellules dans une capture de 20 MHz ; le HackRF est à −3 ppm ; l'une a 1 ppm d'écart en plus."""
    fc = 1840e6
    x = 0
    for k, (cell, off, extra) in enumerate([(11, -6e6, 0.0), (22, 0.3e6, 0.0), (33, 6e6, 1.0)]):
        enb = T.Enb(cell=cell, n_rb=25, ports=2, sib1=T.sib1_bytes(mcc="001", mnc="01"), seed=k + 1)
        f = fc + off
        x = x + to_capture(enb.frames(0, 4), 25, FS, off, cfo=(-3.0 + extra) * 1e-6 * f, snr_db=15, seed=k)
    x = x.astype(np.complex64)
    res = L.scan(x[:int(FS * 0.04)], FS, fc, ppm=-3.0, x_full=x)
    conf = [c for c in res["cells"] if c["confirmed"]]
    assert sorted(c["pci"] for c in conf) == [11, 22, 33]

    for c in conf:
        cells._measure(x, c, fc, 1.0)
    result = {"cells": conf}
    ca = cells.clock_analysis(result)
    assert ca and ca["n"] == 3
    dev = {c["pci"]: c["clock_dev_ppm"] for c in conf}
    assert abs(dev[11]) < 0.01 and abs(dev[22]) < 0.01 and abs(dev[33] - 1.0) < 0.01
    a = vigie.analyse({"id": "x", "created": 1.0, "params": {"bands": ["B3"]}, "cells": conf}, [])
    by = {c["pci"]: c for c in a["cells"]}
    assert by[33]["findings"][0]["code"] == "horloge" and by[33]["findings"][0]["level"] == "moyen"   # pas revérifiée
    assert 11 not in by or all(f["code"] != "horloge" for f in by[11]["findings"])


def _clocked(pci, devs, f=1830.0, recheck=None, snr=8.0, ghost=False):
    c = _cell(f, pci, snr=snr)
    c["clock"] = [dict(t=t, ppm=-3.0 + 0.001 * t + d) for t, d in devs]
    if recheck is not None:
        c["clock"].append(dict(t=99.0, ppm=-3.0 + 0.099 + recheck, recheck=True))
    if ghost:
        c["ghost"] = True
    return c


def test_clock_verdicts_drift_recheck_and_ghost():
    normal = [_clocked(i, [(t, 0.002 * ((i + t) % 3 - 1))], f=1810.0 + i) for i, t in enumerate(range(0, 60, 6))]
    fake = _clocked(90, [(30, 1.2)], f=1875.0, recheck=1.19)          # confirmé par la 2e capture
    flaky = _clocked(91, [(35, 0.4)], f=1876.0, recheck=0.0)          # pas retrouvé : mesure perturbée
    ghost = _clocked(92, [(40, -5.5)], f=1877.0, ghost=True)
    r = _search(5, normal + [fake, flaky, ghost])
    ca = cells.clock_analysis(r)
    assert ca["degree"] == 2 and ca["scatter_ppm"] < 0.01
    assert fake["clock_check"] == "confirmée" and flaky["clock_check"] == "non confirmée"
    a = vigie.analyse(r, [])
    by = {c["pci"]: c for c in a["cells"]}
    assert by[90]["verdict"] == "fort" and any(f["code"] == "horloge" for f in by[90]["findings"])
    assert any(f["code"] == "horloge" and f["level"] == "faible" for f in by[91]["findings"])
    assert by[92]["verdict"] == "info" and by[92]["findings"][0]["code"] == "fantome"
    assert all(c["verdict"] == "info" for p, c in by.items() if p < 90)


def test_recheck_marks_ghost(monkeypatch):
    monkeypatch.setattr(cells.CellSurvey, "_capture_auto",
                        lambda self, path, fc, seconds, gain, amp: (np.zeros(20000, np.int8), dict(lna=0, vga=0)))
    monkeypatch.setattr(L, "scan", lambda *a, **k: {"cells": [], "ppm": None})
    c = {"f_dl_hz": 952.0e6, "pci": 5, "confirmed": True, "clock": [dict(t=1.0, ppm=-8.5)]}
    result = {"captures": [{"fc": 953.6e6}], "cells": [c]}
    s = cells.CellSurvey(None, "/tmp")
    s._recheck_take(c, s._recheck(result, Path("/tmp"), c, dict(lna=0, vga=0), False, -3.0, cells._Inline()))
    assert c["ghost"] is True and c["clock_check"] == "absente"
    assert abs(result["captures"][-1]["fc"] - 952.0e6) > 1e6


# ------------------------------------------------------------------ fuite d'oscillateur, signature, paging, horloge GSM

def test_dc_leak_seen_only_with_leak():
    out = {}
    for leak in (None, -35.0):
        enb = T.Enb(cell=101, n_rb=25, ports=2, sib1=T.sib1_bytes(mcc="001", mnc="01"))
        y = enb.frames(0, 6)
        if leak is not None:
            y = y + np.sqrt(np.mean(np.abs(y) ** 2) * 10 ** (leak / 10))       # raie au centre de la porteuse
        x = to_capture(y, 25, 10e6, 1.5e6, cfo=300.0, snr_db=15)
        c = [c for c in L.scan(x[:500000], 10e6, 1840e6, x_full=x)["cells"] if c["confirmed"]][0]
        out[leak] = L.dc_leak(x, 10e6, c)["excess_db"]
    assert out[None] < cells.DC_SUSPECT_DB <= out[-35.0]
    c = _cell(1830.0, 5)
    c["dc"] = [dict(fc=1825e6, excess_db=14.0, rel_db=-8.0), dict(fc=1835e6, excess_db=13.0, rel_db=-9.0)]
    assert vigie.dc_findings(c)[0]["level"] == "fort"
    c["dc"] = c["dc"][:1]
    assert vigie.dc_findings(c)[0]["level"] == "moyen"


def test_srsran_default_signature_recognised():
    from tests.test_lte import _si_message, _sib2
    name, v = _sib2(nsa=False)
    rc = v["radioResourceConfigCommon"]
    rc["rach-ConfigCommon"]["preambleInfo"]["numberOfRA-Preambles"] = "n52"
    rc["rach-ConfigCommon"]["powerRampingParameters"] = {"powerRampingStep": "dB6",
                                                         "preambleInitialReceivedTargetPower": "dBm-104"}
    rc["rach-ConfigCommon"]["ra-SupervisionInfo"].update({"preambleTransMax": "n10", "mac-ContentionResolutionTimer": "sf64"})
    rc["bcch-Config"]["modificationPeriodCoeff"] = "n16"
    rc["pcch-Config"] = {"defaultPagingCycle": "rf32", "nB": "oneT"}
    rc["prach-Config"].update({"rootSequenceIndex": 128})
    rc["prach-Config"]["prach-ConfigInfo"].update({"prach-ConfigIndex": 3, "zeroCorrelationZoneConfig": 5, "prach-FreqOffset": 4})
    rc["pdsch-ConfigCommon"]["referenceSignalPower"] = 0
    rc["pucch-ConfigCommon"].update({"nRB-CQI": 1, "n1PUCCH-AN": 12})
    rc["uplinkPowerControlCommon"].update({"p0-NominalPUSCH": -85, "alpha": "al07", "p0-NominalPUCCH": -107})
    v["ue-TimersAndConstants"].update({"t300": "ms2000", "t301": "ms100", "t310": "ms200", "n310": "n1"})
    m = lte_rrc.parse_si_full(_si_message([(name, v)]))
    c = _cell(1830.0, 5)
    c["si"] = [{"status": "lu", "message": m}]
    same, n = vigie.signature_match(c)["srsRAN 4G"]
    assert n >= 20 and same / n >= 0.9
    assert vigie.signature_findings(c)[0]["level"] == "fort"
    # un SIB2 d'opérateur ordinaire (celui des tests LTE) ne ressemble à aucun des deux exemples
    c["si"] = [{"status": "lu", "message": lte_rrc.parse_si_full(_si_message([_sib2()]))}]
    assert all(a / b < 0.5 for a, b in vigie.signature_match(c).values() if b)


def test_paging_message_counts_and_occasions():
    from pycrate_asn1dir import RRCLTE
    m = RRCLTE.EUTRA_RRC_Definitions.PCCH_Message
    m.set_val({"message": ("c1", ("paging", {"pagingRecordList": [
        {"ue-Identity": ("s-TMSI", {"mmec": (0x12, 8), "m-TMSI": (0x01020304, 32)}), "cn-Domain": "ps"},
        {"ue-Identity": ("imsi", [0, 0, 1, 0, 1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0]), "cn-Domain": "cs"}]}))})
    p = lte_rrc.parse_paging(m.to_uper())
    assert p == {"records": 2, "s_tmsi": 1, "imsi": 1, "other": 0, "cs": 1, "si_modification": False, "etws": False}
    assert L.paging_occasions("oneT", 32) == (1, (9,))
    assert L.paging_occasions("quarterT", 32) == (4, (9,))
    assert L.paging_occasions("fourT", 128) == (1, (0, 4, 5, 9))


def test_paging_rules():
    others = [dict(records=n, seconds=1.0) for n in (5, 12, 40)]
    c = _cell(1830.0, 5, snr=12.0)
    c["paging"] = dict(records=0, s_tmsi=0, imsi=0, seconds=1.0)
    assert vigie.paging_findings(c, others)[0]["code"] == "paging_absent"
    c["paging"] = dict(records=4, s_tmsi=1, imsi=3, seconds=1.0)
    assert [f["code"] for f in vigie.paging_findings(c, others)] == ["paging_imsi"]
    c["paging"] = dict(records=0, s_tmsi=0, imsi=0, seconds=1.0)
    assert vigie.paging_findings(c, others[:1]) == []          # pas assez de cellules pour comparer


def test_paging_absent_same_operator_and_history():
    """Chaque opérateur règle ses occasions d'appel : une cellule de l'opérateur A, peu appelé (2 par seconde),
    n'est pas comparée à la médiane d'un opérateur B très appelé ; « aucun appel » doit être improbable par hasard."""
    c = _cell(1830.0, 77, mnc="15", snr=12.0)
    c["paging"] = dict(records=0, s_tmsi=0, imsi=0, seconds=1.0)
    op = cells.operator_of(c)
    others = ([dict(records=n, seconds=1.0, operator=op) for n in (2, 2, 4)]
              + [dict(records=n, seconds=1.0, operator="autre") for n in (15, 28, 36, 39)])
    assert vigie.paging_findings(c, others) == []               # 2 attendus : zéro arrive une fois sur huit
    busy = [dict(o, records=o["records"] * 4) if o["operator"] == op else o for o in others]
    f = vigie.paging_findings(c, busy)
    assert [x["level"] for x in f] == ["moyen"] and "les autres cellules de l'opérateur" in f[0]["text"]
    f = vigie.paging_findings(c, busy, past=[7, 10, 0, 5])     # la même cellule était appelée avant
    assert [x["level"] for x in f] == ["faible"] and "dans 3 recherche(s) précédente(s)" in f[0]["text"]
    mid = [dict(o, records=3) if o["operator"] == op else o for o in others]
    assert [x["level"] for x in vigie.paging_findings(c, mid)] == ["faible"]   # 3 attendus : < 5 %
    assert [x["level"] for x in vigie.paging_findings(c, mid, past=[4, 6])] == ["info"]


def test_gsm_beacon_clock():
    fc, f_rf = 942.5e6, 943.0e6
    for ppm_true in (0.0, -3.0, 1.37):
        x = gsm.synth_bcch(FS, 0.25, f_rf - fc + ppm_true * 1e-6 * (f_rf + gsm.TONE_HZ), snr_db=10)
        (g,) = gsm.detect_fcch(x.astype(np.complex64), FS, fc, ppm=0.0)
        assert abs(g["ppm"] - ppm_true) < 0.05
    # écart à la dérive des cellules 4G → règle de la vigie
    r = _search(5, [_clocked(i, [(t, 0.0)], f=1810.0 + i) for i, t in enumerate(range(0, 60, 6))], gsm_carriers=[40])
    r["gsm"]["carriers"][0].update(ppm=-3.0 + 0.001 * 30 + 1.5, t=30.0, ppm_std=0.03)
    cells.clock_analysis(r)
    assert abs(r["gsm"]["carriers"][0]["clock_dev_ppm"] - 1.5) < 0.01
    level = lambda r: [g["level"] for g in vigie.analyse(r, [])["global_findings"] if g["code"] == "gsm_horloge"]  # noqa: E731
    assert level(r) == ["moyen"]                         # une seule mesure : jamais fort
    g = r["gsm"]["carriers"][0]
    for ppm2, want in ((-3.0 + 0.001 * 50 + 1.45, "fort"), (-3.0 + 0.001 * 50 + 0.05, "faible")):
        g["clock2"] = dict(t=50.0, ppm=ppm2, ppm_std=0.03)  # 2e capture (décodage de la balise) : même écart, ou non
        cells.clock_analysis(r)
        assert level(r) == [want]


# ------------------------------------------------------------------ copies de cellule, zone isolée, veille

def test_pci_twin_found_and_not_confused():
    fs = 10e6

    def cell(pci, seed, sfn, delay, cfo, scale=1.0):
        enb = T.Enb(cell=pci, n_rb=25, ports=2, sib1=T.sib1_bytes(mcc="001", mnc="01"), seed=seed)
        return scale * to_capture(enb.frames(sfn, 6), 25, fs, 1.5e6, cfo=cfo, snr_db=20, delay_s=delay, seed=seed)

    def mix(*xs):
        n = min(len(x) for x in xs)
        return sum(x[:n] for x in xs).astype(np.complex64)
    a = cell(77, 1, 100, 0.0037, 300.0)
    found = lambda x: [c.get("pci_twins") for c in L.scan(x, fs, 1840e6, want_sib1=False)["cells"] if c["confirmed"]]  # noqa: E731
    assert found(a.astype(np.complex64)) == [None]
    (tw,) = found(mix(a, cell(77, 2, 500, 0.0054, 310.0, scale=0.7)))           # copie : même PCI, autre trame
    assert len(tw) == 1 and abs(tw[0]["dt_us"] - 1700) < 5 and -5 < tw[0]["rel_db"] < -2
    assert found(mix(a, cell(80, 3, 300, 0.0061, 290.0, scale=0.7))) == [None]  # autre PCI, même racine PSS
    c = _cell(1830.0, 77)
    c["pci_twins"] = tw
    assert vigie.twin_findings(c)[0]["level"] == "fort"
    # deux captures de la cellule (fusion de la recherche) : jumeau dans les deux → fort ; dans une seule → faible
    from hackrf_lab import cells as CS
    for twins2, level in ((tw, "fort"), ([], "faible")):
        r = dict(cells=[])
        CS.CellSurvey._merge(r, dict(_cell(1830.0, 77), pci_twins=tw))
        CS.CellSurvey._merge(r, dict(_cell(1830.0, 77), pci_twins=twins2))
        (m,) = r["cells"]
        assert len(m["twin_obs"]) == 2 and [f["level"] for f in vigie.twin_findings(m)] == [level]


def test_tac_alone_within_one_search():
    normal = [_cell(1810.0 + 10 * i, 10 + i, tac=100) for i in range(3)]
    odd = _cell(1845.0, 50, tac=777, snr=15.0)
    a = vigie.analyse(_search(1, normal + [odd]), [])                # aucune recherche précédente
    by = {c["pci"]: {f["code"]: f["level"] for f in c["findings"]} for c in a["cells"]}
    assert by[50].get("tac") == "moyen" or by[50].get("tac_isole") == "moyen"
    assert all("tac_isole" not in by.get(p, {}) for p in (10, 11, 12))
    # même si cette zone figurait déjà dans une ancienne recherche, elle reste isolée dans celle-ci
    old = _search(0, [_cell(1845.0, 50, tac=777)])
    a = vigie.analyse(_search(1, normal + [odd]), [old])
    assert any(f["code"] == "tac_isole" for c in a["cells"] if c["pci"] == 50 for f in c["findings"])


def test_veille_round_journal_alert_and_postpone(tmp_path):
    from hackrf_lab import veille as V
    results = [_search(0, _normal())]
    sent = []

    class Hub:
        def json(self, **kw):
            sent.append(kw)

    class FakeSurvey:
        running = False
        state = None

        def start(self, bands, **kw):
            fake = _cell(1875.0, 99, tac=4242, ports=1, snr=25.0, prio=5, sib7=7)
            r = _search(len(results), _normal() + [fake])
            r["created"] = time.time()
            results.append(r)
            self.state = dict(result_id=r["id"], error=None, params=dict(note=kw.get("note", "")))

        def stop(self):
            pass

    busy = ["le Live est en marche"]
    v = V.Veille(Hub(), FakeSurvey(), lambda: busy.pop() if busy else None, lambda: results, tmp_path)
    v.start(interval_min=2, bands=["B3"])
    for _ in range(100):
        if v.state["rounds"] >= 1:
            break
        time.sleep(0.05)
    assert v.state["rounds"] == 0        # 1er passage : HackRF pris par l'utilisateur → reporté
    v.state["next_at"] = time.time()     # sans attendre 2 minutes
    for _ in range(200):
        if v.state["rounds"] >= 1:
            break
        time.sleep(0.05)
    v.stop()
    j = v.journal()
    assert [e["status"] for e in j] == ["fait", "reporté"]
    assert j[0]["verdict"] == "fort" and any(c["pci"] == 99 for c in j[0]["flagged"])
    assert any(m["type"] == "veille_alert" for m in sent)
    # cellules apparues / disparues entre deux tours
    app, gone = V.diff(results[0], results[1])
    assert [c["pci"] for c in app] == [99] and gone == []


def test_veille_journal_keeps_cell_loads():
    """Chaque tour garde la charge des cellules 4G mesurées (graphique de la veille), signal faible marqué."""
    from hackrf_lab import veille as V
    strong, weak = _cell(1810.0, 10), _cell(1830.0, 11, snr=4.0)
    strong["load"] = [dict(load_pct=12.5, peak_pct=40.0, cfi_mean=1.2, subframes=200, rb_used="50/50", snr_db=8.0)]
    weak["load"] = [dict(load_pct=35.0, peak_pct=90.0, cfi_mean=1.0, subframes=200, rb_used="48/50", snr_db=4.0)]
    r = _search(1, [strong, weak, _cell(1850.0, 12)])
    e = V.summarize(r, vigie.analyse(r, [r]))
    assert [(c["f_mhz"], c["load_pct"], c["weak"]) for c in e["loads"]] == [(1810.0, 12.5, False), (1830.0, 35.0, True)]


def test_veille_digest_regular_intermittent_new_gone():
    """Résumé d'une période : une cellule faible vue une fois sur trois est intermittente (pas « nouvelle ») ;
    nouvelle = régulière sur la période et jamais vue avant ; disparue = régulière avant, plus vue ; les bandes non
    explorées ne comptent pas ; un signe de la vigie répété est persistant."""
    from hackrf_lab import veille as V
    H = 3600.0
    base = _normal()                                     # 1810, 1830, 1850, 1860 MHz : toujours là
    old = _cell(1870.0, 70)                              # régulière avant, plus après
    faint = _cell(1865.0, 60, snr=0.5)                   # vue une fois sur trois
    new = _cell(1875.0, 90, tac=777)                     # nouvelle, zone isolée
    b8 = _cell(945.0, 54, band="B8")                     # bande explorée seulement sur la période
    ref = [dict(_search(i, base + [old], bands=("B3",)), created=10 * H + i * H, id=f"r{i}") for i in range(3)]
    win = [dict(_search(5 + i, base + [new] + ([faint] if i == 0 else []) + [b8], bands=("B3", "B8")),
                created=40 * H + i * H, id=f"w{i}") for i in range(3)]
    d = V.digest(ref + win, hours=24, now=43 * H)
    assert (d["n_searches"], d["n_ref"], d["ref_kind"]) == (3, 3, "période précédente")
    key = lambda xs: [(x["f_mhz"], x["seen"], x["covered"]) for x in xs]  # noqa: E731
    assert key(d["new"]) == [(1875.0, 3, 3)] and d["new"][0]["before"] == "0/3"
    assert key(d["gone"]) == [(1870.0, 3, 3)] and d["gone"][0]["now"] == "0/3"
    assert key(d["intermittent"]) == [(1865.0, 1, 3)]
    assert d["n_steady"] == 5                            # 4 cellules de base + la B8 (rien à comparer avant)
    persistent = {s["code"] for s in d["signs"] if s["persistent"]}
    assert "tac_isole" in persistent or "tac" in persistent
    # aucune recherche avant : rien à comparer, tout reste « régulier »
    d2 = V.digest(win, hours=24, now=43 * H)
    assert d2["ref_kind"] == "aucune" and d2["new"] == [] and d2["gone"] == []


def test_sites_group_cells_by_enb():
    """Stations de base : cellules regroupées par eNB et opérateur ; « déjà vue » compté sur les recherches qui
    ont exploré une de ses bandes ; cellules sans SIB1 comptées à part. Identités inventées."""
    def cell(f, pci, enb, sector, mnc="15", band="B3", snr=8.0):
        c = _cell(f, pci, mnc=mnc, band=band, snr=snr)
        c["sib1"].update(enb_id=enb, local_cell_id=sector)
        c["load"] = [{"snr_db": snr - 1, "load_pct": 10.0}, {"snr_db": snr, "load_pct": 30.0}]
        return c
    now = [cell(1810.0, 1, 500, 1), cell(806.0, 2, 500, 11, band="B20", snr=15.0), cell(1830.0, 3, 501, 2),
           cell(1860.0, 4, 500, 1, mnc="10")]                     # même n° chez un autre opérateur : autre station
    blind = _cell(1850.0, 5)
    del blind["sib1"]
    cur = _search(5, now + [blind], bands=("B3", "B20"))
    old = [_search(1, [cell(1810.0, 1, 500, 1)], bands=("B3",)), _search(2, [], bands=("B1",)),
           _search(3, [cell(1830.0, 3, 501, 2)], bands=("B3",))]
    s = cells.sites(cells.enrich(cur), [cells.enrich(r) for r in old] + [cur])
    assert s["unassigned"] == 1
    by = {(x["operator"], x["enb_id"]): x for x in s["sites"]}
    assert len(by) == 3
    big = max(s["sites"], key=lambda x: len(x["cells"]))
    assert big["enb_id"] == 500 and big["bands"] == ["B20", "B3"] and big["sectors"] == [1, 11]
    assert big["best_snr_db"] == 15.0 and [c["load_pct"] for c in big["cells"]] == [30.0, 30.0]
    assert (big["seen"], big["of"]) == (1, 2)       # la recherche B1 seule n'a exploré aucune de ses bandes
    assert sorted(op for op, enb in by if enb == 500) == ["Free", "SFR"]


def _enb_cell(f, pci, enb, sector=1, mnc="15", band="B3", snr=8.0, **kw):
    c = _cell(f, pci, mnc=mnc, band=band, snr=snr, **kw)
    c["sib1"].update(enb_id=enb, local_cell_id=sector)
    return c


def test_veille_digest_stations_new_and_gone():
    """« Ce qui a changé » par station : nouvelle = régulière sur la période, jamais vue avant alors que ses bandes
    étaient explorées ; disparue = régulière avant, plus vue ; une station dont les bandes n'étaient pas explorées
    avant ne compte pas comme nouvelle. Identités inventées."""
    from hackrf_lab import veille as V
    H = 3600.0
    base = [_enb_cell(1810.0, 1, 500), _enb_cell(1830.0, 2, 500, 2), _enb_cell(1850.0, 3, 501)]
    old = _enb_cell(1870.0, 70, 502)
    new = _enb_cell(1875.0, 90, 503, snr=20.0)
    b8 = _enb_cell(945.0, 54, 504, band="B8")
    ref = [dict(_search(i, base + [old], bands=("B3",)), created=10 * H + i * H, id=f"r{i}") for i in range(3)]
    win = [dict(_search(5 + i, base + [new, b8], bands=("B3", "B8")), created=40 * H + i * H, id=f"w{i}")
           for i in range(3)]
    st = V.digest(ref + win, hours=24, now=43 * H)["stations"]
    assert [(x["enb_id"], x["seen"], x["covered"], x["before"], x["bands"]) for x in st["new"]] == [(503, 3, 3, "0/3", ["B3"])]
    assert [(x["enb_id"], x["now"]) for x in st["gone"]] == [(502, "0/3")]
    assert st["n_steady"] == 3                     # 500 (2 cellules), 501, et 504 (B8 jamais explorée avant)


def test_vigie_unknown_station():
    """Cellule nouvelle sur une station jamais vue, quand l'opérateur a au moins 3 stations connues : moyen si
    reçue fort, faible sinon ; une nouvelle bande sur une station connue n'est pas signalée."""
    known = [_enb_cell(1810.0, 1, 500), _enb_cell(1830.0, 2, 501), _enb_cell(1850.0, 3, 502)]
    hist = [_search(i, known) for i in range(3)]

    def codes(extra):
        cur = _search(5, known + [extra])
        a = vigie.analyse(cur, hist + [cur])
        return {(x["code"], x["level"]) for c in a["cells"] if c["pci"] == extra["pci"] for x in c["findings"]}
    assert ("station_inconnue", "moyen") in codes(_enb_cell(1875.0, 90, 777, snr=20.0))
    assert ("station_inconnue", "faible") in codes(_enb_cell(1875.0, 91, 777, snr=3.0))
    assert not any(k == "station_inconnue" for k, _ in codes(_enb_cell(1875.0, 92, 501, sector=11, snr=20.0)))
    few = [_search(i, known[:2]) for i in range(3)]          # 2 stations connues seulement : pas de jugement
    cur = _search(5, known[:2] + [_enb_cell(1875.0, 93, 777, snr=20.0)])
    assert not any(x["code"] == "station_inconnue" for c in vigie.analyse(cur, few + [cur])["cells"] for x in c["findings"])


# ------------------------------------------------------------------ profil : IMSI catcher ou SMS blaster

def _gsm_cell(mnc="01", lac=500, decoded=40, assignments=2, paging_ids=30):
    return {"mcc": "208", "mnc": mnc, "operator": "Orange", "lac": lac, "cell_id": lac * 3,
            "ccch": {"decoded": decoded, "assignments": assignments, "paging_ids": paging_ids, "imsi": 0, "seconds": 2.0}}


def test_fake_4g_cell_profiled_as_imsi_catcher():
    hist = [_search(i, _normal(), gsm_carriers=[40]) for i in range(3)]
    fake = _cell(1875.0, 99, tac=4242, ports=1, bw=5, snr=25.0, sib7=7, nsa=False, sched=(3,))
    cur = _search(5, _normal() + [fake], gsm_carriers=[40])
    p = vigie.analyse(cur, hist + [cur])["profile"]
    assert p["kind"] == "imsi_catcher" and p["sms"] == 0
    # rien de suspect : pas de profil
    quiet = _search(6, _normal(), gsm_carriers=[40])
    assert vigie.analyse(quiet, hist + [quiet])["profile"] is None


def test_back_to_back_assignments_profiled_as_sms_blaster():
    """Balise 2G nouvelle et forte dont le CCCH n'attribue que des canaux, sans appel de recherche : déroulé d'un
    SMS blaster. Les autres balises de l'opérateur, ordinaires, restent calmes."""
    hist = [_search(i, _normal(), gsm_carriers=[40, 50]) for i in range(3)]
    for r in hist:
        for g in r["gsm"]["carriers"]:
            g["cell"] = _gsm_cell(lac=500)
    cur = _search(5, _normal(), gsm_carriers=[40, 50, 60])
    cur["gsm"]["carriers"][0]["cell"] = _gsm_cell(lac=500)
    cur["gsm"]["carriers"][1]["cell"] = _gsm_cell(lac=500, assignments=3)
    cur["gsm"]["carriers"][2]["cell"] = _gsm_cell(lac=777, assignments=24, paging_ids=0)
    a = vigie.analyse(cur, hist + [cur])
    (f,) = [g for g in a["global_findings"] if g["code"] == "gsm_assignations"]
    assert f["level"] == "fort" and "947" in f["text"] and "60 %" in f["text"]
    assert f["rule"]["v"] == 1
    assert a["profile"]["kind"] == "sms_blaster"
    assert "777" not in json.dumps(a)                       # zone jamais recopiée dans les textes
    # balise occupée mais avec des appels de recherche, au milieu de balises tout aussi occupées : rien
    assert vigie.assignment_findings({"cell": _gsm_cell(assignments=12)}, [{"cell": _gsm_cell(assignments=10)}],
                                     "Balise", "Orange") == []
    # trop peu de blocs lus : pas de jugement
    assert vigie.assignment_findings({"cell": _gsm_cell(decoded=10, assignments=8, paging_ids=0)}, [], "B", "O") == []


def _caps(band, rms, n=2):
    return [{"fc": 1.84e9, "band": band, "lna": 24, "vga": 20, "rms": rms, "clip_pct": 0.0} for _ in range(n)]


def test_4g_jamming_missing_cells_and_level_rise():
    hist = []
    for i in range(3):
        r = _search(i, _normal(), gsm_carriers=[40], bands=("B3",))
        r["captures"] = _caps("B3", 8.0)
        hist.append(r)
    # cellules habituelles disparues et niveau reçu monté de 20 dB, sans balise 2G suspecte : moyen
    cur = _search(5, [_cell(1860.0, 40, mnc="10", tac=900)], gsm_carriers=[40], bands=("B3",))
    cur["captures"] = _caps("B3", 80.0)
    a = vigie.analyse(cur, hist + [cur])
    (j,) = [g for g in a["global_findings"] if g["code"] == "brouillage_4g"]
    assert j["level"] == "moyen" and "3 des 4" in j["text"] and "20 dB" in j["text"]
    assert a["profile"]["kind"] == "indetermine"           # brouillage seul : ni l'un ni l'autre
    # avec une nouvelle balise 2G forte : fort, et profil SMS blaster
    cur2 = _search(6, [_cell(1860.0, 40, mnc="10", tac=900)], gsm_carriers=[40, 60], bands=("B3",))
    cur2["captures"] = _caps("B3", 80.0)
    a = vigie.analyse(cur2, hist + [cur2])
    (j,) = [g for g in a["global_findings"] if g["code"] == "brouillage_4g"]
    assert j["level"] == "fort" and a["profile"]["kind"] == "sms_blaster"
    # autre antenne que la référence : pas de comparaison
    cur3 = _search(7, [_cell(1860.0, 40, mnc="10", tac=900)], gsm_carriers=[40], bands=("B3",))
    cur3["params"]["antenna"] = "dipole"
    for r in hist:
        r["params"]["antenna"] = "ant500"
    assert not any(g["code"] == "brouillage_4g" for g in vigie.analyse(cur3, hist + [cur3])["global_findings"])


def test_veille_journal_keeps_profile():
    from hackrf_lab import veille
    hist = [_search(i, _normal(), gsm_carriers=[40]) for i in range(3)]
    fake = _cell(1875.0, 99, tac=4242, ports=1, bw=5, snr=25.0, sib7=7, nsa=False, sched=(3,))
    cur = _search(5, _normal() + [fake], gsm_carriers=[40])
    e = veille.summarize(cur, vigie.analyse(cur, hist + [cur]), hist[-1])
    assert e["profile"] == "imsi_catcher"


# ------------------------------------------------------------------ synchronisation des cellules, SI13

def test_lte_frame_timing_measured_per_cell():
    """Deux cellules d'une même capture, trames décalées de 2,1 ms : l'instant de trame lu (début de trame,
    modulo 10 ms) donne bien cet écart."""
    fs = 10e6

    def cell(pci, f_off, delay, seed):
        enb = T.Enb(cell=pci, n_rb=25, ports=2, sib1=T.sib1_bytes(mcc="001", mnc="01"), seed=seed)
        return to_capture(enb.frames(100, 6), 25, fs, f_off, snr_db=25, delay_s=delay, seed=seed)
    a, b = cell(31, -2.2e6, 0.0037, 1), cell(76, 2.2e6, 0.0058, 2)
    n = min(len(a), len(b))
    x = (0.5 * a[:n] + 0.5 * b[:n]).astype(np.complex64)
    got = {c["pci"]: c["_sync"]["frame_1920"] / 1.92 for c in L.scan(x, fs, 1840e6, want_sib1=False)["cells"]
           if c["confirmed"]}
    assert set(got) == {31, 76}
    assert abs(vigie._circ(got[76], got[31], 10000.0) - 2100) < 3


def _fcell(f, pci, us, caps=((1840e6, 1.0),), mnc="15"):
    c = _cell(f, pci, mnc=mnc)
    c["frame"] = [dict(fc=fc, t=t, us=us) for fc, t in caps]
    return c


def test_lte_desynchronised_cell():
    """Opérateur dont les cellules sont alignées (référence et recherche) : une cellule décalée de 3 ms est
    signalée ; sans référence alignée, rien."""
    hist = []
    for i in range(3):
        cs = [_fcell(1810.0, 10, 1000.0 + 3 * i, caps=((1820e6, float(i)),)),
              _fcell(1830.0, 11, 1012.0, caps=((1820e6, float(i)),))]
        hist.append(_search(i, cs))
    cur_cells = [_fcell(1810.0, 10, 4000.0, caps=((1820e6, 9.0),)), _fcell(1830.0, 11, 4010.0, caps=((1820e6, 9.0),)),
                 _fcell(1825.0, 99, 7100.0, caps=((1820e6, 9.0), (1830e6, 10.0))),
                 _fcell(1835.0, 12, 4005.0, caps=((1830e6, 10.0),))]
    cur = _search(5, cur_cells)
    a = vigie.analyse(cur, hist + [cur])
    (fc,) = [c for c in a["cells"] if c["pci"] == 99]
    (f,) = [x for x in fc["findings"] if x["code"] == "lte_desynchro"]
    assert f["level"] == "fort"                                  # vu dans deux captures
    assert not any(x["code"] == "lte_desynchro" for c in a["cells"] if c["pci"] != 99 for x in c["findings"])
    # opérateur qui ne synchronise pas ses cellules : rien
    for r in hist:
        r["cells"][1]["frame"][0]["us"] = 6000.0
    cur["cells"][1]["frame"][0]["us"] = 9000.0
    cur["cells"][3]["frame"][0]["us"] = 2000.0
    a = vigie.analyse(cur, hist + [cur])
    assert not any(x["code"] == "lte_desynchro" for c in a["cells"] for x in c["findings"])


def test_nr_desynchronised_cell():
    def cell(pci, t0, mib=True):
        # faisceaux 0 à 3 aux symboles 2, 8, 16, 22 après le début de la demi-trame t0 (ms)
        return dict(pci=pci, mib={"sfn": 1} if mib else None,
                    ssb=[dict(index=i, t_ms=t0 + (2 + 6 * (i % 2) + 14 * (i // 2)) / 28) for i in range(4)])
    e1 = dict(ss_ref_mhz=3650.0, capture_fc=3650e6, cells=[cell(10, 3.000), cell(11, 3.004)])
    e2 = dict(ss_ref_mhz=3655.0, capture_fc=3650e6, cells=[cell(500, 4.300)])
    fs = vigie.nr_sync_findings([e1, e2])
    assert [(f["code"], f["level"]) for f in fs] == [("nr_desynchro", "fort")] and "PCI 500" in fs[0]["text"]
    assert vigie.nr_sync_findings([e1]) == []
    two = vigie.nr_sync_findings([dict(e1, cells=[cell(10, 3.0), cell(12, 1.0)])])
    assert {f["level"] for f in two} == {"faible"} and len(two) == 2
    # autres captures : jamais comparées entre elles
    assert vigie.nr_sync_findings([e1, dict(e2, capture_fc=3662e6)]) == []


def test_gsm_beacon_without_gprs():
    def car(arfcn, si):
        return {"arfcn": arfcn, "f_mhz": 935 + 0.2 * arfcn, "snr_db": 20.0,
                "cell": {"mcc": "208", "mnc": "01", "operator": "Orange", "lac": 5, "si": si}}
    full = ["SI1", "SI13", "SI2", "SI3", "SI4"]
    cs = [car(40, full), car(42, full), car(60, ["SI1", "SI2", "SI3", "SI4"])]
    fs = [f for f in vigie.gsm_cell_findings(cs) if f["code"] == "gsm_sans_gprs"]
    assert len(fs) == 1 and fs[0]["level"] == "moyen" and "947" in fs[0]["text"]
    cs[1]["cell"]["si"] = ["SI1", "SI2", "SI3", "SI4"]          # l'opérateur n'en diffuse pas partout : rien
    assert not [f for f in vigie.gsm_cell_findings(cs) if f["code"] == "gsm_sans_gprs"]


def test_chaque_signe_a_un_nom():
    """Chaque code de signe émis par la vigie a un nom lisible (affiché à la place du code dans le journal)."""
    import ast
    codes = set()
    for p in (Path(__file__).resolve().parent.parent / "hackrf_lab").rglob("*.py"):
        for n in ast.walk(ast.parse(p.read_text())):
            if (isinstance(n, ast.Call) and getattr(n.func, "id", None) == "_finding" and len(n.args) >= 2
                    and isinstance(n.args[1], ast.Constant)):
                codes.add(n.args[1].value)
    assert len(codes) > 80
    assert sorted(codes - set(vigie.SIGN_NAMES)) == []
    assert vigie.sign_name("horloge") == "horloge décalée" and vigie.sign_name("inconnu") == "inconnu"
