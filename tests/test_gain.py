"""Décision du gain automatique (fonction pure, sans matériel)."""
from hackrf_lab.engines import gain_step


def test_saturation_baisse_vga_puis_lna_puis_ampli():
    assert gain_step(16, 20, False, 5, None)[:3] == (16, 14, False)
    assert gain_step(16, 4, False, 5, None)[:3] == (8, 4, False)
    assert gain_step(0, 0, True, 5, None)[:3] == (0, 0, False)
    assert gain_step(0, 0, False, 5, None)[3] is None  # plus rien à baisser


def test_crete_trop_proche_du_maximum():
    lna, vga, amp, why = gain_step(40, 40, False, 0, -1.8)
    assert (vga, why.startswith("crête")) == (36, True)


def test_signal_faible_remonte_a_la_fin_seulement():
    assert gain_step(16, 10, False, 0, -30)[3] is None           # pas pendant le réglage
    assert gain_step(16, 10, False, 0, -30, final=True)[1] == 30   # vise une crête vers −9 dBFS
    assert gain_step(16, 60, False, 0, -40, final=True)[1] == 62   # borné à 62 dB
    assert gain_step(16, 10, False, 0, -8, final=True)[3] is None  # déjà bien
