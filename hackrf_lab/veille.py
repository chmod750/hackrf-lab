"""Veille : recherche d'antennes relais relancée à intervalle régulier, jugée par la vigie, avec un journal.

Une fausse antenne ne tourne souvent que quelques minutes (un SMS blaster dans un véhicule passe en
moins que ça) : seules des recherches régulières la voient apparaître puis disparaître. La veille ne prend jamais le HackRF à l'utilisateur : si le Live, un balayage ou
une recherche lancée à la main tourne, le tour est reporté (et noté). Le journal (veille.jsonl, à côté des
recherches) garde pour chaque tour : verdict de la vigie, profil probable, signes, cellules apparues et disparues depuis le tour
précédent. Une alerte part sur le hub (type « veille_alert ») dès un signe moyen ou fort.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import cells as C
from . import vigie

ALERT_LEVELS = ("moyen", "fort")


LOAD_WEAK_DB = 6.0      # sous ce RSB, la charge est un majorant (voisines sur la même porteuse)


def cell_keys(result):
    """Cellules confirmées (hors fantômes) d'une recherche : clé (porteuse à 100 kHz, PCI) → description."""
    out = {}
    for c in result.get("cells", []):
        if c.get("confirmed") and not c.get("ghost"):
            out[(round(c["f_dl_hz"] / 1e5), c.get("pci"))] = dict(f_mhz=round(c["f_dl_hz"] / 1e5) / 10, pci=c.get("pci"),
                                                                   operator=C.operator_of(c), snr_db=c.get("snr_db"))
    return out


def diff(prev, cur):
    """Cellules apparues et disparues entre deux recherches (mêmes bandes seulement)."""
    if prev is None:
        return [], []
    bands = set(prev.get("params", {}).get("bands", [])) & set(cur.get("params", {}).get("bands", []))

    def keep(r):
        return {k: v for k, v in cell_keys(r).items()
                if (C.lte_rrc.range_of(v["f_mhz"] * 1e6) or ("", "", ""))[2] in bands}
    a, b = keep(prev), keep(cur)
    return [b[k] for k in sorted(set(b) - set(a))], [a[k] for k in sorted(set(a) - set(b))]


def summarize(result, analysis, prev=None):
    """Entrée du journal pour un tour."""
    flagged = [dict(f_mhz=c["f_mhz"], operator=c["operator"], pci=c["pci"], verdict=c["verdict"],
                    signs=[f["code"] for f in c["findings"] if f["level"] != "info"],
                    texts=[f["text"] for f in c["findings"] if f["level"] in ALERT_LEVELS])
               for c in analysis.get("cells", []) if c["verdict"] not in (None, "info")]
    glob = [dict(level=g["level"], code=g["code"], text=g["text"]) for g in analysis.get("global_findings", [])
            if g["level"] != "info"]
    appeared, gone = diff(prev, result)
    return dict(t=time.time(), id=result["id"], status="fait", duration_s=result.get("duration_s"),
                n_cells=analysis.get("n_cells"), verdict=analysis.get("verdict"),
                profile=(analysis.get("profile") or {}).get("kind"), flagged=flagged, global_findings=glob,
                appeared=appeared, gone=gone, stopped=bool(result.get("stopped")), loads=loads(result))


def loads(result):
    """Charge des cellules 4G mesurées à ce tour (pour le graphique de la veille)."""
    out = []
    for c in result.get("cells", []):
        m = C.load_of(c) if c.get("confirmed") and not c.get("ghost") else None
        if m:
            out.append(dict(f_mhz=round(c["f_dl_hz"] / 1e5) / 10, pci=c.get("pci"), operator=C.operator_of(c),
                            load_pct=m["load_pct"], peak_pct=m["peak_pct"], cfi=m["cfi_mean"],
                            weak=bool(m.get("foreign")) or (m.get("snr_db") if m.get("snr_db") is not None else 99) < LOAD_WEAK_DB))
    return out


# --- Résumé sur une période ------------------------------------------------------------------------------------
# Les cellules faibles (RSB autour de 0 dB) ne sont pas vues à chaque tour : le journal les montre « apparues »
# puis « disparues » sans cesse (réel : 2 à 6 par tour). Le résumé compte donc, pour chaque cellule, dans combien
# des recherches qui couvraient sa bande elle a été vue, sur la période et sur la période précédente.

