"""NB-IoT (NPSS, NSSS) et LTE-M (MIB) : détection, identifiant de cellule, place par rapport à la 4G, repliements."""
import numpy as np
from scipy.signal import resample_poly

from hackrf_lab import cells, lte_rrc, nbiot


def _capture(pci, f_rel, snr_db=0, ms=60, seed=1):
    x = nbiot.synth(ms=ms, pci=pci)
    y = resample_poly(x, 125, 12)                         # 1,92 → 20 Méch/s
    y = y * np.exp(2j * np.pi * f_rel * np.arange(len(y)) / 20e6)
    p = np.mean(np.abs(y[np.abs(y) > 0]) ** 2) * 180e3 / 20e6 * 125 / 12  # bruit rapporté aux 180 kHz du NB-IoT
    rng = np.random.default_rng(seed)
    n = np.sqrt(p / 10 ** (snr_db / 10) / 2 * 20e6 / 180e3) * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))
    return (y + n).astype(np.complex64)


def test_npss_nsss_found():
    x = _capture(246, 1.2025e6, snr_db=3)
    r = nbiot.scan(x, 20e6, 800e6, f_lo=800.5e6, f_hi=802e6)
    assert [(round(float(e["f_mhz"]), 4), e.get("pci")) for e in r] == [(801.2025, 246)]
    assert nbiot.scan(_capture(246, 1.2025e6, snr_db=-30), 20e6, 800e6, f_lo=800.5e6, f_hi=802e6) == []


def test_mode_and_alias():
    lte_cells = [{"f_dl_hz": 1840e6, "confirmed": True, "mib": {"n_rb": 50, "bw_mhz": 10}, "snr_db": 10,
                  "sib1": {"plmn": [{"mcc": "001", "mnc": "01", "operator": "Test"}]}}]
    assert nbiot.mode_of(1844.595, lte_cells)[0] == "bande de garde"
    assert nbiot.mode_of(1840.5, lte_cells)[0] == "in-band"
    assert nbiot.mode_of(1860.0, lte_cells)[0] == "autonome"
    r = {"cells": lte_cells, "nbiot": []}
    cells._merge_nbiot(r["nbiot"], dict(f_mhz=1824.595, q=0.8, pci=7, off_mhz=5.4))     # repliement vu d'abord
    cells._merge_nbiot(r["nbiot"], dict(f_mhz=1844.595, q=0.8, pci=7, off_mhz=4.6))
    cells._merge_nbiot(r["nbiot"], dict(f_mhz=1844.5975, q=0.6, pci=9, off_mhz=8.0))
    cells.nbiot_modes(r)
    assert [(e["f_mhz"], e["pcis"], e["mode"]) for e in r["nbiot"]] == [(1844.595, [7, 9], "bande de garde")]


def test_mib_lte_m():
    bits = [0, 1, 1, 0, 0, 0] + [0] * 8 + [0, 0, 1, 0, 1] + [0] * 5
    m = lte_rrc.parse_mib(bits)
    assert m["bw_mhz"] == 10 and m["sib1_br"] == 5 and m["lte_m"]
    assert not lte_rrc.parse_mib([0, 1, 1] + [0] * 21)["lte_m"]
