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


def test_radio_par_defaut_hackrf_d_abord(tmp_path, monkeypatch):
    """Sans choix enregistré : HackRF s'il est branché (même avec un bladeRF), sinon bladeRF, sinon HackRF."""
    for hk, bl, attendu in (([1], [1], "hackrf"), ([], [1], "bladerf"), ([], [], "hackrf"), ([1], [], "hackrf")):
        monkeypatch.setattr(radio.hackrf_dev, "devices", lambda hk=hk: hk)
        monkeypatch.setattr(radio.bladerf_dev, "devices", lambda bl=bl: bl)
        assert radio.Selector(tmp_path / "absent.json").get() == attendu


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
    # 40 MHz : accepté pour le bladeRF seulement ; 1 MHz : hors plage du bladeRF (70 MHz minimum)
    assert server._rxp(server.RxParams(sr=40e6))["sr"] == 40e6
    with pytest.raises(Exception):
        server._rxp(server.RxParams(freq=1e6))
    sel.set("hackrf")
    with pytest.raises(Exception):
        server._rxp(server.RxParams(sr=40e6))


def test_balayage_bladerf_pas_alignes_sur_20_mhz():
    from hackrf_lab import bladerf_sweep as bs
    c = bs.centers(80e6, 1100e6)
    assert c[0] == 90e6 and c[-1] == 1090e6 and len(c) == 51
    assert bs.centers(1e6, 100e6)[0] == 70e6            # rien sous 70 MHz (limite de libbladeRF)
    assert bs.centers(5990e6, 6000e6) == [5990e6]


class _FauxBladeRF:
    """bladeRF simulé : une porteuse à 945,2 MHz sur un bruit faible, quelle que soit la fréquence d'accord."""
    gain = None

    def __init__(self):
        self.fc, self.rng = 0.0, np.random.default_rng(1)

    def set_freq(self, hz):
        self.fc = hz

    def _read(self, buf, n):
        t = np.arange(n) / 28e6
        x = 30 * (self.rng.standard_normal(n) + 1j * self.rng.standard_normal(n))
        if abs(945.2e6 - self.fc) < 10e6:
            x += 8000 * np.exp(2j * np.pi * (945.2e6 - self.fc) * t)
        buf[0::2], buf[1::2] = x.real.astype(np.int16), x.imag.astype(np.int16)


def test_pas_de_balayage_bladerf_place_la_porteuse():
    from hackrf_lab import bladerf_sweep as bs
    sw = bs.Sweeper.__new__(bs.Sweeper)
    sw.dev, sw.nfft = _FauxBladeRF(), 112
    sw.bw, sw.keep, sw.navg = bs.SR / 112, 80, 146
    sw.buf = np.empty(2 * 40000, np.int16)
    lo, bw, v = sw.step(950e6)
    assert (lo, bw, len(v)) == (940e6, 250e3, 80)
    assert abs(lo + (np.argmax(v) + 0.5) * bw - 945.2e6) <= bw
    assert v.max() - np.median(v) > 40


class _FauxBladeRFCaptures:
    """bladeRF simulé pour la recherche : niveau proportionnel au gain, saturé au-dessus de 40 dB."""

    def __init__(self):
        self.gains = []

    def set_gain(self, g):
        self.g = g

    def set_freq(self, hz):
        pass

    def read_samples(self, n, skip=0):
        self.gains.append(self.g)
        amp = min(2047, 10 ** ((self.g - 10) / 20) * 20)
        x = np.full(2 * n, int(amp), np.int16) << 4
        return x


def test_recherche_bladerf_ajuste_le_gain_et_garde_du_cs16(tmp_path):
    from hackrf_lab import cells
    from hackrf_lab.captures import CaptureStore
    s = cells.CellSurvey(None, tmp_path)
    s._dev = _FauxBladeRFCaptures()
    gain = dict(gain=0)
    raw, info = s._capture_auto(tmp_path / "c.cs8", 800e6, 0.001, gain, False)
    assert raw.dtype == np.int16 and s._dev.gains == [0, 6, 12]      # trop faible : +6 dB, deux fois
    assert info["gain"] == 12 and "vga" not in info
    gain = dict(gain=60)
    s._dev.gains = []
    s._capture_auto(tmp_path / "c.cs8", 800e6, 0.001, gain, False)
    assert s._dev.gains == [60, 54, 48]                               # saturé : −6 dB
    store = CaptureStore(tmp_path / "caps")
    s._keep(store, raw, 800e6, dict(gain=12), False, ("", "", "B20", "B20"))
    m = store.list()[0]
    assert (m["format"], m["radio"], m["gain"], m["samples"]) == ("cs16", "bladerf", 12, len(raw) // 2)


class _LibFlux:
    """libbladeRF simulée pour la boucle de réception : `script` donne le code de retour de chaque lecture."""

    def __init__(self, script):
        self.script = list(script)

    def bladerf_sync_rx(self, dev, buf, n, meta, timeout):
        return self.script.pop(0) if self.script else 0

    def bladerf_strerror(self, r):
        return b"erreur simulee"

    def __getattr__(self, name):
        return lambda *a: 0


def _flux(monkeypatch, script, sr=1e6):
    from hackrf_lab import bladerf_dev as bd
    fake = _LibFlux(script)
    monkeypatch.setattr(bd, "lib", lambda: fake)
    d = bd.BladeRF()
    d.BLOCK = 1024
    d.sr = sr
    return d


def test_flux_bladerf_debranche_signale_et_arrete(monkeypatch):
    import threading
    from hackrf_lab import bladerf_dev as bd
    d = _flux(monkeypatch, [0, 0, bd.ERR_NODEV])
    done, msgs = threading.Event(), []
    d.on_error = lambda m: (msgs.append(m), done.set())
    d.start_rx()
    assert done.wait(2) and "débranché" in msgs[0]
    d._thread.join(2)
    assert not d.streaming and not d._thread.is_alive()
    # un seul délai d'attente : on continue ; deux de suite : radio perdue
    d = _flux(monkeypatch, [bd.ERR_TIMEOUT, 0, bd.ERR_TIMEOUT, bd.ERR_TIMEOUT])
    done, msgs = threading.Event(), []
    d.on_error = lambda m: (msgs.append(m), done.set())
    d.start_rx()
    assert done.wait(2) and "plus aucune donnée" in msgs[0]


def test_flux_bladerf_pertes_comptees(monkeypatch):
    import threading, time
    d = _flux(monkeypatch, [], sr=1e6)       # 1024 échantillons ≈ 1 ms : la lecture simulée va bien plus vite
    lost, blocks = threading.Event(), []
    calls = [0]

    def on_data(b):
        calls[0] += 1
        if calls[0] == 50:
            time.sleep(0.2)             # ≈ 200 blocs pendant ce temps, dont 16 + 49 couverts par la marge
        if calls[0] > 60:
            d._stop.set()

    d.on_data = on_data
    d.on_lost = lambda n: (blocks.append(n), lost.set())
    d._read = lambda buf, n: time.sleep(0.0005)  # plus vite que la radio : aucune perte hors du blocage
    d.start_rx()
    d._thread.join(3)
    # lecture simulée trop rapide pour la radio : le retard n'apparaît qu'avec le blocage
    assert blocks and sum(blocks) == d.lost // d.BLOCK and 50 < sum(blocks) < 200
