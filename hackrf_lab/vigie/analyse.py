"""Vigie : analyse complète d'une recherche (cellules 4G, 5G, balises 2G, référence, verdict et profil)."""
from __future__ import annotations

from .. import cells as C
from .commun import HISTORY_WINDOW, LEVELS, Reference, _band, _entries, _f, _finding, _mhz, fr, verdict
from .lte import check_cell, jamming_findings, lte_sync_findings, tac_alone
from .nr import nr_clock_findings, nr_findings, nr_history_findings, nr_low_findings, nr_sync_findings
from .gsm import _cgi, _gsm_obs, gsm_cell_findings, gsm_history_findings, lte_return_findings
from .profil import profile
from .heure import time_findings
from .umts import umts_findings
from .montante import ul_findings

def same_cell(o, c):
    """Même cellule 4G dans une autre recherche : même fréquence, même groupe de PCI (N_ID1 : une cellule faible est
    parfois lue avec un N_ID2 voisin)."""
    return (abs(o["f_dl_hz"] - c["f_dl_hz"]) < 5e4 and o.get("pci") is not None and c.get("pci") is not None
            and o["pci"] // 3 == c["pci"] // 3)


def _clock_point(t, o, current=False):
    return dict(t=t, ppm=o.get("clock_dev_ppm"), snr_db=o.get("snr_db"), check=o.get("clock_check"),
                recheck_ppm=o.get("clock_recheck_ppm"), pci=o.get("pci"), current=current)


def clock_history(result, history_results, n=HISTORY_WINDOW):
    """Horloge de chaque cellule 4G confirmée au fil des recherches (plus anciennes d'abord, celle-ci en dernier).
    Ajoute c["clock_hist"] = [{t, ppm, snr_db, check, recheck_ppm, pci, current}] aux cellules mesurées au moins
    une fois ; une recherche sans mesure pour la cellule n'y figure pas."""
    C.enrich(result)
    hist = sorted((r for r in history_results if r.get("created", 0) < result.get("created", 0) and r["id"] != result["id"]),
                  key=lambda r: r.get("created", 0))[-n:]
    h_entries = _entries(hist)
    for c in result.get("cells", []):
        if not c.get("confirmed") or c.get("ghost"):
            continue
        pts, seen = [], set()
        for rid, t, o in h_entries:      # une mesure par recherche (la plus forte si deux lectures de la cellule)
            if same_cell(o, c) and o.get("clock_dev_ppm") is not None:
                if rid in seen:
                    if (o.get("snr_db") or -99) > (pts[-1]["snr_db"] or -99):
                        pts[-1] = _clock_point(t, o)
                    continue
                seen.add(rid)
                pts.append(_clock_point(t, o))
        if c.get("clock_dev_ppm") is not None:
            pts.append(_clock_point(result.get("created", 0), c, True))
        if pts:
            c["clock_hist"] = pts
    return result


def analyse(result, history_results):
    """Analyse d'une recherche contre les recherches plus anciennes. → dict pour l'interface."""
    C.enrich(result)
    hist = sorted((r for r in history_results if r.get("created", 0) < result.get("created", 0) and r["id"] != result["id"]),
                  key=lambda r: r.get("created", 0))[-HISTORY_WINDOW:]
    h_entries = _entries(hist)
    history = Reference(h_entries, hist)
    cur = [c for c in result.get("cells", []) if c.get("confirmed") and not c.get("ghost")]
    cells_out = []
    sync = lte_sync_findings(cur, [h for _, _, h in h_entries])
    for c in result.get("cells", []):
        if c.get("confirmed") and c.get("ghost"):
            cells_out.append(dict(f_mhz=_f(c), pci=c.get("pci"), operator=C.operator_of(c), band=_band(c), verdict="info",
                                  findings=[_finding("info", "fantome", "Fantôme du récepteur : vue avec un seul centre de "
                                                     "capture, absente d'une capture décalée de 3 MHz (image ou raie de "
                                                     "la radio, pas un émetteur). Écartée des autres contrôles.")]))
    for c in cur:
        others = [(result["id"], result.get("created", 0), o) for o in cur if o is not c]
        ref = Reference(h_entries + others, hist)
        others_pg = [dict(o["paging"], operator=C.operator_of(o)) for o in cur
                     if o is not c and o.get("paging") and o["paging"]["seconds"] >= 0.3]
        past = [(t, o.get("clock_dev_ppm"), o.get("snr_db")) for _, t, o in h_entries if same_cell(o, c)]
        prev = [o for _, _, o in h_entries if same_cell(o, c)]
        past_pg = [o["paging"]["records"] for o in prev if o.get("paging") and o["paging"].get("seconds")]
        fs = check_cell(c, ref, history, len(hist), others_pg, past, past_pg)
        if not any(f["code"] == "tac" for f in fs):     # sans historique de la zone, ou zone déjà vue avant
            fs += tac_alone(c, cur)
        fs += sync.get(id(c), [])
        if fs:
            cells_out.append(dict(f_mhz=_f(c), pci=c.get("pci"), operator=C.operator_of(c), band=_band(c),
                                  verdict=verdict(fs), findings=fs))
    glob = []
    gsm = result.get("gsm")
    if gsm is None:
        glob.append(_finding("info", "gsm_non_verifie", "Balises GSM (2G) non vérifiées : recherche antérieure à la vigie, "
                             "ou bandes 900 et 1800 MHz non cochées."))
    else:
        # référence GSM : balises vues dans les recherches plus anciennes qui ont exploré les mêmes bandes
        checked = [r for r in hist if r.get("gsm") is not None]
        known = {g["arfcn"] for r in checked for g in r["gsm"].get("carriers", [])}
        for g in gsm.get("carriers", []):
            where = f"{_mhz(g['f_mhz'])} MHz (canal {g['arfcn']}, {g['band']})"
            if g.get("clock_dev_ppm") is not None and abs(g["clock_dev_ppm"]) <= max(0.5, 4 * (g.get("ppm_std") or 0.1)):
                where += (f", horloge {fr(g['clock_dev_ppm'], '+.2f')} ± {fr(g.get('ppm_std') or 0, '.2f')} ppm, "
                          "cohérente avec les cellules 4G")
            if g["arfcn"] in known:
                glob.append(_finding("info", "gsm_connue", f"Balise GSM {where}, déjà vue : réseau 2G en service."))
            elif len(checked) >= 2:
                # une balise faible n'est pas vue à chaque recherche ; une fausse antenne proche arrive forte
                glob.append(_finding("moyen" if g.get("snr_db", 0) >= 18 else "faible", "gsm_nouvelle",
                                     f"Balise GSM nouvelle {where}, absente des {len(checked)} recherches précédentes : "
                                     "une fausse antenne 2G apparaît ainsi (ou l'opérateur a ajouté une porteuse)."))
            else:
                glob.append(_finding("info", "gsm_premiere", f"Balise GSM {where} : référence 2G en cours de constitution "
                                     f"({len(checked)} recherche(s) vérifiée(s) avant celle-ci, il en faut 2)."))
        for g in gsm.get("carriers", []):
            dev = g.get("clock_dev_ppm")
            # précision limitée par la durée des salves FCCH (±0,02 à 0,07 ppm sur de vraies balises) : on ne
            # signale qu'un écart net, bien au-delà de l'incertitude ; une station 2G sur SDR sans GPS
            # s'écarte d'un ppm ou plus
            if dev is None or abs(dev) <= max(0.5, 4 * (g.get("ppm_std") or 0.1)):
                continue
            where = f"{_mhz(g['f_mhz'])} MHz (canal {g['arfcn']})"
            tail = f"{fr(dev, '+.3f')} ppm ({g['clock_dev_hz']:+.0f} Hz)"
            d2 = g.get("clock_recheck_ppm")
            thr = max(0.5, 4 * (g.get("ppm_std") or 0.1))
            # fort seulement si la 2e capture (autre centre, 2 s) retrouve le même écart : une raie du HackRF
            # près du ton FCCH fausserait une mesure isolée
            if d2 is None:
                lvl, chk = "moyen", " (une seule mesure)"
            elif abs(d2) > thr and abs(d2 - dev) < max(0.2, 0.3 * abs(dev)):
                lvl = "fort" if abs(dev) > 1.0 else "moyen"
                chk = f", retrouvé sur une 2e capture ({fr(d2, '+.2f')} ppm)"
            else:
                lvl, chk = "faible", f", pas retrouvé sur la 2e capture ({fr(d2, '+.2f')} ppm : mesure perturbée ?)"
            glob.append(_finding(lvl, "gsm_horloge", f"Balise GSM {where} : horloge décalée de {tail} par rapport aux "
                                 f"cellules 4G{chk} (une station GSM tient ±0,05 ppm ; une station logicielle 2G sur SDR, "
                                 "type OpenBTS/Osmocom, dérive bien plus)."))
        glob += gsm_cell_findings(gsm.get("carriers", []))
        glob += lte_return_findings(gsm.get("carriers", []), cur)
        glob += gsm_history_findings(gsm.get("carriers", []), _gsm_obs(checked))
        # identité déjà vue sur un autre canal dans les recherches précédentes (A4 de SnoopSnitch, dans le temps)
        seen = {}
        for r in checked:
            for h in r["gsm"].get("carriers", []):
                k = _cgi(h.get("cell") or {})
                if k:
                    seen.setdefault(k, set()).add(h["arfcn"])
        for g in gsm.get("carriers", []):
            k = _cgi(g.get("cell") or {})
            if k and k in seen and g["arfcn"] not in seen[k]:
                glob.append(_finding("moyen", "gsm_clone", f"Balise GSM {_mhz(g['f_mhz'])} MHz : identité de cellule (zone "
                                     f"et numéro) vue jusqu'ici sur un autre canal : "
                                     "changement de fréquence de l'opérateur, ou identité copiée."))
        if not gsm.get("carriers"):
            glob.append(_finding("info", "gsm_aucune", "Aucune balise GSM dans les bandes vérifiées ("
                                 + ", ".join(gsm.get("bands", [])) + ")."))
    glob += nr_findings(result.get("nr_ssb") or [])
    glob += nr_clock_findings(result.get("nr_ssb") or [])
    glob += nr_sync_findings(result.get("nr_ssb") or [])
    glob += nr_history_findings(result, hist)
    glob += time_findings(result)
    glob += nr_low_findings(result)
    glob += umts_findings(result)
    glob += ul_findings(result, hist)
    glob += jamming_findings(result, hist, any(g["code"].startswith("gsm_") and g["level"] != "info" for g in glob))
    n_flag = {lv: sum(1 for x in cells_out if x["verdict"] == lv) for lv in LEVELS}
    worst = verdict([dict(level=x["verdict"]) for x in cells_out] + glob)
    span = [r.get("created", 0) for r in hist]
    return dict(verdict=worst, cells=sorted(cells_out, key=lambda x: (-LEVELS.index(x["verdict"]), x["f_mhz"])),
                global_findings=glob, counts=n_flag, n_cells=len(cur), profile=profile(cells_out, glob, worst),
                reference=dict(n_searches=len(hist), n_cells=len(h_entries),
                               first=min(span) if span else None, last=max(span) if span else None))
