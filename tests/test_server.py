"""API web : pages, captures, import, vue d'ensemble, WebSocket (sans matériel)."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from hackrf_lab import server


@pytest.fixture
def client(store, monkeypatch):
    monkeypatch.setattr(server, "STORE", store)
    with TestClient(server.app) as c:
        yield c


def test_page_d_accueil_sans_cache(client):
    r = client.get("/")
    assert r.status_code == 200 and "HackRF" in r.text
    assert r.headers["cache-control"] == "no-cache"


def test_import_puis_vue_d_ensemble(client):
    iq = (np.random.default_rng(0).standard_normal(200_000) * 20).astype(np.int8).tobytes()
    r = client.post("/api/import", files={"file": ("essai.cs8", iq)}, data={"fc": "433920000", "sr": "2000000"})
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["samples"] == 100_000 and meta["format"] == "cs8"
    assert [c["id"] for c in client.get("/api/captures").json()] == [meta["id"]]
    ov = client.get(f"/api/captures/{meta['id']}/overview?rows=50").json()
    assert ov["rows"] == 50 and ov["coverage_pct"] >= 99


def test_import_sans_frequence_refuse(client):
    r = client.post("/api/import", files={"file": ("essai.cs8", b"\x00" * 1000)})
    assert r.status_code == 400


def test_websocket_envoie_l_etat(client):
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "status"


def test_reperes_modifiables_et_tries(client, make_capture):
    m = make_capture(np.zeros(10000, np.complex64), 868.6e6, 2e6)
    r = client.patch(f"/api/captures/{m['id']}", json={"markers": [{"t": 2.5, "label": "descendre"}, {"t": 1.0, "label": "monter"}]})
    assert [x["label"] for x in r.json()["markers"]] == ["monter", "descendre"]


def test_repere_sur_une_plage(client, make_capture):
    """Repère posé sur la sélection du spectrogramme : il garde sa fin (t1), ignorée si elle précède le début."""
    m = make_capture(np.zeros(200_000, np.complex64), 868.6e6, 2e6)
    r = client.patch(f"/api/captures/{m['id']}", json={"markers": [
        {"t": 0.0312, "t1": 0.0456, "label": "monter"}, {"t": 0.02, "t1": 0.01, "label": "à l'envers"}, {"t": 0.06, "label": "stop"}]})
    assert r.json()["markers"] == [{"t": 0.02, "label": "à l'envers"}, {"t": 0.031, "t1": 0.046, "label": "monter"},
                                   {"t": 0.06, "label": "stop"}]
    c = client.post(f"/api/captures/{m['id']}/crop", json={"t0": 0.03, "t1": 0.04}).json()
    assert c["markers"] == [{"t": 0.001, "t1": 0.01, "label": "monter"}]   # décalé, fin ramenée dans la portion


def test_repere_refuse_sans_enregistrement(client):
    assert client.post("/api/rx/marker", json={"label": "x"}).status_code == 400


def test_repere_pendant_un_enregistrement():
    """Le repère est horodaté d'après la quantité de données déjà enregistrée."""
    from hackrf_lab.engines import Hub, RxEngine
    eng = RxEngine(Hub(), None)
    eng.p["sr"] = 2e6
    eng.rec = dict(bytes=int(2 * 2e6 * 3.5), markers=[])
    mk = eng.add_marker("appli Tydom : monter")
    assert mk == {"t": 3.5, "label": "appli Tydom : monter"}


def test_taille_antenne_et_decoupage(client, make_capture):
    x = np.zeros(200_000, np.complex64)
    m = make_capture(x, 868.6e6, 2e6)
    client.patch(f"/api/captures/{m['id']}", json={"antenna": "nouvelle", "rf_filter": "aucun",
                                                   "markers": [{"t": 0.02, "label": "a"}, {"t": 0.08, "label": "b"}]})
    lst = client.get("/api/captures").json()
    assert lst[0]["size"] == 400_000 and lst[0]["antenna"] == "nouvelle"
    r = client.post(f"/api/captures/{m['id']}/crop", json={"t0": 0.05, "t1": 0.09}).json()
    assert r["samples"] == 80_000 and r["antenna"] == "nouvelle"
    assert r["markers"] == [{"t": 0.03, "label": "b"}]   # repère décalé, celui hors plage retiré
    assert len(client.get("/api/captures").json()) == 2  # l'original est conservé


def test_journal_de_veille_recherche_supprimee(client, tmp_path, monkeypatch):
    """Une ligne du journal dont la recherche a été supprimée est marquée, sans lien (plus de 404)."""
    import json
    monkeypatch.setattr(server, "CELLS_DIR", tmp_path)
    monkeypatch.setattr(server.veille, "path", tmp_path / "veille.jsonl")
    (tmp_path / "20261201-100000.json").write_text("{}")
    with open(tmp_path / "veille.jsonl", "w") as f:
        for i, rid in enumerate(("20261201-100000", "20261201-110000")):
            f.write(json.dumps(dict(t=1.0 + i, id=rid, status="fait", n_cells=3, verdict="info", flagged=[],
                                    global_findings=[], appeared=[], gone=[])) + "\n")
    rows = {r["id"]: r["exists"] for r in client.get("/api/veille").json()["journal"]}
    assert rows == {"20261201-100000": True, "20261201-110000": False}


