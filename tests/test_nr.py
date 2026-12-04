"""5G NR : SSB synthétiques (nr_tx) lus par nr.scan, et passe 5G de la recherche avec captures simulées."""
import json

import numpy as np

from hackrf_lab import cells, lte as L, nr, nr_sib1, nr_tx


def _ss(fc, off_lo=1e6):
    return nr.gscn_ref(fc + off_lo, fc + off_lo + 1.44e6)[0][0]


def test_polar_pbch_round_trip():
    mib24 = nr.mib_bits(321, k_ssb=5, pdcch_sib1=0x4A, barred=True)
    for issb in (0, 5):
        b = nr.pbch_encode(mib24, 321 & 0xF, 1, 5, issb, 777)
        llr = 8.0 * (1 - 2 * b.astype(float))
        m = nr.pbch_decode_soft(llr, 777)
        assert m and m["sfn"] == 321 and m["half_frame"] == 1 and m["k_ssb"] == 5
        assert m["pdcch_config_sib1"] == 0x4A and m["cell_barred"] is True


def test_scan_reads_pci_beams_mib():
    fc = 3550e6
    ss = _ss(fc)
    y = nr_tx.burst(pci=517, beams=(0, 1, 2, 3), sfn=100, ms=45, period_ms=20, f_rf=ss)
    for snr in (15, -3):
        (e,) = nr.scan(nr_tx.to_capture(y, 20e6, ss - fc, snr_db=snr, seed=snr + 10), 20e6, fc)
        assert e["gscn"] == nr.gscn_ref(ss - 1, ss + 1)[0][1] and not e["ambiguous"]
        (c,) = e["cells"]
        assert c["pci"] == 517 and c["ssb_indices"] == [0, 1, 2, 3]
        assert c["mib"]["sfn"] == 100 and e["beams"] == 4 and e["period_ms"] == 20.0
    json.dumps(e)                       # enregistrable tel quel


def test_scan_quiet_on_noise_and_lte_band():
    rng = np.random.default_rng(1)
    x = (0.1 * (rng.standard_normal(900_000) + 1j * rng.standard_normal(900_000))).astype(np.complex64)
    assert nr.scan(x, 20e6, 3650e6) == []


def test_nr_plan_covers_blocks():
    assert cells.nr_plan([(3490.0, 3570.0, 12.0)]) == [3494e6, 3506e6, 3518e6, 3530e6, 3542e6, 3554e6, 3566e6]
    assert cells.nr_plan([(3700.0, 3705.0, 8.0), (3702.0, 3710.0, 8.0)]) == [3702.5e6]
    assert cells.nr_plan([]) == []


def _sib1_bytes(mcc=(0, 0, 1), mnc=(0, 1)):
    from pycrate_asn1dir import RRCNR
    m = RRCNR.NR_RRC_Definitions.BCCH_DL_SCH_Message
    m.set_val({"message": ("c1", ("systemInformationBlockType1", {
        "cellSelectionInfo": {"q-RxLevMin": -70},
        "cellAccessRelatedInfo": {"plmn-IdentityInfoList": [{
            "plmn-IdentityList": [{"mcc": list(mcc), "mnc": list(mnc)}], "trackingAreaCode": (0x1234, 24),
            "cellIdentity": (0x123456789, 36), "cellReservedForOperatorUse": "notReserved"}]}}))})
    return m.to_uper()


def _read(y, geo, snr, seed=1, fc_off=0.2e6):
    fc = round(geo["f_center"] / 1e5) * 1e5 + fc_off
    x = nr_tx.to_capture_fs(y, nr_sib1.FS2, 20e6, geo["f_center"] - fc, snr_db=snr, seed=seed)
    (e,) = [e for e in nr.scan(x[:int(20e6 * 0.045)], 20e6, fc) if e["cells"]]
    return nr_sib1.read_sib1(x, 20e6, fc, e["ss_ref_mhz"] * 1e6, e["cells"][0], 0.0)


