"""Décodeur ADS-B / Mode S : messages de référence et signaux synthétiques."""
import numpy as np
import pytest

from conftest import noise
from hackrf_lab import adsb as A
from hackrf_lab import analysis

# messages de référence (« The 1090 MHz Riddle », J. Sun) et valeurs attendues
IDENT = "8D4840D6202CC371C32CE0576098"          # KLM1023
POS_EVEN = "8D40621D58C382D690C8AC2863A7"       # 38 000 ft
POS_ODD = "8D40621D58C386435CC412692AD6"
VEL_GS = "8D485020994409940838175B284F"         # 159,2 kt, 182,9°, −832 ft/min
VEL_AS = "8DA05F219B06B6AF189400CBC33F"         # TAS 375 kt, cap 244°, −2304 ft/min


def test_crc_et_champs_des_messages_de_reference():
    for h in (IDENT, POS_EVEN, POS_ODD, VEL_GS, VEL_AS):
        assert A.residual(bytes.fromhex(h)) == 0
    f = A.parse(bytes.fromhex(IDENT))
    assert (f["icao"], f["callsign"]) == ("4840D6", "KLM1023")
    f = A.parse(bytes.fromhex(VEL_GS))
    assert f["speed_kt"] == pytest.approx(159.2, abs=0.1) and f["track_deg"] == pytest.approx(182.9, abs=0.1)
    assert f["vrate_fpm"] == -832
    f = A.parse(bytes.fromhex(VEL_AS))
    assert (f["airspeed_kt"], f["airspeed_type"], f["vrate_fpm"]) == (375, "TAS", -2304)
    assert f["heading_deg"] == pytest.approx(244.0, abs=0.1)


def test_position_cpr_globale_et_locale():
    e = A.parse(bytes.fromhex(POS_EVEN))
    o = A.parse(bytes.fromhex(POS_ODD))
    assert e["alt_ft"] == 38000 and not e["cpr_odd"] and o["cpr_odd"]
    lat, lon = A.cpr_global(e["cpr"], o["cpr"], newest_odd=False)
    assert lat == pytest.approx(52.2572, abs=1e-4) and lon == pytest.approx(3.9194, abs=1e-4)
    lat2, lon2 = A.cpr_local(o["cpr"], True, (lat, lon))
    assert abs(lat2 - lat) < 0.02 and abs(lon2 - lon) < 0.02


def _ac13(alt):
    n = (alt + 1000) // 25
    return ((n & 0x7E0) << 2) | ((n & 0x10) << 1) | 0x10 | (n & 0xF)


def _id13(code):
    a, b, c, d = (int(ch) for ch in code)
    bit = lambda v, k: (v >> k) & 1  # noqa: E731
    order = [bit(c, 0), bit(a, 0), bit(c, 1), bit(a, 1), bit(c, 2), bit(a, 2), 0,
             bit(b, 0), bit(d, 0), bit(b, 1), bit(d, 1), bit(b, 2), bit(d, 2)]
    return int("".join(map(str, order)), 2)


def surveillance(df, field13, icao):
    """Réponse radar DF4 (altitude) ou DF5 (identité), parité XOR adresse."""
    v = (df << 27) | (field13 & 0x1FFF)  # FS, DR, UM à 0
    return A.with_crc(v.to_bytes(4, "big"), int(icao, 16))


def test_altitude_et_squawk_des_reponses_radar():
    m4 = surveillance(4, _ac13(35000), "40621D")
    assert A.residual(m4) == 0x40621D and A.parse(m4)["alt_ft"] == 35000
    m5 = surveillance(5, _id13("7700"), "40621D")
    f = A.parse(m5)
    assert (f["squawk"], f["icao"]) == ("7700", "40621D")


def test_correction_d_un_bit():
    m = bytearray(bytes.fromhex(IDENT))
    m[6] ^= 0x10
    raw = [dict(msg=bytes(m), df=17, res=A.residual(bytes(m)), nb=112, conf=0.5, t_s=0.0, rssi_db=-20)]
    good = A.validate(raw)
    assert len(good) == 1 and good[0]["corrected"] and good[0]["msg"].hex().upper() == IDENT


