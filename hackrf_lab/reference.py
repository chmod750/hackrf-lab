"""Captures réelles de référence : contre les régressions des décodeurs sur de vrais signaux.

Les tests du dépôt n'emploient que des signaux synthétiques ; plusieurs défauts n'apparaissent qu'avec de vrais
émetteurs (bruit, canal, filtre du HackRF, cellules voisines). Ce module enregistre un petit lot de captures
réelles, centrées sur les cellules d'une recherche (4G, balises 2G, 5G), et garde ce que les décodeurs en
lisent au moment de l'enregistrement. Ensuite, `verifier` (et tests/test_reference.py) relit ces fichiers et
compare : identités et messages décodés doivent rester identiques, mesures dans une tolérance.

Les captures restent dans captures/reference/, hors du dépôt (elles localiseraient le lieu de réception).

    python -m hackrf_lab.reference enregistrer [ID de recherche]   # HackRF libre requis (≈ 1 min)
    python -m hackrf_lab.reference verifier
    python -m hackrf_lab.reference relire        # après un changement voulu et vérifié : nouvelle référence
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

from . import cells as C
from . import gsm, gsm_rx, lte, nr as nr5g, nr_sib1

ROOT = Path(__file__).resolve().parent.parent
REF_DIR = ROOT / "captures" / "reference"
FS = C.FS
LTE_SECONDS = 0.3
GSM_CENTERS = (942.4e6,)          # E-GSM 900 descendant (925–960 MHz) : 932–952 MHz dans une capture
TOL = dict(load_pct=8.0, snr_db=1.5)


# ------------------------------------------------------------------ décodage (identique à l'enregistrement)

def _x(raw):
    return raw.astype(np.float32).view(np.complex64) / 128


def decode(item, x, ppm):
    """Ce que les décodeurs lisent d'une capture de référence → dict comparable (JSON)."""
    kind, fc = item["kind"], item["fc"]
    if kind == "lte":
        f = item["f_dl_hz"]
        res = lte.scan(x[:int(FS * LTE_SECONDS)], FS, fc, f_lo=f - 0.15e6, f_hi=f + 0.15e6, ppm=ppm, x_full=x)
        out = []
        for c in res["cells"]:
            if not c.get("confirmed"):
                continue
            s1 = c.get("sib1") or {}
            d = dict(pci=c["pci"], n_rb=(c.get("mib") or {}).get("n_rb"), ports=(c.get("mib") or {}).get("ports"),
                     snr_db=c.get("snr_db"), sib1=c.get("sib1_status"),
                     plmn=[f"{p['mcc']}-{p['mnc']}" for p in s1.get("plmn", [])], tac=s1.get("tac"),
                     eci=s1.get("cell_identity"))
            if c.get("sib1") and c.get("_sync"):
                si = lte.read_si(x, FS, c)
                d["si"] = sorted(str(m.get("status")) + ":" + ",".join(map(str, m.get("scheduled_sibs") or [])) for m in si)
            ld = lte.rb_load(x, FS, c)
            d["load_pct"] = None if ld is None else ld["load_pct"]
            out.append(d)
        return dict(cells=sorted(out, key=lambda d: d["pci"]))
    if kind == "gsm":
        out = []
        for b in item["carriers"]:
            f_rel = b["f_mhz"] * 1e6 * (1 + ppm * 1e-6) - fc
            cell = gsm_rx.summarize(gsm_rx.decode_carrier(x, FS, f_rel))
            out.append(dict(arfcn=b["arfcn"], bsic=cell.get("bsic"), mcc=cell.get("mcc"), mnc=cell.get("mnc"),
                            lac=cell.get("lac"), cell_id=cell.get("cell_id"), si=cell.get("si")))
        return dict(carriers=out)
    if kind == "nr":
        ss = item["ss_ref_hz"]
        again = nr5g.scan(x, FS, fc, f_lo=ss - 1e3, f_hi=ss + 1e3, ppm=ppm)
        cc = next((k for a in again for k in a["cells"] if k["pci"] == item["pci"] and k.get("mib")), None)
        if cc is None:
            return dict(pci=item["pci"], ssb=False)
        r = nr_sib1.read_sib1(x, FS, fc, ss, cc, ppm, period_ms=item.get("period_ms") or 20.0)
        s1 = r.get("sib1") or {}
        p = (s1.get("plmn") or [{}])[0]
        si = r.get("si") or {}
        pg, ld = r.get("paging") or {}, r.get("load") or {}
        return dict(pci=item["pci"], ssb=True, snr_db=cc.get("snr_db"), sib1=bool(r.get("ok")),
                    plmn=f"{p.get('mcc')}-{p.get('mnc')}" if p else None, tac=p.get("tac"), nci=p.get("nci"),
                    si=sorted(str(m.get("n")) + (":ok" if m.get("ok") else ":non") for m in si.get("messages", [])),
                    paging_slots=pg.get("slots"), paging_dci=pg.get("dci"), load_pct=ld.get("load_pct"))
    raise ValueError(kind)


