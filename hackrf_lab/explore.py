"""Exploration d'une bande : qui émet, où, quand, et sous quelle forme.

Après l'inventaire (toutes les bandes, points de 500 kHz), on balaie une seule bande, finement (points de 2,5 à
100 kHz) et longtemps (15 à 60 s), pour séparer les émetteurs et attraper ceux qui ne parlent que par salves :
- balayage continu (hackrf_sweep, ou balayage logiciel du bladeRF), passes regroupées par tranches de 0,1 s
  (maximum et moyenne de chaque point) ;
- bruit de fond par point, émetteurs = zones contiguës à plus de 10 dB du bruit (maximum sur la durée) ;
- pour chaque émetteur : centre, largeur, niveau, part du temps où il émet, salves (nombre, durée, intervalle,
  régularité), type probable d'après la fréquence et la largeur, démodulation et largeur conseillées pour
  l'écoute ;
- une cascade réduite (temps × fréquence) pour voir qui émet quand.
"""
from __future__ import annotations

import base64
import math
import subprocess
import threading
import time

import numpy as np
from scipy.ndimage import percentile_filter

from . import inventory

DT = 0.1                    # s : tranche de temps (passes regroupées)
ON_DB = 8.0                 # au-dessus du bruit : l'émetteur émet
DETECT_DB = 10.0            # au-dessus du bruit, au moins une fois : c'est un émetteur
MAX_EMITTERS = 60
WF_ROWS, WF_COLS = 240, 900


def bin_for(span_hz):
    """Largeur de point : environ 3000 points sur la bande, entre 2,5 kHz (limite de hackrf_sweep) et 100 kHz."""
    return float(min(100e3, max(2500.0, round(span_hz / 3000 / 500) * 500)))


# ------------------------------------------------------------------ balayage
class _Acc:
    """Passes regroupées par tranches de DT secondes : maximum et moyenne de chaque point."""

    def __init__(self, f0, f1):
        self.f0, self.f1 = f0, f1
        self.F = None
        self.mx, self.sm, self.n = [], [], []
        self.t0 = None
        self.sweeps = 0

    def add(self, f, v, t):
        if self.F is None:
            m = (f >= self.f0) & (f <= self.f1)
            self.keep = m
            self.F = f[m]
            self.t0 = t
        if len(f) != len(self.keep):
            return
        v = v[self.keep]
        k = int((t - self.t0) / DT)
        while len(self.mx) <= k:
            self.mx.append(np.full(len(v), -200.0, np.float32))
            self.sm.append(np.zeros(len(v), np.float32))
            self.n.append(0)
        np.maximum(self.mx[k], v, out=self.mx[k])
        self.sm[k] += v
        self.n[k] += 1
        self.sweeps += 1

    def result(self):
        rows = [i for i, n in enumerate(self.n) if n]
        if not rows:
            raise RuntimeError("aucune donnée de balayage")
        mx = np.array([self.mx[i] for i in rows])
        mean = np.array([self.sm[i] / self.n[i] for i in rows])
        return self.F, mx, mean, np.array(rows) * DT


