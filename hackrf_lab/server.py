"""Serveur web HackRF Lab : API REST + WebSocket temps réel."""
import asyncio
import collections
import json
import shutil
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import analysis, calib, cells, explore, garde as garde_mod, inventory, packets, radio as radio_mod, \
    veille as veille_mod, vigie
from .captures import EXT_FORMAT, FORMATS, CaptureStore, parse_mayhem_txt
from .assistant import Assistant
from .engines import Hub, RxEngine, SweepEngine

ROOT = Path(__file__).resolve().parent
STORE = CaptureStore(ROOT.parent / "captures")
hub = Hub()
RADIO = radio_mod.Selector(STORE.root / "radio.json")
CALIB = calib.PerRadio(STORE.root, RADIO)
rx = RxEngine(hub, STORE, CALIB, RADIO)
sweep = SweepEngine(hub, RADIO)
CELLS_DIR = STORE.root / "cells"
cellsurvey = cells.CellSurvey(hub, CELLS_DIR, CALIB, RADIO)
assistant = Assistant(STORE)


def _veille_round_running():
    return cellsurvey.running and str(((cellsurvey.state or {}).get("params") or {}).get("note", "")).startswith("veille")


def _busy_for_veille():
    """Raison pour laquelle la veille doit laisser passer son tour (le HackRF est à l'utilisateur), ou None."""
    if rx.running:
        return "le Live est en marche"
    if sweep.running:
        return "un balayage est en cours"
    if cellsurvey.running:
        return "une recherche lancée à la main est en cours"
    return None


def _busy_for_garde():
    """Raison pour laquelle la garde 2G doit attendre (radio prise ailleurs), ou None."""
    return _busy_for_veille() or ("une exploration de bande est en cours" if EXPLORE["running"] else None)


garde = garde_mod.Garde(hub, RADIO, CALIB, _busy_for_garde, lambda: _cells_before(), STORE.root / "garde")
veille = veille_mod.Veille(hub, cellsurvey, _busy_for_veille, lambda: _cells_before(), CELLS_DIR,
                           before_round=garde.yield_radio)


@asynccontextmanager
async def lifespan(app):
    hub.loop = asyncio.get_running_loop()
    yield
    veille.stop()
    garde.stop()
    rx.stop()
    sweep.stop()
    cellsurvey.stop()


app = FastAPI(title="HackRF Lab", lifespan=lifespan)


