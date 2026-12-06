"""Radio choisie (HackRF ou bladeRF) : échantillons 8/16 bits, gain automatique, choix, calibration (sans matériel)."""
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from hackrf_lab import calib, radio, server


def test_iq_et_niveaux_8_et_16_bits_a_la_meme_echelle():
    a8 = np.array([64, -64, 127, -128], np.int8)
    a16 = a8.astype(np.int16) << 8
    assert np.allclose(radio.iq(a8), radio.iq(a16))
    assert radio.peak_clip(a8, stride=1)[0] == pytest.approx(1.0)
    # bladeRF : 12 bits décalés de 4 → le code extrême 2047 << 4 compte comme saturé, 2046 << 4 non
    b = np.array([2047 << 4, -2048 << 4, 2046 << 4, 0], np.int16)
    assert radio.peak_clip(b)[1] == pytest.approx(50.0)
    clip8, rms8 = radio.levels(a8)
    clip16, rms16 = radio.levels(a16)
    assert rms8 == pytest.approx(rms16)        # niveau ramené à l'échelle 8 bits


def test_gain_auto_bladerf_un_seul_gain():
    ch, why = radio.gain_step("bladerf", dict(gain=30), 5, None)
    assert ch == dict(gain=24) and why.startswith("saturation")
    ch, why = radio.gain_step("bladerf", dict(gain=-12), 5, None)
    assert ch == dict(gain=-15)                 # borné au minimum
    assert radio.gain_step("bladerf", dict(gain=-15), 5, None) == ({}, None)
    assert radio.gain_step("bladerf", dict(gain=20), 0, -30)[1] is None          # pas pendant le réglage
    assert radio.gain_step("bladerf", dict(gain=20), 0, -30, final=True)[0] == dict(gain=41)
    assert radio.gain_step("bladerf", dict(gain=55), 0, -40, final=True)[0] == dict(gain=60)
    # HackRF : même décision qu'avant (LNA, VGA, ampli)
    assert radio.gain_step("hackrf", dict(lna=16, vga=20, amp=False), 5, None)[0] == dict(lna=16, vga=14, amp=False)


def test_choix_de_radio_enregistre(tmp_path):
    p = tmp_path / "radio.json"
    s = radio.Selector(p)
    s.set("bladerf")
    assert radio.Selector(p).get() == "bladerf"
    with pytest.raises(ValueError):
        s.set("rtlsdr")


def test_calibration_propre_a_chaque_radio(tmp_path):
    sel = radio.Selector(tmp_path / "radio.json")
    sel.set("hackrf")
    per = calib.PerRadio(tmp_path, sel)
    assert per.set_measure(-1.5, 5)
    sel.set("bladerf")
    assert per.get()["ppm"] is None and per.get()["radio"] == "bladerf"
    assert per.set_measure(0.2, 4)
    assert json.loads((tmp_path / "calibration.json").read_text())["ppm"] == -1.5
    assert json.loads((tmp_path / "calibration-bladerf.json").read_text())["ppm"] == 0.2
    # erreur résiduelle d'une capture : calibration de la radio qui l'a enregistrée
    assert calib.residual_ppm(tmp_path, dict(radio="bladerf", ppm_corr=0.0)) == pytest.approx(0.2)
    assert calib.residual_ppm(tmp_path, dict(ppm_corr=-1.0)) == pytest.approx(-0.5)   # ancienne capture : HackRF


def test_api_radio_et_plages(tmp_path, monkeypatch):
    sel = radio.Selector(tmp_path / "radio.json")
    monkeypatch.setattr(server, "RADIO", sel)
    monkeypatch.setattr(radio, "devices", lambda: dict(hackrf=[], bladerf=[]))
    c = TestClient(server.app)
    assert c.post("/api/radio", json=dict(kind="bladerf")).json()["kind"] == "bladerf"
    assert c.get("/api/radio").json()["profile"]["fmt"] == "cs16"
    assert c.post("/api/radio", json=dict(kind="x")).status_code == 400
    # 40 MHz : accepté pour le bladeRF seulement ; 1 MHz : hors plage du bladeRF (47 MHz minimum)
    assert server._rxp(server.RxParams(sr=40e6))["sr"] == 40e6
    with pytest.raises(Exception):
        server._rxp(server.RxParams(freq=1e6))
    sel.set("hackrf")
    with pytest.raises(Exception):
        server._rxp(server.RxParams(sr=40e6))