REGULAR_FRACTION = 0.5     # vue dans au moins la moitié des recherches qui couvraient sa bande : régulière
DIGEST_MAX_SEARCHES = 300  # au plus, par période


def _created(r):
    return r.get("created") or 0.0


def _observations(r):
    """Cellules d'une recherche : clé → (description, bande à couvrir pour la voir)."""
    out = {}
    for c in r.get("cells", []):
        if c.get("confirmed") and not c.get("ghost"):
            f = round(c["f_dl_hz"] / 1e5) / 10
            band = (C.lte_rrc.range_of(c["f_dl_hz"]) or ("", "", ""))[2]
            out[("4G", f, c.get("pci"))] = (dict(gen="4G", f_mhz=f, ident=f"PCI {c.get('pci')}", operator=C.operator_of(c),
                                                   snr_db=c.get("snr_db")), band)
    for e in r.get("nr_ssb") or []:
        for c in e.get("cells") or []:
            out[("5G", e["ss_ref_mhz"], c.get("pci"))] = (dict(gen="5G", f_mhz=e["ss_ref_mhz"], ident=f"PCI {c.get('pci')}",
                                                               operator=c.get("operator") or e.get("operator") or "opérateur non lu",
                                                               snr_db=c.get("snr_db")), "n78")
    g = r.get("gsm") or {}
    for b in g.get("carriers", []):
        op = ((b.get("cell") or {}).get("operator")) or "opérateur non lu"
        out[("2G", b["arfcn"])] = (dict(gen="2G", f_mhz=b["f_mhz"], ident=f"canal {b['arfcn']}", operator=op,
                                        snr_db=b.get("snr_db")), b.get("band") or "")
    return out


def _covered(r):
    """Bandes explorées par une recherche (la 2G seulement si ses balises ont été cherchées)."""
    bands = set(r.get("params", {}).get("bands", []))
    return bands | {f"gsm:{b}" for b in (r.get("gsm") or {}).get("bands", [])}


def _covers(r_bands, key, band):
    return (f"gsm:{band}" if key[0] == "2G" else band) in r_bands


def _tally(results):
    """clé → dict(desc, seen, covered, snr max) sur un ensemble de recherches."""
    obs = [(_covered(r), _observations(r)) for r in results]
    keys = {}
    for _, o in obs:
        for k, (desc, band) in o.items():
            keys.setdefault(k, (desc, band))
    out = {}
    for k, (desc, band) in keys.items():
        cov = [o for b, o in obs if _covers(b, k, band)]
        seen = [o[k][0] for o in cov if k in o]
        snrs = [d["snr_db"] for d in seen if d.get("snr_db") is not None]
        last = seen[-1] if seen else desc
        out[k] = dict(last, seen=len(seen), covered=len(cov), snr_db=max(snrs) if snrs else None, _band=band)
    return out


