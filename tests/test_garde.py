"""Garde 2G : balise nouvelle repérée, lue en détail (voie montante comprise), passage résumé, avec une radio
simulée (signaux synthétiques). Identités fictives ; fréquences quelconques."""
import numpy as np

from hackrf_lab import garde as G, gsm, vigie
from tests.test_gsm import _carrier, si3

FS = 20e6
IA = bytes([0x2D, 0x06, 0x3F, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00]) + b"\x2b" * 12   # attribution de canal


class Hub:
    def __init__(self):
        self.msgs = []

    def json(self, **m):
        self.msgs.append(m)


def _search():
    """Recherche enregistrée : balise Orange connue sur le canal 40 (zone 500, SI13, CCCH ordinaire)."""
    cell = dict(mcc="208", mnc="01", operator="Orange", lac=500, cell_id=11, bsic=0o27,
                si=["SI1", "SI13", "SI2", "SI3", "SI4"],
                ccch=dict(decoded=40, assignments=2, paging_ids=30, imsi=0, seconds=2.0))
    return dict(id="20260101-120000", created=1000.0, params=dict(bands=["B8"]), cells=[],
                gsm=dict(bands=["B8"], carriers=[dict(arfcn=40, f_mhz=943.0, band="GSM 900", snr_db=20.0, cell=cell)]))


def _burst_ul(n_access, seconds=G.UL_S, fs=G.DEEP_SR, seed=3):
    rng = np.random.default_rng(seed)
    n = int(fs * seconds)
    x = 0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    t = np.arange(n) / fs
    for i in range(n_access):
        a = int((0.05 + i * (seconds - 0.1) / max(n_access, 1)) * fs)
        b = a + int(325e-6 * fs)
        x[a:b] += 0.2 * np.exp(2j * np.pi * (-G.DEEP_OFF) * t[a:b])
    return x.astype(np.complex64)


def test_centers_cover_gsm_bands():
    assert G.centers(925.0, 960.0) == [934.3, 950.7]
    c = G.centers(1805.0, 1880.0)
    assert c[0] - 9.3 <= 1805 and c[-1] + 9.3 >= 1880 and len(c) == 5


def test_passage_rise_and_fall():
    tr = dict(arfcn=60, f_mhz=947.0, first=0.0, last=300.0, pts=[(0, 14), (60, 22), (120, 33), (180, 24), (240, 15), (300, 13)])
    f = G.passage(tr, spread_db=2.0)
    assert f["code"] == "gsm_passage" and f["level"] == "moyen"
    flat = dict(tr, pts=[(t, 20 + (i % 2)) for i, (t, _) in enumerate(tr["pts"])])
    assert G.passage(flat, 2.0)["level"] == "faible"
    assert G.passage(dict(tr, last=7200.0), 2.0) is None          # présente 2 h : pas un passage