def compare(exp, got, path=""):
    """Différences entre la référence et la lecture actuelle → liste de textes (vide si conforme).
    Une lecture qui réussit là où la référence échouait n'est pas une différence (amélioration)."""
    out = []
    if isinstance(exp, dict) and isinstance(got, dict):
        for k in exp:
            out += compare(exp[k], got.get(k), f"{path}.{k}" if path else k)
        return out
    if isinstance(exp, list) and isinstance(got, list) and exp and isinstance(exp[0], dict):
        key = next((k for k in ("pci", "arfcn") if k in exp[0]), None)
        idx = {g.get(key): g for g in got}
        for e in exp:
            g = idx.get(e.get(key))
            out += [f"{path}[{key} {e.get(key)}] absente"] if g is None else compare(e, g, f"{path}[{key} {e.get(key)}]")
        return out
    name = path.rsplit(".", 1)[-1]
    if name in TOL:
        if exp is not None and (got is None or abs(got - exp) > TOL[name]):
            out.append(f"{path} : {exp} → {got} (tolérance ±{TOL[name]})")
        return out
    if exp == got:
        return out
    if exp in (False, None, "aucune annonce (DCI) trouvée") and got:
        return out                       # amélioration
    if name == "sib1" and isinstance(exp, str) and exp != "lu" and got == "lu":
        return out
    out.append(f"{path} : {exp!r} → {got!r}")
    return out


# ------------------------------------------------------------------ enregistrement

def _ppm():
    try:
        return float(json.loads((ROOT / "captures" / "calibration.json").read_text()).get("ppm") or 0.0)
    except (OSError, ValueError):
        return 0.0


