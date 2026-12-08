"""Garde 2G : balises GSM surveillées en continu, pour les fausses stations de passage.

Un SMS blaster dans un véhicule ne reste que quelques minutes au même endroit : la veille (une recherche
complète toutes les 5 minutes au moins) peut le manquer. La garde capture les bandes GSM (900, 1800) toutes
les 10 à 60 s, 0,25 s par tranche de 20 MHz, et cherche les balises (FCCH, calcul léger). Une balise
**nouvelle** (absente des recherches enregistrées et de ce que la garde connaît) et assez forte, vue deux fois
de suite, est **lue en détail** : capture de quelques secondes à 2 Méch/s sur la balise (messages système,
blocs de contrôle), puis sur sa voie montante et sur celle d'une balise connue (salves des téléphones,
comptées sans rien décoder). La vigie la juge (vigie.gsm_cell_findings et suivantes) et en tire un profil.
Quand une balise nouvelle disparaît, son passage est résumé (durée, niveau) : un niveau qui monte puis
redescend en quelques minutes est celui d'un émetteur qui se déplace.

La garde laisse toujours la radio à l'utilisateur (Live, balayage, recherche, exploration, tour de veille) :
`yield_radio()` arrête la capture en cours et suspend la garde quelques secondes, le temps que l'autre
fonction prenne la radio ; la garde reprend d'elle-même quand la radio est libre.

Journal : captures/garde/garde.jsonl ; balises connues : captures/garde/known.json (canal → vues).
Réception seule ; on ne garde ni identité de téléphone, ni contenu.
"""
from __future__ import annotations

import contextlib
import json
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from . import cells as C, gsm, gsm_rx, vigie

SCAN_S = 0.25                 # par tranche de 20 MHz
DEEP_SR = 2e6                 # lecture détaillée : 2 Méch/s, balise décalée de 400 kHz (loin de la raie centrale)
DEEP_OFF = 0.4e6
UL_S = 2.0                    # voie montante
MIN_SNR = 12.0                # balise nouvelle assez forte pour être lue
GONE_CYCLES = 3               # absente 3 tours de suite : passage terminé
KNOWN_MIN_SEEN = 10           # vue au moins 10 tours…
KNOWN_MIN_AGE_S = 1800        # … sur plus de 30 min : la garde la considère comme connue
HOLD_S = 5.0                  # après yield_radio : pas de capture pendant 5 s
BANDS = {"900": (925.0, 960.0), "1800": (1805.0, 1880.0)}
PASSAGE_MAX_S = 1800          # passage d'un émetteur mobile : moins de 30 min…
PASSAGE_SWING_DB = 8.0        # … niveau monté puis redescendu d'au moins 8 dB


def centers(lo, hi, half=9.3):
    """Centres de capture (MHz) couvrant [lo, hi] par tranches de 2 × half MHz."""
    import math
    n = max(1, math.ceil((hi - lo) / (2 * half)))
    if n == 1:
        return [round((lo + hi) / 2, 1)]
    step = (hi - lo - 2 * half) / (n - 1)          # tranches réparties, un peu chevauchantes
    return [round(lo + half + i * step, 1) for i in range(n)]


def passage(track, spread_db=3.0):
    """Résumé du passage d'une balise nouvelle (track : first, last, pts [(t, snr)]) → signe ou None.
    spread_db : variation habituelle des balises connues (pour ne pas confondre avec la propagation)."""
    pts = track["pts"]
    dur = track["last"] - track["first"]
    if len(pts) < 3 or dur > PASSAGE_MAX_S:
        return None
    snr = [p[1] for p in pts]
    k = int(np.argmax(snr))
    rise, fall = snr[k] - min(snr[:k + 1]), snr[k] - min(snr[k:])
    swing = max(PASSAGE_SWING_DB, 2 * spread_db)
    where = f"Balise GSM {vigie._mhz(track['f_mhz'])} MHz (canal {track['arfcn']})"
    mins = f"{dur / 60:.0f}" if dur >= 60 else "moins d'une"
    lo, hi = round(min(snr)), round(max(snr))
    if rise >= swing and fall >= swing:
        return vigie._finding("moyen", "gsm_passage",
                              f"{where} : apparue puis disparue en {mins} min, niveau monté de {rise:.0f} dB puis "
                              f"redescendu de {fall:.0f} dB (les balises connues varient de ±{spread_db:.0f} dB) : "
                              "émetteur qui s'est approché puis éloigné, comme une fausse station dans un véhicule.")
    if lo == hi:
        return vigie._finding("faible", "gsm_passage", f"{where} : apparue puis disparue en {mins} min "
                              f"(niveau de {lo} dB au-dessus du bruit) : balise de passage.")
    return vigie._finding("faible", "gsm_passage", f"{where} : apparue puis disparue en {mins} min "
                          f"(niveau de {lo} à {hi} dB au-dessus du bruit) : balise de passage.")


