"""Captures réelles de référence (captures/reference/, hors du dépôt) : les décodeurs doivent en lire la même
chose qu'à l'enregistrement. Ignoré quand le dossier n'existe pas (dépôt cloné, intégration continue).
Enregistrement : python -m hackrf_lab.reference enregistrer ; après un changement voulu : … relire."""
import json

import numpy as np
import pytest

from hackrf_lab import reference as R

MAN = R.REF_DIR / "manifest.json"
ITEMS = json.loads(MAN.read_text())["items"] if MAN.exists() else []


@pytest.mark.skipif(not ITEMS, reason="pas de captures réelles de référence (captures/reference/)")
@pytest.mark.parametrize("item", ITEMS, ids=[it["file"] for it in ITEMS])
def test_real_capture_still_decoded(item):
    ppm = json.loads(MAN.read_text())["ppm"]
    got = R.decode(item, R._x(np.fromfile(R.REF_DIR / item["file"], np.int8)), ppm)
    assert R.compare(item["expected"], got) == []


def test_compare_tolerates_improvements_not_losses():
    exp = dict(cells=[dict(pci=1, sib1="aucune annonce (DCI) trouvée en 13 essais", load_pct=20.0, tac=5)])
    better = dict(cells=[dict(pci=1, sib1="lu", load_pct=25.0, tac=5)])
    assert R.compare(exp, better) == []
    worse = dict(cells=[dict(pci=1, sib1="lu", load_pct=40.0, tac=6)])
    assert len(R.compare(exp, worse)) == 2
    assert R.compare(exp, dict(cells=[])) == ["cells[pci 1] absente"]
