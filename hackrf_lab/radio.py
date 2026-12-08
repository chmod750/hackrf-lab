"""Radio de réception choisie (HackRF One ou bladeRF 2.0 micro) : profils, choix, ouverture, échantillons bruts.

Le HackRF livre des entiers 8 bits (captures .cs8), le bladeRF des entiers 16 bits (12 bits utiles décalés
en pleine échelle, captures .cs16). Les fonctions `iq`, `levels` et `peak_clip` acceptent l'un ou l'autre :
le reste du code ne dépend que du type du tableau (int8 ou int16).

Gains : le HackRF a trois étages (LNA 0–40 dB par pas de 8, VGA 0–62 par pas de 2, ampli +11 dB) ;
le bladeRF un seul gain global (−15 à 60 dB, réparti par la puce AD9361 entre ses étages).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import numpy as np

from . import bladerf_dev, hackrf_dev

PROFILES = {
    "hackrf": dict(
        kind="hackrf", label="HackRF One", fmt="cs8", dtype="int8", bits=8,
        freq_min=1e6, freq_max=6e9, sr_min=2e6, sr_max=20e6,
        gains=("lna", "vga", "amp"),
    ),
    "bladerf": dict(
        kind="bladerf", label="bladeRF 2.0 micro", fmt="cs16", dtype="int16", bits=12,
        freq_min=bladerf_dev.FREQ_MIN, freq_max=bladerf_dev.FREQ_MAX,
        sr_min=1e6, sr_max=bladerf_dev.SR_PRACTICAL_MAX,
        gains=("gain",), gain_min=-15, gain_max=60,
    ),
}
KINDS = tuple(PROFILES)

# pleine échelle et seuil de saturation par type d'échantillon brut
_SCALE = {np.dtype(np.int8): 128.0, np.dtype(np.int16): 32768.0}
_CLIP = {np.dtype(np.int8): 127, np.dtype(np.int16): 2047 << 4}   # bladeRF : code 12 bits extrême


def bytes_per_sample(fmt):
    return 2 if fmt == "cs8" else 4


def dtype_of(fmt):
    return np.int8 if fmt == "cs8" else np.int16


def iq(raw):
    """Échantillons bruts entrelacés (int8 ou int16) → complexe normalisé [-1, 1]."""
    return raw.astype(np.float32).view(np.complex64) * (1 / _SCALE[raw.dtype])


def peak_clip(raw, stride=3):
    """(crête 0..1, % d'échantillons saturés) d'un bloc brut. La crête est estimée sur 1 valeur sur `stride`."""
    if not len(raw):
        return 0.0, 0.0
    c = _CLIP[raw.dtype]
    pk = int(np.abs(raw[::stride].astype(np.int32)).max()) / _SCALE[raw.dtype]
    cl = float(np.count_nonzero((raw >= c) | (raw <= -c))) / len(raw) * 100
    return pk, cl


def levels(raw):
    """(% saturé, niveau efficace) d'une capture brute ; le niveau est ramené à l'échelle 8 bits (0..128)
    pour que les seuils écrits pour le HackRF restent valables."""
    if not len(raw):
        return 0.0, 0.0
    c = _CLIP[raw.dtype]
    a = np.abs(raw.astype(np.int32))
    rms = float(np.sqrt(np.mean(raw.astype(np.float32) ** 2))) * 128 / _SCALE[raw.dtype]
    return float(np.mean(a >= c) * 100), rms


def hackrf_cmd(fc, sr, lna, vga, amp=False, out="-", n=None, bw=None):
    """Commande hackrf_transfer de réception : fc et sr en Hz, gains arrondis aux pas du HackRF (LNA 8 dB,
    VGA 2 dB) ; out : fichier, ou « - » pour un flux ; n : nombre d'échantillons (sans : sans fin) ;
    bw : filtre de bande de base en Hz (sans : choix de hackrf_transfer)."""
    cmd = ["hackrf_transfer", "-r", str(out), "-f", str(int(fc)), "-s", str(int(sr))]
    if bw:
        cmd += ["-b", str(int(bw))]
    cmd += ["-l", str(int(lna) // 8 * 8), "-g", str(int(vga) // 2 * 2), "-a", "1" if amp else "0"]
    if n:
        cmd += ["-n", str(int(n))]
    return cmd


def hackrf_read(path, n, stderr, returncode):
    """Échantillons 8 bits d'une capture hackrf_transfer, ou erreur claire si elle est incomplète."""
    raw = np.fromfile(path, np.int8) if Path(path).exists() else np.zeros(0, np.int8)
    if len(raw) < 2 * n * 0.9:
        lines = (stderr or "").strip().splitlines()
        raise RuntimeError("hackrf_transfer : " + (lines[-1] if lines else f"code {returncode}"))
    return raw


def devices():
    """Radios branchées : {kind: [numéros de série]} (sans les ouvrir)."""
    return {"hackrf": hackrf_dev.devices(), "bladerf": bladerf_dev.devices()}


def open_device(kind):
    dev = bladerf_dev.BladeRF() if kind == "bladerf" else hackrf_dev.HackRF()
    dev.open()
    return dev


# ------------------------------------------------------------------ gain automatique
def gain_step(kind, p, clip_pct, peak_dbfs, final=False):
    """Une étape du gain automatique pour la radio `kind`. Renvoie (changements, raison) ; raison None si rien.

    Saturation (> 0,2 %) ou crête au-dessus de −3 dBFS : on baisse ; à la fin du réglage, si la crête reste
    sous −15 dBFS, on remonte pour viser une crête vers −9 dBFS (marge contre la saturation).
    """
    if kind == "hackrf":
        from .engines import gain_step as hackrf_step
        lna, vga, amp, why = hackrf_step(p["lna"], p["vga"], p["amp"], clip_pct, peak_dbfs, final)
        return dict(lna=lna, vga=vga, amp=amp), why
    g = int(p["gain"])
    lo, hi = PROFILES["bladerf"]["gain_min"], PROFILES["bladerf"]["gain_max"]
    near = peak_dbfs is not None and peak_dbfs > -3
    if clip_pct > 0.2 or near:
        step, why = (6, "saturation") if clip_pct > 0.2 else (4, "crête trop proche du maximum")
        if g - step >= lo:
            return dict(gain=g - step), f"{why} : gain −{step} dB"
        if g > lo:
            return dict(gain=lo), f"{why} : gain au minimum ({lo} dB)"
        return {}, None
    if final and peak_dbfs is not None and peak_dbfs < -15:
        up = min(hi - g, int(-9 - peak_dbfs))
        if up >= 1:
            return dict(gain=g + up), f"signal faible : gain +{up} dB"
    return {}, None


def gain_text(kind, p):
    """Gains lisibles d'un dictionnaire de réglages."""
    if kind == "bladerf":
        return f"gain {p.get('gain')} dB"
    return f"LNA {p.get('lna')} dB, VGA {p.get('vga')} dB" + (", ampli" if p.get("amp") else "")


# ------------------------------------------------------------------ radio choisie
class Selector:
    """Radio utilisée par le labo. Choix enregistré dans captures/radio.json (local, hors dépôt).
    Sans choix enregistré : le HackRF (radio principale du labo) s'il est branché, sinon le bladeRF s'il l'est,
    sinon le HackRF."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._kind = None
        self._auto = (0.0, None)  # (instant, radio détectée) : la détection USB n'est refaite qu'après 5 s
        if self.path:
            try:
                k = json.loads(self.path.read_text()).get("kind")
                if k in PROFILES:
                    self._kind = k
            except (OSError, ValueError):
                pass

    def get(self):
        with self._lock:
            if self._kind:
                return self._kind
            t, k = self._auto
            if k and time.time() - t < 5:
                return k
        k = "bladerf" if not hackrf_dev.devices() and bladerf_dev.devices() else "hackrf"
        with self._lock:
            self._auto = (time.time(), k)
        return k

    def set(self, kind):
        if kind not in PROFILES:
            raise ValueError(f"Radio inconnue : {kind}")
        with self._lock:
            self._kind = kind
            if self.path:
                self.path.write_text(json.dumps(dict(kind=kind)))

    def profile(self):
        return PROFILES[self.get()]

    def info(self):
        found = devices()
        kind = self.get()
        return dict(kind=kind, chosen=self._kind is not None, profile=PROFILES[kind],
                    present={k: bool(v) for k, v in found.items()}, serials=found,
                    profiles=PROFILES)
