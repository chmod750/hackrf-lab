"""5G NR : SSB synthétiques (nr_tx) lus par nr.scan, et passe 5G de la recherche avec captures simulées."""
import json

import numpy as np
import pytest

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


def _sib1_full(period_rf=8, window=20, ss_offset=2, coreset1=None):
    """SIB1 complet : programmation d'un message SI (SIB2 et SIB5), espace de recherche des SI, allocations.
    coreset1 : ControlResourceSet commun n° 1, porteur de l'espace de recherche des SI."""
    from pycrate_asn1dir import RRCNR
    m = RRCNR.NR_RRC_Definitions.BCCH_DL_SCH_Message
    cands = {"aggregationLevel1": "n0", "aggregationLevel2": "n0", "aggregationLevel4": "n2", "aggregationLevel8": "n0",
             "aggregationLevel16": "n0"}
    m.set_val({"message": ("c1", ("systemInformationBlockType1", {
        "cellSelectionInfo": {"q-RxLevMin": -70},
        "cellAccessRelatedInfo": {"plmn-IdentityInfoList": [{
            "plmn-IdentityList": [{"mcc": [0, 0, 1], "mnc": [0, 1]}], "trackingAreaCode": (0x1234, 24),
            "cellIdentity": (0x123456789, 36), "cellReservedForOperatorUse": "notReserved"}]},
        "si-SchedulingInfo": {"schedulingInfoList": [{"si-BroadcastStatus": "broadcasting", "si-Periodicity": f"rf{period_rf}",
                                                      "sib-MappingInfo": [{"type": "sibType2", "valueTag": 0},
                                                                          {"type": "sibType5", "valueTag": 0}]}],
                              "si-WindowLength": f"s{window}"},
        "servingCellConfigCommon": {
            "downlinkConfigCommon": {
                "frequencyInfoDL": {"frequencyBandList": [{"freqBandIndicatorNR": 78}], "offsetToPointA": 34,
                                    "scs-SpecificCarrierList": [{"offsetToCarrier": 0, "subcarrierSpacing": "kHz30",
                                                                 "carrierBandwidth": 106}]},
                "initialDownlinkBWP": {
                    "genericParameters": {"locationAndBandwidth": 28875, "subcarrierSpacing": "kHz30"},
                    "pdcch-ConfigCommon": ("setup", {
                        "controlResourceSetZero": 12, "searchSpaceZero": 5,
                        **({"commonControlResourceSet": coreset1} if coreset1 else {}),
                        "commonSearchSpaceList": [{"searchSpaceId": 1, "controlResourceSetId": 1 if coreset1 else 0,
                                                   "monitoringSlotPeriodicityAndOffset": ("sl10", ss_offset), "duration": 7,
                                                   "monitoringSymbolsWithinSlot": (8192, 14), "nrofCandidates": cands,
                                                   "searchSpaceType": ("common", {"dci-Format0-0-AndFormat1-0": {}})}],
                        "searchSpaceSIB1": 0, "searchSpaceOtherSystemInformation": 1, "pagingSearchSpace": 0}),
                    "pdsch-ConfigCommon": ("setup", {"pdsch-TimeDomainAllocationList": [
                        {"k0": 0, "mappingType": "typeA", "startSymbolAndLength": 40},
                        {"k0": 0, "mappingType": "typeA", "startSymbolAndLength": 53}]})},
                "bcch-Config": {"modificationPeriodCoeff": "n4"},
                "pcch-Config": {"defaultPagingCycle": "rf128", "nAndPagingFrameOffset": ("oneT", 0), "ns": "one"}},
            "ssb-PositionsInBurst": {"inOneGroup": (0xC0, 8)}, "ssb-PeriodicityServingCell": "ms20",
            "ss-PBCH-BlockPower": 10}}))})
    return m.to_uper()


def _si_bytes():
    from pycrate_asn1dir import RRCNR
    m = RRCNR.NR_RRC_Definitions.BCCH_DL_SCH_Message
    m.set_val({"message": ("c1", ("systemInformation", {"criticalExtensions": ("systemInformation", {"sib-TypeAndInfo": [
        ("sib2", {"cellReselectionInfoCommon": {"q-Hyst": "dB2"},
                  "cellReselectionServingFreqInfo": {"threshServingLowP": 2, "cellReselectionPriority": 6},
                  "intraFreqCellReselectionInfo": {"q-RxLevMin": -60, "s-IntraSearchP": 20, "t-ReselectionNR": 1,
                                                   "deriveSSB-IndexFromCell": True}}),
        ("sib5", {"carrierFreqListEUTRA": [{"carrierFreq": 6300, "allowedMeasBandwidth": "mbw50", "presenceAntennaPort1": True,
                                            "cellReselectionPriority": 4, "threshX-High": 4, "threshX-Low": 3,
                                            "q-RxLevMin": -64, "q-QualMin": -34, "p-MaxEUTRA": 23}],
                  "t-ReselectionEUTRA": 2})]})}))})
    return m.to_uper()


