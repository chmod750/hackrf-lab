"""Vigie : heure diffusée par le réseau (SIB16 en 4G, SIB9 en 5G), comparée à l'horloge du PC et entre cellules.

Les stations d'un opérateur sont synchronisées par GPS : l'heure qu'elles diffusent est juste à la fraction
de seconde. Une station logicielle (srsRAN, OpenAirInterface) prend l'heure de son PC ; une fausse antenne
n'en diffuse souvent aucune, ou une heure fausse (PC sans réseau, horloge jamais réglée)."""
from __future__ import annotations

from .. import cells as C
from .commun import _f, _finding, _mhz, fr

TIME_OK_S = 5.0          # écart toléré avec le PC (horloge du PC pas forcément réglée à la seconde)
TIME_BAD_S = 300.0       # au-delà de 5 min : heure fausse
LEAP_NOW = 18            # GPS − UTC depuis le 1er janvier 2017 (aucune seconde intercalaire annoncée depuis)


def broadcast_times(result):
    """Heures diffusées dans une recherche → liste de dict (où, opérateur, écart au PC en s, champs lus)."""
    t0 = result.get("created") or 0
    out = []
    for c in result.get("cells", []):
        if not c.get("confirmed") or c.get("ghost"):
            continue
        for s in c.get("si") or []:
            ti = ((s.get("message") or {}).get("content") or {}).get("16")
            if ti and ti.get("time") and s.get("t") is not None:
                out.append(dict(rat="4G", where=f"{_mhz(_f(c))} MHz (PCI {c.get('pci')})", operator=C.operator_of(c),
                                offset_s=round(ti["utc_unix"] - (t0 + s["t"]), 2), info=ti))
    for e in result.get("nr_ssb") or []:
        for c in e.get("cells") or []:
            ti = (c.get("nr_si") or {}).get("sib9")
            if ti and ti.get("time") and ti.get("t") is not None:
                out.append(dict(rat="5G", where=f"{_mhz(e.get('ss_ref_mhz'))} MHz (PCI {c.get('pci')})",
                                operator=c.get("operator") or "?", offset_s=round(ti["utc_unix"] - (t0 + ti["t"]), 2),
                                info=ti))
    return out


def time_findings(result):
    """Signes de l'heure diffusée. Une cellule seule très décalée alors que d'autres sont à l'heure : moyen ;
    toutes décalées ensemble : c'est l'horloge du PC (info)."""
    ts = broadcast_times(result)
    if not ts:
        return []
    ok = [x for x in ts if abs(x["offset_s"]) <= TIME_OK_S]
    out = []
    # toutes d'accord entre elles, mais loin du PC : l'horloge du PC est fausse
    offs = sorted(x["offset_s"] for x in ts)
    if len(ts) >= 2 and not ok and offs[-1] - offs[0] <= 2 * TIME_OK_S:
        return [_finding("info", "heure_reseau", f"{len(ts)} cellules diffusent la même heure, à "
                         f"{fr(offs[len(offs) // 2], '+.1f')} s de l'horloge du PC : c'est l'horloge du PC qui est "
                         "décalée (à régler par NTP pour que ce contrôle serve).")]
    for x in ts:
        d = x["offset_s"]
        leap = x["info"].get("leap_s")
        what = f"Cellule {x['rat']} {x['where']}, {x['operator']}"
        if abs(d) > TIME_BAD_S:
            lvl = "moyen" if ok else "faible"
            why = (f"alors que {len(ok)} autre(s) cellule(s) sont à l'heure" if ok
                   else "sans autre cellule à l'heure pour confirmer (horloge du PC à vérifier)")
            out.append(_finding(lvl, "heure_reseau", f"{what} : heure diffusée décalée de {_dur(d)} {why}. Une station "
                                "d'opérateur est réglée par GPS ; une station logicielle prend l'heure de son PC."))
        elif abs(d) > TIME_OK_S:
            out.append(_finding("faible", "heure_reseau", f"{what} : heure diffusée à {fr(d, '+.1f')} s de l'horloge du "
                                "PC (les autres cellules sont à l'heure)." if ok else
                                f"{what} : heure diffusée à {fr(d, '+.1f')} s de l'horloge du PC."))
        else:
            out.append(_finding("info", "heure_reseau", f"{what} : heure diffusée juste ({fr(d, '+.1f')} s par "
                                "rapport au PC)."))
        if leap is not None and leap != LEAP_NOW:
            out.append(_finding("faible", "heure_reseau", f"{what} : écart GPS−UTC annoncé de {leap} s au lieu de "
                                f"{LEAP_NOW} s (valeur par défaut d'un logiciel, ou réglage oublié)."))
    return out


def _dur(d):
    a = abs(d)
    sign = "+" if d > 0 else "−"
    if a >= 86400:
        return f"{sign}{fr(a / 86400, '.1f')} j"
    if a >= 3600:
        return f"{sign}{fr(a / 3600, '.1f')} h"
    return f"{sign}{fr(a / 60, '.0f')} min"
