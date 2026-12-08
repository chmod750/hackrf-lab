"""LTE : codes correcteurs, adaptation de débit, recherche de cellules, MIB, SIB1 (signaux synthétiques).

Les identifiants utilisés ici sont inventés (MCC 001 de test ou valeurs arbitraires) : aucun
identifiant de cellule réelle ne doit figurer dans les tests (dépôt public)."""
from fractions import Fraction

import numpy as np
import pytest
from scipy.signal import resample_poly

from hackrf_lab import analysis, cells, lte as L, lte_rrc, lte_tx as T


def to_capture(x, n_rb, fs, f_off, cfo=0.0, snr_db=20, delay_s=0.0037, seed=3):
    """Échantillons de l'émetteur de test → capture à fs, porteuse décalée de f_off, bruit."""
    r = Fraction(fs / (L.SC * L.NFFT[n_rb])).limit_denominator(1000)
    y = resample_poly(x, r.numerator, r.denominator)
    y = y * np.exp(2j * np.pi * (f_off + cfo) * np.arange(len(y)) / fs)
    y = np.r_[np.zeros(int(fs * delay_s)), y]
    p = np.mean(np.abs(y) ** 2)
    rng = np.random.default_rng(seed)
    y = y + np.sqrt(p / 10 ** (snr_db / 10) / 2) * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))
    return (y / np.abs(y).max() * 0.6).astype(np.complex64)


# ------------------------------------------------------------------ briques

def test_sss_sequences_distinct():
    tab = L.sss_table(1)
    flat = tab.reshape(-1, 62)
    corr = flat @ flat.T / 62
    np.fill_diagonal(corr, 0)
    assert corr.max() < 0.6          # 336 séquences bien distinctes


def test_viterbi_tail_biting_roundtrip():
    rng = np.random.default_rng(0)
    for K in (40, 43, 57):
        b = rng.integers(0, 2, K).astype(np.uint8)
        e = L.conv_rate_match(L.conv_encode(b), 3 * K + 50)
        llr = (1 - 2.0 * e) + rng.normal(0, 0.7, len(e))
        assert np.array_equal(L.viterbi_tb(L.conv_rate_dematch(llr, K)), b)


