"""Exploration d'une bande : séparation des émetteurs, rythme, type probable, salves d'une capture (sans matériel)."""
import numpy as np
import pytest

from hackrf_lab import explore
from hackrf_lab.captures import CaptureStore


def _noise(rng, nt, nf, passes=10):
    """Bruit d'un balayage regroupé en tranches : chaque passe donne, par point, la puissance moyenne de quelques
    échantillons (loi gamma) en dB ; la tranche garde la moyenne et le maximum de ses passes."""
    p = 10 * np.log10(rng.gamma(4, 1 / 4, (passes, nt, nf)).astype(np.float32)) - 90
    return p.mean(0), p.max(0)


def _band(seconds=30, bin_hz=2500, f0=863e6, f1=870e6, seed=0):
    """Balayage simulé regroupé en tranches : bruit, un émetteur permanent large, un capteur par salves régulières."""
    rng = np.random.default_rng(seed)
    F = np.arange(f0 + bin_hz / 2, f1, bin_hz)
    nt = int(seconds / explore.DT)
    times = np.arange(nt) * explore.DT
    mean, mx = _noise(rng, nt, len(F))
    wide = np.abs(F - 864.5e6) < 60e3                           # 120 kHz, permanent, +30 dB
    mean[:, wide] += 30
    mx[:, wide] += 30
    narrow = np.abs(F - 868.3e6) < 5e3                          # 10 kHz, 0,2 s toutes les 5 s, +35 dB
    on = (times % 5.0) < 0.2
    mx[np.ix_(on, narrow)] += 35
    mean[np.ix_(on, narrow)] += 20
    return F, mx, mean, times, bin_hz


def test_emetteurs_separes_rythme_et_type():
    r = explore.analyse(*_band())
    em = {round(e["f_hz"] / 1e5) / 10: e for e in r["emitters"]}
    assert set(em) == {864.5, 868.3}
    w, n = em[864.5], em[868.3]
    assert w["kind"] == "permanent" and 100e3 <= w["width_hz"] <= 140e3
    assert "LoRa" in w["type"] and w["mode"] == "lora"
    assert n["kind"] == "regular" and n["interval_s"] == pytest.approx(5.0, abs=0.15) and n["bursts"] == 6
    assert n["activity_pct"] == pytest.approx(4.0, abs=1.0)        # 0,2 s sur 5 s
    assert "868" in n["type"] and n["mode"] == "auto"
    assert r["waterfall"]["rows"] <= explore.WF_ROWS and r["waterfall"]["cols"] <= explore.WF_COLS


def test_bruit_seul_aucun_emetteur():
    F, mx, mean, times, b = _band()
    mean, mx = _noise(np.random.default_rng(3), *mean.shape)
    assert explore.analyse(F, mx, mean, times, b)["emitters"] == []


def test_types_et_ecoute():
    assert explore.classify(446.03125e6, 10e3)[0].endswith("canal 3")
    assert explore.classify(446.03125e6, 10e3)[1] == "nfm"
    assert explore.classify(98.5e6, 150e3)[1] == "wfm"
    assert explore.classify(125.2e6, 8e3)[1] == "am"
    assert "X3D" in explore.classify(868.95e6, 300e3)[0]
    assert explore.classify(2440e6, 18e6)[0].startswith("Wi-Fi")
    s = explore.listen_setup(446.03e6, 10e3, "nfm")
    assert s["sr"] == 2e6 and s["offset"] == 500e3              # pic DC écarté du signal écouté
    assert explore.listen_setup(600e6, 8e6, None)["offset"] == 0  # large : centré
    assert explore.bin_for(7e6) == 2500 and explore.bin_for(224e6) == 74500


def test_rythme():
    a = np.zeros(300, bool)
    a[::50] = True
    b = explore.behaviour(a)
    assert b["kind"] == "regular" and b["interval_s"] == pytest.approx(5.0)
    assert explore.behaviour(np.ones(100, bool))["kind"] == "permanent"
    assert explore.behaviour(np.zeros(100, bool))["bursts"] == 0


def test_salves_d_une_capture(tmp_path):
    store = CaptureStore(tmp_path)
    sr, n = 2e6, 2_000_000
    rng = np.random.default_rng(1)
    x = (rng.normal(0, 2, n) + 1j * rng.normal(0, 2, n)).astype(np.complex64)
    t = np.arange(n) / sr
    for t0 in (0.2, 0.6):                                       # deux trames de 10 ms à +500 kHz
        m = (t >= t0) & (t < t0 + 0.01)
        x[m] += 60 * np.exp(2j * np.pi * 500e3 * t[m])
    meta = store.new("essai", 868.45e6, sr, "cs8")
    iq = np.empty(2 * n, np.int8)
    iq[0::2] = np.clip(np.round(x.real), -127, 127)
    iq[1::2] = np.clip(np.round(x.imag), -127, 127)
    store.data_path(meta).write_bytes(iq.tobytes())
    meta = store.finalize(meta)
    bursts = explore.find_bursts(store, meta, 500e3, 50e3)
    assert len(bursts) == 2
    assert sorted(round(b[0], 2) for b in bursts) == [0.2, 0.6]
    assert all(0.008 < b[1] - b[0] < 0.013 for b in bursts)


def test_deux_frequences_d_une_fsk_regroupees():
    """Les deux fréquences d'une FSK (40 kHz d'écart, mêmes instants) forment un seul émetteur ; un autre appareil
    voisin, qui émet à d'autres moments, reste à part."""
    F, mx, mean, times, b = _band()
    on = (times % 3.0) < 0.2
    for f in (866.48e6, 866.52e6):
        m = np.abs(F - f) < 4e3
        mx[np.ix_(on, m)] += 30
    other = (times % 7.0 > 1.0) & (times % 7.0 < 1.2)
    m = np.abs(F - 866.56e6) < 4e3
    mx[np.ix_(other, m)] += 30
    em = sorted(round(e["f_hz"] / 1e4) / 100 for e in explore.analyse(F, mx, mean, times, b)["emitters"])
    assert em == [864.5, 866.5, 866.56, 868.3]