def record(search_id=None, out=REF_DIR, lna=24, vga=20, amp=False, log=print):
    """Captures centrées sur les cellules de la recherche (la dernière par défaut) + lecture de référence."""
    files = sorted((ROOT / "captures" / "cells").glob("2*.json"))
    src = next((f for f in files if f.stem == search_id), None) if search_id else (files[-1] if files else None)
    if src is None:
        raise SystemExit("aucune recherche enregistrée : lancer d'abord une recherche d'antennes relais")
    d = json.loads(src.read_text())
    ppm = _ppm()
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.cs8"):
        f.unlink()
    surv = C.CellSurvey(type("Hub", (), {"json": lambda self, **kw: None})(), out, calib=None)
    items, seen = [], set()

    def grab(name, fc, seconds):
        gain = dict(lna=lna, vga=vga)
        raw, info = surv._capture_auto(out / "tmp.cs8", fc, seconds, gain, amp)
        raw.tofile(out / f"{name}.cs8")
        return raw, dict(info, fc=fc, seconds=seconds, file=f"{name}.cs8")

    for c in sorted(d.get("cells", []), key=lambda c: c["f_dl_hz"]):
        f = round(c["f_dl_hz"] / 1e5) * 1e5
        if not c.get("confirmed") or c.get("ghost") or f in seen:
            continue
        seen.add(f)
        log(f"4G {f / 1e6:.1f} MHz")
        raw, info = grab(f"lte-{int(f / 1e5)}", f, LTE_SECONDS + 0.05)
        items.append(dict(kind="lte", f_dl_hz=c["f_dl_hz"], **info))
    for fc in GSM_CENTERS:
        log(f"2G autour de {fc / 1e6:.1f} MHz")
        raw, info = grab(f"gsm-{int(fc / 1e5)}", fc, C.GSM_SECONDS)
        found = gsm.detect_fcch(_x(raw), FS, fc, 925e6, 960e6, ppm=ppm)
        found = [b for b in found if abs(b["f_mhz"] * 1e6 - fc) > 150e3]
        if found:
            items.append(dict(kind="gsm", carriers=[dict(arfcn=b["arfcn"], f_mhz=b["f_mhz"]) for b in found], **info))
        else:
            (out / info["file"]).unlink()
    for e in d.get("nr_ssb") or []:
        for c in e["cells"]:
            if not c.get("mib"):
                continue
            ss = e["ss_ref_mhz"] * 1e6
            try:
                geo = nr_sib1.geometry(ss, c["mib"])
            except (IndexError, KeyError):
                continue
            fc = round(geo["f_center"] / 1e5) * 1e5 + 0.2e6
            log(f"5G {e['ss_ref_mhz']:.2f} MHz, PCI {c['pci']}")
            raw, info = grab(f"nr-{int(ss / 1e4)}-{c['pci']}", fc, C.NR_SIB1_SECONDS)
            items.append(dict(kind="nr", ss_ref_hz=ss, pci=c["pci"], period_ms=e.get("period_ms"), **info))
    (out / "tmp.cs8").unlink(missing_ok=True)
    for it in items:
        log(f"lecture de référence : {it['file']}")
        it["expected"] = decode(it, _x(np.fromfile(out / it["file"], np.int8)), ppm)
    man = dict(created=time.time(), source=d["id"], ppm=ppm, items=items)
    (out / "manifest.json").write_text(json.dumps(man, indent=1, ensure_ascii=False, default=float))
    return man


def verify(ref=REF_DIR, log=print):
    """Relit chaque capture de référence → {fichier: [différences]}."""
    man = json.loads((ref / "manifest.json").read_text())
    res = {}
    for it in man["items"]:
        got = decode(it, _x(np.fromfile(ref / it["file"], np.int8)), man["ppm"])
        res[it["file"]] = compare(it["expected"], got)
        log(f"{it['file']} : {'conforme' if not res[it['file']] else '; '.join(res[it['file']])}")
    return res


def refresh(ref=REF_DIR, log=print):
    """Nouvelle lecture de référence à partir des mêmes captures (après un changement voulu des décodeurs) ;
    les différences avec l'ancienne sont affichées."""
    man = json.loads((ref / "manifest.json").read_text())
    for it in man["items"]:
        got = decode(it, _x(np.fromfile(ref / it["file"], np.int8)), man["ppm"])
        diff = compare(it["expected"], got) + [f"(nouveau) {d}" for d in compare(got, it["expected"]) if "absente" in d]
        log(f"{it['file']} : {'inchangé' if not diff else '; '.join(diff)}")
        it["expected"] = got
    man["refreshed"] = time.time()
    (ref / "manifest.json").write_text(json.dumps(man, indent=1, ensure_ascii=False, default=float))
    return man


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "verifier"
    if cmd == "relire":
        refresh()
    elif cmd == "enregistrer":
        m = record(sys.argv[2] if len(sys.argv) > 2 else None)
        print(f"{len(m['items'])} captures de référence dans {REF_DIR}")
    else:
        bad = {k: v for k, v in verify().items() if v}
        sys.exit(1 if bad else 0)