def digest(results, hours=24.0, now=None, analyses=None):
    """Ce qui a changé sur les `hours` dernières heures, par rapport aux `hours` heures d'avant (à défaut, à toutes
    les recherches plus anciennes). results : recherches complétées (cells.enrich). analyses : id → vigie.analyse
    (calculées ici si absentes). → dict pour l'interface."""
    now = time.time() if now is None else now
    t0 = now - hours * 3600
    rs = sorted(results, key=_created)
    win = [r for r in rs if t0 <= _created(r) <= now][-DIGEST_MAX_SEARCHES:]
    ref = [r for r in rs if t0 - hours * 3600 <= _created(r) < t0][-DIGEST_MAX_SEARCHES:]
    ref_kind = "période précédente"
    if not ref:
        ref = [r for r in rs if _created(r) < t0][-DIGEST_MAX_SEARCHES:]
        ref_kind = "recherches plus anciennes" if ref else "aucune"
    a, b = _tally(win), _tally(ref)
    regular = lambda x: x["covered"] and x["seen"] / x["covered"] >= REGULAR_FRACTION  # noqa: E731
    new, gone, intermittent, steady = [], [], [], []
    ref_bands, win_bands = [_covered(r) for r in ref], [_covered(r) for r in win]
    for k, x in a.items():
        if not x["seen"]:
            continue
        y = b.get(k)
        if y is None:
            cov = sum(1 for rb in ref_bands if _covers(rb, k, x["_band"]))
            if not cov:            # bande jamais explorée avant : rien à comparer
                (steady if regular(x) else intermittent).append(dict(x, before=None))
                continue
            (new if regular(x) else intermittent).append(dict(x, before=f"0/{cov}"))
        elif regular(x):
            steady.append(x)
        else:
            intermittent.append(dict(x, before=f"{y['seen']}/{y['covered']}"))
    for k, y in b.items():
        x = a.get(k)
        cov = sum(1 for rb in win_bands if _covers(rb, k, y["_band"]))
        if regular(y) and (x is None or not x["seen"]) and cov:
            gone.append(dict(y, now=f"0/{cov}"))
    # signes de la vigie : chaque recherche de la période jugée contre celles d'avant (comme le fait la veille)
    signs = {}
    for i, r in enumerate(win):
        an = (analyses or {}).get(r["id"])
        if an is None:
            older = [o for o in rs if _created(o) < _created(r)][-60:]
            an = vigie.analyse(r, older)
        items = [(f, f"{vigie._mhz(c['f_mhz'])} MHz PCI {c['pci']}") for c in an.get("cells", []) for f in c["findings"]]
        items += [(f, "") for f in an.get("global_findings", [])]
        for f, where in items:
            if f["level"] == "info":
                continue
            key = (f["code"], where or f["text"][:60])
            s = signs.setdefault(key, dict(code=f["code"], name=vigie.sign_name(f["code"]), where=where, level=f["level"], n=0, text=f["text"],
                                           first=_created(r), last=_created(r)))
            s["n"] += 1
            s["last"] = _created(r)
            if vigie.LEVELS.index(f["level"]) > vigie.LEVELS.index(s["level"]):
                s["level"], s["text"] = f["level"], f["text"]
    sign_list = sorted(signs.values(), key=lambda s: (-vigie.LEVELS.index(s["level"]), -s["n"]))
    for s in sign_list:
        s["persistent"] = s["n"] >= 2
    order = lambda x: (x["gen"], x["f_mhz"], x["ident"])  # noqa: E731
    for x in new + gone + intermittent + steady:
        x.pop("_band", None)
    return dict(hours=hours, start=t0, end=now, n_searches=len(win), n_ref=len(ref), ref_kind=ref_kind,
                new=sorted(new, key=order), gone=sorted(gone, key=order), intermittent=sorted(intermittent, key=order),
                n_steady=len(steady), signs=sign_list, loads=_load_change(win, ref), stations=station_changes(win, ref))


def _stations(r):
    """Stations 4G d'une recherche : (opérateur, eNB) → (description, bandes de ses cellules)."""
    out = {}
    for c in r.get("cells", []):
        s1 = c.get("sib1") or {}
        if not c.get("confirmed") or c.get("ghost") or s1.get("enb_id") is None:
            continue
        op = C.operator_of(c)
        d, bands = out.setdefault((op, s1["enb_id"]), (dict(operator=op, enb_id=s1["enb_id"], n_cells=0, snr_db=None), set()))
        d["n_cells"] += 1
        if c.get("snr_db") is not None:
            d["snr_db"] = c["snr_db"] if d["snr_db"] is None else max(d["snr_db"], c["snr_db"])
        bands.add((C.lte_rrc.range_of(c["f_dl_hz"]) or ("", "", ""))[2])
    return out


def _station_tally(results):
    """(opérateur, eNB) → vue dans combien des recherches qui exploraient au moins une de ses bandes."""
    obs = [(set(r.get("params", {}).get("bands", [])), _stations(r)) for r in results]
    bands_of = {}
    for _, o in obs:
        for k, (_, b) in o.items():
            bands_of.setdefault(k, set()).update(b)
    out = {}
    for k, bands in bands_of.items():
        cov = [o for b, o in obs if b & bands]
        seen = [o[k][0] for o in cov if k in o]
        snrs = [d["snr_db"] for d in seen if d["snr_db"] is not None]
        out[k] = dict(seen[-1] if seen else next(o[k][0] for _, o in obs if k in o), seen=len(seen), covered=len(cov),
                      snr_db=max(snrs) if snrs else None, bands=sorted(b for b in bands if b),
                      n_cells=max((d["n_cells"] for d in seen), default=0), _bands=bands)
    return out


