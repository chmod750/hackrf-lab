"""Décodeur Zigbee / 802.15.4 sur des trames synthétiques conformes à la norme."""
from fractions import Fraction

import numpy as np
import pytest
from scipy import signal

from conftest import noise
from hackrf_lab import analysis
from hackrf_lab import zigbee as Z

DATA = Z.with_fcs(bytes([0x41, 0x88, 0x2A, 0x34, 0x12, 0xFF, 0xFF, 0x00, 0x00,
                         0x08, 0x00, 0xFD, 0xFF, 0x00, 0x00, 0x1E, 0x55]) + bytes([0x88, 0x88, 0x88]) + b"HELLO")
ACK = Z.with_fcs(bytes([0x02, 0x00, 0x2A]))
BEACON_REQ = Z.with_fcs(bytes([0x03, 0x08, 0x07, 0xFF, 0xFF, 0xFF, 0xFF, 0x07]))


def place(x, frame, t, offset, amp, sr, rng):
    bb = Z.modulate_symbols(Z.bytes_to_symbols(Z.ppdu(frame)))
    f = Fraction(sr / Z.FS).limit_denominator(200)
    up = signal.resample_poly(bb, f.numerator, f.denominator)
    n = np.arange(len(up))
    i = int(t * sr)
    x[i:i + len(up)] += amp * up * np.exp(2j * np.pi * offset * n / sr + 1j * rng.uniform(0, 6.28))


def test_modulation_a_enveloppe_constante():
    m = Z.modulate_symbols([0, 5, 9, 15, 3])
    assert np.allclose(np.abs(m[16:-16]), 1.0, atol=1e-3)


def test_trois_trames_sur_deux_canaux_a_20_mhz():
    sr, fc, rng = 20e6, 2427.5e6, np.random.default_rng(3)
    x = noise(int(0.012 * sr), 0.003).astype(np.complex64)
    place(x, DATA, 0.001, Z.channel_freq(15) - fc + 40e3, 0.3, sr, rng)   # contient des symboles 8 (0x88)
    place(x, ACK, 0.004, Z.channel_freq(15) - fc + 40e3, 0.3, sr, rng)
    place(x, BEACON_REQ, 0.007, Z.channel_freq(17) - fc - 70e3, 0.05, sr, rng)
    ch15 = Z.decode(x, sr, Z.channel_freq(15) - fc)["frames"]
    ch17 = Z.decode(x, sr, Z.channel_freq(17) - fc)["frames"]
    assert [bytes.fromhex(f["psdu_hex"].replace(" ", "")) for f in ch15] == [DATA, ACK]
    assert all(f["fcs_ok"] for f in ch15 + ch17)
    assert ch17[0]["mac"]["mac_command"] == "Demande de balise"
    assert ch15[0]["mac"]["nwk"]["version"] == 2


@pytest.mark.parametrize("sr,conj", [(8e6, False), (10e6, True)])
def test_frequence_decalee_et_spectre_inverse(sr, conj):
    rng = np.random.default_rng(5)
    x = noise(int(0.004 * sr), 0.002).astype(np.complex64)
    place(x, DATA, 0.0005, 1.5e6 + 150e3, 0.3, sr, rng)
    if conj:
        x = np.conj(x)
    r = Z.decode(x, sr, -1.5e6 if conj else 1.5e6)
    assert r["frames"] and r["frames"][0]["fcs_ok"]


def test_detecte_thread_6lowpan():
    psdu = Z.with_fcs(bytes([0x41, 0xD8, 0xF0, 0x9C, 0xDC, 0xFF, 0xFF]) + bytes(8) + bytes([0x7F, 0x3B, 0x01, 0xF0, 0x4D, 0x4C, 0x00]))
    mac = Z.parse_mac(psdu)
    assert mac.get("sixlowpan") and "Thread" in mac["protocol"]
    assert "nwk" not in mac


def test_mode_zigbee_de_l_analyse(store, make_capture):
    sr, fc, rng = 20e6, 2427.5e6, np.random.default_rng(7)
    x = noise(int(0.01 * sr), 0.003)
    place(x, DATA, 0.002, Z.channel_freq(16) - fc, 0.3, sr, rng)
    m = make_capture(x, fc, sr)
    r = analysis.analyze(store, m, None, None, 0, None, "zigbee")
    chans = {c["channel"]: c for c in r["decode"]["zigbee"]}
    assert set(chans) == {14, 15, 16, 17}
    assert chans[16]["fcs_ok"] == 1


def test_mode_zigbee_refuse_un_echantillonnage_trop_bas(store, make_capture):
    m = make_capture(noise(20000, 0.01), 2425e6, 2e6)
    with pytest.raises(ValueError):
        analysis.analyze(store, m, None, None, 0, None, "zigbee")


def test_mode_auto_trouve_zigbee(store, make_capture):
    sr, fc, rng = 20e6, 2427.5e6, np.random.default_rng(7)
    x = noise(int(0.01 * sr), 0.003)
    place(x, DATA, 0.002, Z.channel_freq(16) - fc, 0.3, sr, rng)
    m = make_capture(x, fc, sr)
    r = analysis.analyze(store, m, None, None, 0, None, "auto")
    assert r["mode"] == "zigbee" and r["auto"]["steps"][-1]["mode"] == "zigbee"
    assert {c["channel"]: c for c in r["decode"]["zigbee"]}[16]["fcs_ok"] == 1