def _hackrf_sweep(acc, f0, f1, bin_hz, lna, vga, amp, stop, seconds):
    lo, hi = int(math.floor(f0 / 1e6)), int(math.ceil(f1 / 1e6))
    if hi <= lo:
        hi = lo + 1
    cmd = ["hackrf_sweep", "-f", f"{lo}:{hi}", "-w", str(int(bin_hz)), "-l", str(int(lna) // 8 * 8),
           "-g", str(int(vga) // 2 * 2), "-a", "1" if amp else "0"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1 << 20)
    cur, t_end = {}, time.monotonic() + seconds
    err = []
    threading.Thread(target=lambda: err.extend(proc.stderr.readlines()), daemon=True).start()
    try:
        for line in proc.stdout:
            now = time.monotonic()
            if now > t_end or stop.is_set():
                break
            p = line.split(",", 6)
            if len(p) < 7:
                continue
            try:
                start, bw = float(p[2]), float(p[4])
                v = np.array(p[6].split(","), np.float32)
            except ValueError:
                continue
            if start in cur:                   # retour au début de la bande : la passe précédente est complète
                _flush(acc, cur, now)
                cur = {}
            cur[start] = (bw, v)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
    if acc.F is None:
        msg = [l.strip() for l in err if l.strip() and "Output fields" not in l and not l.startswith("\t")]
        raise RuntimeError("hackrf_sweep : " + (msg[-1] if msg else "aucune donnée"))


def _flush(acc, cur, t):
    rs = sorted(cur.items())
    f = np.concatenate([lo + (np.arange(len(v)) + 0.5) * bw for lo, (bw, v) in rs])
    acc.add(f, np.concatenate([v for _, (_, v) in rs]), t)


def _bladerf_sweep(acc, f0, f1, bin_hz, gain, stop, seconds):
    from . import bladerf_sweep
    t_end = time.monotonic() + seconds
    halt = threading.Event()

    def on_sweep(rows):
        f, v = bladerf_sweep.rows_to_spectrum(rows)
        acc.add(f, v.astype(np.float32), time.monotonic())
        if time.monotonic() > t_end or stop.is_set():
            halt.set()

    bladerf_sweep.run(f0, f1, bin_hz, gain, None, stop=halt, on_sweep=on_sweep)


# ------------------------------------------------------------------ analyse
def _runs(active):
    """Plages contiguës de True → liste de (début, fin exclue)."""
    a = np.concatenate([[False], active, [False]]).astype(np.int8)
    d = np.diff(a)
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def _segments(mask, gap):
    """Zones contiguës d'un masque, trous de `gap` points au plus bouchés."""
    segs = []
    for a, b in _runs(mask):
        if segs and a - segs[-1][1] <= gap:
            segs[-1] = (segs[-1][0], b)
        else:
            segs.append((a, b))
    return segs


def _merge_same_timing(segs, mx, nb, bin_hz, max_gap_hz=60e3, min_overlap=0.7):
    """Zones voisines (moins de max_gap_hz d'écart) qui émettent aux mêmes instants : un seul émetteur
    (les deux fréquences d'une FSK, ou les bords d'une émission dont le milieu est creux)."""
    if not segs:
        return segs
    acts = [(mx[:, a:b] - nb[a:b]).max(1) > ON_DB for a, b in segs]
    out, cur, act = [], segs[0], acts[0]
    for (a, b), x in zip(segs[1:], acts[1:]):
        both, either = (act & x).sum(), (act | x).sum()
        if (a - cur[1]) * bin_hz <= max_gap_hz and either and both / either >= min_overlap:
            cur, act = (cur[0], b), act | x
        else:
            out.append(cur)
            cur, act = (a, b), x
    out.append(cur)
    return out


def behaviour(active, dt=DT):
    """Comportement dans le temps d'un émetteur, d'après sa série « émet / n'émet pas »."""
    n = len(active)
    duty = float(active.mean()) if n else 0.0
    runs = _runs(active)
    out = dict(activity_pct=round(duty * 100, 1), bursts=len(runs))
    if runs:
        out["burst_s"] = round(float(np.median([b - a for a, b in runs])) * dt, 2)
    starts = np.array([a for a, _ in runs], float) * dt
    if len(starts) >= 2:
        iv = np.diff(starts)
        out["interval_s"] = round(float(np.median(iv)), 2)
        out["regular"] = bool(len(iv) >= 2 and np.std(iv) < 0.25 * np.mean(iv))
    if duty >= 0.9:
        kind, text = "permanent", "permanent"
    elif len(runs) <= 1:
        kind, text = "once", "une seule émission" if runs else "—"
    elif out.get("regular"):
        kind, text = "regular", f"salves régulières, toutes les {out['interval_s']:g} s"
    elif duty >= 0.3:
        kind, text = "intermittent", "intermittent"
    else:
        kind, text = "bursts", f"salves irrégulières ({len(runs)})"
    out.update(kind=kind, text=text)
    return out


def _weak(e):
    """Émetteur faible : son rythme apparent dépend surtout du bruit."""
    if e["margin_db"] < 14 and e["kind"] != "permanent":
        e["text"] += " · faible : rythme incertain"
        e["weak"] = True
    return e


# Live : échantillonnages proposés (Hz)
_SR = [2e6, 4e6, 8e6, 10e6, 12.5e6, 16e6, 20e6]


def listen_setup(f_hz, width_hz, demod):
    """Réglages d'écoute dans le Live : échantillonnage, et décalage de la radio pour écarter le pic DC central."""
    need = max(2.0 * width_hz, 1.6e6)
    sr = next((s for s in _SR if s >= need), _SR[-1])
    off = 0.0 if width_hz > sr / 3 else round(sr / 4 / 1e3) * 1e3
    return dict(sr=sr, offset=off, demod=demod)


def classify(f_hz, width_hz):
    """Type probable d'un émetteur → (description, démodulation conseillée ou None, mode d'analyse conseillé)."""
    f, w = f_hz / 1e6, width_hz / 1e3        # MHz, kHz
    if 87.5 <= f < 108:
        return "Station de radio FM", "wfm", None
    if 118 <= f < 137:
        return "Voie aviation (phonie en AM)", "am", None
    if 137 <= f < 138:
        return "Satellite météo (NOAA, Meteor)", "wfm", None
    if 144 <= f < 146:
        return "Radioamateur 2 m (phonie FM, APRS 144,800)", "nfm", None
    if 174 <= f < 230 and w >= 800:
        return "Bloc de radio numérique DAB+", None, None
    if 380 <= f < 400:
        return "TETRA secours (numérique, chiffré)", None, None
    if 400 <= f < 406:
        return "Radiosonde météo", "nfm", "fsk"
    if 433.05 <= f < 434.79:
        if w <= 60:
            return "Télécommande / capteur 433 MHz (OOK ou FSK)", "am", "auto"
        return "Radioamateur 70 cm / ISM 433", "nfm", "auto"
    if 430 <= f < 440:
        return "Radioamateur 70 cm (phonie FM, relais)", "nfm", None
    if 446.0 <= f < 446.2:
        ch = int(round((f - 446.00625) / 0.0125)) + 1
        return f"Talkie-walkie PMR446, canal {ch}" if 1 <= ch <= 16 else "Talkie-walkie PMR446", "nfm", None
    if 470 <= f < 694 and w >= 3000:
        return "Multiplex TNT (télévision numérique)", None, None
    if abs(f - 868.95) < 0.15:
        return "Delta Dore X3D probable (868,95 MHz, FSK)", None, "auto"
    if 863 <= f < 870:
        if 90 <= w <= 300:
            return "LoRa probable (125 kHz : LoRaWAN, Meshtastic)", None, "lora"
        if w > 300:
            return "Émission large 868 MHz (LoRa 250/500 kHz ?)", None, "lora"
        return "Capteur / télécommande 868 MHz (FSK ou OOK : X3D, alarme, compteur)", None, "auto"
    if 1088 <= f < 1092:
        return "ADS-B / Mode S (avions)", None, "adsb"
    if 1880 <= f < 1900:
        return "Téléphone sans fil DECT", None, None
    if 2400 <= f < 2483.5:
        if w >= 12000:
            return "Wi-Fi (canal de 20 MHz ou plus)", None, None
        if 1500 <= w <= 3000:
            return "Zigbee / Thread probable (canaux de 2 MHz)", None, "zigbee"
        return "Bluetooth, Zigbee ou autre émetteur 2,4 GHz", None, "auto"
    for a, b, name in inventory.BANDS:
        if a <= f < b:
            if "antennes-relais" in name or "4G" in name or "5G" in name:
                if w >= 1000:
                    return f"Porteuse {name} : voir l'onglet Antennes relais", None, "lte" if "4G" in name else None
                if 925 <= f < 960 and w <= 400:
                    return "Porteuse GSM (2G) : voir l'onglet Antennes relais", None, None
            if 5150 <= f < 5875:
                return "Wi-Fi 5 GHz", None, None
            demod = "nfm" if w <= 30 and f < 1000 else None
            return f"{name} · émission de {_fmt_w(w)}", demod, "auto" if w <= 300 else None
    return f"Émission de {_fmt_w(w)}", None, None


def _fmt_w(khz):
    return f"{khz / 1000:.1f} MHz".replace(".", ",") if khz >= 1000 else f"{khz:.0f} kHz"


def analyse(F, mx, mean, times, bin_hz, radio="hackrf"):
    """Le bruit varie d'une passe à l'autre : son maximum sur une tranche (et plus encore sur toute la durée)
    dépasse de loin sa moyenne. On compare donc des maxima entre eux : le maximum d'un point à celui des points
    de bruit (plancher des maxima), et chaque tranche au maximum typique du bruit sur une tranche."""
    n = len(F)
    size = max(301, n // 3) | 1        # large : une bande pleine (FM) garde des creux de bruit dans la fenêtre
    floor = percentile_filter(np.median(mean, 0), 10, size=size, mode="nearest")      # bruit moyen
    hold = mx.max(0)
    hold_floor = percentile_filter(hold, 10, size=size, mode="nearest")                # maximum du bruit, sur la durée
    nb = percentile_filter(np.median(mx, 0), 10, size=size, mode="nearest")           # maximum du bruit, par tranche
    above = hold - hold_floor
    gap = max(1, int(round(4e3 / bin_hz)))
    em = []
    for a, b in _merge_same_timing(_segments(above > DETECT_DB, gap), mx, nb, bin_hz):
        # 1 ou 2 points : sur une longue durée, le maximum du bruit y dépasse parfois le seuil
        if b - a <= 2 and above[a:b].max() < DETECT_DB + 6:
            continue
        lin = 10 ** ((hold[a:b] - hold[a:b].max()) / 10)
        fc = float((F[a:b] * lin).sum() / lin.sum())
        # niveau de la tranche : moyenne des points de l'émetteur (le bruit y fluctue peu, quelle que soit la largeur)
        ts = (mx[:, a:b] - nb[a:b]).mean(1)
        act = ts > ON_DB
        if act.sum() < 2 and above[a:b].max() < 20:   # une seule tranche, pas très fort : pointe de bruit
            continue
        beh = behaviour(act)
        width = (b - a) * bin_hz
        desc, demod, mode = classify(fc, width)
        ipk = a + int(np.argmax(hold[a:b]))
        em.append(dict(
            f_hz=round(fc), f_peak_hz=round(float(F[ipk])), width_hz=round(width), f0_hz=round(float(F[a] - bin_hz / 2)),
            f1_hz=round(float(F[b - 1] + bin_hz / 2)), peak_db=round(float(hold[a:b].max()), 1),
            margin_db=round(float(above[a:b].max()), 1),
            level_db=round(float(hold[ipk] - floor[ipk]), 1),
            type=desc, demod=demod, mode=mode, listen=listen_setup(fc, width, demod),
            strip=_strip(ts), **beh))
    fl = inventory.artefact_flags([e["f_peak_hz"] for e in em], bin_hz,
                                  [max(1, round(e["width_hz"] / bin_hz)) for e in em], radio=radio)
    real = [_weak(dict(e, artefact=None)) for e, x in zip(em, fl) if not x]
    fake = [dict(e, artefact=x) for e, x in zip(em, fl) if x]
    real.sort(key=lambda e: -e["margin_db"])
    return dict(noise_floor_db=round(float(np.median(floor)), 1), emitters=real[:MAX_EMITTERS],
                more=max(0, len(real) - MAX_EMITTERS), artefacts=fake, waterfall=_waterfall(F, mx, nb, times))


def _strip(ts, n=120):
    """Niveau au-dessus du bruit dans le temps, réduit à n valeurs (maximum de chaque tranche), en dB entiers."""
    k = max(1, int(math.ceil(len(ts) / n)))
    m = len(ts) // k * k
    v = ts[:m].reshape(-1, k).max(1) if m else ts
    if m < len(ts):
        v = np.append(v, ts[m:].max())
    return [int(round(max(0.0, x))) for x in v]


def _waterfall(F, mx, floor, times):
    """Cascade réduite (maximum par case), en octets : 0 = bruit, 255 = 50 dB au-dessus."""
    r, c = mx.shape
    kr, kc = max(1, int(math.ceil(r / WF_ROWS))), max(1, int(math.ceil(c / WF_COLS)))
    rr, cc = r // kr * kr, c // kc * kc
    if rr == 0 or cc == 0:
        rr, cc, kr, kc = r, c, 1, 1
    a = (mx[:rr, :cc] - floor[None, :cc]).reshape(rr // kr, kr, cc // kc, kc).max((1, 3))
    img = np.clip((a - 3) / 47 * 255, 0, 255).astype(np.uint8)
    return dict(rows=img.shape[0], cols=img.shape[1], f0_hz=float(F[0]), f1_hz=float(F[cc - 1]),
                seconds=round(float(times[rr - 1] + DT), 1) if rr else 0.0, data=base64.b64encode(img.tobytes()).decode())


# ------------------------------------------------------------------ point d'entrée
def run(f0_mhz, f1_mhz, seconds=30, radio="hackrf", lna=24, vga=20, amp=False, gain=30, stop=None, name=""):
    stop = stop or threading.Event()
    f0, f1 = f0_mhz * 1e6, f1_mhz * 1e6
    bin_hz = bin_for(f1 - f0)
    acc = _Acc(f0, f1)
    t = time.time()
    if radio == "bladerf":
        _bladerf_sweep(acc, f0, f1, bin_hz, gain, stop, seconds)
        gains = dict(gain=gain)
    else:
        _hackrf_sweep(acc, f0, f1, bin_hz, lna, vga, amp, stop, seconds)
        gains = dict(lna=lna, vga=vga, amp=amp)
    F, mx, mean, times = acc.result()
    bw = float(np.median(np.diff(F))) if len(F) > 1 else bin_hz
    res = analyse(F, mx, mean, times, bw, radio)
    res.update(created=time.time(), duration_s=round(time.time() - t, 1), sweeps=acc.sweeps, name=name,
               params=dict(f0=f0_mhz, f1=f1_mhz, bin_hz=bw, radio=radio, seconds=seconds, **gains),
               stopped=stop.is_set())
    return res


def capture_setup(f_hz, width_hz, beh):
    """Capture d'un émetteur pour l'analyse : échantillonnage, décalage (pic DC écarté), durée.
    Intermittent : de quoi voir au moins deux salves (20 s au plus) ; permanent : 2 s."""
    ls = listen_setup(f_hz, width_hz, None)
    kind = beh.get("kind")
    if kind == "permanent":
        sec = 2.0
    elif beh.get("interval_s"):
        sec = min(20.0, max(3.0, 2.2 * beh["interval_s"] + 1))
    else:
        sec = 15.0
    sec = min(sec, 40e6 / ls["sr"])          # analyse détaillée limitée à 40 M échantillons
    return dict(sr=ls["sr"], offset=ls["offset"], seconds=round(sec, 1))


def find_bursts(store, meta, f_off_hz, width_hz, nfft=1024, max_bursts=50):
    """Salves d'un émetteur dans une capture : puissance dans sa bande (décalage f_off_hz par rapport au centre),
    trame par trame (nfft échantillons), au-dessus du bruit de 10 dB. → liste de (début s, fin s, niveau dB)."""
    sr = meta["sr"]
    f = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / sr))
    band = np.abs(f - f_off_hz) <= max(width_hz / 2, 2 * sr / nfft)
    win = np.hanning(nfft).astype(np.float32)
    pw = []
    chunk = nfft * 2048
    for s0 in range(0, meta["samples"], chunk):
        x = store.read(meta, s0, chunk)
        n = len(x) // nfft
        if n == 0:
            break
        X = np.fft.fftshift(np.fft.fft(x[:n * nfft].reshape(n, nfft) * win, axis=1), axes=1)
        pw.append(10 * np.log10((np.abs(X[:, band]) ** 2).mean(1) + 1e-20))
    if not pw:
        return []
    p = np.concatenate(pw)
    floor = float(np.percentile(p, 20))
    on = p > floor + 10
    dt = nfft / sr
    # trous de moins de 5 ms bouchés (une trame FSK ou OOK a des creux)
    gap = max(1, int(round(5e-3 / dt)))
    out = []
    for a, b in _segments(on, gap):
        if b - a < 2:
            continue
        out.append((round(float(a * dt), 4), round(float(b * dt), 4), round(float(p[a:b].max() - floor), 1)))
    out.sort(key=lambda r: -r[2])
    return out[:max_bursts]