def synth(sr, msgs, f_off=0.0, amp=0.25, lvl=0.01, dc=0.0, seed=1):
    """Capture : bruit + messages (temps en s) modulés autour de f_off, avec un pic DC."""
    rng = np.random.default_rng(seed)
    dur = max(t for t, _ in msgs) + 0.01
    x = noise(int(dur * sr), lvl, seed).astype(np.complex64) + dc
    for t, h in msgs:
        e = A.modulate(bytes.fromhex(h) if isinstance(h, str) else h, sr, amp)
        i = int(t * sr)
        n = np.arange(len(e))
        x[i:i + len(e)] += e * np.exp(2j * np.pi * f_off * (i + n) / sr + 1j * rng.uniform(0, 6.28))
    return x


SCENE = [(0.010, IDENT), (0.0105, VEL_GS), (0.050, POS_ODD), (0.300, POS_EVEN),
         (0.3004, VEL_AS), (0.420, surveillance(4, _ac13(38000), "40621D")),
         (0.480, surveillance(5, _id13("1000"), "40621D"))]


@pytest.mark.parametrize("sr,f_off", [(2e6, 0.0), (2.4e6, 0.0), (4e6, 0.0), (8e6, 1.5e6), (20e6, -3e6)])
def test_scene_synthetique(sr, f_off, make_capture, store):
    fc = A.FREQ - f_off
    m = make_capture(synth(sr, SCENE, f_off, dc=0.05 + 0.03j), fc, sr)
    r = analysis.analyze(store, m, None, None, mode="adsb")
    d = r["decode"]["adsb"]
    got = {x["hex"] for x in d["messages"]}
    want = {h if isinstance(h, str) else h.hex().upper() for _, h in SCENE}
    assert got == want
    planes = {a["icao"]: a for a in d["aircraft"]}
    p = planes["40621D"]
    assert p["lat"] == pytest.approx(52.2572, abs=1e-3) and p["squawk"] == "1000" and p["alt_ft"] == 38000
    assert planes["4840D6"]["callsign"] == "KLM1023"
    t = sorted(x["t_ms"] for x in d["messages"])
    assert t[0] == pytest.approx(10.0, abs=0.01)


def test_bruit_seul_aucun_faux_message(make_capture, store):
    sr = 4e6
    m = make_capture(noise(int(0.5 * sr), 0.05, 7).astype(np.complex64), A.FREQ, sr)
    d = analysis.analyze(store, m, None, None, mode="adsb")["decode"]["adsb"]
    assert d["n_messages"] == 0


def test_signal_faible_a_10_db():
    sr = 4e6
    lvl = 0.02
    amp = lvl * np.sqrt(2) * 10 ** (10 / 20)  # crête des impulsions 10 dB au-dessus du bruit (efficace)
    msgs = [(0.002 + 0.001 * k, IDENT) for k in range(50)]
    x = synth(sr, msgs, 0.0, amp, lvl, seed=4)
    d = A.scan(lambda s, n: x[s:s + n], sr, 0, len(x), 0.0)
    assert d["adsb_ok"] >= 45


def test_hors_bande(make_capture, store):
    m = make_capture(noise(40000, 0.01).astype(np.complex64), 433.92e6, 2e6)
    with pytest.raises(ValueError):
        analysis.analyze(store, m, None, None, mode="adsb")


def test_resume_pour_l_assistant_sans_position(make_capture, store):
    from hackrf_lab import assistant
    sr = 4e6
    m = make_capture(synth(sr, SCENE), A.FREQ, sr)
    out = assistant.compact_analysis(analysis.analyze(store, m, None, None, mode="adsb"))
    assert out["mode"] == "adsb" and out["messages"] == len(SCENE)
    txt = repr(out)
    assert "lat" not in txt and "52.25" not in txt


def test_mode_auto_trouve_adsb(make_capture, store):
    sr = 4e6
    m = make_capture(synth(sr, SCENE), A.FREQ, sr)
    r = analysis.analyze(store, m, None, None, mode="auto")
    assert r["mode"] == "adsb" and r["auto"]["steps"] == [dict(mode="adsb", found=len(SCENE), what="messages")]
