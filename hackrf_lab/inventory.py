"""Inventaire automatique des signaux reçus (balayage en plusieurs passes : hackrf_sweep, ou balayage logiciel
avec le bladeRF).

Pour chaque bande connue : niveau crête, marge au-dessus du bruit, part occupée, activité (part du temps où
ça émet). Liste des émetteurs permanents, avec repérage des artefacts du balayage. Les inventaires sont
enregistrés (captures/inventories/) pour être comparés (jour / nuit, antenne A / B…).
"""
import collections
import json
import subprocess
import time
from pathlib import Path

import numpy as np
from scipy.ndimage import percentile_filter
from scipy.signal import find_peaks

BANDS = [
    (1, 30, "HF / ondes courtes (peu fiable sous 30 MHz)"), (30, 87.5, "VHF basse"), (87.5, 108, "Radio FM"),
    (108, 118, "Balises de navigation aérienne"), (118, 137, "Bande aviation (AM)"), (137, 138, "Satellites météo"),
    (138, 144, "VHF services"), (144, 146, "Radioamateur 2 m"), (146, 174, "VHF services professionnels"),
    (174, 230, "Radio numérique DAB+"), (230, 380, "Militaire / aéronautique"), (380, 400, "TETRA secours (chiffré)"),
    (400, 406, "Radiosondes météo"), (406, 410, "UHF divers"), (410, 430, "TETRA pro / télémétrie"),
    (430, 440, "Radioamateur 70 cm + ISM 433"), (440, 446, "UHF services"), (446, 446.2, "PMR446"),
    (446.2, 470, "UHF services / bipeurs"), (470, 694, "TNT (télévision)"), (694, 790, "4G/5G 700"),
    (790, 862, "4G 800"), (862, 870, "ISM 868 (capteurs, X3D, LoRa)"), (870, 880, "divers"),
    (880, 915, "GSM/4G 900 (montant)"), (915, 925, "divers"), (925, 960, "GSM/4G 900 (antennes-relais)"),
    (960, 1164, "Aéronautique (DME, ADS-B 1090)"), (1164, 1610, "GNSS / satellites"), (1610, 1710, "Satellites"),
    (1710, 1785, "4G 1800 (montant)"), (1785, 1805, "divers"), (1805, 1880, "4G 1800 (antennes-relais)"),
    (1880, 1900, "DECT"), (1900, 1920, "divers"), (1920, 1980, "3G/4G 2100 (montant)"), (1980, 2110, "divers"),
    (2110, 2170, "3G/4G 2100 (antennes-relais)"), (2170, 2400, "divers"),
    (2400, 2483.5, "Wi-Fi / Bluetooth / Zigbee 2,4 GHz"), (2483.5, 2500, "divers"), (2500, 2570, "4G 2600 (montant)"),
    (2570, 2620, "4G 2600 TDD"), (2620, 2690, "4G 2600 (antennes-relais)"), (2690, 3400, "radars / divers"),
    (3400, 3800, "5G 3,5 GHz"), (3800, 5150, "divers"), (5150, 5350, "Wi-Fi 5 GHz (bas)"), (5350, 5470, "divers"),
    (5470, 5725, "Wi-Fi 5 GHz (haut)"), (5725, 5875, "ISM 5,8 GHz"), (5875, 6000, "divers"),
]


def artefact_flags(freqs_hz, bin_hz, widths=None, min_repeat=3, radio="hackrf"):
    """Repère les artefacts du balayage parmi des pics. Renvoie une raison (ou None) par pic.

    Indices exigés ENSEMBLE (une position seule ne suffit pas : une vraie station peut être à 100,0 MHz,
    et les canaux TNT reviennent tous les 40 MHz) :
    - position : les parasites de hackrf_sweep se placent au bord des pas de 20 MHz (à moins de 0,2 MHz
      ou de 0,75 point d'un multiple de 20 MHz) ; à résolution fine (≤ 50 kHz), aussi sur une grille de 2,5 MHz
      (HackRF seulement) ; le balayage du bladeRF a les mêmes pas de 20 MHz, et sa raie DC au milieu de
      chaque pas (…10 MHz) est déjà effacée ;
    - répétition : la même position revient sur au moins `min_repeat` pics ;
    - à résolution fine, finesse : un parasite occupe 1 à 3 points, une vraie émission (FM : ~200 kHz) bien plus.
    """
    mhz = np.asarray(freqs_hz, float) / 1e6
    bin_mhz = bin_hz / 1e6
    fine = bin_hz <= 50e3 and radio == "hackrf"
    widths = np.ones(len(mhz)) if widths is None else np.asarray(widths)
    narrow = (widths <= 3) if fine else np.ones(len(mhz), bool)
    out = [None] * len(mhz)

    def repeated(period, tol, candidates):
        off = mhz % period
        flags = []
        for i, o in enumerate(off):
            if not candidates[i]:
                flags.append(False)
                continue
            d = np.abs(off[candidates] - o)
            d = np.minimum(d, period - d)
            flags.append(int((d < tol).sum()) >= min_repeat)
        return flags

    d20 = np.minimum(mhz % 20, 20 - mhz % 20)
    near_step = (d20 < max(0.2, 0.75 * bin_mhz)) & narrow
    step = repeated(20.0, max(0.02, 0.6 * bin_mhz), near_step)
    if fine:
        d25 = np.minimum(mhz % 2.5, 2.5 - mhz % 2.5)
        grid = repeated(2.5, 0.02, (d25 < 0.02) & narrow)
    else:
        grid = [False] * len(mhz)
    for i, f in enumerate(mhz):
        if step[i]:
            out[i] = f"bord de pas du balayage, position répétée (…{f % 20:.2f} MHz)"
        elif grid[i]:
            out[i] = "grille de 2,5 MHz du balayage (pic étroit, position répétée)"
        elif f < 30 and radio == "hackrf":
            out[i] = "sous 30 MHz (HackRF peu fiable)"
    return out