def test_turbo_rate_matching_uses_turbo_column_permutation():
    """Régression : le turbo-code a sa propre permutation (TS 36.212 tab. 5.1.4-1), différente de
    celle du code convolutif ; avec la mauvaise, aucun SIB1 réel ne se décodait."""
    K, F = 280, 0
    D = K + 4
    R = -(-D // 32)
    st, pos, valid, _ = L.turbo_rm_map(K, F)
    y = np.r_[-np.ones(32 * R - D, int), np.arange(D)].reshape(R, 32)
    expect_v0 = [y[i, L.PERM_TC[j]] for j in range(32) for i in range(R)]
    assert list(pos[:32 * R]) == expect_v0
    assert L.PERM_TC[:4] == (0, 16, 8, 24) and L.PERM[:4] == (1, 17, 9, 25)


@pytest.mark.parametrize("tbs", [120, 256, 600])
def test_turbo_roundtrip_all_rv(tbs):
    rng = np.random.default_rng(tbs)
    data = rng.integers(0, 2, tbs).astype(np.uint8)
    blk = np.r_[data, L.crc24a(data)]
    K = L.cb_size(len(blk))
    F = K - len(blk)
    d = L.turbo_encode(np.r_[np.zeros(F, np.uint8), blk])
    acc = None
    for rv in (0, 2, 3, 1):
        e = L.turbo_rate_match(d, F, rv, int(1.2 * tbs))
        llr = (1 - 2.0 * e) + rng.normal(0, 1.0, len(e))
        acc = L.turbo_rate_dematch(llr, K, F, rv, acc)
    out = L.turbo_decode(acc, K, F, lambda b: np.array_equal(L.crc24a(b[F:F + tbs]), b[F + tbs:F + tbs + 24]))
    assert out is not None and np.array_equal(out[F:F + tbs], data)


def test_qpp_is_permutation():
    for K in (40, 280, 1056, 2112, 6144):
        assert sorted(L.qpp(K)) == list(range(K))


def test_dci_sizes_and_riv():
    assert L.dci_sizes(50) == (27, 13)
    assert L.dci_sizes(25)[0] == 25 and L.dci_sizes(100)[0] == 28
    for n in (25, 50, 100):
        for Lr, s in ((1, 0), (5, 3), (n, 0), (n // 2 + 3, 2)):
            if s + Lr <= n:
                assert L.from_riv(L.to_riv(Lr, s, n), n, n) == (Lr, s)


def test_distributed_mapping_is_injective():
    for n_rb in (25, 50, 100):
        nv = L.n_vrb_dl(n_rb)
        s0, s1 = L.distributed_prbs(n_rb, nv, 0)
        assert len(set(s0)) == nv and len(set(s1)) == nv and max(s0 + s1) < n_rb


def test_sib1_parse_roundtrip():
    raw = T.sib1_bytes(mcc="001", mnc="01", tac=0x1234, cid=0xABCDE01, band=7, sched=((16, []), (32, [3, 5])))
    s = lte_rrc.parse_bcch_dlsch(raw)
    assert s["type"] == "SIB1"
    assert s["plmn"][0]["mcc"] == "001" and s["plmn"][0]["mnc"] == "01"
    assert s["tac"] == 0x1234 and s["cell_identity"] == 0xABCDE01
    assert s["enb_id"] == 0xABCDE and s["local_cell_id"] == 0x01
    assert s["freq_band"] == 7 and s["q_rxlevmin_dbm"] == -128
    assert s["scheduling"] == [{"period_frames": 16, "sibs": [2]}, {"period_frames": 32, "sibs": [3, 5]}]
    assert s["si_window_ms"] == 5 and s["value_tag"] == 7


def test_bands_and_operators():
    assert lte_rrc.band_of(806.0e6) == {"band": 20, "earfcn": 6300, "mode": "FDD", "name": "800 MHz"}
    assert lte_rrc.band_of(1815.0e6)["earfcn"] == 1300
    assert lte_rrc.band_of(2680.0e6)["band"] == 7
    assert lte_rrc.operator_name("208", "15") == "Free"
    assert lte_rrc.operator_name("001", "01") is None


# ------------------------------------------------------------------ chaîne complète

@pytest.mark.parametrize("n_rb,ports,fmt,cell", [(25, 2, "1A", 123), (50, 4, "1C", 301), (6, 1, "1A", 17),
                                                  (100, 4, "1A", 211)])
def test_scan_end_to_end(n_rb, ports, fmt, cell):
    enb = T.Enb(cell=cell, n_rb=n_rb, ports=ports, dci_fmt=fmt,
                sib1=T.sib1_bytes(mcc="001", mnc="01", tac=0x0F0E, cid=0x1234567, band=20))
    fs, fc = (10e6, 800e6) if n_rb < 50 else (20e6, 800e6)
    f_off = 1.5e6 if n_rb < 50 else 0.3e6
    x = to_capture(enb.frames(101, 4), n_rb, fs, f_off, cfo=3.5e3, snr_db=18)
    res = L.scan(x, fs, fc)
    conf = [c for c in res["cells"] if c["confirmed"]]
    assert len(conf) == 1
    c = conf[0]
    assert c["pci"] == cell
    assert abs(c["f_dl_hz"] - (fc + f_off)) < 1
    assert abs(c["cfo_hz"] - 3.5e3) < 50
    assert c["mib"]["n_rb"] == n_rb and c["mib"]["ports"] == ports
    assert c["sib1_status"] == "lu"
    assert c["sib1"]["tac"] == 0x0F0E and c["sib1"]["cell_identity"] == 0x1234567
    assert res["ppm"] == pytest.approx(3.5e3 / (fc + f_off) * 1e6, abs=0.1)


def test_scan_reports_carrier_outside_capture():
    enb = T.Enb(cell=50, n_rb=50, ports=2)
    x = to_capture(enb.frames(0, 3), 50, 20e6, 6e6)       # 10 MHz centrés à +6 MHz : dépasse le bord
    c = [c for c in L.scan(x, 20e6, 1815e6)["cells"] if c["confirmed"]][0]
    assert c["pci"] == 50 and c["sib1_status"] == "hors capture"


def test_scan_nothing_in_noise():
    rng = np.random.default_rng(1)
    x = ((rng.standard_normal(400000) + 1j * rng.standard_normal(400000)) * 0.1).astype(np.complex64)
    assert [c for c in L.scan(x, 10e6, 806e6)["cells"] if c["confirmed"]] == []


def test_analysis_auto_picks_lte(store, make_capture):
    enb = T.Enb(cell=7, n_rb=25, ports=2, sib1=T.sib1_bytes(mcc="001", mnc="01"))
    x = to_capture(enb.frames(10, 3), 25, 8e6, -1.2e6)
    meta = make_capture(x, 945e6, 8e6)
    r = analysis.analyze(store, meta, None, None, mode="auto")
    assert r["mode"] == "lte" and r["auto"]["chosen"] == "lte"
    c = [c for c in r["decode"]["lte"]["cells"] if c["confirmed"]][0]
    assert c["pci"] == 7 and c["sib1"]["plmn"][0]["mcc"] == "001"


# ------------------------------------------------------------------ recherche par bandes

def test_plan_covers_band():
    for lo, hi, tag, _ in lte_rrc.DL_RANGES:
        centers = cells.plan(lo, hi)
        for f in np.arange(lo + 0.7, hi - 0.7, 0.1) * 1e6:
            assert any(abs(f - c) <= cells.HALF + 0.05e6 for c in centers), (tag, f)


def test_drop_aliases():
    real = dict(f_dl_hz=2680e6, pci=354, confirmed=True, capture_fc=2685.8e6, rsrp_dbfs=-42, mib={"n_rb": 100})
    alias = dict(f_dl_hz=2660e6, pci=354, confirmed=True, capture_fc=2667.2e6, rsrp_dbfs=-41, mib={"n_rb": 100})
    # même PCI à 20 MHz d'écart mais vraie porteuse (le filtre aurait effacé l'autre) : gardée
    other = dict(f_dl_hz=1835e6, pci=82, confirmed=True, capture_fc=1833.6e6, rsrp_dbfs=-50, mib={"n_rb": 100})
    first = dict(f_dl_hz=1815e6, pci=82, confirmed=True, capture_fc=1815e6, rsrp_dbfs=-48, mib={"n_rb": 100})
    kept = cells.drop_aliases([real, alias, other, first])
    assert alias not in kept and real in kept and other in kept and first in kept


def test_compare_surveys():
    def cell(f, pci, snr, band, sib1=True):
        return dict(f_dl_hz=f, pci=pci, confirmed=True, snr_db=snr, band_tag=band,
                    sib1={"plmn": [{"operator": "Test", "mcc": "001", "mnc": "01"}]} if sib1 else None)
    a = {"cells": [cell(806e6, 1, 12.0, "B20"), cell(2680e6, 5, 16.5, "B7"), cell(2627.5e6, 7, 1.3, "B7")]}
    b = {"cells": [cell(806e6, 1, 11.6, "B20"), cell(2680e6, 5, 6.0, "B7", sib1=False), cell(945e6, 9, 9.9, "B8")]}
    r = cells.compare(a, b)
    rows = {(x["f_mhz"], x["pci"]): x for x in r["rows"]}
    assert rows[(806.0, 1)]["delta_db"] == -0.4
    assert rows[(2627.5, 7)]["seen_b"] is False and rows[(945.0, 9)]["seen_a"] is False
    b7 = next(x for x in r["bands"] if x["band"] == "B7")
    assert b7["mean_delta_db"] == -10.5 and b7["only_a"] == 1 and b7["sib1_a"] == 2 and b7["sib1_b"] == 0
    assert [x["band"] for x in r["bands"]] == ["B20", "B8", "B7"]


def test_si_parse_lists_sibs():
    s = lte_rrc.parse_si(T.si_bytes([24, 12, 3]))
    assert s["type"] == "SystemInformation" and s["sibs"] == [24, 12, 3] and s["list_complete"]
    s = lte_rrc.parse_si(T.si_bytes([2, 3]))         # SIB2 non délimité : la liste s'arrête là
    assert s["sibs"] == [2] and s["n_sibs"] == 2 and not s["list_complete"]


def test_read_si_messages_long_capture():
    """SIB1 annonçant 3 messages SI (périodes 8, 16 et 32 trames, fenêtre de 10 ms) ; capture de 0,7 s
    lue par morceaux, horloge décalée de 4 ppm (dérive du début de trame à suivre)."""
    msgs = [(8, T.si_bytes([2], seed=1)), (16, T.si_bytes([3], seed=2)), (32, T.si_bytes([12, 5], seed=3))]
    sib1 = T.sib1_bytes(mcc="001", mnc="01", sched=((8, []), (16, [3]), (32, [12, 5])), window_ms=10)
    enb = T.Enb(cell=77, n_rb=25, ports=2, sib1=sib1, si=msgs, si_window=10)
    x = enb.frames(3, 70)
    fs = 10e6
    r = Fraction(fs / (L.SC * 512)).limit_denominator(1000)
    y = resample_poly(x, r.numerator, r.denominator)
    # horloge du récepteur à +4 ppm : fréquence et cadence décalées ensemble
    ppm = 4e-6
    n = np.arange(int(len(y) / (1 + ppm)))
    y = np.interp(n * (1 + ppm), np.arange(len(y)), y.real) + 1j * np.interp(n * (1 + ppm), np.arange(len(y)), y.imag)
    y = y * np.exp(2j * np.pi * (1.2e6 - 806e6 * ppm) * n / fs)
    rng = np.random.default_rng(0)
    y = y + 0.05 * np.sqrt(np.mean(np.abs(y) ** 2)) * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))
    y = (y / np.abs(y).max() * 0.6).astype(np.complex64)
    res = L.scan(y[:int(fs * 0.25)], fs, 806e6)
    c = [c for c in res["cells"] if c.get("sib1")][0]
    assert len(c["sib1"]["scheduling"]) == 3
    si = L.read_si(y, fs, c)
    assert [m["status"] for m in si] == ["lu", "lu", "lu"]
    assert [m["message"]["sibs"] for m in si] == [[2], [3], [12, 5]]
    assert [m["scheduled_sibs"] for m in si] == [[2], [3], [12, 5]]
    assert si[2]["hex"].startswith(msgs[2][1].hex())   # + bourrage jusqu'à la taille du bloc


# ------------------------------------------------------------------ contenu des SIB (pycrate)

def _si_message(sibs):
    """Message SystemInformation encodé (UPER) avec pycrate. Valeurs inventées."""
    from pycrate_asn1dir import RRCLTE
    m = RRCLTE.EUTRA_RRC_Definitions.BCCH_DL_SCH_Message
    m.set_val({"message": ("c1", ("systemInformation", {"criticalExtensions": (
        "systemInformation-r8", {"sib-TypeAndInfo": sibs})}))})
    return m.to_uper()


def _sib2(ul=24250, nsa=True):
    rrc = {"rach-ConfigCommon": {"preambleInfo": {"numberOfRA-Preambles": "n40"},
                                 "powerRampingParameters": {"powerRampingStep": "dB2",
                                                            "preambleInitialReceivedTargetPower": "dBm-100"},
                                 "ra-SupervisionInfo": {"preambleTransMax": "n8", "ra-ResponseWindowSize": "sf10",
                                                        "mac-ContentionResolutionTimer": "sf64"},
                                 "maxHARQ-Msg3Tx": 5},
           "bcch-Config": {"modificationPeriodCoeff": "n4"}, "pcch-Config": {"defaultPagingCycle": "rf128", "nB": "oneT"},
           "prach-Config": {"rootSequenceIndex": 1, "prach-ConfigInfo": {"prach-ConfigIndex": 3, "highSpeedFlag": False,
                                                                         "zeroCorrelationZoneConfig": 5, "prach-FreqOffset": 4}},
           "pdsch-ConfigCommon": {"referenceSignalPower": 15, "p-b": 1},
           "pusch-ConfigCommon": {"pusch-ConfigBasic": {"n-SB": 1, "hoppingMode": "interSubFrame", "pusch-HoppingOffset": 4,
                                                        "enable64QAM": False},
                                  "ul-ReferenceSignalsPUSCH": {"groupHoppingEnabled": False, "groupAssignmentPUSCH": 0,
                                                               "sequenceHoppingEnabled": False, "cyclicShift": 0}},
           "pucch-ConfigCommon": {"deltaPUCCH-Shift": "ds1", "nRB-CQI": 2, "nCS-AN": 0, "n1PUCCH-AN": 10},
           "soundingRS-UL-ConfigCommon": ("release", 0),
           "uplinkPowerControlCommon": {"p0-NominalPUSCH": -100, "alpha": "al08", "p0-NominalPUCCH": -110,
                                        "deltaFList-PUCCH": {"deltaF-PUCCH-Format1": "deltaF0", "deltaF-PUCCH-Format1b": "deltaF1",
                                                             "deltaF-PUCCH-Format2": "deltaF0", "deltaF-PUCCH-Format2a": "deltaF0",
                                                             "deltaF-PUCCH-Format2b": "deltaF0"},
                                        "deltaPreambleMsg3": 2},
           "ul-CyclicPrefixLength": "len1"}
    v = {"radioResourceConfigCommon": rrc,
         "ue-TimersAndConstants": {"t300": "ms1000", "t301": "ms1000", "t310": "ms1000", "n310": "n1",
                                   "t311": "ms10000", "n311": "n1"},
         "freqInfo": {"ul-CarrierFreq": ul, "ul-Bandwidth": "n50", "additionalSpectrumEmission": 1},
         "timeAlignmentTimerCommon": "infinity"}
    if nsa:
        v["plmn-InfoList-r15"] = [{"upperLayerIndication-r15": "true"}]
    return ("sib2", v)


def _sib5(earfcns):
    return ("sib5", {"interFreqCarrierFreqList": [
        {"dl-CarrierFreq": n, "q-RxLevMin": -64, "t-ReselectionEUTRA": 2, "threshX-High": 6, "threshX-Low": 2,
         "allowedMeasBandwidth": "mbw50", "presenceAntennaPort1": True, "neighCellConfig": (0, 2),
         "q-OffsetFreq": "dB0", "cellReselectionPriority": p,
         "interFreqNeighCellList": [{"physCellId": 7, "q-OffsetCell": "dB0"}]} for n, p in earfcns]})


def _sib6():
    return ("sib6", {"carrierFreqListUTRA-FDD": [
        {"carrierFreq": 10700, "cellReselectionPriority": 1, "threshX-High": 4, "threshX-Low": 2,
         "q-RxLevMin": -58, "p-MaxUTRA": 24, "q-QualMin": -18}], "t-ReselectionUTRA": 2})


def test_si_content_decoded():
    pytest.importorskip("pycrate_asn1dir")
    data = _si_message([_sib2(), ("sib3", {
        "cellReselectionInfoCommon": {"q-Hyst": "dB4"},
        "cellReselectionServingFreqInfo": {"s-NonIntraSearch": 8, "threshServingLow": 2, "cellReselectionPriority": 5},
        "intraFreqCellReselectionInfo": {"q-RxLevMin": -62, "s-IntraSearch": 31, "presenceAntennaPort1": True,
                                         "neighCellConfig": (0, 2), "t-ReselectionEUTRA": 1}}),
        _sib5([(6250, 3), (1400, 6)]), _sib6()])
    m = lte_rrc.parse_si_full(data)
    assert m["sibs"] == [2, 3, 5, 6] and m["list_complete"]
    c = m["content"]
    assert c["2"]["rs_power_dbm"] == 15 and c["2"]["nr_nsa"] is True
    assert c["2"]["ul"] == {"f_mhz": 842.0, "band": 20} and c["2"]["ul_bw_mhz"] == 10
    assert c["3"]["priority"] == 5 and c["3"]["q_rxlevmin_dbm"] == -124 and c["3"]["s_non_intra_search_db"] == 16
    assert [(x["f_mhz"], x["band"], x["priority"]) for x in c["5"]["carriers"]] == [(801.0, 20, 3), (1825.0, 3, 6)]
    assert "physCellId" not in repr(c) and c["5"]["carriers"][0]["n_neighbors"] == 1   # nombre seulement
    assert c["6"]["utra_fdd"][0]["f_mhz"] == 2140.0 and c["6"]["utra_fdd"][0]["band"] == "I"
    # sans pycrate (ou message illisible), la liste partielle reste disponible
    assert lte_rrc.decode_si(b"\x00\x01") is None


def test_announced_carriers():
    pytest.importorskip("pycrate_asn1dir")
    si = [{"hex": _si_message([_sib2(nsa=False), _sib5([(6250, 3), (1400, 6)])]).hex(), "status": "lu"},
          {"hex": _si_message([_sib6()]).hex(), "status": "lu"}]
    plmn = [{"mcc": "001", "mnc": "01", "operator": None}]
    res = {"cells": [
        {"f_dl_hz": 801.0e6, "pci": 1, "confirmed": True, "snr_db": 9.0, "sib1": {"plmn": plmn}, "si": si},
        {"f_dl_hz": 2140.0e6, "pci": 2, "confirmed": True, "snr_db": 4.0},
    ]}
    cells.enrich(res)
    a = cells.announced(res)
    (o,) = a["operators"]
    assert o["operator"] == "001-01" and o["nr_nsa"] is False
    assert [(x["f_mhz"], x["found"]) for x in o["carriers"]] == [(801.0, True), (1825.0, False)]
    assert [x["f_mhz"] for x in o["utra"]] == [2140.0]
    assert a["missing"] == [{"f_mhz": 1825.0, "band": 3, "meas_bw_mhz": 10, "operators": ["001-01"]}]


def test_survey_targets_announced_carrier(tmp_path, monkeypatch):
    """Recherche simulée : une cellule lue annonce (SIB5) une porteuse que la recherche rapide n'a pas vue ;
    la 3e passe la cherche avec des seuils abaissés et l'ajoute."""
    pytest.importorskip("pycrate_asn1dir")
    plmn = [{"mcc": "001", "mnc": "01", "operator": None}]
    si_msg = _si_message([_sib5([(6250, 3)])])          # annonce 801,0 MHz

    def fake_scan(x, fs, fc, f_lo=None, f_hi=None, ppm=None, x_full=None, min_score=0.02, min_ratio=10.0, **kw):
        out = []
        if f_lo <= 795.0e6 <= f_hi:      # visible partout
            out.append({"f_dl_hz": 795.0e6, "pci": 5, "confirmed": True, "snr_db": 10.0, "ppm": 0.0,
                        "mib": {}, "sib1": {"plmn": plmn}, "_sync": {"ok": 1}})
        if f_lo <= 801.0e6 <= f_hi and min_ratio < 10:   # seulement en mode sensible
            out.append({"f_dl_hz": 801.0e6, "pci": 9, "confirmed": True, "snr_db": 1.0, "ppm": 0.0,
                        "mib": {}, "sib1": {"plmn": plmn}, "_sync": {"ok": 1}})
        return {"cells": out, "ppm": 0.0}

    monkeypatch.setattr(L, "scan", fake_scan)
    monkeypatch.setattr(L, "read_si", lambda x, fs, c: [{"hex": si_msg.hex(), "status": "lu",
                                                         "message": lte_rrc.parse_si_full(si_msg)}]
                        if c["f_dl_hz"] == 795.0e6 else [])
    monkeypatch.setattr(cells.CellSurvey, "_capture_auto",
                        lambda self, path, fc, seconds, gain, amp: (np.zeros(2000, np.int8), dict(lna=0, vga=0)))

    class Hub:
        def json(self, **kw):
            pass

    s = cells.CellSurvey(Hub(), tmp_path)
    s.start(["B20"], nr=False)
    s.thread.join(timeout=30)
    assert s.state["error"] is None
    import json
    d = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert d["targeted"] == [{"f_mhz": 801.0, "operators": ["001-01"], "found": 1}]
    found = [c for c in d["cells"] if c["f_dl_hz"] == 801.0e6]
    assert found and found[0]["found_by"] == "SIB5"
    assert cells.announced(d)["missing"] == []


def test_plmn_info_and_operator_filter_keys():
    p = lte_rrc.plmn_info("208", "15")
    assert p == {"mcc": "208", "mnc": "15", "plmn": "208-15", "country": "France", "operator": "Free"}
    assert lte_rrc.plmn_info("001", "01")["country"] == "réseau de test"
    s = lte_rrc.parse_bcch_dlsch(T.sib1_bytes(mcc="001", mnc="01"))
    assert s["plmn"][0]["plmn"] == "001-01" and s["plmn"][0]["operator"] is None
    # recherche ancienne (PLMN sans pays) : enrich complète, et chaque cellule porte son opérateur
    res = {"cells": [{"f_dl_hz": 801e6, "pci": 1, "confirmed": True, "sib1": {"plmn": [{"mcc": "001", "mnc": "01"}]}},
                     {"f_dl_hz": 1825e6, "pci": 2, "confirmed": True}]}
    cells.enrich(res)
    assert [c["operator"] for c in res["cells"]] == ["001-01", cells.UNKNOWN_OP]
    assert res["cells"][0]["sib1"]["plmn"][0]["country"] == "réseau de test"
    sm = cells.summary(res)
    assert sm["001-01"]["plmns"] == ["001-01"] and cells.UNKNOWN_OP in sm


@pytest.mark.parametrize("load,lo,hi", [(0.0, 0, 3), (0.3, 25, 36), (0.7, 64, 76), (True, 97, 100)])
def test_rb_load_measures_synthetic_occupancy(load, lo, hi):
    """Charge descendante : part des RB occupés, retrouvée sur une cellule synthétique (RB tirés au hasard)."""
    enb = T.Enb(cell=123, n_rb=25, ports=2, load=load)
    x = to_capture(enb.frames(101, 5), 25, 10e6, 0.3e6, cfo=1e3, snr_db=15)
    c = [c for c in L.scan(x, 10e6, 800e6)["cells"] if c["confirmed"]][0]
    r = L.rb_load(x, 10e6, c)
    assert lo <= r["load_pct"] <= hi, r
    assert r["cfi_mean"] == 2.0 and r["rb_used"] == "25/25"
    assert cells.load_of(dict(load=[dict(r, snr_db=3.0), dict(r, snr_db=12.0, load_pct=-1)]))["load_pct"] == -1


def test_spectrum_extract_identique_a_l_indexation_directe():
    """Extraction par tranches contiguës : mêmes valeurs que l'ancienne indexation X[(sh + fftfreq) % L],
    bords du spectre et débit de sortie supérieur au débit d'entrée compris."""
    from scipy import fft as sfft
    rng = np.random.default_rng(0)
    x = (rng.standard_normal(100_003) + 1j * rng.standard_normal(100_003)).astype(np.complex64)
    sp = L.Spectrum(x, 15.36e6)
    for f in (0.0, 3.3e6, -7.6e6, 7.6e6, 123.4):
        for fo in (1.92e6, 7.68e6, 15.36e6, 30.72e6):
            nb = int(round(sp.L * fo / sp.fs))
            b = f * sp.L / sp.fs
            sh = int(round(b))
            j = L._fft_index(nb)
            Y = sp.X[(sh + j) % sp.L]
            if nb > sp.L:
                Y[np.abs(j) >= sp.L // 2] = 0
            ref = sfft.ifft(Y) * np.float32(nb / sp.L)
            res = (b - sh) * sp.fs / sp.L
            if res:
                ref = ref * np.exp(np.arange(nb, dtype=np.float32) * np.float32(-2 * np.pi * res / fo) * np.complex64(1j))
            assert np.allclose(sp.extract(f, fo, full=False), ref, atol=1e-5)
