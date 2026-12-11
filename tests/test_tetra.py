"""TETRA : codage du bloc de synchronisation et lecture de relais synthétiques."""
import numpy as np

from hackrf_lab import tetra


def test_aller_retour_sb1():
    s = tetra.sync_bits(system_code=1, colour_code=5, timeslot=2, frame=7, multiframe=9, mcc=1, mnc=1234, late_entry=1)
    b, ok = tetra.decode_sb1(tetra.encode_sb1(s))
    assert ok
    f = tetra.sync_fields(b)
    assert (f["mcc"], f["mnc"], f["colour_code"], f["timeslot"], f["frame"], f["multiframe"]) == (1, 1234, 5, 2, 7, 9)


def test_viterbi_corrige_des_erreurs():
    s = tetra.sync_bits(colour_code=3, mcc=1, mnc=42)
    rx = tetra.encode_sb1(s).copy()
    rx[[5, 40, 77, 110]] ^= 1
    b, ok = tetra.decode_sb1(rx)
    assert ok and tetra.sync_fields(b)["mnc"] == 42


def test_crc_rejette_un_bloc_faux():
    rng = np.random.default_rng(0)
    assert not any(tetra.decode_sb1(rng.integers(0, 2, 120).astype(np.uint8))[1] for _ in range(20))


def test_deux_relais_synthetiques():
    fs, fc = 1e6, 428e6
    x = tetra.synth_downlink(fs, 0.6, f_off=150e3 + 300, mcc=1, mnc=77, colour=9, seed=1)
    x = x + 0.5 * tetra.synth_downlink(fs, 0.6, f_off=-200e3 - 500, mcc=1, mnc=12, colour=3, seed=2)
    rng = np.random.default_rng(3)
    x = x + 0.05 * (rng.normal(size=len(x)) + 1j * rng.normal(size=len(x))).astype(np.complex64)
    r = tetra.scan(x, fs, fc)
    assert r["networks"] == [(1, 12), (1, 77)]
    by = {c["identities"][0]["mnc"]: c for c in r["carriers"]}
    assert abs(by[77]["f_hz"] - (fc + 150e3)) < 3e3 and by[77]["identities"][0]["colour_code"] == 9
    assert by[12]["n_bad"] == 0 and by[12]["timeslots"] == {4: by[12]["n_sync"]}
    assert not by[12]["capped"] and tetra.read_carrier(x, fs, fc, by[12]["f_hz"], max_sync=3)["capped"]


def test_selection_etroite_une_porteuse():
    fs, fc = 250e3, 428e6
    x = tetra.synth_downlink(fs, 0.4, f_off=40e3, mcc=1, mnc=5, colour=1, seed=4)
    r = tetra.scan(x, fs, fc, fc + 30e3, fc + 45e3)
    assert r["candidates"] == 1 and r["networks"] == [(1, 5)]


def test_analyse_auto_et_assistant(store, make_capture):
    from hackrf_lab import analysis, assistant
    fs, fc = 1e6, 428.1e6
    x = 0.3 * tetra.synth_downlink(fs, 0.8, f_off=120e3, mcc=1, mnc=4321, colour=6, seed=5)
    m = make_capture(x, fc, fs)
    r = analysis.analyze(store, m, None, None, 0.0, None, "auto")
    assert r["mode"] == "tetra" and r["auto"]["steps"][-1]["mode"] == "tetra"
    c = r["decode"]["tetra"]["carriers"][0]
    assert c["identities"][0]["mnc"] == 4321 and abs(r["f_off"] - 120e3) < 3e3
    r2 = analysis.analyze(store, m, None, None, 120e3, 25e3, "tetra")
    assert r2["decode"]["tetra"]["networks"] == [(1, 4321)]
    out = assistant._compact_analysis(r)
    assert out["mode"] == "tetra" and out["relais"][0]["pays_mcc"] == [1]
    assert "4321" not in str(out)          # le numéro de réseau situerait l'utilisateur


def test_aach_reed_muller():
    for usage in ("control", "free", "traffic", "assigned"):
        info = tetra.aach_info(usage)
        cw = tetra.rm_encode(info)
        cw[[0, 11, 25]] ^= 1                      # 3 erreurs : corrigées (distance minimale 8)
        dec, d = tetra.rm_decode(cw)
        assert d == 3 and (dec == info).all() and tetra.aach_usage(dec) == usage


def test_usage_des_creneaux_et_changement():
    fs = 250e3
    n = 71.5 * 255 / tetra.SYM                   # 72 créneaux = 18 trames : la seconde moitié reste alignée
    a = tetra.synth_downlink(fs, n, mcc=1, mnc=3, colour=2, seed=6, usage={1: "control", 2: "traffic", 3: "assigned"})
    b = tetra.synth_downlink(fs, n, mcc=1, mnc=3, colour=2, seed=7, usage={1: "control", 2: "free", 3: "assigned"})
    c = tetra.scan(np.concatenate([a, a, b, b]), fs, 428e6)["carriers"][0]
    u = c["usage"]
    assert set(u["slots"][1]) == {"control"} and set(u["slots"][3]) == {"assigned"} and set(u["slots"][4]) == {"free"}
    assert set(u["slots"][2]) == {"traffic", "free"} and u["n_bad"] == 0
    assert [(x["slot"], x["before"], x["after"]) for x in u["changes"]] == [(2, "traffic", "free")]
    assert abs(u["changes"][0]["t_s"] - 2 * 72 * 255 / tetra.SYM) < 0.1