def test_sib1_then_other_si_synthetic():
    """SIB1 complet → fenêtre SI (rf8, 20 créneaux, espace de recherche 1) → DCI « autre SI » → PDSCH (allocation du
    SIB1, DMRS repérés depuis le point A) → SIB2 et SIB5."""
    ss = _ss(3550e6, 0)
    sib1 = _sib1_full()
    d = nr_sib1.parse_sib1(sib1)
    assert d["si_messages"] == [dict(n=1, period_rf=8, broadcasting=True, sibs=[2, 5])] and d["si_window_slots"] == 20
    assert d["si_search_space"]["offset"] == 2 and d["pdsch_tdra"] == [(1, 13, "A"), (2, 12, "A")]
    assert nr_sib1.si_capture_s(d) == round(0.08 + 0.01 + 0.03, 3)
    geo0 = nr_sib1.geometry(ss, dict(coreset0=12, k_ssb=12))
    si = dict(payload=_si_bytes(), period_rf=8, window=20, sp=d["si_search_space"], tdra=d["pdsch_tdra"], row=1,
              crb0=34 // 2 - geo0["offset"], mcs=1, rb=(6, 20))
    y, geo = nr_tx.sib1_signal(211, ss, sib1, beams=(0, 1), ms=200, rb=(2, 24), si=si)
    r = _read(y, geo, 10)
    assert r["ok"] and r["sib1"]["si_messages"]
    s = r["si"]
    assert s["ok"], s
    assert s["sibs"]["sib2"]["priority"] == 6 and s["sibs"]["sib2"]["q_rxlevmin_dbm"] == -120
    (eu,) = s["sibs"]["sib5"]
    assert eu["earfcn"] == 6300 and eu["band"] == 20 and eu["priority"] == 4
    json.dumps(s)


def test_other_si_on_own_coreset():
    """SI dans un CORESET commun autre que le #0 (n° 1 : groupes de 6 RB depuis la BWP, 2 symboles, paquets de 2 REG
    entrelacés R = 3, décalage 5, DMRS embrouillés par un identifiant propre et repérés depuis le point A), qui
    déborde du CORESET#0 d'un RB vers le bas : grille élargie, PDSCH à partir du début de ce CORESET."""
    ss = _ss(3550e6, 0)
    c1 = {"controlResourceSetId": 1, "frequencyDomainResources": (0b1111 << 41, 45), "duration": 2,
          "cce-REG-MappingType": ("interleaved", {"reg-BundleSize": "n2", "interleaverSize": "n3", "shiftIndex": 5}),
          "precoderGranularity": "sameAsREG-bundle", "pdcch-DMRS-ScramblingID": 777}
    sib1 = _sib1_full(coreset1=c1)
    d = nr_sib1.parse_sib1(sib1)
    assert d["coreset1"] == dict(id=1, groups=[0, 1, 2, 3], n_sym=2, interleaved=True, L=2, R=3, shift=5, nid=777)
    assert d["bwp"] == [0, 106] and d["si_search_space"]["coreset"] == 1 and d["si_search_space"]["candidates"] == [[4, 2]]
    geo0 = nr_sib1.geometry(ss, dict(coreset0=12, k_ssb=12))
    view, why = nr_sib1.coreset_view(d, geo0, 211, d["si_search_space"])
    cs, lo, hi, rb_start = view
    assert (lo, hi, rb_start) == (-1, 48, 0) and cs["crbs"][:2] == [0, 1] and len(cs["rbs"]) == 24
    # répartition générale = CORESET#0 dans son cas particulier
    assert nr_sib1.cce_regs(range(3), 48, 1, 6, 2, 211, True) == nr_sib1.cce_to_rbs(range(3), 48, 1, 211)
    si = dict(payload=_si_bytes(), period_rf=8, window=20, sp=d["si_search_space"], tdra=d["pdsch_tdra"], row=1,
              crb0=34 // 2 - geo0["offset"], mcs=1, rb=(0, 20), view=view, al=4, cce=4)
    y, geo = nr_tx.sib1_signal(211, ss, sib1, beams=(0, 1), ms=200, rb=(2, 24), si=si)
    r = _read(y, geo, 10)
    assert r["ok"], r
    s = r["si"]
    assert s["ok"] and s.get("coreset") == 1, s
    assert s["sibs"]["sib2"]["priority"] == 6 and s["sibs"]["sib5"][0]["earfcn"] == 6300
    # sans la description du CORESET : raison claire
    d2 = dict(d, coreset1=None)
    assert nr_sib1.coreset_view(d2, geo0, 211, d["si_search_space"]) == (None, "CORESET 1 non décrit dans le SIB1")


def _pcch_bytes():
    """Message de paging : un enregistrement par 5G-S-TMSI, un par I-RNTI (identités fictives)."""
    from pycrate_asn1dir import RRCNR
    m = RRCNR.NR_RRC_Definitions.PCCH_Message
    m.set_val({"message": ("c1", ("paging", {"pagingRecordList": [
        {"ue-Identity": ("ng-5G-S-TMSI", (0x123456789ABC, 48))}, {"ue-Identity": ("fullI-RNTI", (0xABCDEF0123, 40))}]}))})
    return m.to_uper()


def test_paging_5g_synthetic_counts_only():
    """Paging 5G : DCI au P-RNTI aux occasions du SIB1 (espace de recherche 0), PDSCH (DMRS depuis le point A,
    facteur d'échelle), message PCCH → comptes (enregistrements, messages courts), aucune identité gardée."""
    ss = _ss(3550e6, 0)
    sib1 = _sib1_full()
    d = nr_sib1.parse_sib1(sib1)
    assert d["paging_search_space"] == 0 and d["paging"] == dict(cycle_rf=128, n="oneT", offset=0, ns=1)
    assert nr_sib1.parse_pcch(_pcch_bytes()) == dict(records=2, tmsi=1, irnti=1)
    geo0 = nr_sib1.geometry(ss, dict(coreset0=12, k_ssb=12))
    pg = dict(payload=_pcch_bytes(), frames=(3, 7, 11), tdra=d["pdsch_tdra"], row=0, crb0=34 // 2 - geo0["offset"],
              mcs=2, rb=(4, 12))
    y, geo = nr_tx.sib1_signal(211, ss, sib1, beams=(0, 1), ms=200, rb=(2, 24), paging=pg)
    y2, _ = nr_tx.sib1_signal(211, ss, sib1, beams=(0,), ms=200, rb=(2, 24),
                              paging=dict(pg, frames=(15,), indicator=3, short=0x80))
    y2 = y2 - nr_tx.sib1_signal(211, ss, sib1, beams=(0,), ms=200, rb=(2, 24))[0]      # le seul paging en plus
    r = _read(y + y2, geo, 10)
    assert r["ok"], r.get("why")
    p = r["paging"]
    assert (p["dci"], p["messages"], p["records"], p["tmsi"], p["irnti"]) == (4, 4, 8, 4, 4), p
    assert (p["short"], p["si_change"], p["etws_cmas"], p["undecoded"]) == (1, 1, 0, 0)
    assert "ng-5G" not in json.dumps(p) and p["cycle_rf"] == 128


def test_ldpc_several_code_blocks():
    from hackrf_lab import nr_ldpc
    rng = np.random.default_rng(3)
    for A, G, Qm in ((9000, 12000, 4), (4200, 18000, 2)):          # graphe 1, graphe 2
        a = rng.integers(0, 2, A).astype(np.uint8)
        p = nr_ldpc.tb_params(A, G, A / G, Qm)
        assert p["C"] >= 2
        e = nr_ldpc.encode_tb(a, G, A / G, Qm)
        b, _ = nr_ldpc.decode_tb((1 - 2 * e.astype(float)) * 4 + rng.standard_normal(G), A, A / G, Qm)
        assert b is not None and np.array_equal(b, a)
    assert nr_sib1.sliv(40) == (1, 13) and nr_sib1.sliv(53) == (2, 12) and nr_sib1.nr_arfcn_mhz(151600) == 758.0 and nr_sib1.nr_arfcn_mhz(630000) == 3450.0


def _nr_result(id_, created, cells_):
    return dict(id=id_, created=created, cells=[], nr_ssb=[dict(ss_ref_mhz=f, cells=[c]) for f, c in cells_])


def _nr_cell(pci, tac=1, nci=100, mcc="208", mnc="15", snr=5.0, clock=None, si=None, sibs=(2, 3)):
    c = dict(pci=pci, snr_db=snr, mib=dict(sfn=1),
             sib1=dict(plmn=[dict(mcc=mcc, mnc=mnc, tac=tac, nci=nci, reserved=False)], sibs=list(sibs)),
             sib1_read=dict(ok=True))
    if clock is not None:
        c["clock"] = clock
    if si is not None:
        c["nr_si"] = si
    return c


def test_nr_clock_against_lte_drift_and_vigie():
    from hackrf_lab import vigie
    # 4G : HackRF à −2,0 ppm ; 5G : une cellule juste, une à +0,4 ppm vue sur deux captures, une à +0,3 ppm une fois
    lte_cells = [dict(confirmed=True, snr_db=10, f_dl_hz=f, clock=[dict(t=t, ppm=-2.0)]) for f, t in
                 ((800e6, 1), (1800e6, 20), (2600e6, 40))]
    good = _nr_cell(1, clock=[dict(t=60, ppm=-2.15, n=2), dict(t=70, ppm=-2.05, n=24, err_ppm=0.005, second=True)])
    bad = _nr_cell(2, clock=[dict(t=61, ppm=-1.6, n=2), dict(t=75, ppm=-1.61, n=24, err_ppm=0.005, second=True)])
    once = _nr_cell(3, clock=[dict(t=40, ppm=-1.7, n=20, err_ppm=0.005)])
    single = _nr_cell(4, clock=[dict(t=41, ppm=-1.5, n=1)])        # un seul SSB : indicatif, pas un indice
    r = _nr_result("r", 10, [(3680.0, good), (3690.0, bad), (3700.0, once), (3710.0, single)])
    r["cells"] = lte_cells
    cells.clock_analysis(r)
    assert abs(good["clock_dev_ppm"] + 0.05) < 0.01 and good["clock_ref"] == "4G" and "clock_check" not in good
    assert bad["clock_thr_ppm"] == round(0.2 + 35 * cells.NR_DRIFT_PPM_S, 3)     # 35 s après la dernière mesure 4G
    assert abs(bad["clock_dev_ppm"] - 0.39) < 0.005                                # mesure principale : 24 SSB
    assert bad["clock_check"] == "confirmée" and abs(bad["clock_dev_hz"] - 0.39 * 3690) < 5
    got = sorted((f["level"], "3690" in f["text"].replace(" ", "").replace(",", "")) for f in vigie.nr_clock_findings(r["nr_ssb"]))
    assert got == [("fort", True), ("moyen", False)]
    assert single["clock_weak"] and abs(single["clock_dev_ppm"] - 0.5) < 0.01 and not bad["clock_weak"]
    # sans 4G : médiane des cellules 5G (3 cellules au moins)
    r2 = _nr_result("r2", 10, [(3680.0, _nr_cell(1, clock=[dict(t=1, ppm=-2.0)])),
                               (3690.0, _nr_cell(2, clock=[dict(t=2, ppm=-2.02)])),
                               (3700.0, _nr_cell(3, clock=[dict(t=3, ppm=-1.5)]))])
    cells.clock_analysis(r2)
    devs = [c["clock_dev_ppm"] for e in r2["nr_ssb"] for c in e["cells"]]
    assert abs(devs[0]) < 0.03 and abs(devs[2] - 0.51) < 0.02 and r2["nr_ssb"][2]["cells"][0]["clock_ref"] == "5G"


def test_vigie_nr_history_and_si_rules():
    from hackrf_lab import vigie
    si_ok = dict(sib2=dict(priority=7, q_rxlevmin_dbm=-126), sib5=[dict(earfcn=6300, priority=4)])
    h = [_nr_result(f"h{i}", i, [(3680.0, _nr_cell(1, tac=10, nci=500, si=si_ok))]) for i in range(2)]
    cur = _nr_result("c", 5, [(3680.0, _nr_cell(1, tac=10, nci=999, si=dict(sib2=dict(priority=5, q_rxlevmin_dbm=-126),
                                                                               sib5=[]))),
                              (3690.0, _nr_cell(9, tac=77, nci=1, snr=15.0, sibs=()))])
    for r in h + [cur]:
        cells.nr_operators(r)
    codes = {(f["code"], f["level"]) for f in vigie.nr_history_findings(cur, h)}
    assert ("nr_nci", "moyen") in codes and ("nr_sib2_change", "faible") in codes
    assert ("nr_nouvelle", "moyen") in codes and ("nr_tac", "moyen") in codes
    assert ("nr_minimale", "faible") in codes and ("nr_sans_4g", "faible") in codes
    assert vigie.nr_history_findings(h[1], h[:1]) == []     # même cellule, mêmes réglages, une seule recherche avant



def test_spur_removal_keeps_ssb_frequency():
    """Raie parasite du HackRF dans la bande du SSB (réel : +0,17 ppm à certains centres de capture, mesuré au
    HackRF) : trouvée et retirée sans toucher au SSB (même fréquence et même MIB que sans la raie)."""
    from hackrf_lab import dsp
    fs, fc = 20e6, 3550e6
    ss = _ss(fc)
    y = nr_tx.burst(pci=212, beams=(0, 1, 2, 3), sfn=40, ms=100, period_ms=20, f_rf=ss)
    x = nr_tx.to_capture(y, fs, ss - fc, snr_db=10, seed=4)
    p = float(np.mean(np.abs(x) ** 2))
    f_spur = ss - fc - 880e3 + 37.0                      # ni sur une sous-porteuse, ni au centre
    xs = (x + np.sqrt(p * 0.1) * np.exp(2j * np.pi * f_spur / fs * np.arange(len(x)))).astype(np.complex64)
    lines = dsp.spur_lines(xs, fs)
    assert any(abs(f - f_spur) < 50 for f in lines)
    clean = dsp.remove_tones(xs, fs, lines)
    assert not any(abs(f - f_spur) < 50 for f in dsp.spur_lines(clean, fs))
    assert abs(float(np.mean(np.abs(clean - x) ** 2))) < 0.01 * p      # le reste du signal est intact
    assert dsp.spur_lines(x, fs) == []                                  # pas de fausse raie sur un SSB seul
    (ref,) = nr.scan(x, fs, fc, clean=False)
    (got,) = nr.scan(xs, fs, fc)
    assert got["cells"][0]["mib"]["sfn"] == ref["cells"][0]["mib"]["sfn"]
    assert abs(got["cells"][0]["cfo_hz"] - ref["cells"][0]["cfo_hz"]) < 5


def test_tdd_patterns_1_and_2():
    """Motif TDD complet (TS 38.213 § 11.1) : motif 1 puis motif 2, période totale de 5 ou 20 ms (parité de trame),
    espacement de référence 15 kHz ; occasion de paging écartée si elle touche un symbole montant."""
    kind = lambda sib, sfn: "".join("D" if nr_sib1._dl_slot(sib, s, sfn) else "U" if nr_sib1._ul_slot(sib, s, sfn)  # noqa: E731
                                    else "S" for s in range(20))
    one = {"tdd": dict(period="ms2p5", dl_slots=3, ul_slots=1, dl_symbols=6, ul_symbols=4, ref_scs_khz=30)}
    assert kind(one, 0) == "DDDSU" * 4
    two = {"tdd": dict(period="ms3", dl_slots=3, ul_slots=2, dl_symbols=10, ul_symbols=0, ref_scs_khz=30,
                       pattern2=dict(period="ms2", dl_slots=4, ul_slots=0, dl_symbols=0, ul_symbols=0))}
    assert kind(two, 7) == "DDDSUUDDDD" * 2
    long_ = {"tdd": dict(period="ms10", dl_slots=18, ul_slots=1, dl_symbols=0, ul_symbols=0, ref_scs_khz=30,
                         pattern2=dict(period="ms10", dl_slots=0, ul_slots=20, dl_symbols=0, ul_symbols=0))}
    assert kind(long_, 4) == "D" * 18 + "SU" and kind(long_, 5) == "U" * 20     # 20 ms : trames paires / impaires
    ref15 = {"tdd": dict(period="ms5", dl_slots=3, ul_slots=1, dl_symbols=7, ul_symbols=0, ref_scs_khz=15)}
    assert kind(ref15, 0) == "DDDDDDDSUU" * 2                                   # 1 créneau à 15 kHz = 2 à 30 kHz
    assert nr_sib1.tdd_symbols(dict(period="ms5", dl_slots=7, ul_slots=2, ref_scs_khz=15)) is None
    # créneau mixte : 6 symboles DL, puis flexibles, puis 4 UL
    assert not nr_sib1._hits_ul(one, 3, 0, 0, 2) and nr_sib1._hits_ul(one, 3, 0, 10, 2) and nr_sib1._hits_ul(one, 4, 0, 0, 1)
    assert nr_sib1._dl_slot({}, 7) and not nr_sib1._ul_slot({}, 7)              # sans motif connu : tout descendant


def test_nr_decoder_pool_falls_back_inline(monkeypatch):
    """Décodage sur plusieurs cœurs : si un processus meurt, la suite se décode sur place."""
    import os
    monkeypatch.setattr(cells, "DECODE_WORKERS", 6)
    from concurrent.futures.process import BrokenProcessPool
    if (os.cpu_count() or 1) < 3:
        pytest.skip("un seul processus de décodage")
    with cells._decoder() as pool:
        assert pool.submit(abs, -2).result() == 2
        with pytest.raises(BrokenProcessPool):
            pool.submit(os._exit, 1).result()
        assert pool.submit(abs, -3).result() == 3