def test_inventaire_supprime(client, tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(server, "INV_DIR", tmp_path)
    for iid in ("20260101-000000", "20260102-000000"):
        (tmp_path / f"{iid}.json").write_text(json.dumps(dict(id=iid, created=1.0, params=dict(f0=1, f1=6000))))
    assert client.delete("/api/inventory/20260101-000000").status_code == 200
    assert [x["id"] for x in client.get("/api/inventory").json()] == ["20260102-000000"]
    assert client.delete("/api/inventory/20260101-000000").status_code == 404
    assert client.delete("/api/inventory/..%2Fcalibration").status_code in (404, 405)
    assert client.delete("/api/inventory/calibration").status_code == 404


def test_journal_de_veille_suppression(client, tmp_path, monkeypatch):
    """Retirer un tour, puis vider le journal ; les recherches de la veille seulement si demandé,
    jamais une recherche lancée à la main."""
    import json
    monkeypatch.setattr(server, "CELLS_DIR", tmp_path)
    monkeypatch.setattr(server.veille, "path", tmp_path / "veille.jsonl")
    ids = ("20261201-100000", "20261201-110000", "20261201-120000")
    notes = ("veille (tour 1)", "veille (tour 2)", "")
    with open(tmp_path / "veille.jsonl", "w") as f:
        for i, (rid, note) in enumerate(zip(ids, notes)):
            (tmp_path / f"{rid}.json").write_text(json.dumps(dict(id=rid, note=note)))
            f.write(json.dumps(dict(t=1000.5 + i, id=rid, status="fait", n_cells=3, verdict="info", flagged=[],
                                    global_findings=[], appeared=[], gone=[])) + "\n")
        f.write(json.dumps(dict(t=2000.0, status="reporté", reason="Live en marche")) + "\n")
    r = client.post("/api/veille/journal/delete", json={"times": [1000.5]}).json()
    assert r == {"removed": 1, "searches": 0} and (tmp_path / f"{ids[0]}.json").exists()
    assert [x.get("id") for x in client.get("/api/veille").json()["journal"]] == [None, ids[2], ids[1]]
    r = client.post("/api/veille/journal/delete", json={"times": None, "searches": True}).json()
    assert r == {"removed": 3, "searches": 1}
    assert client.get("/api/veille").json()["journal"] == []
    assert not (tmp_path / f"{ids[1]}.json").exists()       # recherche de la veille : supprimée
    assert (tmp_path / f"{ids[2]}.json").exists()           # recherche à la main : gardée


def test_analyse_arretee_par_l_api(client, make_capture, monkeypatch):
    """Le bouton Arrêter (ou une nouvelle analyse) arrête l'analyse en cours : réponse 409."""
    import threading
    started, release = threading.Event(), threading.Event()
    real = server.analysis.analyze

    def slow(*a, cancel=None, **k):
        started.set()
        release.wait(5)
        return real(*a, cancel=cancel, **k)
    monkeypatch.setattr(server.analysis, "analyze", slow)
    m = make_capture(np.zeros(100_000, np.complex64), 433.92e6, 2e6)
    out = {}
    t = threading.Thread(target=lambda: out.update(r=client.post(f"/api/captures/{m['id']}/analyze", json={"mode": "ook"})))
    t.start()
    assert started.wait(5)
    assert client.post("/api/analyze/cancel").json() == {"cancelled": True}
    release.set()
    t.join(10)
    assert out["r"].status_code == 409


def test_balayage_limite_et_fusionne_par_maximum(monkeypatch):
    """Un balayage étroit produit > 80 spectres/s : au plus EMIT_HZ envois, les spectres sautés fusionnés par
    maximum (une salve brève reste visible)."""
    import struct
    from hackrf_lab.engines import Hub, SweepEngine
    sent = []
    hub = Hub()
    monkeypatch.setattr(hub, "send", lambda b: sent.append(b))
    eng = SweepEngine(hub)
    now = [1000.0]
    monkeypatch.setattr("hackrf_lab.engines.time.time", lambda: now[0])
    row = lambda peak_at: [(2400e6, 1e6, np.array([-80.0 if i != peak_at else -20.0 for i in range(5)], np.float32))]
    eng._emit(row(None), 2400e6, 2405e6)                # premier : envoyé
    for k in range(3):                                  # 3 balayages en 30 ms : retenus, fusionnés
        now[0] += 0.01
        eng._emit(row(k), 2400e6, 2405e6)
    now[0] += 0.05
    eng._emit(row(None), 2400e6, 2405e6)                # 80 ms après le premier envoi : envoyé, avec les maxima
    assert len(sent) == 2 and eng.count == 5
    v = np.frombuffer(sent[1][1 + struct.calcsize("<dd"):], np.float32)
    assert list(v) == [-20.0, -20.0, -20.0, -80.0, -80.0]


def test_recherches_chargees_selon_le_besoin(tmp_path, monkeypatch):
    """Seules les recherches utiles sont lues (les n dernières avant un instant), et la mémoire est bornée."""
    import json
    import time
    monkeypatch.setattr(server, "CELLS_DIR", tmp_path)
    monkeypatch.setattr(server, "CELLS_CACHE_MAX", 25)
    server._CELLS_CACHE.clear()
    t0 = time.time() - 100 * 600
    for i in range(100):
        t = t0 + i * 600
        rid = time.strftime("%Y%m%d-%H%M%S", time.localtime(t))
        (tmp_path / f"{rid}.json").write_text(json.dumps(dict(id=rid, created=t, cells=[], params={})))
    last = server._cells_before(n=10)
    assert [r["created"] for r in last] == [t0 + i * 600 for i in range(90, 100)]
    mid = server._cells_before(t0 + 40 * 600, n=5)
    assert [r["created"] for r in mid] == [t0 + i * 600 for i in range(36, 41)]
    server._cells_before(n=60)
    assert len(server._CELLS_CACHE) == 25
    server._CELLS_CACHE.clear()