def peak_widths_bins(margin, idx, drop_db=6):
    """Largeur (en points) de chaque pic : points contigus à moins de drop_db sous son sommet."""
    out = []
    for i in idx:
        lvl = margin[i] - drop_db
        a = i
        while a > 0 and margin[a - 1] > lvl:
            a -= 1
        b = i
        while b < len(margin) - 1 and margin[b + 1] > lvl:
            b += 1
        out.append(b - a + 1)
    return out


def parse_sweep(lines):
    """Lignes texte de hackrf_sweep -n → (fréquences, matrice [balayages × points] en dB, largeur de point)."""
    rows, order = collections.defaultdict(list), []
    for line in lines:
        p = line.split(",")
        if len(p) < 7:
            continue
        k = p[0] + p[1]
        if k not in rows:
            order.append(k)
        try:
            rows[k].append((float(p[2]), float(p[4]), [float(x) for x in p[6:]]))
        except ValueError:
            continue
    sweeps = []
    for k in order:
        rs = sorted(rows[k])
        f = np.concatenate([lo + (np.arange(len(v)) + 0.5) * bw for lo, bw, v in rs])
        d = np.concatenate([v for _, _, v in rs])
        sweeps.append((f, d))
    if not sweeps:
        raise ValueError("aucune donnée de balayage")
    sizes = [len(f) for f, _ in sweeps]
    n = max(set(sizes), key=sizes.count)  # on écarte les balayages incomplets
    sweeps = [(f, d) for f, d in sweeps if len(f) == n]
    bin_hz = float(rows[order[0]][0][1])
    return sweeps[0][0], np.array([d for _, d in sweeps]), bin_hz


def analyse(F, D, bin_hz, radio="hackrf"):
    med, hold = np.median(D, 0), D.max(0)
    floor = percentile_filter(med, 20, size=101)
    duty = (D > floor + 8).mean(0)
    bands = []
    for a, b, name in BANDS:
        w = (F >= a * 1e6) & (F < b * 1e6)
        if not w.any():
            continue
        marg = hold[w] - floor[w]
        bands.append(dict(f0=a, f1=b, name=name, peak_db=round(float(hold[w].max()), 1),
                          margin_db=round(float(marg.max()), 1), occupied_pct=round(float((marg > 10).mean() * 100), 1),
                          activity_pct=round(float(duty[w].max() * 100))))
    pk, _ = find_peaks(med - floor, height=15, distance=6)
    flags = artefact_flags(F[pk], bin_hz, peak_widths_bins(med - floor, pk), radio=radio)
    carriers = [dict(f_mhz=round(F[i] / 1e6, 3), above_floor_db=round(float(med[i] - floor[i]), 1),
                     activity_pct=round(float(duty[i] * 100)), artefact=fl) for i, fl in zip(pk, flags)]
    return dict(noise_floor_db=round(float(np.median(floor)), 1), bands=bands,
                active_bands=sum(1 for b in bands if b["margin_db"] >= 10), carriers=carriers)


def run(f0=1, f1=6000, bin_hz=500000, lna=24, vga=20, amp=False, sweeps=25, note="", outdir=None, timeout=180,
        radio="hackrf", gain=30):
    t = time.time()
    if radio == "bladerf":
        from . import bladerf_sweep
        F, D, bw = bladerf_sweep.run(f0 * 1e6, f1 * 1e6, bin_hz, gain, int(sweeps))
        m = (F >= f0 * 1e6) & (F <= f1 * 1e6)
        F, D = F[m], D[:, m]
        gains = dict(gain=gain)
    else:
        F, D, bw = _hackrf_sweep(f0, f1, bin_hz, lna, vga, amp, sweeps, timeout)
        gains = dict(lna=lna, vga=vga, amp=amp)
    res = analyse(F, D, bw, radio)
    res.update(id=time.strftime("%Y%m%d-%H%M%S"), created=time.time(), duration_s=round(time.time() - t, 1),
               params=dict(f0=f0, f1=f1, bin_hz=bin_hz, radio=radio, **gains, sweeps=len(D)), note=note)
    if outdir:
        Path(outdir).mkdir(parents=True, exist_ok=True)
        (Path(outdir) / f"{res['id']}.json").write_text(json.dumps(res, ensure_ascii=False))
    return res


def _hackrf_sweep(f0, f1, bin_hz, lna, vga, amp, sweeps, timeout):
    cmd = ["hackrf_sweep", "-f", f"{int(f0)}:{int(f1)}", "-w", str(int(bin_hz)), "-l", str(int(lna) // 8 * 8),
           "-g", str(int(vga) // 2 * 2), "-a", "1" if amp else "0", "-N", str(int(sweeps)), "-n"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0 and not r.stdout:
        raise RuntimeError("hackrf_sweep : " + (r.stderr.strip().splitlines() or ["échec"])[-1])
    return parse_sweep(r.stdout.splitlines())


def compare(a, b):
    """Écart bande par bande entre deux inventaires (b − a)."""
    ia = {(x["f0"], x["f1"]): x for x in a["bands"]}
    out = []
    for x in b["bands"]:
        y = ia.get((x["f0"], x["f1"]))
        if y:
            out.append(dict(f0=x["f0"], f1=x["f1"], name=x["name"], d_margin_db=round(x["margin_db"] - y["margin_db"], 1),
                            d_occupied_pct=round(x["occupied_pct"] - y["occupied_pct"], 1),
                            d_activity_pct=x["activity_pct"] - y["activity_pct"]))
    return out