@app.middleware("http")
async def no_stale_assets(request, call_next):
    """Les navigateurs revalident l'interface à chaque chargement (sinon une mise à jour reste invisible)."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def _err(e):
    raise HTTPException(400, str(e))


# ------------------------------------------------------------------ matériel
def _radio_busy():
    return rx.running or sweep.running or cellsurvey.running or EXPLORE["running"]


@app.get("/api/radio")
async def radio_get():
    return await run_in_threadpool(lambda: dict(RADIO.info(), busy=_radio_busy()))


class RadioParams(BaseModel):
    kind: str


@app.post("/api/radio")
async def radio_set(p: RadioParams):
    if p.kind not in radio_mod.PROFILES:
        _err("Radio inconnue")
    if p.kind != RADIO.get() and (_radio_busy() or veille.status().get("running") or garde.running):
        _err("La radio est en cours d'utilisation (Live, balayage, recherche, veille ou garde 2G) : arrête-la avant d'en changer.")
    RADIO.set(p.kind)
    info = await run_in_threadpool(RADIO.info)
    hub.json(type="radio", **info)
    hub.json(type="calibration", **CALIB.get())
    return dict(info, busy=False)


@app.get("/api/device")
async def device():
    kind = RADIO.get()
    label = radio_mod.PROFILES[kind]["label"]
    if _radio_busy() or garde.capturing:
        return dict(busy=True, info=f"Le {label} est en cours d'utilisation par le labo.")

    def info():
        cmd = ["bladeRF-cli", "-e", "info; version"] if kind == "bladerf" else ["hackrf_info"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            return dict(busy=False, info=(r.stdout + r.stderr).strip())
        except Exception as e:
            return dict(busy=False, info=f"{cmd[0]} indisponible : {e}")

    return await run_in_threadpool(info)


@app.get("/api/status")
async def status():
    return dict(rx=rx.status(), sweep=sweep.status(), cells=cellsurvey.status(), calibration=CALIB.get(),
                veille=veille.status(), garde=garde.status())


class GardeParams(BaseModel):
    interval_s: float = 20
    bands: List[str] = ["900", "1800"]
    uplink: bool = True
    deep_s: float = 6.0
    lna: int = 24
    vga: int = 20
    gain: int = 40


@app.post("/api/garde/start")
async def garde_start(p: GardeParams):
    try:
        garde.start(p.interval_s, p.bands, p.uplink, p.deep_s, p.lna, p.vga, p.gain)
    except Exception as e:
        _err(e)
    return garde.status()


@app.post("/api/garde/stop")
async def garde_stop():
    await run_in_threadpool(garde.stop)
    return garde.status()


@app.get("/api/garde")
async def garde_get(limit: int = 200):
    return dict(status=garde.status(), journal=garde.journal(max(1, min(limit, 2000))))


@app.post("/api/garde/journal/clear")
async def garde_clear():
    garde.clear()
    hub.json(type="garde_event")
    return dict(ok=True)


class VeilleParams(BaseModel):
    interval_min: float = 10.0
    bands: list = ["B28", "B20", "B8", "B3", "B1", "B7", "n78"]
    antenna: str = ""
    rf_filter: str = ""
    si: bool = True
    targeted: bool = False


@app.post("/api/veille/start")
async def veille_start(p: VeilleParams):
    valid = {b[2] for b in cells.lte_rrc.DL_RANGES}
    if not p.bands or any(b not in valid for b in p.bands):
        _err("Bandes invalides")
    try:
        veille.start(p.interval_min, p.bands, p.antenna[:80], p.rf_filter[:80], p.si, p.targeted)
    except Exception as e:
        _err(e)
    return veille.status()


@app.post("/api/veille/stop")
async def veille_stop():
    await run_in_threadpool(veille.stop)
    return veille.status()


@app.post("/api/veille/now")
async def veille_now():
    if not veille.running:
        _err("La veille n'est pas en marche")
    veille.run_now()
    return veille.status()


@app.get("/api/veille/digest")
async def veille_digest(hours: float = 24.0):
    """Ce qui a changé sur la période (cellules nouvelles, disparues, intermittentes ; signes ; charge)."""
    if not 0.1 <= hours <= 24 * 31:
        _err("Période : 6 min à 31 jours")
    return await run_in_threadpool(lambda: veille_mod.digest(_cells_for_digest(hours), hours))


@app.get("/api/veille")
async def veille_get(limit: int = 200):
    rows = veille.journal(max(1, min(limit, 2000)))
    for r in rows:      # recherche supprimée depuis : la ligne reste, sans lien
        r["exists"] = bool(r.get("id")) and (CELLS_DIR / f"{r['id']}.json").exists()
    return dict(status=veille.status(), journal=rows)


class VeilleDeleteParams(BaseModel):
    times: Optional[list[float]] = None   # heures (champ t) des tours à retirer ; None : tout le journal
    searches: bool = False                # supprimer aussi les recherches faites par ces tours


@app.post("/api/veille/journal/delete")
async def veille_journal_delete(p: VeilleDeleteParams):
    removed = await run_in_threadpool(veille.delete, p.times)
    n_search = 0
    if p.searches:
        cur = (cellsurvey.state or {}).get("result_id") if cellsurvey.running else None
        for e in removed:
            rid = e.get("id")
            f = CELLS_DIR / f"{rid}.json" if rid else None
            if not f or rid == cur or not f.exists() or "/" in rid or ".." in rid:
                continue
            try:   # seulement une recherche faite par la veille (jamais une recherche lancée à la main)
                if not str(json.loads(f.read_text()).get("note", "")).startswith("veille"):
                    continue
            except ValueError:
                continue
            f.unlink()
            n_search += 1
    hub.json(type="veille_round")   # les autres onglets ouverts relisent le journal
    return dict(removed=len(removed), searches=n_search)


class CalibParams(BaseModel):
    apply: bool


@app.get("/api/calibration")
async def calibration_get():
    return CALIB.get()


@app.post("/api/calibration")
async def calibration_set(p: CalibParams):
    CALIB.set_apply(p.apply)
    await run_in_threadpool(rx.retune)
    hub.json(type="calibration", **CALIB.get())
    return CALIB.get()


def _free_for_rx():
    if _veille_round_running():      # l'utilisateur passe avant la veille : son tour est interrompu
        cellsurvey.stop()
    if cellsurvey.running:
        _err("Recherche d'antennes relais en cours : attends la fin ou arrête-la.")


async def _take_radio(free=True):
    """Avant tout usage de la radio demandé par l'utilisateur : (free) interrompt le tour de veille et refuse
    pendant une recherche, puis fait céder la garde 2G (capture en cours arrêtée, pause de quelques secondes)."""
    if free:
        _free_for_rx()
    await run_in_threadpool(garde.yield_radio)


class RxParams(BaseModel):
    freq: Optional[float] = None
    sr: Optional[float] = None
    lna: Optional[int] = None
    vga: Optional[int] = None
    amp: Optional[bool] = None
    gain: Optional[int] = None
    bias: Optional[bool] = None
    nfft: Optional[int] = None
    fps: Optional[float] = None
    demod: Optional[str] = None
    demod_offset: Optional[float] = None
    squelch: Optional[float] = None
    clear_demod: bool = False
    clear_squelch: bool = False


def _rxp(p: RxParams):
    d = {k: v for k, v in p.model_dump().items() if v is not None and not k.startswith("clear_")}
    if p.clear_demod:
        d["demod"] = None
    if p.clear_squelch:
        d["squelch"] = None
    pr = RADIO.profile()
    if "freq" in d and not (pr["freq_min"] <= d["freq"] <= pr["freq_max"]):
        _err(f"Fréquence hors plage pour le {pr['label']} ({pr['freq_min'] / 1e6:g} MHz – {pr['freq_max'] / 1e9:g} GHz)")
    if "sr" in d and not (pr["sr_min"] <= d["sr"] <= pr["sr_max"]):
        _err(f"Échantillonnage hors plage pour le {pr['label']} ({pr['sr_min'] / 1e6:g} – {pr['sr_max'] / 1e6:g} MHz)")
    if "gain" in d and not (pr.get("gain_min", -99) <= d["gain"] <= pr.get("gain_max", 99)):
        _err("Gain hors plage")
    return d


@app.post("/api/rx/start")
async def rx_start(p: RxParams):
    d = _rxp(p)
    await _take_radio()
    sweep.stop()
    try:
        await run_in_threadpool(rx.start, **d)
    except Exception as e:
        _err(e)
    return rx.status()


@app.post("/api/rx/set")
async def rx_set(p: RxParams):
    d = _rxp(p)
    try:
        await run_in_threadpool(rx.apply, **d)
    except Exception as e:
        _err(e)
    return rx.status()


@app.post("/api/rx/stop")
async def rx_stop():
    await run_in_threadpool(rx.stop)
    return rx.status()


class RecParams(BaseModel):
    name: str = ""
    seconds: Optional[float] = None
    antenna: str = ""
    rf_filter: str = ""


@app.post("/api/rx/record")
async def rx_record(p: RecParams):
    try:
        meta = rx.start_record(p.name, p.seconds, p.antenna, p.rf_filter)
    except Exception as e:
        _err(e)
    return meta


class AutogainParams(BaseModel):
    seconds: float = 10


@app.post("/api/rx/autogain")
async def rx_autogain(p: AutogainParams):
    try:
        return rx.autogain(max(3.0, min(30.0, p.seconds)))
    except Exception as e:
        _err(e)


class MarkerParams(BaseModel):
    label: str = ""


@app.post("/api/rx/marker")
async def rx_marker(p: MarkerParams):
    try:
        return rx.add_marker(p.label)
    except Exception as e:
        _err(e)


@app.post("/api/rx/record/stop")
async def rx_record_stop():
    return await run_in_threadpool(rx.stop_record) or {}


class SweepParams(BaseModel):
    f0: int = 80
    f1: int = 1100
    bin: int = 250000
    lna: int = 24
    vga: int = 20
    amp: bool = False
    gain: int = 30


@app.post("/api/sweep/start")
async def sweep_start(p: SweepParams):
    if not (0 <= p.f0 < p.f1 <= 7250):
        _err("Plage invalide")
    if not (2445 <= p.bin <= 5_000_000):
        _err("Résolution invalide (2445 Hz – 5 MHz)")
    await _take_radio()
    await run_in_threadpool(rx.stop)
    await asyncio.sleep(0.3)
    try:
        sweep.start(**p.model_dump())
    except FileNotFoundError:
        _err("hackrf_sweep introuvable")
    return sweep.status()


@app.post("/api/sweep/stop")
async def sweep_stop():
    await run_in_threadpool(sweep.stop)
    return sweep.status()


# ------------------------------------------------------------------ inventaire
INV_DIR = STORE.root / "inventories"


class InventoryParams(BaseModel):
    f0: int = 1
    f1: int = 6000
    bin_hz: int = 500000
    lna: int = 24
    vga: int = 20
    amp: bool = False
    gain: int = 30
    sweeps: int = 25
    note: str = ""


@app.post("/api/inventory")
async def inventory_run(p: InventoryParams):
    if not (0 <= p.f0 < p.f1 <= 7250) or not (1 <= p.sweeps <= 200):
        _err("Paramètres invalides")
    await _take_radio()
    await run_in_threadpool(rx.stop)
    await run_in_threadpool(sweep.stop)
    await asyncio.sleep(0.3)
    try:
        return await run_in_threadpool(inventory.run, outdir=INV_DIR, radio=RADIO.get(), **p.model_dump())
    except Exception as e:
        _err(e)


@app.get("/api/inventory")
async def inventory_list():
    out = []
    for f in sorted(INV_DIR.glob("*.json"), reverse=True) if INV_DIR.exists() else []:
        try:
            d = json.loads(f.read_text())
            out.append(dict(id=d["id"], created=d["created"], note=d.get("note", ""), params=d["params"],
                            active_bands=d.get("active_bands")))
        except Exception:
            pass
    return out


def _inv(iid):
    f = INV_DIR / f"{iid}.json"
    if not iid.replace("-", "").isdigit() or not f.exists():
        raise HTTPException(404, "Inventaire inconnu")
    return json.loads(f.read_text())


@app.get("/api/inventory/{iid}")
async def inventory_get(iid: str, compare_to: Optional[str] = None):
    d = _inv(iid)
    if compare_to:
        d["comparison"] = dict(other=compare_to, bands=inventory.compare(_inv(compare_to), d))
    return d


@app.delete("/api/inventory/{iid}")
async def inventory_delete(iid: str):
    _inv(iid)
    (INV_DIR / f"{iid}.json").unlink()
    return {}


# ------------------------------------------------------------------ exploration d'une bande
EXPLORE = dict(running=False, stop=threading.Event())


class ExploreParams(BaseModel):
    f0: float
    f1: float
    seconds: float = 30
    lna: int = 24
    vga: int = 20
    amp: bool = False
    gain: int = 30
    name: str = ""


@app.post("/api/explore")
async def explore_run(p: ExploreParams):
    prof = RADIO.profile()
    lo = max(p.f0, prof["freq_min"] / 1e6)
    if not (lo < p.f1 <= prof["freq_max"] / 1e6) or not (5 <= p.seconds <= 120):
        _err(f"Bande hors de portée du {prof['label']}" if p.f1 <= prof["freq_min"] / 1e6 else "Paramètres invalides")
    if EXPLORE["running"]:
        _err("Exploration déjà en cours")
    await _take_radio()
    await run_in_threadpool(rx.stop)
    await run_in_threadpool(sweep.stop)
    await asyncio.sleep(0.3)
    EXPLORE.update(running=True, stop=threading.Event())
    try:
        return await run_in_threadpool(explore.run, lo, p.f1, p.seconds, RADIO.get(), p.lna, p.vga, p.amp, p.gain,
                                       EXPLORE["stop"], p.name)
    except Exception as e:
        _err(e)
    finally:
        EXPLORE["running"] = False


@app.post("/api/explore/stop")
async def explore_stop():
    EXPLORE["stop"].set()
    return {}


class ExploreCaptureParams(BaseModel):
    f_hz: float
    width_hz: float
    behaviour: dict = {}
    lna: int = 24
    vga: int = 20
    amp: bool = False
    gain: int = 30
    name: str = ""
    notes: str = ""
    antenna: str = ""
    rf_filter: str = ""


def _explore_capture(p: ExploreCaptureParams):
    import time as _t
    cs = explore.capture_setup(p.f_hz, p.width_hz, p.behaviour)
    rx.stop()
    sweep.stop()
    rx.start(freq=p.f_hz - cs["offset"], sr=cs["sr"], lna=p.lna, vga=p.vga, amp=p.amp, gain=p.gain,
             demod=None, demod_offset=0.0, squelch=None, bias=False)
    try:
        _t.sleep(0.3)
        meta = rx.start_record(name=p.name or f"Émetteur {p.f_hz / 1e6:.4f} MHz", seconds=cs["seconds"],
                               antenna=p.antenna, rf_filter=p.rf_filter)
        t_end = _t.time() + cs["seconds"] + 10
        while _t.time() < t_end:
            try:
                m = STORE.get(meta["id"])
            except KeyError:          # enregistrement vide, supprimé
                raise RuntimeError("aucune donnée reçue")
            if m.get("complete"):
                break
            _t.sleep(0.1)
        else:
            raise RuntimeError("enregistrement non terminé")
    finally:
        rx.stop()
        hub.json(type="status", **rx.status())     # l'interface voit la réception arrêtée
    if p.notes:
        m["notes"] = p.notes[:2000]
        STORE.save(m)
    bursts = explore.find_bursts(STORE, m, cs["offset"], p.width_hz)
    return dict(meta=m, setup=cs, bursts=[dict(t0=a, t1=b, level_db=l) for a, b, l in bursts])


@app.post("/api/explore/capture")
async def explore_capture(p: ExploreCaptureParams):
    prof = RADIO.profile()
    if not (prof["freq_min"] <= p.f_hz <= prof["freq_max"]) or not (0 < p.width_hz < 60e6):
        _err("Paramètres invalides")
    if EXPLORE["running"]:
        _err("Exploration en cours : attends la fin ou arrête-la.")
    await _take_radio()
    try:
        return await run_in_threadpool(_explore_capture, p)
    except Exception as e:
        _err(e)


# ------------------------------------------------------------------ antennes relais (4G)
class CellsParams(BaseModel):
    bands: list = ["B28", "B20", "B8", "B3", "B1", "B7", "n78"]
    lna: int = 24
    vga: int = 20
    amp: bool = False
    gain: int = 40
    seconds: float = 0.25
    keep: bool = False
    note: str = ""
    antenna: str = ""
    rf_filter: str = ""
    si: bool = True
    targeted: bool = True
    gsm_decode: bool = True
    umts: bool = True
    uplink: bool = True


@app.post("/api/cells/start")
async def cells_start(p: CellsParams):
    valid = {b[2] for b in cells.lte_rrc.DL_RANGES}
    if not p.bands or any(b not in valid for b in p.bands):
        _err("Bandes invalides")
    if not (0.1 <= p.seconds <= 1.0):
        _err("Durée par capture : 0,1 à 1 s")
    await run_in_threadpool(rx.stop)
    await run_in_threadpool(sweep.stop)
    await _take_radio(free=False)
    await asyncio.sleep(0.3)
    try:
        cellsurvey.start(p.bands, p.lna, p.vga, p.amp, p.seconds, store=STORE, keep=p.keep, note=p.note,
                         antenna=p.antenna[:80], rf_filter=p.rf_filter[:80], si=p.si,
                         targeted=p.targeted, gsm_decode=p.gsm_decode, gain=p.gain,
                         umts=p.umts, uplink=p.uplink)
    except Exception as e:
        _err(e)
    return cellsurvey.status()


@app.post("/api/cells/stop")
async def cells_stop():
    await run_in_threadpool(cellsurvey.stop)
    return cellsurvey.status()


@app.get("/api/cells")
async def cells_list():
    out = []
    for f in sorted(CELLS_DIR.glob("*.json"), reverse=True) if CELLS_DIR.exists() else []:
        try:
            d = json.loads(f.read_text())
            out.append(dict(id=d["id"], created=d["created"], note=d.get("note", ""), bands=d["params"]["bands"],
                            antenna=d["params"].get("antenna", ""),
                            n_cells=sum(1 for c in d["cells"] if c.get("confirmed")),
                            operators=sorted(cells.summary(d))))
        except Exception:
            pass
    return out


def _cells(cid):
    f = CELLS_DIR / f"{cid}.json"
    if not cid.replace("-", "").isdigit() or not f.exists():
        raise HTTPException(404, "Recherche inconnue")
    return json.loads(f.read_text())


# Recherches enregistrées, complétées (SIB décodés). Seules celles qui servent sont lues : les 300 dernières
# avant un instant donné (référence de la vigie, stations déjà vues, balises connues de la garde) ou les
# périodes du résumé « Ce qui a changé ». Les plus récemment utilisées restent en mémoire (CELLS_CACHE_MAX) :
# une veille de plusieurs semaines n'occupe pas la mémoire avec toutes ses recherches.
CELLS_REF_MAX = 300
CELLS_CACHE_MAX = 700
_CELLS_CACHE = collections.OrderedDict()   # chemin → (date de modification, recherche complétée)
_CELLS_LOCK = threading.Lock()


def _cells_index():
    """[(instant, chemin)] de toutes les recherches, triées, sans les lire (instant tiré du nom du fichier)."""
    out = []
    for f in CELLS_DIR.glob("*.json") if CELLS_DIR.exists() else []:
        try:
            out.append((time.mktime(time.strptime(f.stem, "%Y%m%d-%H%M%S")), f))
        except ValueError:
            continue
    return sorted(out)


def _cells_load(paths):
    out = []
    with _CELLS_LOCK:
        for f in paths:
            try:
                m = f.stat().st_mtime
            except OSError:
                continue
            hit = _CELLS_CACHE.get(f)
            if hit is None or hit[0] != m:
                try:
                    hit = (m, cells.enrich(json.loads(f.read_text())))
                except Exception:
                    continue
                _CELLS_CACHE[f] = hit
            _CELLS_CACHE.move_to_end(f)
            out.append(hit[1])
        while len(_CELLS_CACHE) > CELLS_CACHE_MAX:
            _CELLS_CACHE.popitem(last=False)
    return out


def _cells_before(t=None, n=CELLS_REF_MAX):
    """Les n dernières recherches jusqu'à l'instant t (par défaut : maintenant), elle comprise."""
    idx = _cells_index()
    if t is not None:
        idx = [x for x in idx if x[0] <= t + 1]
    return _cells_load([f for _, f in idx[-n:]])


def _cells_for_digest(hours):
    """Les recherches que veille.digest regarde : la période, celle d'avant (ou, vide, ce qui la précède)."""
    now = time.time()
    t0 = now - hours * 3600
    idx = _cells_index()
    m = veille_mod.DIGEST_MAX_SEARCHES
    win = [f for t, f in idx if t0 - 60 <= t <= now + 60][-m - 5:]
    ref = [f for t, f in idx if t0 - hours * 3600 - 60 <= t < t0 + 60][-m - 5:]
    if len(ref) <= 1:
        ref = [f for t, f in idx if t < t0 + 60][-m - 5:]
    # chaque recherche de la période est jugée par la vigie contre les 60 qui la précèdent
    first = min((t for t, f in idx if f in set(win)), default=now)
    older = [f for t, f in idx if t < first + 60][-(vigie.HISTORY_WINDOW + 5):]
    return _cells_load(sorted(set(win) | set(ref) | set(older)))