def station_changes(win, ref):
    """Stations 4G nouvelles (régulières sur la période, jamais vues avant alors que leurs bandes étaient
    explorées) et disparues (régulières avant, plus vues du tout). Comme pour les cellules, une station
    lointaine vue une fois sur deux n'est ni l'une ni l'autre."""
    a, b = _station_tally(win), _station_tally(ref)
    regular = lambda x: x["covered"] and x["seen"] / x["covered"] >= REGULAR_FRACTION  # noqa: E731
    new, gone, steady = [], [], 0
    for k, x in a.items():
        if not regular(x):
            continue
        if k in b and b[k]["seen"]:
            steady += 1
            continue
        cov = sum(1 for r in ref if set(r.get("params", {}).get("bands", [])) & x["_bands"])
        if cov:
            new.append(dict(x, before=f"0/{cov}"))
        else:
            steady += 1          # bandes jamais explorées avant : rien à comparer
    for k, y in b.items():
        x = a.get(k)
        cov = sum(1 for r in win if set(r.get("params", {}).get("bands", [])) & y["_bands"])
        if regular(y) and (x is None or not x["seen"]) and cov:
            gone.append(dict(y, now=f"0/{cov}"))
    for x in new + gone:
        x.pop("_bands", None)
    order = lambda x: (x["operator"], x["enb_id"])  # noqa: E731
    return dict(new=sorted(new, key=order), gone=sorted(gone, key=order), n_steady=steady)


def _load_change(win, ref):
    """Charge 4G moyenne par opérateur (cellules au signal suffisant), sur la période et sur la référence."""
    def avg(rs):
        by = {}
        for r in rs:
            for m in loads(r):
                if not m["weak"]:
                    by.setdefault(m["operator"], []).append(m["load_pct"])
        return {op: sum(v) / len(v) for op, v in by.items()}
    a, b = avg(win), avg(ref)
    return [dict(operator=op, load_pct=round(a[op], 1), before_pct=None if op not in b else round(b[op], 1))
            for op in sorted(a)]


