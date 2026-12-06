"""GSM (2G) : codage canal, chaîne de réception complète sur une porteuse synthétique, contenu des messages,
règles de la vigie, intégration à la recherche. Identités fictives (PLMN de test 001-01)."""
import json
from fractions import Fraction

import numpy as np
from scipy.signal import resample_poly

from hackrf_lab import cells, gsm_rx as R, gsm_tx as T, lte as L, vigie


def _bits(s):
    return [int(c) for c in s]


def _pack_msb(bits):
    bits = list(bits) + [0] * (-len(bits) % 8)
    return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def si3(mcc="001", mnc="01", lac=0x1234, ci=0x0042, cro=None):
    lai = bytes([(int(mcc[1]) << 4) | int(mcc[0]), (0xF0 | int(mcc[2])) if len(mnc) == 2 else (int(mnc[2]) << 4) | int(mcc[2]),
                 (int(mnc[1]) << 4) | int(mnc[0]), lac >> 8, lac & 0xFF])
    pad = [0, 0, 1, 0, 1, 0, 1, 1] * 4
    rest = list(pad)
    if cro is not None:              # H : paramètres de sélection présents
        sel = [1, 0] + [int(b) for b in f"{cro // 2:06b}"] + [0, 0, 0] + [0, 0, 0, 0, 0]
        rest = sel + pad[len(sel):]
    return (bytes([0x49, 0x06, 0x1B, ci >> 8, ci & 0xFF]) + lai + bytes([0x00, 0x05, 0x1E, 0x00, 0xA2, 0x02, 0x00, 0x00, 0x00])
            + _pack_msb(rest))


def test_channel_coding_round_trips():
    rng = np.random.default_rng(0)
    u = rng.integers(0, 2, 184).astype(np.uint8)
    B, j = R.xcch_interleave_index()
    cB = R.conv_encode(np.concatenate([u, R.crc_bits(u, R.FIRE_POLY, 40, R.FIRE_REM)]))
    iB = np.zeros((4, 114))
    iB[B, j] = 1 - 2.0 * cB
    iB += 0.6 * rng.standard_normal(iB.shape)               # bruit : le code corrige
    assert R.xcch_decode(iB.ravel()) == R.pack_lsb(u)
    iB[0, :40] *= -1                                         # trop d'erreurs : le code de Fire refuse
    assert R.xcch_decode(iB.ravel()) is None or R.xcch_decode(iB.ravel()) == R.pack_lsb(u)
    for fn in (11, 1000 - 1000 % 51 + 21, 2715647 - 2715647 % 51 + 41):
        p = R.sch_parse(R.sch_info_bits(0o53, fn))
        assert p["fn"] == fn and p["bsic"] == 0o53 and p["ncc"] == 5 and p["bcc"] == 3


def _carrier(seconds_frames, f_off, fs, noise, si=None, ccch=None, seed=1):
    x = T.bcch_carrier(seconds_frames, bsic=0o27, fn0=51 * 20, si_by_tc=si or {2: si3()}, ccch=ccch)
    r = Fraction(fs / R.FS).limit_denominator(1000)
    y = resample_poly(x, r.numerator, r.denominator)
    y = y * np.exp(2j * np.pi * f_off * np.arange(len(y)) / fs)
    rng = np.random.default_rng(seed)
    return (y + noise * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))).astype(np.complex64)


def test_decode_synthetic_carrier():
    page = bytes([0x15, 0x06, 0x21, 0x00, 0x05, 0xF4, 1, 2, 3, 4, 0x17, 0x08, 0x09, 0x10, 0x10, 0x32, 0x54, 0x76, 0x98, 0x10]) + b"\x2b" * 3
    y = _carrier(51 * 4, 300e3 + 77.0, 2e6, 0.6, ccch=page)
    out = R.decode_carrier(y, 2e6, 300e3)          # écart de 77 Hz corrigé sur les FCCH
    assert abs(out["f_residual_hz"] - 77.0) < 15
    assert len(out["sch"]) >= 15 and {s["bsic"] for s in out["sch"]} == {0o27}
    assert any(b["hex"] == si3().hex() for b in out["bcch"])
    c = R.summarize(out)
    assert c["mcc"] == "001" and c["mnc"] == "01" and c["lac"] == 0x1234 and c["cell_id"] == 0x42 and c["bsic"] == 0o27
    assert c["ccch"]["decoded"] >= 20 and c["ccch"]["imsi"] == c["ccch"]["tmsi"] == c["ccch"]["decoded"]