def test_sib1_synthetic_coreset_variants():
    """PDCCH (DCI SI-RNTI, code polaire) → PDSCH (LDPC) → SIB1 : CORESET#0 de 48 ou 24 RB, 1 ou 2 symboles."""
    ss = _ss(3550e6, 0)
    sib = _sib1_bytes()
    for cs0, ss0, beams, snr in ((12, 5, (0, 1), 12), (1, 2, (0,), 8), (13, 0, (1,), 3)):
        nrb = nr_sib1.CORESET0[cs0][0]
        y, geo = nr_tx.sib1_signal(517, ss, sib, coreset0=cs0, ss0=ss0, beams=beams, ms=60, rb=(2, min(24, nrb - 4)))
        r = _read(y, geo, snr)
        assert r["ok"], (cs0, r.get("why"))
        (p,) = r["sib1"]["plmn"]
        assert (p["mcc"], p["mnc"], p["tac"], p["nci"]) == ("001", "01", 0x1234, 0x123456789)
        assert r["sib1"]["q_rxlevmin_dbm"] == -140


def test_sib1_repetitions_combined():
    """MCS élevé, RSB faible : une réception seule ne suffit pas, les répétitions (RV 0, 2, 3, 1) combinées oui."""
    ss = _ss(3550e6, 0)
    y, geo = nr_tx.sib1_signal(211, ss, _sib1_bytes(), beams=(0,), ms=100, mcs=9, rb=(2, 8))
    r = _read(y, geo, 2.0, seed=4)
    assert r["ok"] and r["combined"] >= 2


def test_sib1_parse_and_carrier_span():
    d = nr_sib1.parse_sib1(_sib1_bytes((2, 0, 8), (1, 5)))
    assert d["plmn"][0]["mcc"] == "208" and d["plmn"][0]["mnc"] == "15"
    sib = dict(offset_to_point_a=34, carrier_prb=189, carrier_scs_khz=30, offset_to_carrier=0)
    lo, hi = nr_sib1.carrier_span(3600.0e6, 12, sib)
    assert (round(hi - lo, 2), round(lo, 2)) == (68.04, round(3600.0 - 3.6 - 0.18 - 6.12, 2))
    assert nr_sib1.tbs(32, 12, 3, 1) == 1064 and nr_sib1.dci_size(48) == 39
    assert nr_sib1.riv_decode(nr_sib1.riv_encode(5, 32, 48), 48) == (5, 32)


def test_survey_nr_pass(tmp_path, monkeypatch):
    """Recherche simulée : SSB sur la bande, puis capture centrée sur le CORESET#0 et SIB1 lu → opérateur du PLMN."""
    ss = _ss(3550e6, 0)
    y, geo = nr_tx.sib1_signal(211, ss, _sib1_bytes(), beams=(0, 2), ms=360, rb=(2, 24))

    def fake_capture(self, path, fc, seconds, gain, amp):
        n = int(cells.FS * seconds)
        if abs(geo["f_center"] - fc) < 8e6:
            x = nr_tx.to_capture_fs(y, nr_sib1.FS2, cells.FS, geo["f_center"] - fc, snr_db=12)[:n]
        else:
            x = nr_tx.to_capture_fs(np.zeros(len(y)), nr_sib1.FS2, cells.FS, 0, snr_db=12, ref_power=1.0)[:n]
        x = x / np.max(np.abs(x)) * 0.5
        raw = np.empty(2 * len(x), np.int8)
        raw[0::2] = np.round(x.real * 127)
        raw[1::2] = np.round(x.imag * 127)
        return raw, dict(lna=0, vga=0)

    monkeypatch.setattr(cells.CellSurvey, "_capture_auto", fake_capture)
    monkeypatch.setattr(L, "scan", lambda *a, **k: {"cells": [], "ppm": None})
    monkeypatch.setattr(cells, "nr_energy", lambda *a, **k: [])      # rien au balayage : SSB lus quand même
    monkeypatch.setattr(cells, "NR_RANGE", (3540, 3560))

    class Hub:
        def json(self, **kw):
            pass

    s = cells.CellSurvey(Hub(), tmp_path)
    s.start(["n78"], nr=True)
    s.thread.join(timeout=300)
    assert s.state["error"] is None
    d = cells.enrich(json.loads(next(tmp_path.glob("*.json")).read_text()))
    assert d["nr"] == [] and [c["fc"] for c in d["captures"] if c["band"] == "n78" and not c.get("purpose")] == [3544e6, 3556e6]
    assert [c for c in d["captures"] if c.get("purpose") == "SIB1"]
    (e,) = d["nr_ssb"]
    c = e["cells"][0]
    assert c["pci"] == 211 and c["mib"]["sfn"] == 100 and c["sib1_read"]["ok"]
    assert e["operator"] == "001-01" and e["operator_source"] == "SIB1 (PLMN)"


