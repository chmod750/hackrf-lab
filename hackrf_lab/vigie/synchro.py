"""Vigie : synchronisation entre stations au fil des recherches (affichage).

4G : écart d'instant de trame entre deux cellules d'un même opérateur dans une même capture (modulo 10 ms) ;
5G à 3,5 GHz (TDD) : écart de début de demi-trame des SSB entre cellules d'une même capture (modulo 5 ms).
Un réseau synchronisé par GPS garde ses paires alignées à quelques dizaines de µs (propagation comprise) d'une
recherche à l'autre ; une part alignée qui chute, ou une paire qui dérive, se voit sur la courbe."""
from __future__ import annotations

import statistics

from .. import cells as C
from .lte import SYNC_OK_US, _circ, _frame_pairs
from .nr import _ssb_phase


def _stats(ds):
    if not ds:
        return None
    return dict(pairs=len(ds), aligned_pct=round(100 * sum(d <= SYNC_OK_US for d in ds) / len(ds)),
                median_us=round(statistics.median(ds), 1), max_us=round(max(ds), 1))


def _nr_pairs(nr_ssb):
    groups = {}
    for e in nr_ssb or []:
        for c in e.get("cells") or []:
            ph = sorted(_ssb_phase(s) for s in c.get("ssb") or [] if s.get("t_ms") is not None)
            if ph:
                groups.setdefault(e.get("capture_fc"), []).append(ph[len(ph) // 2])
    out = []
    for xs in groups.values():
        for i in range(len(xs)):
            for j in range(i + 1, len(xs)):
                out.append(_circ(xs[i], xs[j], 5.0) * 1000)
    return out


def sync_point(result):
    """Une recherche → {t, lte: {opérateur: stats}, nr: stats}."""
    cells_ = [c for c in result.get("cells", []) if c.get("confirmed") and not c.get("ghost")]
    by = {}
    for a, b, d in _frame_pairs(cells_):
        by.setdefault(C.operator_of(a) or "?", []).append(d)
    lte = {op: _stats(ds) for op, ds in sorted(by.items())}
    return dict(t=result.get("created"), id=result.get("id"), lte=lte, nr=_stats(_nr_pairs(result.get("nr_ssb"))))


def sync_timeline(result, hist, n=30):
    """Recherches passées (dans l'ordre) puis celle-ci → points ; seules celles qui ont au moins une paire."""
    pts = []
    seen = set()
    for r in list(hist or [])[-n:] + [result]:
        if r.get("id") in seen:
            continue
        seen.add(r.get("id"))
        p = sync_point(r)
        if p["lte"] or p["nr"]:
            pts.append(p)
    return pts