def test_garde_reads_new_beacon_and_summarises_passage(tmp_path, monkeypatch):
    """Balise connue (canal 40) et balise nouvelle (canal 60, PLMN Orange, zone inconnue) qui n'attribue que des
    canaux, avec beaucoup de salves d'accès sur sa voie montante : lue au 2e tour, jugée (SMS blaster), puis son
    passage résumé quand elle disparaît."""
    hub = Hub()

    class Radio:
        def get(self):
            return "hackrf"

    class Calib:
        def get(self):
            return dict(ppm=0.0)

    g = G.Garde(hub, Radio(), Calib(), lambda: None, lambda: [_search()], tmp_path)
    g.params = dict(interval_s=20, bands=["900"], uplink=True, deep_s=2.0, radio="hackrf")
    g.gain = dict(lna=24, vga=20)
    monkeypatch.setattr(G, "_iq", lambda raw: raw)
    monkeypatch.setattr(g, "_adjust_gain", lambda raw: None)
    monkeypatch.setattr(g, "_narrow_gain", lambda dev, path, fc: dict(g.gain))
    level = {"now": None}
    rng = np.random.default_rng(0)

    synth = {}     # signaux fabriqués une fois par centre (bruit) et par balise, puis mis à l'échelle

    def unit(key, make):
        if key not in synth:
            synth[key] = make().astype(np.complex64)
        return synth[key]

    def capture(dev, path, fc, sr, seconds, gain=None):
        if sr == FS:                                    # balayage : balises 40 (connue) et 60 (nouvelle)
            n = int(FS * seconds)
            x = 0.003 * unit(("bruit", fc, n), lambda: rng.standard_normal(n) + 1j * rng.standard_normal(n))
            for f, amp in ((943.0e6, 0.1), (947.0e6, level["now"])):
                if amp and abs(f - fc) < 9e6:
                    x = x + amp * unit((f, fc, n), lambda: gsm.synth_bcch(FS, seconds, f - fc, snr_db=40,
                                                                           seed=int(f) % 97))
            return x.astype(np.complex64)
        if abs(fc - (947.0e6 + G.DEEP_OFF)) < 1e3:      # lecture détaillée de la balise
            return _carrier(int(seconds / gsm.FRAME_S), -G.DEEP_OFF, sr, 0.05,
                            si={2: si3(mcc="208", mnc="01", lac=777, ci=99)}, ccch=IA)
        return _burst_ul(30 if abs(fc - (902.0e6 + G.DEEP_OFF)) < 1e3 else 2)   # voie montante : 60 ou 40

    monkeypatch.setattr(g, "_capture", capture)
    for amp in (0.02, 0.05, 0.2, 0.05, 0.02, None, None, None):
        level["now"] = amp
        g._cycle()
    ev = g.journal()
    (read,) = [e for e in ev if e["kind"] == "lecture"]
    assert read["arfcn"] == 60 and read["operator"] == "Orange"
    codes = {f["code"]: f["level"] for f in read["findings"]}
    assert codes.get("gsm_assignations") == "fort" and codes.get("gsm_acces") in ("moyen", "fort")
    assert read["profile"] == "sms_blaster" and read["verdict"] == "fort"
    assert read["ul"]["access"] >= 20 and read["ul_ref"]["access"] <= 3
    (gone,) = [e for e in ev if e["kind"] == "passage"]
    assert gone["arfcn"] == 60 and gone["findings"][0]["code"] == "gsm_passage"
    assert any(m["type"] == "garde_alert" for m in hub.msgs)
    assert all("777" not in f["text"] for e in ev for f in e.get("findings") or [])   # zone jamais dans les textes
    # la balise connue n'a jamais été lue
    assert all(e["arfcn"] != 40 for e in ev)


def test_lac_cycling_seen_by_garde_reads():
    obs = [(1.0, 60, 947.0, "Orange", 700, 0o27), (2.0, 60, 947.0, "Orange", 701, 0o27)]
    carrier = dict(arfcn=60, f_mhz=947.0, cell=dict(mcc="208", mnc="01", operator="Orange", lac=702, bsic=0o27))
    (f,) = [x for x in vigie.gsm_history_findings([carrier], obs) if x["code"].startswith("gsm_lac")]
    assert f["code"] == "gsm_lac_cycle" and f["level"] == "fort"
    one = vigie.gsm_history_findings([carrier], obs[:1])
    assert [x["code"] for x in one] == ["gsm_lac_change"]
    other_bsic = dict(carrier, cell=dict(carrier["cell"], bsic=0o11))
    assert vigie.gsm_history_findings([other_bsic], obs) == []    # autre station sur le même canal


def test_channel_of_another_operator():
    obs = [(float(i), a, 935 + 0.2 * a, op, 1, 1) for i, (a, op) in enumerate(
        [(10, "SFR"), (10, "SFR"), (12, "SFR"), (16, "SFR"), (20, "SFR"), (60, "Orange"), (62, "Orange"), (66, "Orange")])]
    fake = dict(arfcn=10, f_mhz=937.0, cell=dict(mcc="208", mnc="01", operator="Orange", lac=5, bsic=1))
    assert [x["code"] for x in vigie.gsm_history_findings([fake], obs)] == ["gsm_canal_autre"]
    inside = dict(arfcn=14, f_mhz=937.8, cell=dict(mcc="208", mnc="01", operator="Orange", lac=5, bsic=1))
    (f,) = vigie.gsm_history_findings([inside], obs)
    assert f["code"] == "gsm_canal_hors_plage" and f["level"] == "moyen"
    own = dict(arfcn=64, f_mhz=947.8, cell=dict(mcc="208", mnc="01", operator="Orange", lac=5, bsic=1))
    assert vigie.gsm_history_findings([own], obs) == []
