"""Outils communs aux tests : capture IQ synthétique dans un dossier temporaire (aucun matériel requis)."""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hackrf_lab.captures import CaptureStore  # noqa: E402


@pytest.fixture
def store(tmp_path):
    return CaptureStore(tmp_path / "captures")


@pytest.fixture
def make_capture(store):
    """Écrit un signal complexe (amplitude ≤ 1) en .cs8 et renvoie ses métadonnées."""
    def _make(x, fc, sr, name="test"):
        m = store.new(name, fc, sr, "cs8")
        a = np.empty(2 * len(x), np.int8)
        a[0::2] = np.clip(np.round(x.real * 127), -127, 127)
        a[1::2] = np.clip(np.round(x.imag * 127), -127, 127)
        store.data_path(m).write_bytes(a.tobytes())
        return store.finalize(m)
    return _make


def noise(n, level, seed=0):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(n) + 1j * rng.standard_normal(n)) * level


@pytest.fixture(autouse=True)
def _decode_in_process(monkeypatch):
    """Recherches simulées : décodage sur place, pour que les fonctions remplacées par monkeypatch servent
    (un processus de décodage réimporte les modules d'origine)."""
    from hackrf_lab import cells
    monkeypatch.setattr(cells, "DECODE_WORKERS", 0)
