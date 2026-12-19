"""3G (UMTS FDD) : codes, canal de transport BCH, chaîne de réception complète sur une porteuse synthétique
(horloge de la radio décalée, bruit), résumé des SIB et signes de la vigie. PLMN de test 001-01."""
import numpy as np
import pytest

from hackrf_lab import umts as U, vigie

pytest.importorskip("pycrate_asn1dir")
from hackrf_lab import umts_tx as T  # noqa: E402


def test_codes():
    # P-SCH : pic d'autocorrélation net ; codes d'embrouillage quasi orthogonaux entre eux
    c = np.correlate(U.PSC, U.PSC, "full")
    assert c.max() == 256 and np.sort(np.abs(c))[-2] < 80
    a, b = U.scrambling_code(0), U.scrambling_code(1)
    assert abs(np.vdot(a, a)) == 2 * U.FRAME and abs(np.vdot(a, b)) < 0.03 * 2 * U.FRAME
    assert (U.ovsf(256, 1) == np.r_[np.ones(128), -np.ones(128)]).all()


def test_bch_round_trip_with_noise():
    rng = np.random.default_rng(3)
    tb = rng.integers(0, 2, U.TB_BITS).astype(np.uint8)
    f0, f1 = U.bch_encode(tb)
    soft = [(1 - 2 * f.astype(np.float32)) + 0.7 * rng.standard_normal(270) for f in (f0, f1)]
    assert (U.bch_decode(*soft) == tb).all()
    soft[0][:40] *= -1                          # trop d'erreurs groupées : le CRC refuse
    assert U.bch_decode(*soft) is None or not (U.bch_decode(*soft) == tb).all()


def _capture(**kw):
    blocks = [T.bch_block(i, [("masterInformationBlock", T.mib()), ("extensionType", T.sib19(**kw))]) for i in range(2)]
    blocks.append(T.bch_block(2, [("systemInformationBlockType3", T.sib3(0x0ABC1234))]))
    ch = T.carrier(77, 12, blocks)
    return T.to_capture(ch, 10e6, f_off=-2e6 + 1800, snr_db=3, clock_ppm=-2.5, seed=1)


def test_end_to_end_synthetic_carrier():
    r = U.scan_carrier(_capture(), 10e6, f_rel=-2e6, cfo_hz=1500)
    assert r["found"] and len(r["cells"]) == 1
    c = r["cells"][0]
    assert c["code"] == 77 and c["tti_ok"] == c["tti_total"] >= 4 and abs(c["cfo_hz"] - 1800) < 30
    s = c["sib"]
    assert (s["mcc"], s["mnc"]) == ("001", "01") and "SIB19" in s["read"] and s["announced"] == ["SIB3", "SIB19"]
    assert s["priority"] == 2 and [(e["earfcn"], e["priority"]) for e in s["eutra"]] == [(1300, 7), (6300, 5)]
    # identité de cellule du SIB3 : RNC (12 bits) × 65536 + C-ID (16 bits)
    assert "SIB3" in s["read"] and (s["cell_identity"], s["rnc"], s["c_id"]) == (0x0ABC1234, 0xABC, 0x1234)
    assert s["cell_barred"] is False


def test_nothing_in_noise():
    rng = np.random.default_rng(0)
    y = (rng.standard_normal(400000) + 1j * rng.standard_normal(400000)).astype(np.complex64)
    assert not U.scan_carrier(y, 10e6)["found"]


def _result(cells=None, found=True, ops=("SFR",)):
    car = dict(f_mhz=2137.4, operators=list(ops), found=found, cells=cells or [])
    return {"ppm": -2.4, "umts": {"carriers": [car]}}


def _cell(mcc="208", mnc="10", operator="SFR", **sib):
    return dict(code=12, ec_io_db=-6.0, tti_ok=10, ppm=-2.41, operator=operator, sib=dict(mcc=mcc, mnc=mnc, **sib))


def _codes(fs):
    return [(f["level"], f["code"]) for f in fs]


def test_vigie_umts():
    assert _codes(vigie.umts_findings(_result(found=False))) == [("info", "umts_absente")]
    assert _codes(vigie.umts_findings(_result([_cell(eutra=[dict(priority=7)], priority=2)]))) == [("info", "umts_lue")]
    fs = vigie.umts_findings(_result([_cell(mcc="001", mnc="01", operator=None)]))
    assert ("fort", "umts_plmn_test") in _codes(fs)
    fs = vigie.umts_findings(_result([_cell(eutra=[dict(priority=3)], priority=2, gsm_priority=5)]))
    assert ("moyen", "umts_retrogradation") in _codes(fs)
    c = _cell()
    c["ppm"] = -1.5
    assert ("faible", "umts_horloge") in _codes(vigie.umts_findings(_result([c])))