def test_nr_operator_from_french_plan_and_vigie():
    from hackrf_lab import vigie
    assert cells.nr_operator(3600.0) == "Bouygues Telecom" and cells.nr_operator(3780.0) == "Orange"
    assert cells.nr_operator(3571.0) is None            # SSB à cheval sur deux blocs
    assert cells.nr_operator(3450.0) is None            # 3410–3490 : pas de mobile
    mib = dict(sfn=1)
    r = dict(cells=[], nr_ssb=[dict(ss_ref_mhz=3520.0, cells=[dict(pci=1, mib=mib)]),
                               dict(ss_ref_mhz=3450.0, cells=[dict(pci=2, mib=mib)]),
                               dict(ss_ref_mhz=3460.0, cells=[dict(pci=3, mib=None)]),
                               dict(ss_ref_mhz=3466.0, cells=[])])
    cells.nr_operators(r)
    assert [e["operator"] for e in r["nr_ssb"]] == ["SFR", None, None, None]
    assert "supposée" in r["nr_ssb"][0]["operator_source"]
    assert [f["level"] for f in vigie.nr_findings(r["nr_ssb"])] == ["moyen", "faible"]
    assert cells.summary(r)["SFR"]["nr_ssb"] == [3520.0]
    # hors de France (PLMN étranger lu en 4G) : pas d'opérateur déduit, pas d'alerte
    r2 = dict(cells=[dict(confirmed=True, sib1=dict(plmn=[dict(mcc="234", mnc="15")]))],
              nr_ssb=[dict(ss_ref_mhz=3450.0, cells=[dict(pci=2, mib=mib)])])
    cells.nr_operators(r2)
    assert "operator" not in r2["nr_ssb"][0] and vigie.nr_findings(r2["nr_ssb"]) == []


def test_vigie_nr_sib1_rules():
    from hackrf_lab import vigie
    mib = dict(sfn=1)

    def cell(mcc, mnc, span=None):
        return dict(pci=7, mib=mib, sib1=dict(plmn=[dict(mcc=mcc, mnc=mnc, reserved=False)]),
                    sib1_read=dict(ok=True, carrier_mhz=span))
    r = dict(cells=[], nr_ssb=[dict(ss_ref_mhz=3680.0, cells=[cell("208", "15", (3640.98, 3709.02))]),   # Free chez Free
                               dict(ss_ref_mhz=3600.0, cells=[cell("208", "15")]),                     # Free chez Bouygues
                               dict(ss_ref_mhz=3750.0, cells=[cell("001", "01")]),                     # PLMN de test
                               dict(ss_ref_mhz=3730.0, cells=[cell("208", "01", (3700.0, 3790.0))])])  # déborde
    cells.nr_operators(r)
    assert [e["operator_source"] for e in r["nr_ssb"]][:2] == ["SIB1 (PLMN)"] * 2
    assert r["nr_ssb"][0]["operator"] == "Free" and r["nr_ssb"][1]["operator_freq"] == "Bouygues Telecom"
    codes = [(f["code"], f["level"]) for f in vigie.nr_findings(r["nr_ssb"])]
    assert ("nr_autre_bloc", "fort") in codes and ("nr_plmn_test", "fort") in codes
    assert ("nr_porteuse_hors_bloc", "moyen") in codes
    assert vigie.nr_findings(r["nr_ssb"][:1]) == []