@app.get("/api/cells/{cid}")
async def cells_get(cid: str, compare_to: Optional[str] = None):
    d = await run_in_threadpool(lambda: cells.enrich(_cells(cid)))
    for c in d.get("cells", []):
        if cells.sib_content(c).get("2"):
            c["sig"] = [dict(name=k, same=a, n=b) for k, (a, b) in vigie.signature_match(c).items()]
    hist = await run_in_threadpool(lambda: _cells_before(d.get("created"), vigie.HISTORY_WINDOW + 1))
    try:
        d["vigie"] = await run_in_threadpool(lambda: vigie.analyse(d, hist))
    except Exception as e:   # la vigie ne doit jamais empêcher d'afficher une recherche
        d["vigie"] = dict(error=f"{type(e).__name__}: {e}")
    try:     # horloge de chaque cellule au fil des recherches (détail 🔍)
        await run_in_threadpool(lambda: vigie.clock_history(d, hist))
    except Exception:
        pass
    d["summary"] = cells.summary(d)
    d["announced"] = cells.announced(d)
    try:
        d["sync"] = await run_in_threadpool(lambda: vigie.sync_timeline(d, _cells_before(d.get("created"), 30)))
    except Exception as e:   # comme la vigie : ne jamais empêcher l'affichage
        d["sync"] = dict(error=f"{type(e).__name__}: {e}")
    try:
        d["sites"] = await run_in_threadpool(lambda: cells.sites(d, _cells_before(d.get("created"))))
    except Exception as e:   # comme la vigie : ne jamais empêcher l'affichage
        d["sites"] = dict(error=f"{type(e).__name__}: {e}")
    d["pycrate"] = cells.lte_rrc.pycrate_available()
    if compare_to:
        o = _cells(compare_to)
        d["comparison"] = dict(other=compare_to, other_created=o["created"], other_note=o.get("note", ""),
                               other_antenna=o["params"].get("antenna", ""), **cells.compare(o, d))
    return d


