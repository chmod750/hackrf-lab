"""Recherche des antennes relais 4G (LTE) par bandes, avec le HackRF.

Pour chaque bande descendante choisie : captures de 20 MHz qui se chevauchent (hackrf_transfer),
recherche des cellules (lte.scan), puis, pour chaque porteuse trouvée dont le SIB1 n'a pas pu être
lu (porteuse qui dépasse de la capture), une capture centrée sur elle. Les résultats sont
enregistrés dans captures/cells/<id>.json. Les IQ sont effacés sauf si on demande de les garder.

5G 3,5 GHz (n78) : on ne décode pas le NR ; un balayage rapide indique seulement s'il y a des
blocs occupés.
"""
from __future__ import annotations

import concurrent.futures
import concurrent.futures.process
import contextlib
import json
import multiprocessing
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from . import gsm, gsm_rx, lte, lte_rrc, radio as radio_mod
from . import lte_ul, nbiot, nr as nr5g, nr_sib1, umts

FS = 20e6
HALF = FS / 2 - 0.7e6        # demi-largeur explorée par lte.scan dans une capture


GSM_BANDS = ("B8", "B3")   # 900 et 1800 MHz : bandes partagées avec la 2G
# Horloge des émetteurs : une station de base tient sa fréquence à ±0,05 ppm (3GPP TS 36.104) ; une station
# logicielle sans GPS (USRP, bladeRF…) dérive d'un ppm ou plus. On compare chaque cellule à la dérive du HackRF,
# commune à toutes les cellules (mesurée à ±0,01–0,02 ppm sur de vraies recherches).
CLOCK_FRAMES = 20
LOAD_FRAMES = 50           # charge (RB occupés) mesurée sur 500 ms (le trafic vient par rafales)
CLOCK_SUSPECT_PPM = 0.1     # deux fois la tolérance de la norme
# Sous-porteuse centrale : vide chez une station de base, raie de fuite d'oscillateur chez beaucoup de SDR.
# Mesurée seulement si la porteuse tient entière dans la capture (sinon le repliement remplit le centre) et
# loin du centre de la capture (raie du HackRF lui-même). Vraies cellules : −17 à −3 dB par rapport au bruit.
DC_SUSPECT_DB = 8.0
GSM_SECONDS = 2.0          # capture des balises GSM : un cycle complet des 8 messages système (1,9 s)
GSM_MAX_CARRIERS = 8
UMTS_SECONDS = 0.8         # capture d'une porteuse 3G : le SIB19 revient toutes les 64 trames (0,64 s)
UMTS_OFFSET = 3e6          # porteuse 3G à 3 MHz du centre de capture (raie centrale de la radio à l'écart)
UMTS_MAX_CARRIERS = 6
NR_LOW = {"B28": "n28", "B20": "n20", "B8": "n8", "B3": "n3", "B1": "n1", "B7": "n7"}   # bande 4G → 5G (DSS)
NBIOT_BANDS = ("B20", "B8", "B28")   # bandes où les opérateurs placent le NB-IoT (objets connectés)
NBIOT_SECONDS = 0.045      # NPSS toutes les 10 ms, NSSS toutes les 20 ms : quatre trames
NR_LOW_SECONDS = 0.06      # SSB toutes les 20 ms : trois salves au moins
UL_SECONDS = 0.4           # capture d'une voie montante 4G (énergie seulement)
UL_GROUP_MHZ = 14.0        # porteuses montantes réunies dans une même capture de 20 MHz
PAGING_FRAMES = 100        # 1 s d'appels de recherche au plus (vraies cellules mesurées : 2 à 47 appels/s)


def clock_analysis(result, min_snr=0.0):
    """Dérive du HackRF pendant la recherche (ajustement robuste, degré 2 au plus, de l'horloge mesurée de
    toutes les cellules en fonction du temps) ; écart de chaque cellule à cette dérive (clock_dev_ppm) et, si
    une contre-vérification a eu lieu, son verdict (clock_check). → résumé (aussi dans result["clock"])."""
    pts = []
    for c in result.get("cells", []):
        if c.get("confirmed") and not c.get("ghost") and (c.get("snr_db") if c.get("snr_db") is not None else -99) >= min_snr:
            pts += [(m["t"], m["ppm"]) for m in c.get("clock") or [] if not m.get("recheck")]
    if len(pts) < 2:
        nr_clock(result, None)
        return None
    T, P = np.array(pts, float).T
    k = len({round(t * 2) for t in T})          # instants de capture distincts (à 0,5 s près)
    deg = 0 if k < 3 else 1 if k < 6 else 2     # assez de points par coefficient, sinon la courbe suit la cellule aberrante
    # départ robuste : droite de Theil-Sen (médiane des pentes : résiste à ~29 % de cellules aberrantes) ;
    # un ajustement ordinaire se laisse tirer par elles et les garde
    if deg > 0:
        i, j = np.triu_indices(len(T), 1)
        ok = np.abs(T[j] - T[i]) > 1e-6
        slope = float(np.median((P[j] - P[i])[ok] / (T[j] - T[i])[ok])) if ok.any() else 0.0
        co = np.array([slope, float(np.median(P - slope * T))])
    else:
        co = np.array([np.median(P)])
    res = P - np.polyval(co, T)
    s = 1.4826 * float(np.median(np.abs(res)))
    keep = np.abs(res) < max(5 * s, 0.02)
    if keep.sum() < 2:
        keep = np.ones(len(P), bool)
    for _ in range(5):
        co = np.polyfit(T[keep], P[keep], deg) if deg > 0 else np.array([np.median(P[keep])])
        res = P - np.polyval(co, T)
        s = 1.4826 * float(np.median(np.abs(res[keep])))
        new = np.abs(res) < max(5 * s, 0.02)
        if new.sum() < 2 or (new == keep).all():
            break
        keep = new
    thr = max(CLOCK_SUSPECT_PPM, 4 * s)
    for c in result.get("cells", []):
        ms = c.get("clock") or []
        if not ms:
            continue
        first = [m["ppm"] - float(np.polyval(co, m["t"])) for m in ms if not m.get("recheck")]
        again = [m["ppm"] - float(np.polyval(co, m["t"])) for m in ms if m.get("recheck")]
        dev = float(np.median(first)) if first else None
        c["clock_dev_ppm"] = None if dev is None else round(dev, 4)
        c["clock_dev_hz"] = None if dev is None else round(dev * c["f_dl_hz"] / 1e6, 1)
        if again and dev is not None:
            d2 = float(np.median(again))
            c["clock_recheck_ppm"] = round(d2, 4)
            same = abs(d2) > thr and abs(d2 - dev) < max(0.05, 0.3 * abs(dev))
            c["clock_check"] = "confirmée" if same else "non confirmée"
    # balises GSM : même dérive du HackRF, même tolérance (±0,05 ppm) pour une station GSM
    for g in (result.get("gsm") or {}).get("carriers", []):
        if g.get("ppm") is not None and g.get("t") is not None:
            g["clock_dev_ppm"] = round(g["ppm"] - float(np.polyval(co, g["t"])), 4)
            c2 = g.get("clock2")
            if c2 and c2.get("ppm") is not None:
                g["clock_recheck_ppm"] = round(c2["ppm"] - float(np.polyval(co, min(max(c2["t"], T.min()), T.max()))), 4)
            g["clock_dev_hz"] = round(g["clock_dev_ppm"] * g["f_mhz"], 1)
    nr_clock(result, co, (float(T.min()), float(T.max())))
    out = dict(n=int(len(P)), degree=deg, scatter_ppm=round(s, 4), threshold_ppm=round(thr, 3),
               start_ppm=round(float(np.polyval(co, T.min())), 3), end_ppm=round(float(np.polyval(co, T.max())), 3),
               span_s=round(float(T.max() - T.min()), 1))
    result["clock"] = out
    return out


NR_CLOCK_MIN_CELLS = 3     # sans 4G : référence = médiane des cellules 5G (robuste à une cellule aberrante sur 3)
# 5G : fréquence mesurée sur les seuls SSB (quelques dizaines de µs de signal par SSB) : ±0,03 à 0,06 ppm d'une
# capture à l'autre sur de vraies cellules (erreur annoncée souvent trop optimiste) → seuil plus large qu'en 4G
NR_CLOCK_SUSPECT_PPM = 0.2
NR_CLOCK_MIN_SSB = 3       # mesure principale sur moins de SSB : indicative seulement (réel : un SSB à −2,6 dB → +0,49 ppm)
NR_CLOCK_ERR_FLOOR = 0.03
NR_DRIFT_PPM_S = 0.0015    # dérive du HackRF au-delà de la plage de temps des mesures 4G (échauffement ≈ 0,2 ppm / 3 min)


def nr_clock(result, co, t_range=None):
    """Cellules 5G : écart de leur horloge à la dérive du HackRF (co, ajustée sur les cellules 4G) ou, sans 4G,
    à la médiane de toutes les cellules 5G. Deux captures différentes (passe SSB, capture du SIB1) servent de
    contre-vérification. → clock_dev_ppm, clock_dev_hz, clock_err_ppm, clock_check, clock_ref sur chaque cellule."""
    cells = [(e, c) for e in result.get("nr_ssb") or [] for c in e.get("cells") or [] if c.get("clock")]
    if co is None:
        per = [float(np.median([m["ppm"] for m in c["clock"]])) for _, c in cells]
        if len(cells) < NR_CLOCK_MIN_CELLS:
            return
    lo, hi = t_range if t_range else (-np.inf, np.inf)
    clamp = lambda t: min(max(t, lo), hi)
    for i, (e, c) in enumerate(cells):
        if co is not None:
            # hors de la plage des mesures 4G, la courbe n'est pas extrapolée : valeur au bord + marge de dérive
            ref_of = lambda m: float(np.polyval(co, clamp(m["t"])))
        else:
            ref = float(np.median(per))
            ref_of = lambda m: ref
        # mesure principale : celle qui repose sur le plus de SSB (capture du SIB1 : jusqu'à 24) ; les autres
        # (passe de 45 ms : 2 SSB, bruitée sur une cellule faible) servent de contre-vérification
        ms = sorted(c["clock"], key=lambda m: -(m.get("n") or 0))
        main, rest = ms[0], ms[1:]
        dev = main["ppm"] - ref_of(main)
        again = [m["ppm"] - ref_of(m) for m in rest]
        first = [dev]
        err = main.get("err_ppm")
        if (main.get("n") or 0) < NR_CLOCK_MIN_SSB:
            err = max(err or 0.0, 2 * NR_CLOCK_ERR_FLOOR)
        c["clock_dev_ppm"] = round(dev, 4)
        c["clock_dev_hz"] = round(dev * e["ss_ref_mhz"], 1)
        c["clock_err_ppm"] = err
        c["clock_ref"] = "4G" if co is not None else "5G"
        c["clock_weak"] = (main.get("n") or 0) < NR_CLOCK_MIN_SSB
        slack = abs(main["t"] - clamp(main["t"])) * NR_DRIFT_PPM_S if co is not None else 0.0
        thr = max(NR_CLOCK_SUSPECT_PPM, 4 * max(err or 0.0, NR_CLOCK_ERR_FLOOR)) + slack
        c["clock_thr_ppm"] = round(thr, 3)
        c.pop("clock_check", None)
        if first and again:
            d2 = float(np.median(again))
            c["clock_recheck_ppm"] = round(d2, 4)
            if abs(dev) > thr:
                c["clock_check"] = "confirmée" if abs(d2) > thr and abs(d2 - dev) < max(0.05, 0.3 * abs(dev)) else "non confirmée"


