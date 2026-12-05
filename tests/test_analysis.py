"""Spectrogramme, statistiques, détection d'activité et limites d'analyse (régressions corrigées)."""
import numpy as np

from conftest import noise
from hackrf_lab import analysis

SR = 2e6


def tone(n, f, amp):
    return amp * np.exp(2j * np.pi * f * np.arange(n) / SR)


def test_spectrogramme_couvre_toutes_les_donnees_et_voit_une_salve_breve(store, make_capture):
    """Régression : seules 16 à 20 % des données étaient calculées sur les captures longues."""
    x = noise(int(4 * SR), 0.003)
    i = int(3.2 * SR)
    x[i:i + 2000] += tone(2000, 400e3, 0.5)  # salve de 1 ms dans la seconde moitié
    m = make_capture(x, 433.92e6, SR)
    ov = analysis.overview(store, m, nfft=1024, rows=200, agg="max")
    assert ov["coverage_pct"] >= 99
    assert ov["stats"]["peak_db"] - ov["stats"]["noise_floor_db"] > 20


def test_saturation_mesuree_sur_tout_le_fichier(store, make_capture):
    """Régression : seules les 0,5 premières secondes étaient examinées."""
    x = noise(int(2 * SR), 0.003)
    x[int(1.5 * SR):] += tone(int(0.5 * SR), 200e3, 1.5)  # écrêté à la conversion en 8 bits
    m = make_capture(np.clip(x.real, -1, 1) + 1j * np.clip(x.imag, -1, 1), 868.6e6, SR)
    st = analysis.overview(store, m)["stats"]
    assert st["clip_pct"] > 1
    assert st["clip_burst_pct"] > 50


def test_activite_un_groupe_par_appui_et_centre_fsk(store, make_capture):
    x = noise(int(1.0 * SR), 0.003)
    for t0 in (0.2, 0.6):  # deux « appuis » de 5 paquets FSK espacés de 18 ms
        for k in range(5):
            i = int((t0 + k * 0.018) * SR)
            n = int(0.008 * SR)
            f = np.where((np.arange(n) // 50) % 2 == 0, 280e3, 120e3)  # FSK autour de 200 kHz
            x[i:i + n] += 0.4 * np.exp(1j * np.cumsum(2 * np.pi * f / SR))
    m = make_capture(x, 868.6e6, SR)
    regs = [r for r in analysis.activity(store, m)["regions"] if r["above_floor_db"] > 20]
    assert len(regs) == 2
    assert all(abs(r["f_center_hz"] - (868.6e6 + 200e3)) < 30e3 for r in regs)


def test_analyse_tronquee_signalee(store, make_capture, monkeypatch):
    monkeypatch.setattr(analysis, "MAX_ANALYZE", 100_000)
    m = make_capture(noise(400_000, 0.01) + tone(400_000, 100e3, 0.3), 433.92e6, SR)
    r = analysis.analyze(store, m, None, None, 100e3, 50e3, "ook")
    assert r["truncated"] and abs(r["t1"] - 0.05) < 1e-3


def test_impulsions_sur_du_bruit_rapides_et_bornees(monkeypatch):
    """Régression : sur du bruit (Wi-Fi à 2,4 GHz), le regroupement des durées était quadratique :
    l'analyse Auto d'une capture de 2 s à 20 MHz ne finissait jamais et bloquait le Live."""
    import time
    b = np.random.default_rng(0).random(500_000) > 0.6
    t = time.time()
    d = analysis.decode_pulses(b, 20e6)
    assert time.time() - t < 5          # 11 s avant la correction (quadratique)
    assert not d["runs_truncated"]
    monkeypatch.setattr(analysis, "MAX_RUNS", 10_000)
    d = analysis.decode_pulses(b, 20e6)
    assert d["runs_truncated"] and d["runs_total"] > 10_000 and 0 < d["runs_end_ms"] < 25


def test_regroupement_des_durees_inchange():
    assert analysis._clusters([10, 11, 10, 30, 31, 29, 10]) == [dict(us=10.0, count=4), dict(us=30.0, count=3)]


def test_analyse_arretee(store, make_capture):
    import threading
    m = make_capture(noise(400_000, 0.01), 433.92e6, SR)
    ev = threading.Event()
    ev.set()
    try:
        analysis.analyze(store, m, None, None, 0.0, None, "auto", cancel=ev)
        assert False, "l'analyse aurait dû s'arrêter"
    except analysis.Cancelled:
        pass