@app.delete("/api/cells/{cid}")
async def cells_delete(cid: str):
    _cells(cid)
    (CELLS_DIR / f"{cid}.json").unlink()
    return {}


# ------------------------------------------------------------------ captures
@app.get("/api/captures")
async def captures():
    return STORE.list()


def _meta(cid):
    try:
        return STORE.get(cid)
    except KeyError:
        raise HTTPException(404, "Capture inconnue")


class MetaPatch(BaseModel):
    name: Optional[str] = None
    notes: Optional[str] = None
    fc: Optional[float] = None
    sr: Optional[float] = None
    markers: Optional[list] = None
    antenna: Optional[str] = None
    rf_filter: Optional[str] = None


@app.patch("/api/captures/{cid}")
async def capture_patch(cid: str, p: MetaPatch):
    m = _meta(cid)
    for k, v in p.model_dump().items():
        if v is not None:
            m[k] = v
    if p.markers is not None:  # repères : [{t, label}], triés et nettoyés
        m["markers"] = sorted((dict({"t": round(float(x["t"]), 3), "label": str(x.get("label", ""))[:80]},
                                    **({"t1": round(float(x["t1"]), 3)} if x.get("t1") is not None and float(x["t1"]) > float(x["t"]) else {}))
                               for x in p.markers if "t" in x), key=lambda x: x["t"])
    if p.sr:
        m["duration"] = m["samples"] / m["sr"]
    STORE.save(m)
    return m


