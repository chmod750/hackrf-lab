"""Inventaire : lecture du format hackrf_sweep, classement par bande, artefacts, comparaison."""
import numpy as np

from hackrf_lab import inventory as I


def fake_sweep(n_sweeps=10, stations=True, seed=0):
    """Format « hackrf_sweep -n », 60 à 180 MHz, points de 1 MHz centrés sur les demi-MHz."""
    rng = np.random.default_rng(seed)
    lines = []
    for s in range(n_sweeps):
        ts = f"2026-11-22, 01:00:{s:02d}"
        for k in range(24):
            lo = 59.0 + 5 * k
            vals = rng.normal(-70, 1, 5)
            for i in range(5):
                f = lo + 0.5 + i
                if f % 20 == 19.5:
                    vals[i] = -45  # artefact : bord de chaque pas de 20 MHz (…19,5 MHz)
                if stations and f in (88.5, 97.5):
                    vals[i] = -35  # vraies stations FM (97,5 : multiple de 2,5 MHz)
            lines.append(f"{ts}, {int(lo * 1e6)}, {int((lo + 5) * 1e6)}, 1000000.00, 20, " + ", ".join(f"{v:.2f}" for v in vals))
    return lines


def test_lecture_et_classement():
    F, D, bw = I.parse_sweep(fake_sweep())
    assert D.shape == (10, 120) and bw == 1e6
    r = I.analyse(F, D, bw)
    fm = next(b for b in r["bands"] if b["name"] == "Radio FM")
    assert fm["margin_db"] > 30 and fm["activity_pct"] == 100
    real = [c["f_mhz"] for c in r["carriers"] if not c["artefact"]]
    fake = [c["f_mhz"] for c in r["carriers"] if c["artefact"]]
    assert real == [88.5, 97.5]
    assert fake == [79.5, 119.5, 139.5, 159.5]  # 99,5 MHz est absorbé par la station voisine ; 179,5 est le dernier point (un pic en bord de données ne compte pas)


def test_artefacts_releves_reels():
    """Pics relevés le 2026-11-22 (points de 250 kHz) : 7 artefacts répétés, 2 vrais émetteurs."""
    f = [119.881, 319.881, 659.881, 839.881, 860.119, 880.119, 900.119, 945.357, 810.357]
    flags = I.artefact_flags(np.array(f) * 1e6, 250e3)
    assert [bool(x) for x in flags] == [True] * 7 + [False, False]


def test_canaux_tnt_et_stations_fm_ne_sont_pas_des_artefacts():
    """Régressions (revue de code) : TNT tous les 40 MHz ; stations FM rondes en résolution fine."""
    assert not any(I.artefact_flags(np.array([474.0, 514.0, 554.0]) * 1e6, 250e3))
    assert not any(I.artefact_flags(np.array([95.0, 97.5, 100.0]) * 1e6, 12.5e3, widths=[16, 16, 16]))
    # mais de vrais parasites étroits à résolution fine restent repérés
    assert all(I.artefact_flags(np.array([400.006, 420.006, 440.006]) * 1e6, 12.5e3, widths=[1, 1, 2]))


def test_comparaison():
    a = I.analyse(*I.parse_sweep(fake_sweep(stations=False)))
    b = I.analyse(*I.parse_sweep(fake_sweep(stations=True, seed=1)))
    fm = next(x for x in I.compare(a, b) if x["name"] == "Radio FM")
    assert fm["d_margin_db"] > 5  # stations (−35 dB) contre seul artefact (−45 dB) dans la bande FM
