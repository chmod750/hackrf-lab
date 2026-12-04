"""Décodage d'une télécommande synthétique (24 bits PWM, 5 répétitions), en OOK et en FSK."""
import numpy as np
import pytest

from conftest import noise
from hackrf_lab import analysis

SR = 2e6
CODE = "101100111000111101010010"


def burst():
    seq = []
    for b in CODE:
        seq += [(1, 1050), (0, 350)] if b == "1" else [(1, 350), (0, 1050)]
    return seq + [(1, 350), (0, 10850)]


def synth(fsk):
    sig, phase = [np.zeros(int(0.02 * SR))], 0.0
    for _ in range(5):
        for lvl, us in burst():
            n = int(us * 1e-6 * SR)
            t = np.arange(n)
            if fsk:
                f = 300e3 + (25e3 if lvl else -25e3)
                sig.append(0.5 * np.exp(1j * (phase + 2 * np.pi * f / SR * t)))
                phase += 2 * np.pi * f / SR * n
            else:
                sig.append(0.5 * np.exp(2j * np.pi * 300e3 / SR * t) if lvl else np.zeros(n))
    x = np.concatenate(sig)
    return x + noise(len(x), 0.01, seed=1)


@pytest.mark.parametrize("mode", ["ook", "fsk"])
def test_decode_le_code_et_les_repetitions(store, make_capture, mode):
    m = make_capture(synth(mode == "fsk"), 433.92e6, SR)
    r = analysis.analyze(store, m, None, None, 300e3, 150e3, mode)
    d = r["decode"]
    assert d["n_packets"] == 5
    p = d["packets"][0]
    assert p["decodes"]["PWM"]["bits"].startswith(CODE)
    assert p["repeats"] == 5


def test_selection_partielle_separe_les_paquets(store, make_capture):
    """Régression : le silence tronqué au début de la sélection empêchait de séparer les paquets."""
    m = make_capture(synth(False), 433.92e6, SR)
    r = analysis.analyze(store, m, 0.015, 0.07, 300e3, 140e3, "ook")
    assert r["decode"]["n_packets"] == 2
    assert r["decode"]["packets"][0]["decodes"]["PWM"]["bits"].startswith(CODE)


@pytest.mark.parametrize("fsk", [False, True])
@pytest.mark.parametrize("sel", [(300e3, 150e3), (0.0, None)])
def test_mode_auto_choisit_ook_ou_fsk(store, make_capture, fsk, sel):
    """Auto : pas de LoRa à 433,92 MHz → OOK ou FSK d'après la fréquence instantanée ;
    sans sélection, se cale sur la zone active la plus forte."""
    m = make_capture(synth(fsk), 433.92e6, SR)
    r = analysis.analyze(store, m, None, None, sel[0], sel[1], "auto")
    assert r["mode"] == ("fsk" if fsk else "ook")
    assert r["auto"]["chosen"] == r["mode"]
    assert [s["mode"] for s in r["auto"]["steps"]][0] == "lora"
    assert abs(r["f_off"] - 300e3) < 20e3
    assert r["decode"]["n_packets"] == 5
    assert r["decode"]["packets"][0]["decodes"]["PWM"]["bits"].startswith(CODE)


def test_mode_auto_fsk_rapide_type_delta_dore(store, make_capture):
    """FSK 40 kbit/s ±82 kHz (comme le Delta Dore X3D) : les transitions laissent un plancher entre les deux
    tons ; régression : l'ancien critère y voyait de l'OOK, et la zone retenue faisait ~1 MHz de large."""
    sr, rng = 4e6, np.random.default_rng(3)
    parts, phase = [noise(int(0.01 * sr), 0.003, seed=2)], 0.0
    for _ in range(3):
        bits = rng.integers(0, 2, 400)
        f = np.repeat(np.where(bits, 82e3, -82e3), int(sr / 40e3)) + 350e3
        ph = phase + 2 * np.pi * np.cumsum(f) / sr
        phase = ph[-1]
        parts += [0.5 * np.exp(1j * ph), noise(int(0.01 * sr), 0.003, seed=4)]
    m = make_capture(np.concatenate(parts), 868.6e6, sr)
    r = analysis.analyze(store, m, None, None, 0.0, None, "auto")
    assert r["mode"] == "fsk"
    assert abs(r["f_off"] - 350e3) < 15e3 and r["bw"] < 400e3
    assert r["decode"]["fsk"]["shift"] == pytest.approx(164e3, rel=0.1)
