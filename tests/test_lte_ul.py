"""4G, voie montante : énergie par RB et par ms sur un signal synthétique, porteuse montante d'une cellule, vigie."""
import numpy as np

from hackrf_lab import cells, lte_ul, vigie

FS = 20e6


def _uplink(seed=0, every_ms=4, rbs=(10, 20), prach_ms=(), edge=True):
    rng = np.random.default_rng(seed)
    n = int(FS * 0.4)
    y = (0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)
    lo = -3e6 - 25 * 180e3                      # porteuse de 10 MHz (50 RB) à −3 MHz du centre

    def burst(ms, r0, r1, a=0.05):
        i, j = int(ms * 1e-3 * FS), int((ms + 1) * 1e-3 * FS)
        s = np.fft.fft(rng.standard_normal(j - i) + 1j * rng.standard_normal(j - i))
        f = np.fft.fftfreq(j - i, 1 / FS)
        s[(f < lo + r0 * 180e3) | (f >= lo + r1 * 180e3)] = 0
        y[i:j] += a * np.fft.ifft(s).astype(np.complex64)
    for ms in range(0, 400, every_ms):
        burst(ms, *rbs)
    for ms in prach_ms:
        burst(ms, 30, 36)
    if edge:
        for ms in range(0, 400, 2):
            burst(ms, 0, 1, 0.03)
    return y


def test_load_and_edges():
    u = lte_ul.measure(_uplink(), FS, -3e6, 10)
    assert u["n_rb"] == 50 and abs(u["load_pct"] - 100 * 10 / 46 / 4) < 1.0
    assert abs(u["active_ms_pct"] - 25) < 1 and u["pucch_pct"] > 10 and u["access_bursts"] == 0


def test_access_bursts_and_quiet():
    u = lte_ul.measure(_uplink(every_ms=1000, prach_ms=(5, 77, 150), edge=False), FS, -3e6, 10)
    assert u["access_bursts"] == 3 and u["load_pct"] < 2
    rng = np.random.default_rng(1)
    q = (0.01 * (rng.standard_normal(int(FS * 0.4)) + 1j * rng.standard_normal(int(FS * 0.4)))).astype(np.complex64)
    u = lte_ul.measure(q, FS, -3e6, 10)
    assert u["load_pct"] < 1 and u["access_bursts"] <= 1


def test_ul_carrier_from_sib2_or_duplex():
    c = {"band": {"band": 20, "earfcn": 6200, "mode": "FDD"}, "mib": {"bw_mhz": 10}}
    assert cells.ul_carrier(c) == 837.0 and c["_ul_bw"] == 10      # EARFCN 24200 : 832 + 0,1 × 50
    c["si"] = [{"message": {"content": {"2": {"ul": {"f_mhz": 847.0}, "ul_bw_mhz": 5}}}}]
    assert cells.ul_carrier(c) == 847.0 and c["_ul_bw"] == 5


def test_vigie_access_jump():
    def r(n):
        return {"cells": [{"confirmed": True, "ul": dict(f_mhz=847.0, seconds=0.4, access_bursts=n, load_pct=1.0)}]}
    assert vigie.ul_findings(r(1), [r(0)] * 2) == []                 # trop peu d'historique
    assert vigie.ul_findings(r(1), [r(0)] * 3) == []
    fs = vigie.ul_findings(r(8), [r(0), r(1), r(0)])
    assert [(f["level"], f["code"]) for f in fs] == [("faible", "ul_acces")]