class CropParams(BaseModel):
    t0: float
    t1: float
    name: Optional[str] = None


@app.post("/api/captures/{cid}/crop")
async def capture_crop(cid: str, p: CropParams):
    m = _meta(cid)
    try:
        return await run_in_threadpool(STORE.crop, m, p.t0, p.t1, p.name)
    except Exception as e:
        _err(e)


@app.delete("/api/captures/{cid}")
async def capture_delete(cid: str):
    if rx.rec and rx.rec["meta"]["id"] == cid:
        _err("Enregistrement en cours")
    _meta(cid)
    STORE.delete(cid)
    return {}


@app.get("/api/captures/{cid}/overview")
async def capture_overview(cid: str, t0: Optional[float] = None, t1: Optional[float] = None,
                           nfft: int = 1024, rows: int = 500, agg: str = "mean"):
    m = _meta(cid)
    nfft = max(64, min(8192, nfft))
    try:
        return await run_in_threadpool(analysis.overview, STORE, m, t0, t1, nfft, min(rows, 1500),
                                       "max" if agg == "max" else "mean")
    except Exception as e:
        _err(e)


class AnalyzeParams(BaseModel):
    t0: Optional[float] = None
    t1: Optional[float] = None
    f_off: float = 0.0
    bw: Optional[float] = None
    mode: str = "ook"
    threshold: Optional[float] = None
    min_us: float = 0


