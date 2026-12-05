"""Veille : recherche d'antennes relais relancée à intervalle régulier, jugée par la vigie, avec un journal.

Un intercepteur ne tourne souvent que quelques minutes : seules des recherches régulières le voient
apparaître puis disparaître. La veille ne prend jamais le HackRF à l'utilisateur : si le Live, un balayage ou
une recherche lancée à la main tourne, le tour est reporté (et noté). Le journal (veille.jsonl, à côté des
recherches) garde pour chaque tour : verdict de la vigie, signes, cellules apparues et disparues depuis le tour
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
                n_cells=analysis.get("n_cells"), verdict=analysis.get("verdict"), flagged=flagged, global_findings=glob,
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


class Veille:
    """busy() → raison (texte) si le HackRF est pris par l'utilisateur, sinon None.
    load_all() → toutes les recherches enregistrées (pour la référence de la vigie)."""

    def __init__(self, hub, survey: C.CellSurvey, busy, load_all, outdir: Path, history_window=60):
        self.hub, self.survey, self.busy, self.load_all = hub, survey, busy, load_all
        self.path = Path(outdir) / "veille.jsonl"
        self.window = history_window
        self.thread = None
        self.stop_flag = threading.Event()
        self.params = None
        self.state = dict(running=False, rounds=0, next_at=None, last=None, message="arrêtée")
        self._prev = None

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
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out

    # ------------------------------------------------------------------ interne
    def _emit(self):
        self.hub.json(type="veille", **self.status())

    def _log(self, entry):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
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