class Veille:
    """busy() → raison (texte) si le HackRF est pris par l'utilisateur, sinon None.
    load_all() → toutes les recherches enregistrées (pour la référence de la vigie)."""

    def __init__(self, hub, survey: C.CellSurvey, busy, load_all, outdir: Path, history_window=60, before_round=None):
        self.hub, self.survey, self.busy, self.load_all = hub, survey, busy, load_all
        self.before_round = before_round    # avant chaque tour : la garde 2G cède la radio
        self.path = Path(outdir) / "veille.jsonl"
        self.window = history_window
        self.thread = None
        self.stop_flag = threading.Event()
        self.params = None
        self.state = dict(running=False, rounds=0, next_at=None, last=None, message="arrêtée")
        self._prev = None
        self.log_lock = threading.Lock()  # écriture d'un tour / suppression de lignes

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, interval_min=10.0, bands=None, antenna="", rf_filter="", si=True, targeted=False):
        if self.running:
            raise RuntimeError("la veille tourne déjà")
        if not 2 <= interval_min <= 24 * 60:
            raise ValueError("intervalle : 2 min à 24 h")
        self.params = dict(interval_min=float(interval_min), bands=bands or [b[2] for b in C.lte_rrc.DL_RANGES],
                           antenna=antenna, rf_filter=rf_filter, si=si, targeted=targeted)
        self.stop_flag.clear()
        self.state.update(running=True, rounds=0, next_at=time.time(), message="démarrage", since=time.time())
        self._prev = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self._emit()

    def stop(self):
        self.stop_flag.set()
        if self.survey.running and (self.survey.state or {}).get("params", {}).get("note", "").startswith("veille"):
            self.survey.stop()
        if self.thread:
            self.thread.join(timeout=30)
        self.state.update(running=False, next_at=None, message="arrêtée")
        self._emit()

    def status(self):
        return dict(self.state, params=self.params)

    def journal(self, limit=200):
        if not self.path.exists():
            return []
        lines = self.path.read_text().splitlines()[-limit:]
        out = []
        for ln in reversed(lines):
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            for c in e.get("flagged") or []:      # noms lisibles des signes, aussi pour les tours anciens
                c["sign_names"] = [vigie.sign_name(x) for x in c.get("signs") or []]
            for g in e.get("global_findings") or []:
                g["name"] = vigie.sign_name(g.get("code"))
            out.append(e)
        return out

    def delete(self, times=None):
        """Retire du journal les tours dont l'heure (champ t) est dans times ; tout le journal si times est None.
        → les entrées retirées (pour supprimer aussi leurs recherches)."""
        with self.log_lock:
            if not self.path.exists():
                return []
            keep, removed = [], []
            want = None if times is None else {round(float(t), 3) for t in times}
            for ln in self.path.read_text().splitlines():
                try:
                    e = json.loads(ln)
                except ValueError:
                    keep.append(ln)  # ligne illisible : on ne la perd pas en silence (sauf « tout vider »)
                    continue
                if want is None or round(float(e.get("t", -1)), 3) in want:
                    removed.append(e)
                else:
                    keep.append(ln)
            if want is None:
                keep = []
            tmp = self.path.with_suffix(".jsonl.tmp")
            tmp.write_text("".join(k + "\n" for k in keep))
            tmp.replace(self.path)
            last = self.state.get("last")
            if last and any(last.get("t") == e.get("t") for e in removed):
                self.state["last"] = None
            return removed

    # ------------------------------------------------------------------ interne
    def _emit(self):
        self.hub.json(type="veille", **self.status())

    def _log(self, entry):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_lock, self.path.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.state["last"] = entry
        self.hub.json(type="veille_round", **entry)

    def _wait(self):
        """Jusqu'à l'heure du prochain tour, relue en continu (« maintenant » la ramène à tout de suite)."""
        while not self.stop_flag.is_set() and time.time() < (self.state.get("next_at") or 0):
            self.stop_flag.wait(min(0.5, max(0.0, self.state["next_at"] - time.time())))

    def run_now(self):
        if self.running:
            self.state["next_at"] = time.time()

    def _run(self):
        p = self.params
        while not self.stop_flag.is_set():
            self._wait()
            if self.stop_flag.is_set():
                break
            started = time.time()
            self.state["next_at"] = started + p["interval_min"] * 60
            why = self.busy()
            if why:
                self._log(dict(t=started, status="reporté", reason=why))
                self.state["message"] = f"tour reporté : {why}"
                self._emit()
                continue
            self.state["message"] = "recherche en cours"
            self._emit()
            if self.before_round:
                self.before_round()
            try:
                self.survey.start(p["bands"], note=f"veille (tour {self.state['rounds'] + 1})", antenna=p["antenna"],
                                  rf_filter=p["rf_filter"], si=p["si"], targeted=p["targeted"])
            except Exception as e:      # recherche lancée à la main entre-temps, HackRF absent…
                self._log(dict(t=started, status="erreur", reason=str(e)))
                continue
            while self.survey.running:
                self.stop_flag.wait(1.0)
            st = self.survey.state or {}
            if st.get("error") or not st.get("result_id"):
                self._log(dict(t=started, status="erreur", reason=st.get("error") or "recherche sans résultat"))
                continue
            try:
                self._judge(st["result_id"])
            except Exception as e:
                self._log(dict(t=started, status="erreur", reason=f"vigie : {type(e).__name__}: {e}"))
            self.state["rounds"] += 1
            self.state["message"] = "en attente du prochain tour"
            self._emit()
        self.state.update(running=False, next_at=None, message="arrêtée")

    def _judge(self, rid):
        allr = self.load_all()
        cur = next(r for r in allr if r.get("id") == rid)
        older = sorted((r for r in allr if r.get("created", 0) < cur.get("created", 0)),
                       key=lambda r: r.get("created", 0))[-self.window:]
        a = vigie.analyse(cur, older)
        entry = summarize(cur, a, self._prev)
        self._prev = cur
        self._log(entry)
        if entry["verdict"] in ALERT_LEVELS:
            self.hub.json(type="veille_alert", **entry)