def _iq(raw):
    return C._iq(raw)


class Garde:
    """busy() → raison si la radio est prise (Live, balayage, recherche, exploration), sinon None.
    load_searches() → recherches enregistrées (balises GSM connues, balises de comparaison).
    radio : radio.Selector ; calib : calib.PerRadio (erreur d'horloge de la radio)."""

    def __init__(self, hub, radio, calib, busy, load_searches, outdir: Path):
        self.hub, self.radio, self.calib, self.busy, self.load_searches = hub, radio, calib, busy, load_searches
        self.dir = Path(outdir)
        self.path = self.dir / "garde.jsonl"
        self.known_path = self.dir / "known.json"
        self.thread = None
        self.stop_flag = threading.Event()
        self.params = None
        self.state = dict(running=False, cycles=0, message="arrêtée", beacons=[], paused=None)
        self.tracks = {}             # arfcn → suivi pendant que la balise est vue
        self.capturing = False
        self._proc = None            # hackrf_transfer en cours (arrêté par yield_radio)
        self._hold_until = 0.0
        self._lock = threading.Lock()
        self.known = {}
        self.gain = None

    # ------------------------------------------------------------------ commandes
    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, interval_s=20, bands=("900", "1800"), uplink=True, deep_s=6.0, lna=24, vga=20, gain=40):
        if self.running:
            raise RuntimeError("la garde tourne déjà")
        if not 10 <= interval_s <= 600:
            raise ValueError("intervalle : 10 s à 10 min")
        bands = [b for b in bands if b in BANDS]
        if not bands:
            raise ValueError("choisis au moins une bande GSM (900, 1800)")
        if not 2 <= deep_s <= 20:
            raise ValueError("lecture détaillée : 2 à 20 s")
        kind = self.radio.get()
        self.params = dict(interval_s=float(interval_s), bands=bands, uplink=bool(uplink), deep_s=float(deep_s),
                           radio=kind)
        self.gain = dict(gain=int(gain)) if kind == "bladerf" else dict(lna=int(lna), vga=int(vga))
        self.known = self._load_known()
        self.tracks = {}
        self.stop_flag.clear()
        self.state.update(running=True, cycles=0, message="démarrage", beacons=[], paused=None, since=time.time())
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self._emit()

    def stop(self):
        self.stop_flag.set()
        self._kill()
        if self.thread:
            self.thread.join(timeout=30)
        self._save_known()
        self.state.update(running=False, message="arrêtée", paused=None)
        self._emit()

    def yield_radio(self, timeout=None):
        """L'utilisateur (ou la veille) prend la radio : capture en cours arrêtée, pas de nouvelle capture avant
        quelques secondes. Rend la main quand la radio est libérée (au plus timeout secondes)."""
        if not self.running:
            return
        self._hold_until = time.time() + HOLD_S
        self._kill()
        limit = time.time() + (timeout if timeout is not None else (self.params or {}).get("deep_s", 6) + 4)
        while self.capturing and time.time() < limit:
            time.sleep(0.05)

    def status(self):
        return dict(self.state, params=self.params, n_known=len(self.known))

    def journal(self, limit=200):
        if not self.path.exists():
            return []
        out = []
        for ln in reversed(self.path.read_text().splitlines()[-limit:]):
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out

    def clear(self):
        with self._lock:
            if self.path.exists():
                self.path.unlink()

    # ------------------------------------------------------------------ interne
    def _emit(self):
        self.hub.json(type="garde", **self.status())

    def _log(self, entry):
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._lock, self.path.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.hub.json(type="garde_event", **entry)
        if entry.get("verdict") in ("moyen", "fort"):
            self.hub.json(type="garde_alert", **entry)

    def _kill(self):
        p = self._proc
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

    def _load_known(self):
        try:
            return {int(k): v for k, v in json.loads(self.known_path.read_text()).items()}
        except (OSError, ValueError):
            return {}

    def _save_known(self):
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self.known_path.write_text(json.dumps({str(k): v for k, v in self.known.items()}))
        except OSError:
            pass

    def _ppm(self):
        try:
            d = self.calib.get()
            return float(d.get("ppm") or 0.0)
        except Exception:
            return 0.0

    def _searched_arfcns(self):
        """Balises vues par les recherches enregistrées → {arfcn: dernière lecture (carrier)}."""
        out = {}
        for r in sorted(self.load_searches() or [], key=lambda r: r.get("created", 0)):
            for g in (r.get("gsm") or {}).get("carriers", []):
                out[g["arfcn"]] = g
        return out

    def _is_known(self, arfcn, searched, now):
        if arfcn in searched:
            return True
        k = self.known.get(arfcn)
        return bool(k and k["n"] >= KNOWN_MIN_SEEN and now - k["first"] >= KNOWN_MIN_AGE_S)

    # captures --------------------------------------------------------------
    def _capture(self, dev, path, fc, sr, seconds, gain=None):
        """Capture brute (HackRF : hackrf_transfer arrêtable ; bladeRF : lecture directe)."""
        gain = gain or self.gain
        if self.stop_flag.is_set() or time.time() < self._hold_until:
            raise InterruptedError
        if dev is not None:
            dev.set_sample_rate(sr)
            dev.set_bb_filter(sr)
            return C.capture_bladerf(dev, fc, seconds, gain["gain"])
        n = int(sr * seconds)
        cmd = ["hackrf_transfer", "-r", str(path), "-f", str(int(fc)), "-s", str(int(sr)),
               "-b", str(int(min(sr * 0.875, 20e6))), "-l", str(gain["lna"] // 8 * 8),
               "-g", str(gain["vga"] // 2 * 2), "-a", "0", "-n", str(n)]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            _, err = self._proc.communicate(timeout=seconds + 15)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            raise RuntimeError("hackrf_transfer ne répond plus")
        finally:
            rc, self._proc = self._proc.returncode, None
        if self.stop_flag.is_set() or time.time() < self._hold_until:
            raise InterruptedError
        raw = np.fromfile(path, np.int8) if Path(path).exists() else np.zeros(0, np.int8)
        if len(raw) < 2 * n * 0.9:
            lines = (err or "").strip().splitlines()
            raise RuntimeError("hackrf_transfer : " + (lines[-1] if lines else f"code {rc}"))
        return raw

    def _narrow_gain(self, dev, path, fc):
        """Gain de la lecture détaillée (filtre étroit : les porteuses 4G fortes sont écartées, le gain peut
        monter bien au-delà de celui du balayage) : essais de 0,1 s, visés entre 15 et 60 (échelle 8 bits)."""
        g = dict(self.gain)
        for _ in range(4):
            raw = self._capture(dev, path, fc, DEEP_SR, 0.1, g)
            clip, rms = C.levels(raw)
            if clip > 0.05:
                if "gain" in g:
                    g["gain"] -= 6
                else:
                    g["vga"] = max(0, g["vga"] - 6)
            elif rms < 15:
                if "gain" in g:
                    if g["gain"] > 54:
                        break
                    g["gain"] += 6
                elif g["vga"] <= 34:
                    g["vga"] += 6
                elif g["lna"] <= 32:
                    g["lna"] += 8
                else:
                    break
            else:
                break
        return g

    def _adjust_gain(self, raw):
        """Gain de la capture suivante : baisse si ça sature, hausse si c'est trop faible."""
        clip, rms = C.levels(raw)
        k = "gain" if "gain" in self.gain else "vga"
        lo, hi = (-15, 60) if k == "gain" else (0, 62)
        if clip > 0.05 and self.gain[k] >= lo + 6:
            self.gain[k] -= 6
        elif rms < 4 and clip == 0 and self.gain[k] <= hi - 6:
            self.gain[k] += 6

    # boucle ----------------------------------------------------------------
    def _run(self):
        p = self.params
        next_at = time.time()
        try:
            while not self.stop_flag.is_set():
                while not self.stop_flag.is_set() and time.time() < next_at:
                    self.stop_flag.wait(0.2)
                if self.stop_flag.is_set():
                    break
                next_at = time.time() + p["interval_s"]
                why = self.busy() or ("radio cédée" if time.time() < self._hold_until else None)
                if why:
                    if self.state.get("paused") != why:
                        self.state.update(paused=why, message=f"en pause : {why}")
                        self._emit()
                    next_at = time.time() + 2.0      # reprise dès que la radio est libre
                    continue
                self.state["paused"] = None
                try:
                    self._cycle()
                except InterruptedError:
                    self.state["message"] = "capture interrompue : radio cédée"
                except Exception as e:     # radio absente, débranchée… : on réessaie au tour suivant
                    self.state["message"] = f"erreur : {type(e).__name__}: {e}"
                    self._log(dict(t=time.time(), kind="erreur", reason=self.state["message"]))
                self._emit()
        finally:
            self.capturing = False
            self._save_known()

    def _cycle(self):
        p = self.params
        ppm = self._ppm()
        t = time.time()
        found = []
        self.capturing = True
        try:
            with contextlib.ExitStack() as stack:
                tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="hackrf-garde-")))
                dev = None
                if p["radio"] == "bladerf":
                    from .bladerf_dev import BladeRF
                    dev = stack.enter_context(BladeRF())
                    dev.gain = self.gain["gain"]
                    C.bladerf_setup(dev)
                for b in p["bands"]:
                    lo, hi = BANDS[b]
                    for fc in centers(lo, hi):
                        raw = self._capture(dev, tmp / "s.cs8", fc * 1e6, C.FS, SCAN_S)
                        self._adjust_gain(raw)
                        found += gsm.detect_fcch(_iq(raw), C.FS, fc * 1e6, lo * 1e6, hi * 1e6, ppm=ppm)
                self.state["cycles"] += 1
                deep = self._update_tracks(found, t)
                for tr in deep:
                    self._deep_read(dev, tmp, tr, ppm)
        finally:
            self.capturing = False
        self._close_tracks(t)
        self.state["message"] = f"{len(found)} balise(s) au dernier tour"

    def _update_tracks(self, found, t):
        """Suivi des balises vues ; → balises nouvelles à lire en détail (vues 2 tours de suite)."""
        searched = self._searched_arfcns()
        seen = {}
        for g in found:
            if g["arfcn"] not in seen or g["snr_db"] > seen[g["arfcn"]]["snr_db"]:
                seen[g["arfcn"]] = g
        deep = []
        for a, g in seen.items():
            k = self.known.setdefault(a, dict(first=t, n=0, f_mhz=g["f_mhz"]))
            tr = self.tracks.get(a)
            if tr is None:
                tr = self.tracks[a] = dict(arfcn=a, f_mhz=g["f_mhz"], band=g["band"], first=t, pts=[], read=False,
                                           new=not self._is_known(a, searched, t), missed=0)
            tr.update(last=t, missed=0, snr_db=g["snr_db"])
            tr["pts"].append((round(t, 1), g["snr_db"]))
            tr["pts"] = tr["pts"][-400:]
            k.update(n=k["n"] + 1, last=t)
            if tr["new"] and not tr["read"] and len(tr["pts"]) >= 2 and g["snr_db"] >= MIN_SNR:
                deep.append(tr)
        for a, tr in self.tracks.items():
            if a not in seen:
                tr["missed"] += 1
        self.state["beacons"] = sorted(
            (dict(arfcn=tr["arfcn"], f_mhz=tr["f_mhz"], snr_db=tr.get("snr_db"), new=tr["new"], read=tr["read"],
                  since=tr["first"], verdict=tr.get("verdict"), profile=tr.get("profile"), operator=tr.get("operator"))
             for tr in self.tracks.values() if tr["missed"] == 0), key=lambda x: x["f_mhz"])
        if self.state["cycles"] % 30 == 0:
            self._save_known()
        return deep

    def _spread(self):
        """Variation habituelle (écart type, dB) du niveau des balises connues suivies."""
        v = [np.std([p[1] for p in tr["pts"]]) for tr in self.tracks.values() if not tr["new"] and len(tr["pts"]) >= 5]
        return float(np.median(v)) if v else 3.0

    def _close_tracks(self, t):
        for a in [a for a, tr in self.tracks.items() if tr["missed"] >= GONE_CYCLES]:
            tr = self.tracks.pop(a)
            if not tr["new"]:
                continue
            f = passage(tr, self._spread())
            if f is None:
                continue
            fs = [f] + (tr.get("findings") or [])
            lv = vigie.verdict(fs)
            self._log(dict(t=t, kind="passage", arfcn=a, f_mhz=tr["f_mhz"], first=tr["first"], last=tr["last"],
                           pts=tr["pts"][-120:], findings=fs, verdict=lv, operator=tr.get("operator"),
                           profile=(vigie.profile([], fs, lv) or {}).get("kind")))

    def _reference(self, tr):
        """Balise connue la plus forte de la même bande (voie montante de comparaison)."""
        same = [x for x in self.tracks.values() if not x["new"] and x["missed"] == 0
                and (x["f_mhz"] > 1500) == (tr["f_mhz"] > 1500)]
        return max(same, key=lambda x: x.get("snr_db") or 0, default=None)

    def _deep_read(self, dev, tmp, tr, ppm):
        """Lecture détaillée d'une balise nouvelle, voie montante comprise, puis jugement de la vigie."""
        p = self.params
        err = ppm * 1e-6
        tr["read"] = True
        self.state["message"] = f"lecture détaillée de la balise {tr['f_mhz']:.1f} MHz"
        self._emit()
        fc = tr["f_mhz"] * 1e6 + DEEP_OFF
        g = self._narrow_gain(dev, tmp / "d.cs8", fc)
        raw = self._capture(dev, tmp / "d.cs8", fc, DEEP_SR, p["deep_s"], g)
        x = _iq(raw)
        f_rel = tr["f_mhz"] * 1e6 * (1 + err) - fc
        blocks = int(9 * p["deep_s"] / 0.235) + 9
        dec = gsm_rx.decode_carrier(x, DEEP_SR, f_rel, max_blocks=blocks)
        cell = gsm_rx.summarize(dec)
        target = dict(arfcn=tr["arfcn"], f_mhz=tr["f_mhz"], band=tr["band"], snr_db=tr.get("snr_db"), cell=cell)
        ref_ul = None
        if p["uplink"]:
            target["ul"] = self._uplink(dev, tmp, tr["f_mhz"], err, g)
            ref = self._reference(tr)
            if ref is not None:     # même gain : les deux voies montantes se comparent
                ref_ul = dict(arfcn=ref["arfcn"], f_mhz=ref["f_mhz"], band=ref["band"],
                              ul=self._uplink(dev, tmp, ref["f_mhz"], err, g))
        fs = self.judge(target, ref_ul)
        lv = vigie.verdict(fs)
        prof = vigie.profile([], fs, lv)
        op = cell.get("operator") or (f"{cell['mcc']}-{cell['mnc']}" if cell.get("mcc") else None)
        tr.update(findings=fs, verdict=lv, profile=(prof or {}).get("kind"), operator=op)
        self._log(dict(t=time.time(), kind="lecture", arfcn=tr["arfcn"], f_mhz=tr["f_mhz"], snr_db=tr.get("snr_db"),
                       operator=op, cell=dict(lac=cell.get("lac"), bsic=cell.get("bsic"), mcc=cell.get("mcc"),
                                              mnc=cell.get("mnc"), si=cell.get("si"), ccch=cell.get("ccch"),
                                              t3212_min=cell.get("t3212_min")),
                       ul=target.get("ul"), ul_ref=ref_ul and dict(f_mhz=ref_ul["f_mhz"], **ref_ul["ul"]),
                       findings=fs, verdict=lv, profile=(prof or {}).get("kind")))

    def _uplink(self, dev, tmp, f_dl_mhz, err, gain=None):
        f_ul = gsm_rx.uplink_mhz(f_dl_mhz) * 1e6
        fc = f_ul + DEEP_OFF
        raw = self._capture(dev, tmp / "u.cs8", fc, DEEP_SR, UL_S, gain)
        return gsm_rx.uplink_bursts(_iq(raw), DEEP_SR, f_ul * (1 + err) - fc)

    def judge(self, target, ref_ul=None):
        """Signes de la vigie pour une balise lue par la garde, comparée aux balises des recherches enregistrées
        (même opérateur : zone, SI13, attributions) et aux lectures précédentes de la garde (zone qui change)."""
        searched = self._searched_arfcns()
        others = [g for a, g in searched.items() if a != target["arfcn"] and g.get("cell")]
        carriers = [target] + others + ([ref_ul] if ref_ul else [])
        fs = vigie.gsm_cell_findings(carriers, only=[target])
        obs = vigie._gsm_obs(sorted(self.load_searches() or [], key=lambda r: r.get("created", 0)))
        for e in reversed(self.journal(500)):
            c = e.get("cell") or {}
            if e.get("kind") == "lecture" and c.get("mcc") and e.get("operator"):
                obs.append((e["t"], e["arfcn"], e["f_mhz"], e["operator"], c.get("lac"), c.get("bsic")))
        obs.sort(key=lambda o: o[0])
        fs += vigie.gsm_history_findings([target], obs)
        return fs