def plan(lo_mhz, hi_mhz):
    """Centres de capture (Hz) couvrant toutes les porteuses possibles d'une bande."""
    lo, hi = lo_mhz * 1e6 + 0.7e6, hi_mhz * 1e6 - 0.7e6
    out = []
    c = lo + HALF
    while True:
        out.append(round(c / 1e5) * 1e5)
        if c + HALF >= hi:
            break
        c += 2 * HALF
    return out


def capture(path, fc, seconds, lna, vga, amp, timeout=30):
    n = int(FS * seconds)
    cmd = radio_mod.hackrf_cmd(fc, FS, lna, vga, amp, out=path, n=n, bw=20e6)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return radio_mod.hackrf_read(path, n, r.stderr, r.returncode)


# bladeRF : capture par lecture directe (appareil ouvert pour toute la recherche). Filtre de réception DEC2 :
# bruit plat jusqu'à ±8,6 MHz, alors que DEC1 le fait monter de 6 dB à ±6 MHz et de 12 dB vers ±8,6 MHz,
# là où lte.scan cherche encore des cellules (voir bladerf_dev)
BLADERF_RXFIR = 3          # bladerf_dev.RXFIR_DEC2
BLADERF_SKIP = 20000       # échantillons jetés au début de chaque capture (1 ms : régime transitoire)


def bladerf_setup(dev):
    """Réglages du bladeRF pour les captures de la recherche (après ouverture, ou après un balayage)."""
    dev.set_tuning_fpga()
    dev.set_rx_fir(BLADERF_RXFIR)
    dev.set_sample_rate(FS)
    dev.set_bb_filter(FS)
    if dev.gain is not None:
        dev.set_gain(dev.gain)


def capture_bladerf(dev, fc, seconds, gain):
    dev.set_gain(gain)
    dev.set_freq(fc)
    return dev.read_samples(int(FS * seconds), skip=BLADERF_SKIP)


def capture_auto(dev, path, fc, seconds, gain, amp):
    """Capture avec ajustement du gain (VGA du HackRF, gain du bladeRF ouvert `dev`) : baisse si ça sature,
    hausse si c'est trop faible (niveau efficace sous 4 à l'échelle 8 bits). gain (dict) est mis à jour pour
    la capture suivante. → (échantillons bruts, infos : gain utilisé, % saturé, niveau efficace)."""
    k = "gain" if dev is not None else "vga"
    lo, hi = (-15, 60) if k == "gain" else (0, 62)
    for _ in range(3):
        used = dict(gain)    # gain de cette capture (celui de `gain` peut encore bouger pour la suivante)
        if dev is not None:
            raw = capture_bladerf(dev, fc, seconds, gain["gain"])
        else:
            raw = capture(path, fc, seconds, gain["lna"], gain["vga"], amp)
        clip, rms = levels(raw)
        if clip > 0.05 and gain[k] >= lo + 6:
            gain[k] -= 6
            continue
        if rms < 4 and clip == 0 and gain[k] <= hi - 6:
            gain[k] += 6
            continue
        break
    return raw, dict(**used, clip_pct=round(clip, 3), rms=round(rms, 1))


def levels(raw):
    """(% saturé, niveau efficace à l'échelle 8 bits) d'une capture brute (HackRF int8 ou bladeRF int16)."""
    return radio_mod.levels(raw)


