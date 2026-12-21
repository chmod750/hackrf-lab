"""Vigie, horloge 4G : signal trop faible, deux mesures qui ne concordent pas, historique instable, profil."""
from hackrf_lab import vigie
from hackrf_lab.vigie import lte as V, profil


def _c(dev, snr=12.0, d2=None, chk=None):
    return {"clock_dev_ppm": dev, "clock_dev_hz": dev * 1000.0, "snr_db": snr, "clock_recheck_ppm": d2, "clock_check": chk}


def test_low_snr_is_weak():
    f = V.clock_findings(_c(0.2, snr=1.5, d2=0.15, chk="confirmée"))
    assert f[0]["level"] == "faible" and "trop faible" in f[0]["text"]


def test_confirmation_needs_close_values():
    assert V.clock_findings(_c(0.2, d2=0.195, chk="confirmée"))[0]["level"] == "fort"
    f = V.clock_findings(_c(0.2, d2=0.15, chk="confirmée"))
    assert f[0]["level"] == "moyen" and "pas au même point près" in f[0]["text"]
    assert V.clock_findings(_c(2.0, d2=1.85, chk="confirmée"))[0]["level"] == "fort"   # 10 % de l'écart


def test_history():
    unstable = [(1.7e9, 6.6, 0.3), (1.7e9 + 9e5, 1.2, 1.0)]
    f = V.clock_findings(_c(0.2, d2=0.195, chk="confirmée"), unstable)
    assert f[0]["level"] == "moyen" and "mesure instable" in f[0]["text"]
    steady = [(1.7e9, 0.21, 10.0), (1.7e9 + 9e5, 0.19, 10.0)]
    f = V.clock_findings(_c(0.2, d2=0.195, chk="confirmée"), steady)
    assert f[0]["level"] == "fort" and "Même écart" in f[0]["text"]


def test_profile_needs_more_than_one_hardware_sign():
    one = [{"findings": [{"level": "fort", "code": "horloge", "text": ""}]}]
    assert profil.profile(one, [], "fort")["kind"] == "indetermine"
    two = [{"findings": [{"level": "fort", "code": "horloge", "text": ""}, {"level": "fort", "code": "dc", "text": ""}]}]
    assert profil.profile(two, [], "fort")["kind"] == "imsi_catcher"
    assert vigie.verdict([{"level": "fort"}]) == "fort"


def _search(i, t, cells):
    return {"id": f"r{i}", "created": t, "cells": [dict(confirmed=True, **c) for c in cells]}


def test_clock_history_same_cell_only():
    f0, f1 = 1815.0e6, 2140.0e6        # fréquences de test (pas celles du lieu)
    old = [_search(0, 100, [dict(f_dl_hz=f0, pci=31, clock_dev_ppm=0.01, snr_db=9.0),
                            dict(f_dl_hz=f0, pci=31, clock_dev_ppm=0.30, snr_db=1.0),    # 2e lecture, plus faible
                            dict(f_dl_hz=f1, pci=31, clock_dev_ppm=0.5, snr_db=9.0)]),   # autre fréquence
           _search(1, 200, [dict(f_dl_hz=f0 + 2e4, pci=32, clock_dev_ppm=-0.02, snr_db=2.0),  # même groupe de PCI
                            dict(f_dl_hz=f0, pci=40, clock_dev_ppm=0.9, snr_db=9.0)]),       # autre groupe
           _search(2, 250, [dict(f_dl_hz=f0, pci=31, snr_db=9.0)])]                           # sans mesure
    cur = _search(3, 300, [dict(f_dl_hz=f0, pci=31, clock_dev_ppm=0.015, snr_db=8.0, clock_check="confirmée")])
    later = _search(4, 400, [dict(f_dl_hz=f0, pci=31, clock_dev_ppm=0.7, snr_db=8.0)])          # plus récente : ignorée
    vigie.clock_history(cur, old + [cur, later])
    h = cur["cells"][0]["clock_hist"]
    assert [p["t"] for p in h] == [100, 200, 300]
    assert [p["ppm"] for p in h] == [0.01, -0.02, 0.015]
    assert h[1]["pci"] == 32 and h[-1]["current"] and h[-1]["check"] == "confirmée" and not h[0]["current"]


def test_clock_history_absent_without_measurement():
    cur = _search(0, 100, [dict(f_dl_hz=1815e6, pci=31, snr_db=8.0)])
    vigie.clock_history(cur, [cur])
    assert "clock_hist" not in cur["cells"][0]