# Une seule analyse à la fois : une nouvelle demande (ou le bouton Arrêter) arrête la précédente.
# Sans cela, une analyse longue lancée deux fois occupe deux fils et ralentit le Live et l'enregistrement.
ANALYZE_LOCK = threading.Lock()
ANALYZE_CANCEL = {"ev": None}


def _analyze_job(m, p, ev):
    with ANALYZE_LOCK:
        if ev.is_set():
            raise analysis.Cancelled("Analyse arrêtée")
        return analysis.analyze(STORE, m, p.t0, p.t1, p.f_off, p.bw, p.mode, p.threshold, p.min_us, cancel=ev)


@app.post("/api/captures/{cid}/analyze")
async def capture_analyze(cid: str, p: AnalyzeParams):
    m = _meta(cid)
    ev = threading.Event()
    old, ANALYZE_CANCEL["ev"] = ANALYZE_CANCEL["ev"], ev
    if old is not None:
        old.set()
    try:
        return await run_in_threadpool(_analyze_job, m, p, ev)
    except analysis.Cancelled as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        _err(e)
    finally:
        if ANALYZE_CANCEL["ev"] is ev:
            ANALYZE_CANCEL["ev"] = None


@app.post("/api/analyze/cancel")
async def capture_analyze_cancel():
    ev = ANALYZE_CANCEL["ev"]
    if ev is not None:
        ev.set()
    return {"cancelled": ev is not None}