def test_parse_messages_and_frequency_lists():
    m = R.parse_l3(si3(cro=24))
    assert (m["type"], m["mcc"], m["mnc"], m["lac"], m["cell_id"]) == ("SI3", "001", "01", 0x1234, 0x42)
    assert m["cell_reselect_offset_db"] == 24 and m["rxlev_access_min_dbm"] == -110 + 0x02
    assert "cell_reselect_offset_db" not in R.parse_l3(si3())          # « L » : paramètres absents
    bm0 = bytes([0x08] + [0] * 14 + [0x01])                           # bitmap 0 : ARFCN 124 et 1
    assert R._neighbours(bm0) == [1, 124]
    var = bytes([0x8F, 0xE7, 0x80, 0x08] + [0] * 12)                  # bitmap variable : origine 975, +12
    assert R._neighbours(var) == [975, 987]
    si2 = bytes([0x59, 0x06, 0x1A]) + var + bytes([0xFF, 0x00, 0x00, 0x00])
    p = R.parse_l3(si2)
    assert p["type"] == "SI2" and p["neighbours"] == [975, 987] and p["ncc_permitted"] == list(range(8))
    pg = R.parse_l3(bytes([0x15, 0x06, 0x21, 0x00, 0x08, 0x09, 0x10, 0x10, 0x32, 0x54, 0x76, 0x98, 0x10]) + b"\x2b" * 10)
    assert pg == {"type": "paging1", "ids": ["imsi"]}


def _gsm(f, snr=25.0, **cell):
    base = dict(mcc="208", mnc="20", operator="Bouygues Telecom", lac=100, neighbours=[975, 980], ba_ext=False,
                cell_reselect_offset_db=0, ccch=dict(decoded=30, paging_ids=20, imsi=0, tmsi=20, seconds=2.0))
    base.update(cell)
    return dict(arfcn=int(round((f - 935) / 0.2)) % 1024, f_mhz=f, band="E-GSM 900", hits=8, snr_db=snr, cell=base)


def test_vigie_gsm_rules():
    normal = [_gsm(927.6), _gsm(932.4), _gsm(933.4)]
    fake = _gsm(930.0, lac=999, neighbours=[], cell_reselect_offset_db=40,
                ccch=dict(decoded=30, paging_ids=0, imsi=0, tmsi=0, seconds=2.0))
    test = _gsm(931.0, mcc="001", mnc="01", operator=None)
    codes = {(f["code"], f["level"]) for f in vigie.gsm_cell_findings(normal + [fake, test])}
    assert {("gsm_lac_isole", "moyen"), ("gsm_sans_voisines", "moyen"), ("gsm_cro", "moyen"),
            ("gsm_paging_absent", "moyen"), ("gsm_plmn_test", "fort")} <= codes
    assert vigie.gsm_cell_findings(normal) == []
    # liste vide mais annoncée incomplète (la suite est dans SI2bis/ter) : pas d'alerte
    assert vigie.gsm_cell_findings([_gsm(927.6, neighbours=[], ba_ext=True)]) == []


