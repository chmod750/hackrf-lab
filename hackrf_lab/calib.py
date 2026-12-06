"""Calibration de l'horloge de la radio (HackRF ou bladeRF) d'après les antennes relais 4G.

Les stations de base sont calées à 0,05 ppm sur un raster de 100 kHz : l'écart moyen mesuré sur les
cellules d'une recherche est l'erreur d'horloge de la radio. Convention : ppm mesuré = (fréquence vue −
fréquence vraie) / fréquence. Un oscillateur trop haut fait voir les signaux trop bas (ppm < 0).

Correction : accorder l'oscillateur sur f × (1 + ppm·1e-6) pour qu'un signal à f tombe pile au centre.
Le Live l'applique (si activée) ; les captures gardent leur fréquence nominale et notent la correction
appliquée (« ppm_corr ») et la radio (« radio »). Fichiers : captures/calibration.json (HackRF),
captures/calibration-bladerf.json (bladeRF) : données locales, hors dépôt.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()
MIN_CELLS = 3          # mesure retenue seulement si au moins 3 cellules l'ont confirmée
MAX_ABS_PPM = 50.0


def file_name(kind):
    """Fichier de calibration d'une radio : chaque appareil a sa propre horloge."""
    return "calibration.json" if kind in (None, "", "hackrf") else f"calibration-{kind}.json"


def residual_ppm(store_root, meta):
    """Erreur d'horloge qui reste dans une capture : mesure connue (de la radio qui l'a enregistrée)
    − correction appliquée à l'enregistrement."""
    try:
        d = json.loads((Path(store_root) / file_name(meta.get("radio"))).read_text())
    except (OSError, ValueError):
        return None
    if d.get("ppm") is None:
        return None
    return float(d["ppm"]) - float(meta.get("ppm_corr") or 0.0)


class Calibration:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.d = dict(ppm=None, measured_at=None, n_cells=0, source="", apply=True, history=[])
        try:
            self.d.update(json.loads(self.path.read_text()))
        except (OSError, ValueError):
            pass

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.d, indent=1, ensure_ascii=False))

    def get(self):
        return dict(self.d, applied_ppm=self.applied_ppm())

    def applied_ppm(self) -> float:
        return float(self.d["ppm"]) if self.d.get("apply") and self.d.get("ppm") is not None else 0.0

    def tune(self, f_hz: float) -> float:
        """Fréquence à donner à l'oscillateur pour recevoir f_hz au centre."""
        return f_hz * (1 + self.applied_ppm() * 1e-6)

    def set_measure(self, ppm, n_cells, source="antennes relais"):
        if ppm is None or n_cells < MIN_CELLS or abs(ppm) > MAX_ABS_PPM:
            return False
        with _LOCK:
            now = time.time()
            self.d.update(ppm=round(float(ppm), 3), measured_at=now, n_cells=int(n_cells), source=source)
            self.d["history"] = (self.d.get("history") or [])[-49:] + [dict(t=now, ppm=round(float(ppm), 3),
                                                                            n_cells=int(n_cells))]
            self._save()
        return True

    def set_apply(self, on: bool):
        with _LOCK:
            self.d["apply"] = bool(on)
            self._save()


class PerRadio:
    """Une calibration par radio ; s'utilise comme une Calibration, celle de la radio choisie (selector.get())."""

    def __init__(self, root: Path, selector):
        self.root, self.selector = Path(root), selector
        self._by_kind = {}

    def of(self, kind) -> Calibration:
        with _LOCK:
            if kind not in self._by_kind:
                self._by_kind[kind] = Calibration(self.root / file_name(kind))
            return self._by_kind[kind]

    def current(self) -> Calibration:
        return self.of(self.selector.get())

    def __getattr__(self, name):
        return getattr(self.current(), name)

    def get(self):
        return dict(self.current().get(), radio=self.selector.get())