class PacketParams(BaseModel):
    t0: Optional[float] = None
    t1: Optional[float] = None
    profile: Optional[str] = None
    freq_hz: Optional[float] = None
    bw_hz: Optional[float] = None
    baud: Optional[float] = None
    mode: Optional[str] = None
    sync_hex: Optional[str] = None
    sync_bits: Optional[int] = None
    max_err: Optional[int] = None
    length: Optional[int] = None
    group: Optional[list] = None
    vote: bool = True


@app.get("/api/packets/profiles")
async def packet_profiles():
    return {k: {kk: vv for kk, vv in v.items() if kk not in ("crc", "counter")} for k, v in packets.PROFILES.items()}


@app.post("/api/captures/{cid}/packets")
async def capture_packets(cid: str, p: PacketParams):
    m = _meta(cid)
    d = p.model_dump()
    if d.get("group") is not None:
        d["group"] = [tuple(int(x) for x in g) for g in d["group"]]
    try:
        return await run_in_threadpool(packets.compare, STORE, m, **d)
    except Exception as e:
        _err(e)


@app.get("/api/captures/{cid}/demod.wav")
async def capture_demod(cid: str, mode: str = "nfm", f_off: float = 0.0,
                        t0: Optional[float] = None, t1: Optional[float] = None):
    m = _meta(cid)
    if mode not in ("wfm", "nfm", "am"):
        _err("Mode inconnu")
    try:
        wav = await run_in_threadpool(analysis.demod_wav, STORE, m, t0, t1, f_off, mode)
    except Exception as e:
        _err(e)
    return Response(wav, media_type="audio/wav")