def test_vigie_gsm_rules_from_snoopsnitch():
    """Règles reprises de SnoopSnitch : T3212 court (T1), voisines non réciproques (R1), groupes d'appel (R2),
    même identité sur deux canaux (A4, dans une recherche et d'une recherche à l'autre), seuil du CRO (K2)."""
    m = R.parse_l3(si3())
    assert m["bs_pa_mfrms"] == 7 and m["t3212_min"] == 180 and m["ccch_conf"] == 0 and m["bs_ag_blks_res"] == 0
    assert vigie.paging_groups(m) == 63

    def codes(cs):
        return {(f["code"], f["level"]) for f in vigie.gsm_cell_findings(cs)}

    # trois balises qui s'annoncent les unes les autres, réglages d'opérateur
    fs = (927.6, 932.4, 933.4)
    arf = [int(round((f - 935) / 0.2)) % 1024 for f in fs]
    pg = dict(ccch_conf=0, bs_ag_blks_res=1, bs_pa_mfrms=4, t3212_min=240, lac=4321)
    normal = [_gsm(f, neighbours=[a for a in arf if a != arf[i]], cell_id=i + 1, **pg) for i, f in enumerate(fs)]
    assert vigie.gsm_cell_findings(normal) == []

    intruder = _gsm(930.0, neighbours=arf, cell_id=50, t3212_min=12, ccch_conf=0, bs_ag_blks_res=0, bs_pa_mfrms=9)
    c = codes(normal + [intruder])
    assert {("gsm_voisine_ignoree", "moyen"), ("gsm_t3212", "moyen"), ("gsm_groupes", "faible")} <= c
    weak = _gsm(930.0, snr=10.0, neighbours=arf, cell_id=50, t3212_min=42)
    assert {("gsm_voisine_ignoree", "faible"), ("gsm_t3212", "faible")} <= codes(normal + [weak])

    # copie d'identité : la plus faible est signalée ; 15 dB plus bas, c'est une image du récepteur
    copy = _gsm(930.0, snr=20.0, neighbours=arf, cell_id=1, **pg)
    found = [f for f in vigie.gsm_cell_findings(normal + [copy]) if f["code"] == "gsm_clone"]
    assert [f["level"] for f in found] == ["moyen"] and "930,0" in found[0]["text"]
    image = _gsm(930.0, snr=8.0, neighbours=arf, cell_id=1, **pg)
    assert ("gsm_clone", "info") in codes(normal + [image])

    # CRO : 40 dB seul n'est plus suspect (courant sur les vrais réseaux) ; au-delà, oui
    assert not any(k == "gsm_cro" for k, _ in codes([_gsm(927.6, cell_reselect_offset_db=40, neighbours=[1])]))
    assert ("gsm_cro", "moyen") in codes([_gsm(927.6, cell_reselect_offset_db=50, neighbours=[1])])

    # d'une recherche à l'autre : même identité, autre canal
    def search(i, carriers):
        return {"id": f"2026010{i}-120000", "created": 1000.0 + i, "params": {"bands": ["B8"]}, "cells": [],
                "gsm": {"bands": ["B8"], "carriers": carriers}}
    hist = [search(i, normal) for i in range(2)]
    moved = [normal[0], normal[1], _gsm(931.0, neighbours=arf[:2], cell_id=3, **pg)]
    a = vigie.analyse(search(5, moved), hist)
    assert [(g["code"], g["level"]) for g in a["global_findings"] if g["code"] == "gsm_clone"] == [("gsm_clone", "moyen")]
    assert "rule" in next(g for g in a["global_findings"] if g["code"] == "gsm_clone")
    assert "4321" not in json.dumps([g["text"] for g in a["global_findings"]])   # zone jamais dans les textes


def test_survey_decodes_gsm_beacon(tmp_path, monkeypatch):
    f_gsm = 943.0e6
    monkeypatch.setattr(cells, "GSM_SECONDS", 0.3)

    def fake_capture(self, path, fc, seconds, gain, amp):
        off = f_gsm - fc
        n = int(cells.FS * seconds)
        if abs(off) > 9e6:
            rng = np.random.default_rng(3)
            x = 0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
        else:
            x = _carrier(int(seconds / (R.FRAME_BITS / R.RATE)) + 2, off, cells.FS, 0.05)[:n] * 0.3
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
    s.thread.join(timeout=120)
    assert s.state["error"] is None
    d = json.loads(next(tmp_path.glob("*.json")).read_text())
    (g,) = d["gsm"]["carriers"]
    assert g["arfcn"] == 40 and g["cell"]["mcc"] == "001" and g["cell"]["lac"] == 0x1234
    assert any(c["band"] == "GSM" for c in d["captures"])
