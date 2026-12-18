"""Vigie : voie montante 4G (énergie seulement), comparée aux recherches précédentes.

Une fausse station attire les téléphones proches : ils s'y présentent (salves d'accès) puis échangent quelques
messages. Vu d'ici, cela se traduit par des accès montants plus nombreux que d'habitude sur la porteuse montante
qu'elle utilise. Indice faible : un téléphone de la maison qui se connecte fait la même chose."""
from __future__ import annotations

from statistics import median

from .commun import _finding, _mhz, fr

UL_MIN_HIST = 3          # recherches précédentes avec une mesure de la même porteuse montante
UL_ACCESS_JUMP = 5.0     # accès par seconde au-delà de l'habitude


def _ul_by_freq(result):
    out = {}
    for c in result.get("cells", []):
        u = c.get("ul")
        if c.get("confirmed") and u and u.get("seconds"):
            out[u["f_mhz"]] = u
    return out


def ul_findings(result, hist):
    cur = _ul_by_freq(result)
    if not cur:
        return []
    past = {}
    for r in hist:
        for f, u in _ul_by_freq(r).items():
            past.setdefault(f, []).append(u)
    out = []
    for f, u in sorted(cur.items()):
        rate = u["access_bursts"] / u["seconds"]
        h = past.get(f) or []
        if len(h) < UL_MIN_HIST:
            continue
        hr = [x["access_bursts"] / x["seconds"] for x in h]
        hl = [x["load_pct"] for x in h]
        if rate > max(3 * median(hr), median(hr) + UL_ACCESS_JUMP):
            out.append(_finding("faible", "ul_acces", f"Voie montante 4G {_mhz(f)} MHz : {fr(rate, '.0f')} accès par seconde, "
                                f"contre {fr(median(hr), '.0f')} d'habitude ({len(h)} recherches) ; charge montante "
                                f"{fr(u['load_pct'])} % (habituellement {fr(median(hl))} %). Des téléphones proches se "
                                "présentent à une cellule : normal si l'on vient d'allumer un téléphone ici."))
    return out