@app.get("/api/captures/{cid}/export")
async def capture_export(cid: str, fmt: str = "cs8", t0: Optional[float] = None, t1: Optional[float] = None):
    m = _meta(cid)
    dur = (t1 or m["duration"]) - (t0 or 0)
    if dur * m["sr"] > 200e6:
        _err("Sélection trop longue pour l'export (max 200 M échantillons)")
    data, name, mime = await run_in_threadpool(analysis.export, STORE, m, t0, t1, fmt)
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/captures/{cid}/raw")
async def capture_raw(cid: str):
    m = _meta(cid)
    return FileResponse(STORE.data_path(m), filename=f"{m['name']}.{m['format']}")


@app.post("/api/import")
async def import_capture(file: UploadFile = File(...), txt: Optional[UploadFile] = File(None),
                         fc: Optional[float] = Form(None), sr: Optional[float] = Form(None),
                         fmt: Optional[str] = Form(None), name: Optional[str] = Form(None)):
    ext = Path(file.filename or "").suffix.lower()
    fmt = fmt or EXT_FORMAT.get(ext)
    if fmt not in FORMATS:
        _err("Format inconnu : précise cs8, cu8, cs16 ou cf32")
    info = {}
    if txt is not None and txt.filename:
        info = parse_mayhem_txt((await txt.read()).decode(errors="replace"))
    fc = fc or info.get("fc")
    sr = sr or info.get("sr")
    if not fc or not sr:
        _err("Fréquence centrale et échantillonnage requis (ou fichier .TXT du PortaPack)")
    m = STORE.new(name or Path(file.filename).stem, fc, sr, fmt, source="import",
                  original=file.filename)
    with open(STORE.data_path(m), "wb") as f:
        await run_in_threadpool(shutil.copyfileobj, file.file, f, 4 << 20)
    return STORE.finalize(m)


# ------------------------------------------------------------------ assistant Claude
@app.get("/api/assistant/status")
async def assistant_status():
    ok, info = assistant.available()
    return dict(available=ok, info=info)


class AskParams(BaseModel):
    capture: str
    question: str
    conversation: Optional[str] = None
    context: Optional[dict] = None
    images: Optional[list] = None
    lang: str = "fr"   # langue de l'interface : fr ou en


@app.post("/api/assistant")
async def assistant_ask(p: AskParams):
    _meta(p.capture)
    ok, info = assistant.available()
    if not ok:
        _err(info)
    if not p.question.strip():
        _err("Question vide")

    def events():
        try:
            for ev in assistant.chat(p.capture, p.conversation, p.question, p.context, (p.images or [])[:3], "en" if p.lang == "en" else "fr"):
                yield "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"
        except Exception as e:  # erreur inattendue : on la remonte proprement au navigateur
            yield "data: " + json.dumps(dict(type="error", error=str(e)), ensure_ascii=False) + "\n\n"
            yield "data: " + json.dumps(dict(type="done")) + "\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class ResetParams(BaseModel):
    conversation: str


@app.post("/api/assistant/reset")
async def assistant_reset(p: ResetParams):
    assistant.reset(p.conversation)
    return {}


# ------------------------------------------------------------------ temps réel
@app.websocket("/ws")
async def ws(sock: WebSocket):
    """Diffuse les données temps réel au navigateur.

    Deux tâches en parallèle : l'une envoie les messages, l'autre écoute la connexion pour
    remarquer sa fermeture (onglet fermé, ou arrêt du serveur avec Ctrl+C). Sans cette écoute,
    l'envoi attendrait indéfiniment et l'arrêt du serveur resterait bloqué.
    """
    await sock.accept()
    q = asyncio.Queue()
    hub.add(q)

    async def sender():
        await sock.send_json(dict(type="status", **rx.status()))
        while True:
            msg = await q.get()
            if isinstance(msg, bytes):
                await sock.send_bytes(msg)
            else:
                await sock.send_text(msg)

    async def receiver():
        while True:
            if (await sock.receive())["type"] == "websocket.disconnect":
                return

    tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:  # on ne masque pas une annulation : on nettoie et on la laisse se propager
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)  # récupère les erreurs d'envoi sans les afficher
        hub.remove(q)


app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="static")