def nr_energy(lna, vga, amp, f0=3400, f1=3800, dev=None, gain=None):
    """Blocs occupés en 3,4–3,8 GHz → [(début MHz, fin MHz, marge dB)]. Balayage hackrf_sweep, ou balayage
    logiciel avec le bladeRF ouvert `dev` (gain `gain`)."""
    acc = {}
    if dev is not None:
        from . import bladerf_sweep
        sw = bladerf_sweep.Sweeper(dev, 250e3, gain)
        try:
            rows = [r for _ in range(8) for r in sw.sweep(f0 * 1e6, f1 * 1e6)]
        finally:
            sw.stop()
            bladerf_setup(dev)
        for lo, w, v in rows:
            for i, x in enumerate(v):
                acc.setdefault(round((lo + (i + 0.5) * w) / 1e5), []).append(float(x))
        acc = {k: v for k, v in acc.items() if f0 * 10 <= k <= f1 * 10}
    else:
        cmd = ["hackrf_sweep", "-f", f"{f0}:{f1}", "-w", "250000", "-l", str(int(lna) // 8 * 8),
               "-g", str(int(vga) // 2 * 2), "-a", "1" if amp else "0", "-N", "8"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        for line in r.stdout.splitlines():
            p = line.split(",")
            if len(p) < 7:
                continue
            try:
                lo, w = float(p[2]), float(p[4])
                v = [float(x) for x in p[6:]]
            except ValueError:
                continue
            for i, x in enumerate(v):
                acc.setdefault(round((lo + (i + 0.5) * w) / 1e5), []).append(x)
    if not acc:
        return []
    f = np.array(sorted(acc)) / 10
    p = np.array([np.mean(acc[k]) for k in sorted(acc)])
    floor = np.percentile(p, 20)
    m = p > floor + 6
    out, i = [], 0
    while i < len(f):
        if m[i]:
            j = i
            while j + 1 < len(f) and m[j + 1]:
                j += 1
            if f[j] - f[i] >= 4:
                out.append((round(float(f[i]), 1), round(float(f[j]), 1), round(float(p[i:j + 1].mean() - floor), 1)))
            i = j + 1
        else:
            i += 1
    return out


NR_RANGE = (3400, 3800)
NR_SECONDS = 0.045         # deux salves de SSB à la période par défaut (20 ms)
NR_STEP = 12e6             # nr.scan explore ±6 MHz autour du centre d'une capture de 20 MHz
NR_SIB1_SECONDS = 0.36     # deux périodes du SIB1 (160 ms) au moins : répétitions combinées
NR_SI_MAX_SECONDS = 1.4    # capture des SIB2 à 5 5G : période des SI ≤ 1,28 s
NR_SIB1_MAX = 8            # cellules 5G dont on lit le SIB1, par recherche
DECODE_WORKERS = 4         # processus de décodage (2G, 4G, 5G), un par cœur physique ; < 2 : sur place
DECODE_NICE = 5            # priorité abaissée : les autres calculs de la machine et hackrf_transfer passent avant


def nr_plan(blocks):
    """Centres de capture (Hz) couvrant des blocs [(début MHz, fin MHz, marge dB)]."""
    out = []
    for lo, hi, _ in blocks:
        lo, hi = max(lo, NR_RANGE[0]) * 1e6, min(hi, NR_RANGE[1]) * 1e6
        n = max(1, int(np.ceil((hi - lo) / NR_STEP)))
        first = (lo + hi) / 2 - (n - 1) * NR_STEP / 2
        for k in range(n):
            fc = round((first + k * NR_STEP) / 1e5) * 1e5
            if not any(abs(fc - o) < NR_STEP / 2 for o in out):
                out.append(fc)
    return sorted(out)


# Bande 3490–3800 MHz en métropole (Arcep, attribution de novembre 2020, enchère de positionnement ; positions
# inchangées en 2026, réorganisation envisagée au plus tôt en 2035). 3410–3490 : boucle locale radio, pas de mobile.
NR_FR_BLOCKS = ((3490.0, 3570.0, "SFR"), (3570.0, 3640.0, "Bouygues Telecom"),
                (3640.0, 3710.0, "Free"), (3710.0, 3800.0, "Orange"))
SSB_HALF_MHZ = 3.6         # 240 sous-porteuses à 30 kHz


def nr_operator(ss_ref_mhz):
    """Opérateur dont le bloc contient le SSB entier (le SSB est toujours dans la porteuse), sinon None."""
    for lo, hi, op in NR_FR_BLOCKS:
        if lo <= ss_ref_mhz - SSB_HALF_MHZ and ss_ref_mhz + SSB_HALF_MHZ <= hi:
            return op
    return None


def nr_operators(result):
    """Opérateur de chaque fréquence SSB : PLMN du SIB1 5G s'il est lu (operator_source « SIB1 »), sinon plan de
    fréquences français si la recherche a lieu en France (PLMN 208 lu, ou aucun PLMN lu : supposé). operator_freq :
    opérateur du bloc de fréquences, gardé pour la vigie. Recoupement avec la 4G du même opérateur qui annonce la
    5G NSA (SIB2) ou une porteuse 5G autonome proche (SIB24)."""
    nr_cells = [c for e in result.get("nr_ssb") or [] for c in e["cells"]]
    for c in nr_cells:
        for p in (c.get("sib1") or {}).get("plmn") or []:
            for k, v in lte_rrc.plmn_info(p.get("mcc"), p.get("mnc", "")).items():
                p.setdefault(k, v)
        plmn = (c.get("sib1") or {}).get("plmn") or []
        if plmn:
            c["operator"] = plmn[0].get("operator") or f"{plmn[0]['mcc']}-{plmn[0]['mnc']}"
    mccs = {p.get("mcc") for c in result.get("cells", []) + nr_cells for p in (c.get("sib1") or {}).get("plmn") or []}
    france = not mccs or "208" in mccs
    for e in result.get("nr_ssb") or []:
        read = [c["operator"] for c in e["cells"] if c.get("operator")]
        op_f = nr_operator(e["ss_ref_mhz"]) if france else None
        if france:
            e["operator_freq"] = op_f
        if read:
            e["operator"], e["operator_source"] = read[0], "SIB1 (PLMN)"
        elif france:
            e["operator"] = op_f
            e["operator_source"] = "plan de fréquences (Arcep)" + ("" if mccs else ", France supposée")
        op = e.get("operator")
        if not op:
            continue
        mine = [c for c in result.get("cells", []) if c.get("confirmed") and operator_of(c) == op]
        sc = [sib_content(c) for c in mine]
        e["operator_nsa"] = True if any((x.get("2") or {}).get("nr_nsa") for x in sc) else (False if any("2" in x for x in sc) else None)
        e["operator_sa_mhz"] = sorted({x["f_mhz"] for y in sc for x in (y.get("24") or {}).get("nr", [])
                                      if x.get("f_mhz") and abs(x["f_mhz"] - e["ss_ref_mhz"]) < 100})


# ------------------------------------------------------------------ décodage sur plusieurs cœurs
# Fonctions de niveau module (appelées dans un autre processus) : elles reçoivent les octets bruts de la capture.

def _iq(raw):
    return radio_mod.iq(raw)


def _nr_scan_job(raw, fc, f_lo, f_hi, ppm):
    return nr5g.scan(_iq(raw), FS, fc, f_lo=f_lo, f_hi=f_hi, ppm=ppm)


def _nr_reread(x, fc, ss, pci, ppm):
    """La cellule relue dans une capture centrée sur son CORESET#0 (repère de temps et horloge)."""
    again = nr5g.scan(x, FS, fc, f_lo=ss - 1e3, f_hi=ss + 1e3, ppm=ppm)
    return next((k for a in again for k in a["cells"] if k["pci"] == pci and k.get("mib")), None)


def _nr_sib1_job(raw, fc, ss, pci, ppm, period_ms):
    x = _iq(raw)
    cc = _nr_reread(x, fc, ss, pci, ppm)
    return (None, None) if cc is None else (cc, nr_sib1.read_sib1(x, FS, fc, ss, cc, ppm, period_ms=period_ms))


def _nr_si_job(raw, fc, ss, pci, ppm, sib1, period_ms):
    x = _iq(raw)
    cc = _nr_reread(x, fc, ss, pci, ppm)
    return (None, None) if cc is None else (cc, nr_sib1.read_si(x, FS, fc, ss, cc, ppm, sib1, period_ms=period_ms))


def _lte_scan_job(raw, fc, f_lo, f_hi, tag, guess, wide, gsm_band, t):
    """1re passe : cellules d'une capture de bande (horloge, charge, raie centrale) et balises GSM éventuelles."""
    x = _iq(raw)
    res = lte.scan(x, FS, fc, f_lo=f_lo, f_hi=f_hi, ppm=guess)
    if wide and guess is not None and not any(c.get("confirmed") for c in res["cells"]):
        res = lte.scan(x, FS, fc, f_lo=f_lo, f_hi=f_hi, ppm=None)
    for c in res["cells"]:
        c["band_tag"] = tag
        c["capture_fc"] = fc
        _measure(x, c, fc, t)
    beacons = None
    if gsm_band:
        beacons = gsm.detect_fcch(x, FS, fc, f_lo, f_hi, ppm=guess or 0.0)
        for b in beacons:
            b["t"] = t
    # 5G partagée avec la 4G (DSS) dans les bandes sous 3 GHz : SSB à 15 kHz sur la grille GSCN de la bande
    nrb = NR_LOW.get(tag)
    if nrb:
        lo_b, hi_b = nr5g.LOW_BANDS[nrb][:2]
        try:
            found = nr5g.scan(x[:int(FS * NR_LOW_SECONDS)], FS, fc, f_lo=max(f_lo, lo_b * 1e6), f_hi=min(f_hi, hi_b * 1e6),
                              ppm=guess or 0.0, scs=15e3)
        except Exception as e:  # une lecture ratée ne doit pas arrêter la recherche
            found = [dict(error=f"{type(e).__name__}: {e}")]
        res["nr_low"] = [dict(e, band=nrb, t=t, capture_fc=fc, ppm_guess=guess or 0.0) for e in found
                         if e.get("cells") or e.get("error")]
    if tag in NBIOT_BANDS:
        try:
            nb = nbiot.scan(x[:int(FS * NBIOT_SECONDS)], FS, fc, f_lo, f_hi, ppm=guess or 0.0)
        except Exception:  # une lecture ratée ne doit pas arrêter la recherche
            nb = []
        res["nbiot"] = [dict(e, f_mhz=float(e["f_mhz"]), band=tag, t=t, off_mhz=round(abs(float(e["f_mhz"]) - fc / 1e6), 2))
                        for e in nb]
    return res, beacons


def _lte_centered_job(raw, f, ppm, si, sensitive, t):
    """Capture centrée : cellules, SIB1 et autres SIB, paging. → (cellules à fusionner, nb de confirmées)."""
    x = _iq(raw)
    out, n_ok = [], 0
    # mode sensible : seuils abaissés et trois débuts différents (la synchro n'est cherchée que sur 20 ms)
    starts = [0, int(FS * 0.33), int(FS * 0.66)] if sensitive else [0]
    for s0 in starts:
        if s0 and s0 + int(FS * 0.3) > len(x):
            break
        kw = dict(min_score=0.01, min_ratio=5.0) if sensitive else {}
        res = lte.scan(x[s0:s0 + int(FS * 0.3)], FS, f, f_lo=f - 0.15e6, f_hi=f + 0.15e6, ppm=ppm,
                       x_full=x[s0:], **kw)
        for c in res["cells"]:
            rng = lte_rrc.range_of(c["f_dl_hz"])
            c["band_tag"] = rng[2] if rng else "?"
            c["capture_fc"] = f
            _measure(x[s0:], c, f, round(t + s0 / FS, 3))
            if sensitive:
                c["found_by"] = "SIB5"
            if si and c.get("sib1") and c.get("_sync"):
                try:
                    c["si"] = lte.read_si(x[s0:], FS, c)
                    for s in c["si"]:            # instant de la capture (s, depuis le début de la recherche) :
                        s["t"] = round(t + s0 / FS, 3)   # l'heure du SIB16 lui est comparée
                except Exception as e:  # une lecture ratée ne doit pas arrêter la recherche
                    c["si_error"] = f"{type(e).__name__}: {e}"
                _paging(x[s0:], c)
            n_ok += bool(c.get("confirmed"))
            if c.get("confirmed") or not sensitive:
                out.append(c)
        if n_ok:
            break
    return out, n_ok


def _lte_recheck_job(raw, fc2, f, pci, ppm, t):
    """Contre-vérification d'horloge : la cellule (ou None si absente) relue sur une capture décalée."""
    x = _iq(raw)
    res = lte.scan(x[:int(FS * 0.3)], FS, fc2, f_lo=f - 0.15e6, f_hi=f + 0.15e6, ppm=ppm, x_full=x, want_sib1=False)
    same = [o for o in res["cells"] if o.get("confirmed") and o.get("pci") == pci]
    if not same:
        return None
    _measure(x, same[0], fc2, t)
    return same[0]


def _gsm_job(raw, fc, grp, err, t):
    """Balises GSM d'une capture : horloge remesurée (contre-vérification pour la vigie) et lecture complète.
    → un dict de champs ajoutés par balise."""
    x = _iq(raw)
    out = []
    for g in grp:
        d = {}
        f_rel = g["f_mhz"] * 1e6 * (1 + err) - fc
        # horloge remesurée sur cette 2e capture (autre centre, 2 s) : contre-vérification pour la vigie
        f_nom = g["f_mhz"] * 1e6 + gsm.TONE_HZ
        try:
            tf = gsm.tone_offset(x, FS, f_nom * (1 + err) - fc)
        except Exception:
            tf = None
        if tf is not None:
            d["clock2"] = dict(t=t, fc=fc, ppm=round(((tf[0] + fc) - f_nom) / f_nom * 1e6, 5),
                               ppm_std=round(tf[1] / f_nom * 1e6, 4), bursts=tf[2])
        try:
            dec = gsm_rx.decode_carrier(x, FS, f_rel)
            d["cell"] = gsm_rx.summarize(dec)
            d["bcch_hex"] = [b["hex"] for b in dec.get("bcch", [])]
        except Exception as e:          # une balise illisible ne doit pas arrêter la recherche
            d["cell_error"] = f"{type(e).__name__}: {e}"
        out.append(d)
    return out


def _merge_nr_low(lst, e):
    """SSB 5G sous 3 GHz vus dans plusieurs captures : une entrée par fréquence, la mieux lue."""
    if e.get("error"):
        return
    old = next((o for o in lst if o["ss_ref_mhz"] == e["ss_ref_mhz"]), None)
    if old is None:
        lst.append(e)
    elif _nr_rank(e) > _nr_rank(old):
        lst[lst.index(old)] = e
    lst.sort(key=lambda o: o["ss_ref_mhz"])


def _merge_nbiot(lst, e):
    """Une porteuse NB-IoT par fréquence (à 5 kHz près) ; plusieurs identifiants de cellule possibles (sites
    entendus dans des captures différentes)."""
    # repliement : le filtre du HackRF laisse passer un signal fort à une fréquence d'échantillonnage (20 MHz) près ;
    # même identifiant de cellule à ±FS, on garde la lecture la plus proche du centre de sa capture
    fs_mhz = FS / 1e6
    for o in list(lst):
        if e.get("pci") is not None and e.get("pci") in (o.get("pcis") or []) and \
                abs(abs(o["f_mhz"] - e["f_mhz"]) - fs_mhz) < 0.01:
            if e.get("off_mhz", 0) >= o.get("off_mhz", 0):
                return
            o["pcis"].remove(e["pci"])
            if not o["pcis"]:
                lst.remove(o)
    old = next((o for o in lst if abs(o["f_mhz"] - e["f_mhz"]) < 0.006), None)
    if old is None:
        e = dict(e, pcis=[e["pci"]] if e.get("pci") is not None else [], seen=1)
        lst.append(e)
        lst.sort(key=lambda o: o["f_mhz"])
        return
    old["seen"] += 1
    if e.get("pci") is not None and e["pci"] not in old["pcis"]:
        old["pcis"].append(e["pci"])
    if e["q"] > old["q"]:
        old.update({k: v for k, v in e.items() if k not in ("pcis", "seen")})


def nbiot_modes(result):
    """Place de chaque NB-IoT par rapport aux porteuses 4G reçues, et opérateur de la porteuse 4G voisine."""
    lte_cells = [c for c in result.get("cells", []) if c.get("confirmed") and not c.get("ghost") and c.get("mib")]
    for e in result.get("nbiot") or []:
        mode, host = nbiot.mode_of(e["f_mhz"], lte_cells)
        e["mode"] = mode
        e["lte_f_mhz"] = round(host["f_dl_hz"] / 1e6, 1) if host else None
        e["operator"] = _operator(host) if host else None
    return result


def nr_low_operators(result):
    """Opérateur de chaque SSB 5G sous 3 GHz : celui de la porteuse 4G qui le contient (DSS : même porteuse
    partagée), et horloge de chaque cellule rapportée à celle de la radio (ppm)."""
    lte_cells = [c for c in result.get("cells", []) if c.get("confirmed") and not c.get("ghost") and c.get("mib")]
    missing = []
    if result.get("nr_low"):
        try:
            missing = [(o["operator"], a) for o in announced(result)["operators"] for a in o.get("carriers") or []
                       if not a.get("found") and a.get("f_mhz")]
        except Exception:  # l'attribution reste possible par la porteuse 4G reçue
            missing = []
    # porteuses 5G que les cellules 5G lues listent elles-mêmes (SIB4 : autres porteuses du même opérateur)
    nr_listed = {}
    for e5 in result.get("nr_ssb") or []:
        for c5 in e5.get("cells") or []:
            for fq in (c5.get("nr_si") or {}).get("sib4") or []:
                op5 = e5.get("operator") or next((p.get("operator") for p in (c5.get("sib1") or {}).get("plmn") or []
                                                  if p.get("operator")), None)
                if op5 and fq.get("f_mhz") is not None:
                    nr_listed[round(fq["f_mhz"], 2)] = op5
    for e in result.get("nr_low") or []:
        f = e["ss_ref_mhz"]
        e.pop("listed_by_nr", None)
        host = [c for c in lte_cells if abs(c["f_dl_hz"] / 1e6 - f) < c["mib"]["bw_mhz"] / 2]
        host.sort(key=lambda c: -(c.get("snr_db") or -99))
        e["lte_f_mhz"] = round(host[0]["f_dl_hz"] / 1e6, 1) if host else None
        e["operator"] = _operator(host[0]) if host else None
        e.pop("announced_f_mhz", None)
        if not host:
            # porteuse 4G annoncée (SIB5) mais introuvable, qui contient le SSB : l'opérateur l'a passée en 5G
            near = sorted((abs(a["f_mhz"] - f), a["f_mhz"], op) for op, a in missing
                          if abs(a["f_mhz"] - f) < (a.get("meas_bw_mhz") or 10) / 2)
            if near:
                e["announced_f_mhz"], e["operator"] = near[0][1], near[0][2]
        if round(f, 2) in nr_listed:             # preuve directe : la 5G de l'opérateur annonce cette porteuse
            if e.get("announced_f_mhz") is not None and e.get("operator") != nr_listed[round(f, 2)]:
                e.pop("announced_f_mhz")         # porteuse 4G voisine d'un autre opérateur : pas la même
            e["listed_by_nr"] = True
            e["operator"] = nr_listed[round(f, 2)]
        for c in e.get("cells", []):
            if c.get("cfo_hz") is not None:
                c["ppm"] = round(c["cfo_hz"] / (f * 1e6) * 1e6 + (e.get("ppm_guess") or 0.0), 3)
    return result


def ul_carrier(c):
    """Porteuse montante d'une cellule 4G FDD (MHz) : SIB2 si lu, sinon EARFCN montant = descendant + 18 000
    (TS 36.101) ; largeur dans c["_ul_bw"] (SIB2, sinon celle de la descendante)."""
    s2 = sib_content(c).get("2") or {}
    bw = s2.get("ul_bw_mhz") or (c.get("mib") or {}).get("bw_mhz")
    if not bw:
        return None
    f = (s2.get("ul") or {}).get("f_mhz")
    if f is None:
        n = (c.get("band") or {}).get("earfcn")
        u = lte_rrc.earfcn_ul(n + 18000) if n is not None else None
        f = u and u["f_mhz"]
    if f is None:
        return None
    c["_ul_bw"] = bw
    return f


def _ul_job(raw, fc, carriers):
    """Voies montantes d'une capture : [(f MHz, largeur MHz)] → mesures d'énergie (lte_ul.measure)."""
    x = _iq(raw)
    return [lte_ul.measure(x, FS, f * 1e6 - fc, bw) for f, bw in carriers]


def _umts_job(raw, fc, f, ppm, t):
    """Porteuse 3G d'une capture : cellules (code primaire, Ec/Io, horloge), MIB et SIB lus."""
    x = _iq(raw)
    r = umts.scan_carrier(x, FS, f_rel=f - fc, cfo_hz=ppm * 1e-6 * f)
    for c in r.get("cells", []):
        c["ppm"] = round(c["cfo_hz"] / f * 1e6, 3)
        if c["sib"].get("mcc"):
            c["operator"] = lte_rrc.operator_name(c["sib"]["mcc"], c["sib"]["mnc"])
    r["t"] = t
    return r


def _measure(x, c, fc, t):
    """Mesure fine de l'horloge d'une cellule confirmée (ajoutée à c["clock"], avec l'instant de la capture)."""
    if not c.get("confirmed") or not c.get("_sync"):
        return
    # instant de trame (début de la trame SFN 0, modulo 10,24 s ; et début de trame modulo 10 ms), relatif au
    # début de la capture : comparé entre cellules d'une même capture (synchronisation, vigie)
    sy = c["_sync"]
    if sy.get("frame_1920") is not None and sy.get("sfn") is not None:
        us = sy["frame_1920"] / 1.92
        c.setdefault("frame", []).append(dict(t=t, fc=fc, us=round(us % 10000, 1),
                                              sfn0_ms=round((us / 1000 - sy["sfn"] * 10) % 10240, 4)))
    try:
        r = lte.fine_cfo(x, FS, c, max_frames=CLOCK_FRAMES)
    except Exception:   # une mesure ratée ne doit pas arrêter la recherche
        return
    if r is None:
        return
    ppm = (c["cfo_hz"] + r["resid_hz"]) / c["f_dl_hz"] * 1e6
    c.setdefault("clock", []).append(dict(t=t, fc=fc,
                                          ppm=round(ppm, 5), std_hz=r["std_hz"], frames=r["frames"]))
    off = abs(c["f_dl_hz"] - fc)
    bw = ((c.get("mib") or {}).get("bw_mhz") or 20) * 1e6
    occ = ((c.get("mib") or {}).get("n_rb") or 100) * 90e3      # demi-largeur occupée (RB de 180 kHz)
    if off + occ < FS / 2 - 0.2e6:          # porteuse entière dans la capture : charge (RB occupés)
        try:
            ld = lte.rb_load(x, FS, c, max_frames=LOAD_FRAMES)
        except Exception:
            ld = None
        if ld:
            c.setdefault("load", []).append(dict(ld, t=t, fc=fc,
                                                 snr_db=c.get("snr_db")))
    if off > 100e3 and off + bw / 2 < FS / 2 - 0.5e6:
        try:
            d = lte.dc_leak(x, FS, c, max_frames=CLOCK_FRAMES)
        except Exception:
            d = None
        if d:
            c.setdefault("dc", []).append(dict(fc=fc, excess_db=float(d["excess_db"]), rel_db=float(d["dc_rel_db"])))


def _paging(x, c):
    """Appels de recherche (paging) de la cellule, aux occasions annoncées dans son SIB2 (nB, T).
    Comptes seulement : aucune identité n'est gardée."""
    s2 = sib_content(c).get("2") or {}
    fp = s2.get("fp") or {}
    if not fp.get("nB") or not fp.get("defaultPagingCycle"):
        return
    try:
        t_frames = int(str(fp["defaultPagingCycle"]).lstrip("rf"))
        r = lte.read_paging(x, FS, c, nb=fp["nB"], t_frames=t_frames, max_frames=PAGING_FRAMES)
    except Exception:
        return
    if not r or not r["frames"]:
        return
    tot = dict(records=0, s_tmsi=0, imsi=0, other=0, cs=0, unreadable=0)
    for h in r["hex"]:
        p = lte_rrc.parse_paging(bytes.fromhex(h))
        if p is None:
            tot["unreadable"] += 1
            continue
        for k in ("records", "s_tmsi", "imsi", "other", "cs"):
            tot[k] += p[k]
    c["paging"] = dict(seconds=round(r["frames"] * 0.01, 2), occasions=r["occasions"], dci=r["dci"],
                       messages=r["messages"], nB=fp["nB"], T=t_frames, **tot)

def _worker_init():
    lte.FFT_WORKERS = 1
    try:
        os.nice(DECODE_NICE)
    except OSError:
        pass


class _Inline:
    """Repli sans processus séparés (même interface que l'exécuteur)."""
    def submit(self, f, *a, **k):
        fut = concurrent.futures.Future()
        try:
            fut.set_result(f(*a, **k))
        except Exception as e:
            fut.set_exception(e)
        return fut


@contextlib.contextmanager
def _decoder():
    """Processus de décodage (« spawn » : le serveur a des fils d'exécution, un fork serait risqué), un fil
    chacun, en priorité basse. Mesuré sur 4 cœurs physiques (8 fils) : 6 processus à FFT multi-fils → chaque
    décodage 2,5× plus lent ; 4 processus à un fil → 6 captures 4G en 9,7 s au lieu de ≈ 25 s."""
    n = min(DECODE_WORKERS, (os.cpu_count() or 1) - 1)
    if n < 2:
        yield _Inline()
        return
    pool = _Pool(n)
    try:
        yield pool
    finally:
        pool.shutdown()


class _Pool(_Inline):
    """Exécuteur de processus qui se replie sur le décodage sur place si un processus meurt."""
    def __init__(self, n):
        # bibliothèques de calcul à un fil dans les processus de décodage (lu à leur démarrage)
        for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ.setdefault(k, "1")
        self.ex = concurrent.futures.ProcessPoolExecutor(n, mp_context=multiprocessing.get_context("spawn"),
                                                         initializer=_worker_init)
        self.broken = False

    def submit(self, f, *a, **k):
        if not self.broken:
            try:
                fut = self.ex.submit(f, *a, **k)
                fut.add_done_callback(self._check)
                return fut
            except (concurrent.futures.process.BrokenProcessPool, RuntimeError):
                self.broken = True
        return super().submit(f, *a, **k)

    def _check(self, fut):
        if isinstance(fut.exception(), concurrent.futures.process.BrokenProcessPool):
            self.broken = True

    def shutdown(self):
        self.ex.shutdown(wait=True, cancel_futures=True)


def _nr_rank(e):
    """Pour garder la meilleure lecture d'une même fréquence SSB vue dans deux captures."""
    return (sum(1 for c in e["cells"] if c.get("mib")), len(e["cells"]), e.get("snr_db") or -99, e["pss_q"])


def _clean(c):
    """Champs utiles d'une cellule pour l'affichage et l'enregistrement."""
    keep = {k: v for k, v in c.items() if k not in ("sib1_tries", "_sync")}
    tries = c.get("sib1_tries") or []
    keep["sib1_attempts"] = len(tries)
    keep["sib1_dci_seen"] = sum(1 for t in tries if t.get("dci"))
    return keep


class CellSurvey:
    """Moteur en tâche de fond. Progression envoyée sur le hub (type « cells »)."""

    def __init__(self, hub, outdir: Path, calib=None, radio=None):
        self.hub = hub
        self.calib = calib
        self.radio = radio or radio_mod.Selector()
        self._dev = None     # bladeRF ouvert pendant la recherche (le HackRF passe par hackrf_transfer)
        self.outdir = Path(outdir)
        self.thread = None
        self.stop_flag = threading.Event()
        self.state = None

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, bands, lna=24, vga=20, amp=False, seconds=0.25, nr=True, store=None, keep=False, note="",
              antenna="", rf_filter="", si=True, targeted=True, gsm_decode=True, gain=40, umts=True, uplink=True):
        if self.running:
            raise RuntimeError("une recherche est déjà en cours")
        self.stop_flag.clear()
        kind = self.radio.get()
        self.state = dict(running=True, step=0, steps=0, message="préparation…", cells=[], error=None,
                          params=dict(bands=bands, lna=lna, vga=vga, amp=amp, gain=gain, radio=kind, seconds=seconds,
                                      nr=nr, keep=keep, note=note, antenna=antenna, rf_filter=rf_filter, si=si,
                                      targeted=targeted, gsm_decode=gsm_decode, umts=umts, uplink=uplink))
        self.thread = threading.Thread(target=self._run, args=(bands, lna, vga, amp, seconds, nr, store, keep, note,
                                                               antenna, rf_filter, si, targeted, gsm_decode, kind,
                                                               gain, umts, uplink),
                                       daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag.set()
        if self.thread:
            self.thread.join(timeout=20)

    def status(self):
        return dict(mode="cells" if self.running else None, state=self.state)

    def _emit(self, **kw):
        self.state.update(kw)
        self.hub.json(type="cells", **{k: v for k, v in self.state.items() if k != "cells"},
                      n_cells=len(self.state["cells"]))

    def _run(self, bands, lna, vga, amp, seconds, nr, store, keep, note, antenna="", rf_filter="", si=True,
             targeted=True, gsm_decode=True, kind="hackrf", gain_db=40, umts_read=True, ul_read=True):
        t0 = self._t0 = time.time()
        sel = [b for b in lte_rrc.DL_RANGES if b[2] in bands]
        lte_bands = [b for b in sel if b[2] != "n78"]
        steps = [(b, fc) for b in lte_bands for fc in plan(b[0], b[1])]
        self.state["steps"] = len(steps) + (1 if nr and any(b[2] == "n78" for b in sel) else 0)
        result = dict(id=time.strftime("%Y%m%d-%H%M%S"), created=t0, note=note,
                      params=dict(bands=bands, radio=kind, seconds=seconds, antenna=antenna,
                                  rf_filter=rf_filter, si=si, targeted=targeted,
                                  **(dict(gain=gain_db) if kind == "bladerf" else dict(lna=lna, vga=vga, amp=amp))),
                      captures=[], cells=[], nr=None, ppm=None)
        ppm = None   # mesuré pendant cette recherche
        hint = (self.calib.d.get("ppm") if self.calib else None)  # calibration précédente : point de départ
        gain = dict(gain=int(gain_db)) if kind == "bladerf" else dict(lna=lna, vga=vga)
        try:
            with contextlib.ExitStack() as radio_ctx, _decoder() as pool, \
                    tempfile.TemporaryDirectory(prefix="hackrf-cells-") as tmp:
                if kind == "bladerf":
                    from .bladerf_dev import BladeRF
                    self._dev = radio_ctx.enter_context(BladeRF())
                    radio_ctx.callback(setattr, self, "_dev", None)
                    self._dev.gain = int(gain_db)
                    bladerf_setup(self._dev)
                pending = []

                def take(band, fc, fut):
                    nonlocal ppm
                    try:
                        res, beacons = fut.result()
                    except Exception as e:      # une capture illisible ne doit pas arrêter la recherche
                        result.setdefault("lte_errors", []).append(f"{fc / 1e6:.1f} MHz : {type(e).__name__}: {e}")
                        return
                    if res["ppm"] is not None and ppm is None:
                        ppm = res["ppm"]
                    for c in res["cells"]:
                        self._merge(result, c)
                    for e in res.get("nr_low") or []:
                        _merge_nr_low(result.setdefault("nr_low", []), e)
                    for e in res.get("nbiot") or []:
                        _merge_nbiot(result.setdefault("nbiot", []), e)
                    if beacons is not None:     # balises GSM (2G) dans la même capture : pour la vigie
                        g = result.setdefault("gsm", dict(bands=[], carriers=[]))
                        if band[2] not in g["bands"]:
                            g["bands"].append(band[2])
                        for bc in beacons:
                            old = next((o for o in g["carriers"] if o["arfcn"] == bc["arfcn"]), None)
                            if old is None:
                                g["carriers"].append(bc)
                            elif bc["hits"] > old["hits"]:
                                old.update(bc)
                    self._emit(cells=result["cells"])

                for i, (band, fc) in enumerate(steps):
                    if self.stop_flag.is_set():
                        break
                    self._emit(step=i, message=f"{band[3]} : capture à {fc / 1e6:.1f} MHz")
                    raw, info = self._capture_auto(Path(tmp) / "c.cs8", fc, seconds, gain, amp)
                    result["captures"].append(dict(fc=fc, band=band[2], **info))
                    if keep and store is not None:
                        self._keep(store, raw, fc, info, amp, band, antenna, rf_filter)
                    # décodée sur un autre cœur pendant les captures suivantes ; la calibration précédente peut
                    # être fausse (autre HackRF, température) : grille large si rien n'est confirmé avec elle
                    guess = ppm if ppm is not None else hint
                    pending.append((band, fc, pool.submit(
                        _lte_scan_job, raw, fc, band[0] * 1e6, band[1] * 1e6, band[2], guess, ppm is None,
                        band[2] in GSM_BANDS, self._t())))
                    while pending and pending[0][2].done():     # dans l'ordre des captures
                        take(*pending.pop(0))
                self._wait(pending, take, "recherche des cellules")
                # 2e passe : capture centrée sur chaque porteuse confirmée dont le SIB1 n'a pas été lu (porteuse
                # qui débordait) et, si demandé, sur toutes pour lire les autres SIB (capture assez longue pour
                # couvrir les périodes annoncées dans le SIB1) ; balises GSM : une capture de 2 s par groupe de
                # balises (≤ 18 MHz), décodage de chacune
                gsm_jobs = []
                if gsm_decode and (result.get("gsm") or {}).get("carriers") and not self.stop_flag.is_set():
                    gsm_jobs = self._gsm_pass(result, Path(tmp), gain, amp, ppm if ppm is not None else hint, pool)
                todo = [c for c in result["cells"] if c.get("confirmed") and (si or "sib1" not in c)]
                carriers = sorted({round(c["f_dl_hz"] / 1e5) * 1e5 for c in todo})
                self.state["steps"] += len(carriers)
                jobs = []
                for j, f in enumerate(carriers):
                    if self.stop_flag.is_set():
                        break
                    here = [c for c in todo if round(c["f_dl_hz"] / 1e5) * 1e5 == f]
                    dur = max(seconds, 0.2)
                    if si:   # périodes connues par le SIB1 ; sinon 1 s (couvre les périodes de 160 à 640 ms courantes)
                        known = [si_duration(c["sib1"]) for c in here if c.get("sib1")]
                        dur = max(dur, max(known) if known else 1.0)
                    what = "SIB1 et autres SIB" if si else "SIB1"
                    self._emit(step=len(steps) + j, message=f"{what} : capture centrée sur {f / 1e6:.1f} MHz ({dur:.1f} s)")
                    jobs.append(self._centered(result, Path(tmp), f, dur, gain, amp, ppm, si, keep, store, antenna,
                                               rf_filter, pool))
                self._wait(gsm_jobs, self._gsm_take, "lecture des balises 2G")
                self._wait([(result, fut) for fut in jobs], self._centered_take, "lecture des SIB")
                # 3e passe : porteuses annoncées par les cellules lues (SIB5) mais pas trouvées par la recherche
                # (trop faibles pour la détection rapide) : capture centrée plus longue, seuils de détection
                # abaissés (le MIB, protégé par un CRC, écarte les fausses alarmes)
                if si and targeted and not self.stop_flag.is_set():
                    missing = [a for a in announced(result)["missing"]
                               if (lte_rrc.range_of(a["f_mhz"] * 1e6) or ("", "", ""))[2] in bands]
                    result["targeted"] = []
                    self.state["steps"] += len(missing)
                    jobs = []
                    for k, a in enumerate(missing):
                        if self.stop_flag.is_set():
                            break
                        f = a["f_mhz"] * 1e6
                        self._emit(step=self.state["steps"] - len(missing) + k,
                                   message=f"porteuse annoncée ({', '.join(a['operators'])}) : {a['f_mhz']:.1f} MHz")
                        dur = max(seconds, 1.0)
                        jobs.append((a, self._centered(result, Path(tmp), f, dur, gain, amp, ppm, si, keep, store,
                                                       antenna, rf_filter, pool, sensitive=True)))

                    def took(a, fut):
                        found = self._centered_take(result, fut)
                        result["targeted"].append(dict(f_mhz=a["f_mhz"], operators=a["operators"], found=found))
                    self._wait(jobs, took, "porteuses annoncées")
                # voie montante 4G : énergie par RB et par ms des porteuses montantes (SIB2, ou écart duplex)
                if ul_read and not self.stop_flag.is_set():
                    self._ul_pass(result, Path(tmp), gain, amp, pool)
                # 3G : porteuses annoncées par les SIB6 (UMTS 900 et 2100), une capture de UMTS_SECONDS chacune ;
                # code primaire, Ec/Io, MIB (opérateur) et SIB3 / SIB19 (priorités vers la 4G)
                if umts_read and si and not self.stop_flag.is_set():
                    self._umts_pass(result, Path(tmp), gain, amp, ppm if ppm is not None else hint, pool)
                # horloge : dérive du HackRF, puis contre-vérification des cellules hors tolérance avec une
                # capture décalée de 3 MHz (un « fantôme » du récepteur dépend du centre de capture et disparaît)
                if clock_analysis(result) and not self.stop_flag.is_set():
                    sus = [c for c in result["cells"] if c.get("confirmed")
                           and abs(c.get("clock_dev_ppm") or 0) > CLOCK_SUSPECT_PPM][:6]
                    jobs = []
                    for c in sus:
                        if self.stop_flag.is_set():
                            break
                        self._emit(message=f"horloge suspecte à {c['f_dl_hz'] / 1e6:.1f} MHz : contre-vérification")
                        jobs.append((c, self._recheck(result, Path(tmp), c, gain, amp, ppm, pool)))
                    self._wait(jobs, self._recheck_take, "contre-vérification des horloges")
                    clock_analysis(result)
                if nr and any(b[2] == "n78" for b in sel) and not self.stop_flag.is_set():
                    self._emit(step=self.state["steps"] - 1, message="5G 3,5 GHz : balayage de présence")
                    result["nr"] = nr_energy(gain.get("lna"), gain.get("vga"), amp, dev=self._dev, gain=gain.get("gain"))
                    # SSB sur toute la bande : la nuit, une cellule TDD peu chargée n'émet guère que ses SSB (5 % du
                    # temps au plus), invisibles en puissance moyenne (réel : aucun bloc au balayage, une cellule lue)
                    if not self.stop_flag.is_set():
                        self._nr_pass(result, dict(gain), amp, ppm if ppm is not None else hint, pool=pool)
                        if not self.stop_flag.is_set():
                            self._clock_bracket(result, gain, amp, ppm)
                        clock_analysis(result)
            conf_ppm = [c["ppm"] for c in result["cells"] if c.get("confirmed") and c.get("ppm") is not None]
            result["ppm"] = round(float(np.median(conf_ppm)), 2) if conf_ppm else ppm
            if self.calib and result["ppm"] is not None and not self.stop_flag.is_set():
                result["calibration_saved"] = self.calib.set_measure(result["ppm"], len(conf_ppm))
                if result["calibration_saved"]:
                    self.hub.json(type="calibration", **self.calib.get())
            result["duration_s"] = round(time.time() - t0, 1)
            result["stopped"] = self.stop_flag.is_set()
            result["cells"] = drop_aliases([_clean(c) for c in result["cells"]])
            result["cells"].sort(key=lambda c: (not c.get("confirmed"), c["f_dl_hz"], c.get("pci") or 0))
            self.outdir.mkdir(parents=True, exist_ok=True)
            (self.outdir / f"{result['id']}.json").write_text(json.dumps(result, indent=1, ensure_ascii=False,
                                                                           default=_json))
            self.state.update(running=False, message="terminé", result_id=result["id"])
            self.hub.json(type="cells_done", id=result["id"], n_cells=len(result["cells"]),
                          duration_s=result["duration_s"])
        except Exception as e:
            self.state.update(running=False, error=f"{type(e).__name__}: {e}", message="erreur")
            self.hub.json(type="cells_error", error=self.state["error"])

    def _clock(self, x, c, fc):
        _measure(x, c, fc, self._t())

    def _gsm_pass(self, result, tmp, gain, amp, ppm, pool):
        """Balises GSM relevées en 1re passe : capture de GSM_SECONDS par groupe (≤ 18 MHz), puis lecture de
        chacune (SCH, messages système, paging du CCCH) ; résumé dans carrier["cell"].
        → [(balises, futur)] : décodage en cours (_gsm_take)."""
        carriers = sorted(result["gsm"]["carriers"], key=lambda g: -g.get("snr_db", 0))[:GSM_MAX_CARRIERS]
        carriers.sort(key=lambda g: g["f_mhz"])
        groups, cur = [], []
        for g in carriers:
            if cur and g["f_mhz"] - cur[0]["f_mhz"] > 18.0:
                groups.append(cur)
                cur = []
            cur.append(g)
        if cur:
            groups.append(cur)
        err = (ppm or 0.0) * 1e-6
        jobs = []
        for grp in groups:
            if self.stop_flag.is_set():
                break
            fc = round((grp[0]["f_mhz"] + grp[-1]["f_mhz"]) / 2 * 10) / 10 * 1e6
            while any(abs(g["f_mhz"] * 1e6 - fc) < 150e3 for g in grp):   # pas de balise sur la raie centrale
                fc += 0.3e6
            self._emit(message=f"2G : lecture des balises GSM autour de {fc / 1e6:.1f} MHz ({GSM_SECONDS:.0f} s)")
            raw, info = self._capture_auto(tmp / "c.cs8", fc, GSM_SECONDS, gain, amp)
            result["captures"].append(dict(fc=fc, band="GSM", seconds=GSM_SECONDS, **info))
            jobs.append((grp, pool.submit(_gsm_job, raw, fc, grp, err, self._t())))
        return jobs

    def _ul_pass(self, result, tmp, gain, amp, pool):
        """Voies montantes des cellules 4G confirmées, regroupées par captures de 20 MHz ; résultat recopié dans
        c["ul"] de chaque cellule qui partage la porteuse montante."""
        ul = {}
        for c in result["cells"]:
            if not c.get("confirmed") or c.get("ghost") or (c.get("band") or {}).get("mode") != "FDD":
                continue
            u = ul_carrier(c)
            if u:
                ul.setdefault(u, []).append(c)
        if not ul:
            return
        fs_ = sorted(ul)
        groups, cur = [], []
        for f in fs_:
            bw = ul[f][0]["_ul_bw"]
            if cur and (f + bw / 2) - (cur[0] - ul[cur[0]][0]["_ul_bw"] / 2) > UL_GROUP_MHZ:
                groups.append(cur)
                cur = []
            cur.append(f)
        if cur:
            groups.append(cur)
        self.state["steps"] += len(groups)
        jobs = []
        for k, grp in enumerate(groups):
            if self.stop_flag.is_set():
                break
            lo = grp[0] - ul[grp[0]][0]["_ul_bw"] / 2
            hi = grp[-1] + ul[grp[-1]][0]["_ul_bw"] / 2
            # raie centrale de la radio : constante dans le temps, elle relève le bruit d'un seul RB (mesuré par RB)
            fc = round((lo + hi) / 2, 1) * 1e6
            self._emit(step=self.state["steps"] - len(groups) + k,
                       message=f"4G : voie montante autour de {fc / 1e6:.1f} MHz ({UL_SECONDS:.1f} s)")
            raw, info = self._capture_auto(tmp / "c.cs8", fc, UL_SECONDS, gain, amp)
            result["captures"].append(dict(fc=fc, band="UL", seconds=UL_SECONDS, **info))
            jobs.append((grp, pool.submit(_ul_job, raw, fc, [(f, ul[f][0]["_ul_bw"]) for f in grp])))

        def took(grp, fut):
            try:
                res = fut.result()
            except Exception as e:
                res = [dict(error=f"{type(e).__name__}: {e}")] * len(grp)
            for f, r in zip(grp, res):
                for c in ul[f]:
                    c["ul"] = dict(r or {}, f_mhz=f)
        self._wait(jobs, took, "voies montantes 4G")
        for cs in ul.values():
            for c in cs:
                c.pop("_ul_bw", None)

    def _umts_pass(self, result, tmp, gain, amp, ppm, pool):
        """Porteuses 3G annoncées (SIB6 des cellules 4G lues) : capture décalée de UMTS_OFFSET (raie centrale de la
        radio hors de la porteuse), puis recherche des cellules et lecture du BCH sur un autre cœur."""
        ann = {}
        for o in announced(result)["operators"]:
            for u in o.get("utra") or []:
                if u.get("f_mhz"):
                    a = ann.setdefault(u["f_mhz"], dict(f_mhz=u["f_mhz"], uarfcn=u.get("uarfcn"), band=u.get("band"),
                                                        operators=[], priority=u.get("priority")))
                    a["operators"].append(o["operator"])
        u = result["umts"] = dict(carriers=[])
        if not ann:
            return
        self.state["steps"] += len(ann)
        jobs = []
        for k, a in enumerate(sorted(ann.values(), key=lambda a: a["f_mhz"])[:UMTS_MAX_CARRIERS]):
            if self.stop_flag.is_set():
                break
            self._emit(step=self.state["steps"] - len(ann) + k,
                       message=f"3G annoncée ({', '.join(a['operators'])}) : {a['f_mhz']:.1f} MHz ({UMTS_SECONDS:.1f} s)")
            fc = a["f_mhz"] * 1e6 + UMTS_OFFSET
            raw, info = self._capture_auto(tmp / "c.cs8", fc, UMTS_SECONDS, gain, amp)
            result["captures"].append(dict(fc=fc, band="3G", seconds=UMTS_SECONDS, **info))
            jobs.append((a, pool.submit(_umts_job, raw, fc, a["f_mhz"] * 1e6, ppm or 0.0, self._t())))

        def took(a, fut):
            try:
                r = fut.result()
            except Exception as e:      # une porteuse illisible ne doit pas arrêter la recherche
                r = dict(found=False, error=f"{type(e).__name__}: {e}")
            u["carriers"].append(dict(a, **r))
            u["carriers"].sort(key=lambda c: c["f_mhz"])
        self._wait(jobs, took, "lecture des porteuses 3G")

    def _gsm_take(self, grp, fut):
        try:
            done = fut.result()
        except Exception as e:
            done = [dict(cell_error=f"{type(e).__name__}: {e}")] * len(grp)
        for g, d in zip(grp, done):
            g.update(d)

    def _nr_pass(self, result, gain, amp, ppm, sib1=True, pool=None):
        """5G n78 : capture de NR_SECONDS tous les 12 MHz de NR_RANGE, lecture des SSB (PCI, faisceaux, période,
        MIB) → result["nr_ssb"], une entrée par fréquence SSB (GSCN). Le HackRF capture pendant que d'autres
        cœurs décodent les captures précédentes (réel : 24 → ≈ 9 s pour 34 captures)."""
        centers = nr_plan([(NR_RANGE[0], NR_RANGE[1], 0.0)])
        found = {}
        self.state["steps"] += len(centers)
        base = self.state["step"] + 1
        ppm0 = ppm or 0.0

        def take(fc, t_cap, fut):
            try:
                entries = fut.result()
            except Exception as e:      # une capture illisible ne doit pas arrêter la recherche
                result.setdefault("nr_errors", []).append(f"{fc / 1e6:.1f} MHz : {type(e).__name__}: {e}")
                return
            for e in entries:
                e["capture_fc"] = fc
                e["snr_db"] = max((c["snr_db"] for c in e["cells"]), default=None)
                for c in e["cells"]:
                    self._nr_clock_point(c, e["ss_ref_mhz"], c, ppm, fc, t=t_cap)
                old = found.get(e["gscn"])
                if old is None or _nr_rank(e) > _nr_rank(old):
                    found[e["gscn"]] = e
            result["nr_ssb"] = [found[k] for k in sorted(found)]
            self._emit(nr_ssb=result["nr_ssb"])

        with contextlib.ExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="hackrf-nr-"))
            pool = pool or stack.enter_context(_decoder())
            pending = []
            for i, fc in enumerate(centers):
                if self.stop_flag.is_set():
                    break
                self._emit(step=base + i, message=f"5G : lecture des blocs de synchronisation à {fc / 1e6:.1f} MHz")
                raw, info = self._capture_auto(Path(tmp) / "c.cs8", fc, NR_SECONDS, gain, amp)
                result["captures"].append(dict(fc=fc, band="n78", seconds=NR_SECONDS, **info))
                pending.append((fc, self._t(), pool.submit(_nr_scan_job, raw, fc, NR_RANGE[0] * 1e6,
                                                           NR_RANGE[1] * 1e6, ppm0)))
                while pending and pending[0][2].done():     # dans l'ordre des captures : résultat reproductible
                    take(*pending.pop(0))
            if pending and not self.stop_flag.is_set():
                self._emit(message=f"5G : décodage des {len(pending)} dernières captures")
            for item in pending:
                if self.stop_flag.is_set():
                    break
                take(*item)
            result.setdefault("nr_ssb", [])
            if sib1 and not self.stop_flag.is_set():
                self._nr_sib1(result, Path(tmp), gain, amp, ppm, pool)

    def _t(self):
        return round(time.time() - getattr(self, "_t0", time.time()), 2)

    def _wait(self, items, take, what):
        """Résultats des décodages encore en cours, dans l'ordre des captures (take(*item), futur en dernier)."""
        left = [it for it in items if not it[-1].done()]
        if left and not self.stop_flag.is_set():
            self._emit(message=f"{what} : décodage des {len(left)} dernières captures")
        for it in items:
            if self.stop_flag.is_set():
                return
            take(*it)

    def _nr_sib1(self, result, tmp, gain, amp, ppm, pool):
        """SIB1 5G de chaque cellule dont le MIB est lu : capture centrée sur son CORESET#0, nouvelle lecture des
        SSB (repère de temps), puis PDCCH → PDSCH → RRC (nr_sib1.read_sib1). Les captures se suivent ; le
        décodage de chaque cellule se fait en parallèle, puis les SIB2 à 5 de celles qui en ont besoin."""
        todo = sorted(((e, c) for e in result.get("nr_ssb") or [] for c in e["cells"] if c.get("mib")),
                      key=lambda t: -(t[1].get("snr_db") or -99))[:NR_SIB1_MAX]
        self.state["steps"] += len(todo)
        ppm0 = ppm or 0.0
        jobs = []
        for e, c in todo:
            if self.stop_flag.is_set():
                return
            ss = e["ss_ref_mhz"] * 1e6
            try:
                geo = nr_sib1.geometry(ss, c["mib"])
            except (IndexError, KeyError):
                c["sib1_read"] = dict(ok=False, why="CORESET#0 non pris en charge")
                continue
            fc = round(geo["f_center"] / 1e5) * 1e5 + 0.2e6    # raie du HackRF hors d'une sous-porteuse utile
            self._emit(step=self.state["step"] + 1,
                       message=f"5G : lecture du SIB1 de la cellule {c['pci']} ({ss / 1e6:.2f} MHz)")
            raw, info = self._capture_auto(tmp / "s.cs8", fc, NR_SIB1_SECONDS, gain, amp)
            result["captures"].append(dict(fc=fc, band="n78", seconds=NR_SIB1_SECONDS, purpose="SIB1", **info))
            # toute la capture : plus de SSB, donc une horloge plus précise (24 SSB au plus, ≈ 2 s)
            jobs.append((e, c, ss, fc, self._t(), pool.submit(_nr_sib1_job, raw, fc, ss, c["pci"], ppm0,
                                                             e.get("period_ms") or 20.0)))
        if jobs:
            self._emit(message="5G : décodage des SIB1")
        si_jobs = []
        for e, c, ss, fc, t_cap, fut in jobs:
            if self.stop_flag.is_set():
                return
            try:
                cc, r = fut.result()
            except Exception as ex:    # une cellule illisible ne doit pas arrêter la recherche
                c["sib1_read"] = dict(ok=False, why=f"{type(ex).__name__}: {ex}")
                continue
            if cc is None:
                c["sib1_read"] = dict(ok=False, why="SSB non relu dans la capture centrée")
                continue
            self._nr_clock_point(c, e["ss_ref_mhz"], cc, ppm, fc, second=True, t=t_cap)
            si = r.pop("si", None)
            c["sib1_read"] = {k: v for k, v in r.items() if k not in ("sib1", "geometry")}
            if r.get("sib1"):
                c["sib1"] = r["sib1"]
                need = nr_sib1.si_capture_s(r["sib1"])
                missing = si is None or any(m.get("why") == "fenêtre hors de la capture" for m in si.get("messages", []))
                if need and missing:
                    if need > NR_SI_MAX_SECONDS:
                        si = dict(ok=False, messages=[], why=f"période des SI trop longue ({need:.2f} s)")
                    else:
                        self._emit(message=f"5G : lecture des SIB2 à 5 de la cellule {c['pci']} ({need:.2f} s)")
                        raw, info = self._capture_auto(tmp / "si.cs8", fc, need, gain, amp)
                        result["captures"].append(dict(fc=fc, band="n78", seconds=need, purpose="SI", **info))
                        si_jobs.append((e, c, fc, si, self._t(), pool.submit(
                            _nr_si_job, raw, fc, ss, c["pci"], ppm0, r["sib1"], e.get("period_ms") or 20.0)))
                        continue
            self._nr_si_store(c, si, t_cap)
            self._emit(nr_ssb=result["nr_ssb"])
        if si_jobs:
            self._emit(message="5G : décodage des SIB2 à 5")
        for e, c, fc, si0, t_cap, fut in si_jobs:
            if self.stop_flag.is_set():
                return
            try:
                cc, si = fut.result()
                if cc is None:
                    si = dict(ok=False, messages=[], why="SSB non relu dans la capture des SI")
                else:
                    self._nr_clock_point(c, e["ss_ref_mhz"], cc, ppm, fc, second=True, t=t_cap)
            except Exception as ex:
                si = dict(ok=False, messages=[], why=f"{type(ex).__name__}: {ex}")
            self._nr_si_store(c, si or si0, t_cap)
            self._emit(nr_ssb=result["nr_ssb"])

    @staticmethod
    def _nr_si_store(c, si, t=None):
        if si is None:
            return
        if t is not None and (si.get("sibs") or {}).get("sib9"):
            si["sibs"]["sib9"]["t"] = t      # instant de la capture : l'heure du SIB9 lui est comparée
        c["si_read"] = dict(si, messages=[{k: v for k, v in m.items() if k not in ("hex", "content")}
                                          for m in si.get("messages", [])])
        if si.get("sibs"):
            c["nr_si"] = si.pop("sibs")
            c["si_read"].pop("sibs", None)

    def _nr_clock_point(self, c, ss_mhz, meas, ppm, fc, second=False, t=None):
        """Horloge apparente d'une cellule 5G (ppm) = erreur du HackRF supposée + écart mesuré sur ses SSB.
        t : instant de la capture (pas du décodage, fait plus tard sur un autre cœur)."""
        if meas.get("cfo_hz") is None:
            return
        ss = ss_mhz * 1e6
        err = meas.get("cfo_err_hz")
        c.setdefault("clock", []).append(dict(
            t=self._t() if t is None else t, fc=fc, f_mhz=ss_mhz, n=meas.get("cfo_n"),
            ppm=round((ppm or 0.0) + meas["cfo_hz"] / ss * 1e6, 4),
            err_ppm=None if err is None else round(err / ss * 1e6, 4), **({"second": True} if second else {})))

    def _clock_bracket(self, result, gain, amp, ppm):
        """Après la passe 5G : nouvelle mesure de l'horloge de la cellule 4G la plus stable, pour que les mesures
        5G tombent dans la plage de temps de la dérive du HackRF au lieu d'être extrapolées (réel : 40 à 50 s
        après la dernière mesure 4G, HackRF en train de chauffer → +0,2 ppm attribués à tort à une cellule 5G)."""
        if not any(k.get("clock") for e in result.get("nr_ssb") or [] for k in e.get("cells") or []):
            return
        best = [c for c in result.get("cells", []) if c.get("confirmed") and not c.get("ghost") and c.get("clock")]
        if not best:
            result["clock_bracket"] = dict(ok=False, why="aucune cellule 4G mesurée")
            return
        c = max(best, key=lambda c: c.get("snr_db") or -99)
        f = c["f_dl_hz"]
        note = result["clock_bracket"] = dict(ok=False, pci=c.get("pci"), f_mhz=round(f / 1e6, 1))
        self._emit(message=f"horloge de la radio après la 5G : cellule {c['pci']} ({f / 1e6:.1f} MHz)")
        with tempfile.TemporaryDirectory(prefix="hackrf-cells-") as tmp:
            self._bracket_capture(result, Path(tmp), c, f, note, gain, amp, ppm)

    def _bracket_capture(self, result, tmp, c, f, note, gain, amp, ppm):
        for attempt in range(2):
            try:
                raw, info = self._capture_auto(tmp / "b.cs8", f, 0.35, gain, amp)
            except RuntimeError as ex:
                note["why"] = str(ex)
                continue
            result["captures"].append(dict(fc=f, band="horloge", seconds=0.35, **info))
            x = radio_mod.iq(raw)
            res = lte.scan(x[:int(FS * 0.3)], FS, f, f_lo=f - 0.15e6, f_hi=f + 0.15e6, ppm=ppm, x_full=x,
                           want_sib1=False)
            o = next((o for o in res["cells"] if o.get("confirmed") and o.get("pci") == c.get("pci")), None)
            if o is None:
                note["why"] = "cellule non retrouvée"
                continue
            self._clock(x, o, f)
            if o.get("clock"):
                c["clock"].append(dict(o["clock"][-1], bracket=True))
                note.update(ok=True, why=None)
                return
            note["why"] = "mesure fine impossible"

    def _recheck(self, result, tmp, c, gain, amp, ppm, pool):
        """Contre-vérification d'une horloge suspecte : nouvelle capture, centre décalé de 3 MHz. → futur."""
        f = c["f_dl_hz"]
        prev = {cap["fc"] for cap in result["captures"]}
        fc2 = next((f + d for d in (3.1e6, -3.1e6, 5.3e6, -5.3e6) if all(abs(f + d - p) > 1e6 for p in prev)), f + 3.1e6)
        raw, info = self._capture_auto(tmp / "c.cs8", fc2, 0.35, gain, amp)
        result["captures"].append(dict(fc=fc2, band="horloge", seconds=0.35, **info))
        return pool.submit(_lte_recheck_job, raw, fc2, f, c.get("pci"), ppm, self._t())

    @staticmethod
    def _recheck_take(c, fut):
        try:
            o = fut.result()
        except Exception:
            o = False
        if o is None:
            c["clock_check"] = "absente"
            c["ghost"] = True       # vue avec un seul centre de capture : sans doute un artefact du HackRF
            return
        n0 = len(c.get("clock") or [])
        if o and o.get("clock"):
            c.setdefault("clock", []).append(dict(o["clock"][-1], recheck=True))
        c["clock_check"] = "mesurée" if len(c.get("clock") or []) > n0 else "sans mesure"

    def _centered(self, result, tmp, f, dur, gain, amp, ppm, si, keep, store, antenna, rf_filter, pool,
                  sensitive=False):
        """Capture centrée sur une porteuse ; cellules, SIB1 et, si demandé, autres SIB lus sur un autre cœur.
        → futur (_centered_take donne le nombre de cellules confirmées)."""
        raw, info = self._capture_auto(tmp / "c.cs8", f, dur, gain, amp)
        result["captures"].append(dict(fc=f, band="SIB" if not sensitive else "ciblée", seconds=round(dur, 2), **info))
        if keep and store is not None:
            self._keep(store, raw, f, info, amp, ("", "", "SIB1", f"{f / 1e6:.1f} MHz"), antenna, rf_filter)
        return pool.submit(_lte_centered_job, raw, f, ppm, si, sensitive, self._t())

    def _centered_take(self, result, fut):
        try:
            found, n_ok = fut.result()
        except Exception as e:      # une capture illisible ne doit pas arrêter la recherche
            result.setdefault("lte_errors", []).append(f"capture centrée : {type(e).__name__}: {e}")
            return 0
        for c in found:
            self._merge(result, c)
        self._emit(cells=result["cells"])
        return n_ok

    def _capture_auto(self, path, fc, seconds, gain, amp):
        return capture_auto(self._dev, path, fc, seconds, gain, amp)

    @staticmethod
    def _merge(result, c):
        """Une même cellule vue dans deux captures : garder la mieux décodée (et le dernier
        diagnostic du SIB1 s'il n'a pas pu être lu)."""
        key = (round(c["f_dl_hz"] / 1e5), c.get("pci"))
        c.setdefault("twin_obs", [c.get("pci_twins") or []])   # jumeaux de PCI vus dans chaque capture
        for i, o in enumerate(result["cells"]):
            if (round(o["f_dl_hz"] / 1e5), o.get("pci")) == key:
                score = lambda d: (bool(d.get("sib1")), bool(d.get("mib")), d.get("snr_db") or -99)  # noqa: E731
                best, other = (c, o) if score(c) > score(o) else (o, c)
                clk = (o.get("clock") or []) + (c.get("clock") or [])
                if clk:
                    best["clock"] = sorted(clk, key=lambda m: m["t"])
                dc = (o.get("dc") or []) + (c.get("dc") or [])
                if dc:
                    best["dc"] = dc
                ld = (o.get("load") or []) + (c.get("load") or [])
                if ld:
                    best["load"] = ld
                fr = (o.get("frame") or []) + (c.get("frame") or [])
                if fr:
                    best["frame"] = fr
                if "paging" in other and "paging" not in best:
                    best["paging"] = other["paging"]
                if other.get("pci_twins") and not best.get("pci_twins"):
                    best["pci_twins"] = other["pci_twins"]
                best["twin_obs"] = (o.get("twin_obs") or []) + c["twin_obs"]
                for k in ("clock_check", "ghost"):
                    if k in other and k not in best:
                        best[k] = other[k]
                if "si" not in best and other.get("si"):
                    best["si"] = other["si"]
                if "sib1" not in best and other.get("sib1_status") and other.get("sib1_status") != "hors capture":
                    best["sib1_status"] = other["sib1_status"]
                    best.pop("sib1_error", None)
                result["cells"][i] = best
                return
        result["cells"].append(c)

    @staticmethod
    def _keep(store, raw, fc, gain, amp, band, antenna="", rf_filter=""):
        bladerf = raw.dtype == np.int16
        meta = store.new(f"Antennes relais {band[3]} – {fc / 1e6:.1f} MHz", fc, FS, "cs16" if bladerf else "cs8",
                         **(dict(radio="bladerf", gain=gain["gain"]) if bladerf
                            else dict(lna=gain["lna"], vga=gain["vga"], amp=amp)),
                         source="cells", antenna=antenna, rf_filter=rf_filter)
        raw.tofile(store.data_path(meta))
        store.finalize(meta)


def _json(o):
    if isinstance(o, bytes):
        return o.hex()
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    raise TypeError(type(o))


def si_duration(sib1, max_s=1.4):
    """Durée de capture pour voir chaque message SI au moins une fois (période la plus longue + fenêtres)."""
    sched = sib1.get("scheduling") or []
    if not sched:
        return 0.3
    w = (sib1.get("si_window_ms") or 20) / 1000
    longest = max(s["period_frames"] for s in sched) * 0.01
    return min(max_s, longest + len(sched) * w + 0.06)


def drop_aliases(cells, fs=FS):
    """Une porteuse forte juste hors d'une capture de 20 MHz s'y replie à ± 20 MHz de sa vraie
    fréquence (même PCI, même MIB). On garde l'exemplaire vu à l'intérieur de sa capture."""
    out = []
    for c in cells:
        alias = False
        for o in cells:
            if o is c or o.get("pci") != c.get("pci") or not o.get("confirmed"):
                continue
            if abs(abs(o["f_dl_hz"] - c["f_dl_hz"]) - fs) < 0.3e6:
                # c est un repli si sa « vraie » fréquence (celle de o) était juste au-delà du bord de la
                # capture de c (entre 10 et 14 MHz du centre : le filtre de 20 MHz l'atténue peu) ;
                # plus loin, le filtre l'efface, et deux porteuses à 20 MHz d'écart avec le même PCI
                # existent (même site, même opérateur).
                d = abs(o["f_dl_hz"] - c.get("capture_fc", c["f_dl_hz"]))
                same_mib = (o.get("mib") or {}).get("n_rb") == (c.get("mib") or {}).get("n_rb")
                if fs / 2 < d < fs / 2 + 4e6 and same_mib and \
                        (o.get("rsrp_dbfs") or -999) >= (c.get("rsrp_dbfs") or -999) - 3:
                    alias = True
        if alias:
            continue
        out.append(c)
    return out


def compare(a, b):
    """Deux recherches (ex. deux antennes) : même cellule = même porteuse (100 kHz) et même PCI.
    On compare le RSB, indépendant du gain (le RSRP en dBFS dépend du VGA, qui s'ajuste tout seul).
    → lignes par cellule + bilan par bande."""
    def idx(d):
        return {(round(c["f_dl_hz"] / 1e5), c.get("pci")): c for c in d.get("cells", []) if c.get("confirmed")}
    A, B = idx(a), idx(b)
    rows, bands = [], {}
    for key in sorted(set(A) | set(B)):
        ca, cb = A.get(key), B.get(key)
        c = ca or cb
        op = next((operator_of(x) for x in (c, cb or {}, ca or {}) if x.get("sib1")), UNKNOWN_OP)
        sa, sb = (ca or {}).get("snr_db"), (cb or {}).get("snr_db")
        d = round(sb - sa, 1) if sa is not None and sb is not None else None
        row = dict(f_mhz=key[0] / 10, pci=key[1], band=c.get("band_tag"), operator=op,
                   snr_a=sa, snr_b=sb, delta_db=d, sib1_a=bool((ca or {}).get("sib1")), sib1_b=bool((cb or {}).get("sib1")),
                   seen_a=ca is not None, seen_b=cb is not None)
        rows.append(row)
        g = bands.setdefault(row["band"] or "?", dict(deltas=[], only_a=0, only_b=0, sib1_a=0, sib1_b=0))
        if d is not None:
            g["deltas"].append(d)
        g["only_a"] += ca is not None and cb is None
        g["only_b"] += cb is not None and ca is None
        g["sib1_a"] += row["sib1_a"]
        g["sib1_b"] += row["sib1_b"]
    order = [b[2] for b in lte_rrc.DL_RANGES]
    per_band = []
    for tag in sorted(bands, key=lambda t: order.index(t) if t in order else 99):
        g = bands[tag]
        dl = g.pop("deltas")
        per_band.append(dict(band=tag, mean_delta_db=round(float(np.mean(dl)), 1) if dl else None, n=len(dl), **g))
    return dict(rows=rows, bands=per_band)


UNKNOWN_OP = "opérateur non lu"


def load_of(c):
    """Charge retenue d'une cellule 4G : la mesure au meilleur RSB, puis sur le plus de RB et de sous-trames."""
    ms = c.get("load") or []
    key = lambda m: (m.get("snr_db") or -99, int(str(m.get("rb_used", "0/1")).split("/")[0]), m.get("subframes") or 0)  # noqa: E731
    return max(ms, key=key) if ms else None


def operator_of(c):
    """Opérateur principal d'une cellule (1er PLMN du SIB1) : nom, sinon code MCC-MNC, sinon « non lu »."""
    plmn = ((c.get("sib1") or {}).get("plmn") or [])
    if not plmn:
        return UNKNOWN_OP
    return plmn[0].get("operator") or f"{plmn[0]['mcc']}-{plmn[0]['mnc']}"


def _operator(c):
    op = operator_of(c)
    return None if op == UNKNOWN_OP else op


def enrich(result):
    """Complète une recherche enregistrée : opérateur de chaque cellule, pays et code des PLMN, et contenu
    des SIB décodé depuis les octets gardés (recherches antérieures à pycrate)."""
    with_asn = lte_rrc.pycrate_available()
    for c in result.get("cells", []):
        for p in (c.get("sib1") or {}).get("plmn") or []:
            for k, v in lte_rrc.plmn_info(p.get("mcc"), p.get("mnc", "")).items():
                p.setdefault(k, v)
        c["operator"] = operator_of(c)
        if not with_asn:
            continue
        for s in c.get("si") or []:
            if s.get("hex") and (s.get("message") or {}).get("v") != lte_rrc.SI_DECODE_VERSION:
                s["message"] = lte_rrc.parse_si_full(bytes.fromhex(s["hex"]))
    nr_operators(result)
    nr_low_operators(result)
    nbiot_modes(result)
    return result


def sib_content(c):
    """Contenu de tous les SIB lus d'une cellule, fusionné : {"2": {...}, "5": {...}}."""
    out = {}
    for s in c.get("si") or []:
        out.update((s.get("message") or {}).get("content") or {})
    return out


def announced(result):
    """Ce que les cellules lues annoncent, par opérateur : porteuses 4G (SIB5, avec « trouvée » ou non),
    3G (SIB6), 2G (SIB7), 5G NR (SIB24), 5G NSA (SIB2), alertes. Aucun identifiant de cellule."""
    found = {}
    for c in result.get("cells", []):
        if c.get("confirmed"):
            k = round(c["f_dl_hz"] / 1e5)
            if found.get(k) is None or (c.get("snr_db") or -99) > found[k]:
                found[k] = c.get("snr_db") if c.get("snr_db") is not None else -99
    ops = {}
    for c in result.get("cells", []):
        sc = sib_content(c)
        op = _operator(c)
        if not sc or not op:
            continue
        o = ops.setdefault(op, dict(operator=op, carriers={}, utra={}, geran={}, nr={}, nr_nsa=set(), alerts=set(),
                                    own={}))
        f_own = round(c["f_dl_hz"] / 1e5) / 10
        o["own"][f_own] = (sc.get("3") or {}).get("priority")
        if "2" in sc:
            o["nr_nsa"].add(bool(sc["2"].get("nr_nsa")))
        for x in (sc.get("5") or {}).get("carriers", []):
            if x.get("f_mhz") is not None:
                o["carriers"].setdefault(x["f_mhz"], x)
        for x in (sc.get("6") or {}).get("utra_fdd", []):
            o["utra"].setdefault(x["f_mhz"] or x["uarfcn"], x)
        for x in (sc.get("7") or {}).get("geran", []):
            o["geran"].setdefault(x["f_mhz"] or x["arfcn"], x)
        for x in (sc.get("24") or {}).get("nr", []):
            o["nr"].setdefault(x["f_mhz"], x)
        if "12" in sc:
            o["alerts"].add("FR-Alert (CMAS)")
        if "10" in sc or "11" in sc:
            o["alerts"].add("ETWS")
    out, missing = [], {}
    for op, o in sorted(ops.items()):
        carriers = []
        for f, x in sorted(o["carriers"].items()):
            k = round(f * 10)
            ok = k in found
            carriers.append(dict(f_mhz=f, band=x.get("band"), meas_bw_mhz=x.get("meas_bw_mhz"), priority=x.get("priority"),
                                 found=ok, snr_db=found.get(k) if ok and found.get(k) != -99 else None))
            if not ok and lte_rrc.range_of(f * 1e6):
                m = missing.setdefault(f, dict(f_mhz=f, band=x.get("band"), meas_bw_mhz=x.get("meas_bw_mhz"), operators=[]))
                m["operators"].append(op)
        for f, prio in sorted(o["own"].items()):
            if not any(x["f_mhz"] == f for x in carriers):
                carriers.append(dict(f_mhz=f, band=(lte_rrc.band_of(f * 1e6) or {}).get("band"), meas_bw_mhz=None,
                                     priority=prio, found=True, snr_db=found.get(round(f * 10)), own=True))
        carriers.sort(key=lambda x: x["f_mhz"])
        out.append(dict(operator=op, carriers=carriers,
                        nr_nsa=(True in o["nr_nsa"]) if o["nr_nsa"] else None,
                        utra=sorted(o["utra"].values(), key=lambda x: x.get("f_mhz") or 0),
                        geran=sorted(o["geran"].values(), key=lambda x: x.get("f_mhz") or 0),
                        nr=sorted(o["nr"].values(), key=lambda x: x.get("f_mhz") or 0),
                        alerts=sorted(o["alerts"])))
    return dict(operators=out, missing=sorted(missing.values(), key=lambda x: x["f_mhz"]))


def _site_keys(result):
    """{(opérateur, eNB)} des cellules 4G confirmées dont le SIB1 est lu."""
    out = set()
    for c in result.get("cells", []):
        s1 = c.get("sib1") or {}
        if c.get("confirmed") and not c.get("ghost") and s1.get("enb_id") is not None:
            out.add((operator_of(c), s1["enb_id"]))
    return out


def sites(result, history=()):
    """Cellules 4G regroupées par station de base (eNB = ECI ÷ 256, le reste est le n° de secteur), par
    opérateur : une station porte souvent plusieurs bandes et trois secteurs. history : recherches plus
    anciennes, pour dire dans combien d'entre elles (parmi celles qui ont exploré une de ses bandes) la
    station a été vue. Interface seulement : l'eNB situe l'antenne, il n'est jamais transmis à l'assistant."""
    groups, unassigned = {}, 0
    for c in result.get("cells", []):
        if not c.get("confirmed") or c.get("ghost"):
            continue
        s1 = c.get("sib1") or {}
        if s1.get("enb_id") is None:
            unassigned += 1
            continue
        op = operator_of(c)
        g = groups.setdefault((op, s1["enb_id"]), dict(operator=op, enb_id=s1["enb_id"], tacs=set(), cells=[]))
        if s1.get("tac") is not None:
            g["tacs"].add(s1["tac"])
        loads = [m for m in c.get("load") or [] if m.get("load_pct") is not None]
        best = max(loads, key=lambda m: m.get("snr_db") if m.get("snr_db") is not None else -99) if loads else None
        g["cells"].append(dict(f_mhz=round(c["f_dl_hz"] / 1e5) / 10, band=c.get("band_tag"), pci=c.get("pci"),
                               sector=s1.get("local_cell_id"), snr_db=c.get("snr_db"),
                               load_pct=best and best["load_pct"]))
    hist = [(r, set((r.get("params") or {}).get("bands", [])), _site_keys(r))
            for r in history if r.get("created", 0) < result.get("created", 0) and r.get("id") != result.get("id")]
    out = []
    for (op, enb), g in groups.items():
        g["cells"].sort(key=lambda x: (x["f_mhz"], x["sector"] if x["sector"] is not None else -1))
        bands = sorted({x["band"] for x in g["cells"] if x["band"]})
        snrs = [x["snr_db"] for x in g["cells"] if x["snr_db"] is not None]
        explored = [keys for _, b, keys in hist if b & set(bands)]
        out.append(dict(operator=op, enb_id=enb, tacs=sorted(g["tacs"]), bands=bands, cells=g["cells"],
                        sectors=sorted({x["sector"] for x in g["cells"] if x["sector"] is not None}),
                        best_snr_db=max(snrs) if snrs else None,
                        seen=sum(1 for keys in explored if (op, enb) in keys), of=len(explored)))
    out.sort(key=lambda s: (s["operator"], -(s["best_snr_db"] if s["best_snr_db"] is not None else -99)))
    return dict(sites=out, unassigned=unassigned)


def summary(result):
    """Résumé par opérateur et par bande (pour l'interface et l'assistant)."""
    ops = {}
    for c in result.get("cells", []):
        if not c.get("confirmed"):
            continue
        op = operator_of(c)
        d = ops.setdefault(op, dict(cells=0, carriers=set(), bands=set(), plmns=set()))
        d["cells"] += 1
        d["carriers"].add(round(c["f_dl_hz"] / 1e5) / 10)
        d["bands"].add(c.get("band_tag"))
        for p in (c.get("sib1") or {}).get("plmn") or []:
            d["plmns"].add(f"{p['mcc']}-{p['mnc']}")
    for e in result.get("nr_ssb") or []:      # 5G : opérateur d'après la fréquence (nr_operators)
        if e.get("operator"):
            d = ops.setdefault(e["operator"], dict(cells=0, carriers=set(), bands=set(), plmns=set()))
            d.setdefault("nr", []).append(e["ss_ref_mhz"])
    def get(op):
        return ops.setdefault(op, dict(cells=0, carriers=set(), bands=set(), plmns=set()))
    for car in (result.get("umts") or {}).get("carriers") or []:      # 3G : opérateur lu dans le MIB
        for x in car.get("cells") or []:
            if x.get("operator"):
                get(x["operator"]).setdefault("umts", set()).add(car["f_mhz"])
    for e in result.get("nr_low") or []:                               # 5G sous 3 GHz : opérateur de la 4G hôte
        if e.get("operator"):
            get(e["operator"]).setdefault("nr_low", set()).add(e["ss_ref_mhz"])
    for e in result.get("nbiot") or []:
        if e.get("operator"):
            get(e["operator"]).setdefault("nbiot", set()).add(e["f_mhz"])
    return {k: dict(cells=v["cells"], carriers=sorted(v["carriers"]), bands=sorted(b for b in v["bands"] if b),
                    plmns=sorted(v["plmns"]), nr_ssb=sorted(v.get("nr", [])), umts=sorted(v.get("umts", [])),
                    nr_low=sorted(v.get("nr_low", [])), nbiot=sorted(v.get("nbiot", [])))
            for k, v in sorted(ops.items())}

