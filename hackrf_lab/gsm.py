"""GSM (2G) : présence de cellules d'après leur canal de correction de fréquence (FCCH).

Une cellule GSM émet, sur sa porteuse de balise (BCCH), une salve FCCH : 148 bits nuls en GMSK, soit un
ton pur à +67,708 kHz (1625/24 kHz) de la porteuse, pendant 0,577 ms, aux trames 0, 10, 20, 30 et 40 de
chaque multitrame de 51 trames de 4,615 ms (écarts de 46,15 ms et 50,77 ms). On cherche ce ton intermittent,
revenant avec ce rythme, sur chaque canal du plan de fréquences. Un ton permanent (raie parasite du HackRF,
porteuse non modulée) est écarté, de même qu'une pointe isolée (bruit, OFDM de la 4G).
"""
from __future__ import annotations

import collections

import numpy as np
from scipy import fft as sfft

TONE_HZ = 1625e3 / 24          # 67,708 kHz
FRAME_S = 120e-3 / 26          # 4,615 ms
WIN_S = 0.5e-3                 # fenêtre d'analyse (résolution 2 kHz), un peu plus courte qu'une salve
THRESH_DB = 13.0               # ton au-dessus de la médiane du canal (±90 kHz)

# Canaux descendants (TS 45.005) : (nom, premier ARFCN, dernier ARFCN, fonction ARFCN → MHz)
BANDS = [
    ("E-GSM 900", 975, 1023, lambda n: 935.0 + 0.2 * (n - 1024)),
    ("GSM 900", 1, 124, lambda n: 935.0 + 0.2 * n),
    ("DCS 1800", 512, 885, lambda n: 1805.2 + 0.2 * (n - 512)),
]


def channels(f_lo_hz, f_hi_hz):
    """Canaux GSM (ARFCN, MHz, bande) dont la porteuse tombe dans [f_lo, f_hi]."""
    out = []
    for name, a, b, fn in BANDS:
        for n in range(a, b + 1):
            f = fn(n)
            if f_lo_hz <= f * 1e6 <= f_hi_hz:
                out.append((n, round(f, 1), name))
    return out


FCCH_FRAMES = (0, 10, 20, 30, 40)    # place des salves FCCH dans la multitrame de 51 trames


def _events(idx):
    """Fenêtres au-dessus du seuil → salves (fenêtres consécutives) : [(indice moyen, nombre de fenêtres)]."""
    ev = []
    for j in idx:
        if ev and j - ev[-1][-1] <= 1:
            ev[-1].append(j)
        else:
            ev.append([j])
    return [(float(np.mean(e)), len(e)) for e in ev]


def _rhythm(times, tol_s=0.4e-3):
    """Plus grand nombre de salves compatibles avec une même multitrame FCCH (trames 0, 10, 20, 30, 40
    modulo 51) : on essaie chaque salve comme repère, et chacune des 5 places possibles pour elle."""
    best = 0
    for t0 in times:
        for p in FCCH_FRAMES:
            n = 0
            for t in times:
                k = (t - t0) / FRAME_S
                kr = round(k)
                if abs(k - kr) * FRAME_S <= tol_s and (kr + p) % 51 in FCCH_FRAMES:
                    n += 1
            best = max(best, n)
    return best


def tone_offset(x, fs, f_rel, rate=400e3, bw=10e3):
    """Fréquence exacte du ton FCCH (Hz, relative au centre de capture).

    Toute la capture est ramenée autour de la place attendue du ton (f_rel) et filtrée à ±5 kHz : le ton y
    ressort 20 à 50 fois au-dessus des salves ordinaires de la porteuse. Chaque salve est repérée à
    l'échantillon près par son enveloppe (0,4 à 0,8 ms au-dessus de 6 fois la médiane) ; on ne garde que son
    centre (ton pur) et on mesure la pente de sa phase. La phase n'est pas continue d'une salve à l'autre :
    la précision est limitée par la durée d'une salve (≈ ±60 Hz chacune, ±20 à 60 Hz en moyenne sur 0,5 s,
    mesuré sur de vraies balises). → (fréquence, incertitude de la moyenne en Hz, nombre de salves) ou None."""
    d1 = max(1, int(fs // rate))
    rate = fs / d1
    n = len(x) // d1 * d1
    if n < d1 * 100:
        return None
    # translation puis moyenne par blocs de d1 : x[m·d1 + r]·e^(−jw(m·d1 + r)) = e^(−jw·m·d1) · x·e^(−jw·r),
    # deux petits oscillateurs (d1 et n/d1 valeurs) au lieu d'un de n valeurs
    w = -2 * np.pi * f_rel / fs
    lo_r = np.exp(1j * w * np.arange(d1)).astype(np.complex64)
    z = (np.asarray(x[:n], np.complex64).reshape(-1, d1) * lo_r).mean(axis=1)
    z = z * np.exp(1j * w * d1 * np.arange(len(z)))
    m = max(1, int(rate // bw))
    z = np.convolve(z, np.ones(m) / m, mode="same")
    p = np.abs(z) ** 2
    on = p > 6 * np.median(p)
    edges = np.flatnonzero(np.diff(np.r_[0, on.astype(np.int8), 0]))
    trim = int(0.1e-3 * rate)
    fr = []
    for a, b in zip(edges[0::2], edges[1::2]):
        if not 0.4e-3 <= (b - a) / rate <= 0.8e-3:
            continue
        seg = z[a + trim:b - trim]
        if len(seg) < 8:
            continue
        ph = np.unwrap(np.angle(seg))
        fr.append(np.polyfit(np.arange(len(seg)) / rate, ph, 1)[0] / (2 * np.pi))
    if len(fr) < 2:
        return None
    fr = np.array(fr)
    ok = np.abs(fr - np.median(fr)) < 300            # salve abîmée (voisine, brouillage) : écartée
    if ok.sum() < 2:
        return None
    return f_rel + float(fr[ok].mean()), float(fr[ok].std() / np.sqrt(ok.sum())), int(ok.sum())


def detect_fcch(x, fs, fc, f_lo=None, f_hi=None, ppm=0.0, margin_hz=0.7e6):
    """Cherche les balises GSM dans une capture (IQ complexes, fs, fréquence centrale fc).

    ppm : erreur d'horloge connue du HackRF (le ton est cherché à ±3 kHz autour de sa place corrigée).
    → liste de dicts {arfcn, f_mhz, band, hits, snr_db}."""
    x = np.asarray(x, np.complex64)
    n = int(round(fs * WIN_S))
    hop = n // 2
    if len(x) < 4 * n:
        return []
    lo = fc - fs / 2 + margin_hz if f_lo is None else max(f_lo, fc - fs / 2 + margin_hz)
    hi = fc + fs / 2 - margin_hz if f_hi is None else min(f_hi, fc + fs / 2 - margin_hz)
    chans = channels(lo, hi)
    if not chans:
        return []
    df = fs / n
    win = np.hanning(n).astype(np.float32)
    err = (ppm or 0.0) * 1e-6
    # pour chaque canal : cases du ton (±3 kHz) et cases du canal (±90 kHz, ton exclu)
    plan = []
    for arfcn, f_mhz, band in chans:
        f0 = f_mhz * 1e6 * (1 + err) - fc
        if abs(f0 + TONE_HZ) < 10e3:        # raie de la composante continue du HackRF
            continue
        kt = int(round((f0 + TONE_HZ) / df))
        tone = np.arange(kt - 1, kt + 2) % n
        k0, k1 = int(round((f0 - 90e3) / df)), int(round((f0 + 90e3) / df))
        ref = np.array([k % n for k in range(k0, k1 + 1) if abs(k - kt) > 3])
        plan.append((arfcn, f_mhz, band, tone, ref))
    n_win = (len(x) - n) // hop + 1
    ratios = np.zeros((len(plan), n_win), np.float32)
    # canaux regroupés par nombre de cases du canal : une médiane et un maximum pour tout le groupe
    groups = collections.defaultdict(list)
    for i, (_, _, _, _, ref) in enumerate(plan):
        groups[len(ref)].append(i)
    groups = [(np.array(ii), np.stack([plan[i][3] for i in ii]), np.stack([plan[i][4] for i in ii]))
              for ii in groups.values()]
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop][:n_win]
    for j0 in range(0, n_win, 64):
        j1 = min(n_win, j0 + 64)
        F = sfft.fft(frames[j0:j1] * win, axis=1, workers=-1)      # simple précision
        P = F.real ** 2 + F.imag ** 2
        for ii, tone, ref in groups:
            ratios[ii, j0:j1] = (P[:, tone].max(axis=2) / (np.median(P[:, ref], axis=2) + 1e-20)).T
    out = []
    thr = 10 ** (THRESH_DB / 10)
    for i, (arfcn, f_mhz, band, _, _) in enumerate(plan):
        hit = ratios[i] > thr
        if hit.sum() < 6 or hit.mean() > 0.10:     # trop peu, ou ton (presque) permanent
            continue
        # une salve de 0,577 ms couvre 2 à 3 fenêtres décalées de 0,25 ms ; une pointe de bruit, une seule
        ev = [(j * hop / fs) for j, n_w in _events(np.nonzero(hit)[0]) if n_w >= 2]
        n_ok = _rhythm(ev) if len(ev) >= 3 else 0
        if n_ok < 3:
            continue
        g = dict(arfcn=arfcn, f_mhz=f_mhz, band=band, hits=n_ok,
                 snr_db=round(float(10 * np.log10(np.median(ratios[i][hit]))), 1))
        # horloge de la station : fréquence exacte du ton, rapportée au ton nominal (en ppm, erreur du HackRF
        # comprise ; cells.clock_analysis la compare à la dérive mesurée sur les cellules 4G)
        f_nom = f_mhz * 1e6 + TONE_HZ
        tf = tone_offset(x, fs, f_nom * (1 + err) - fc)
        if tf is not None:
            g["ppm"] = round(((tf[0] + fc) - f_nom) / f_nom * 1e6, 5)
            g["ppm_std"] = round(tf[1] / f_nom * 1e6, 4)
            g["tone_bursts"] = tf[2]
        out.append(g)
    # un même émetteur déborde sur le canal voisin (±200 kHz) : garder le plus fort
    out.sort(key=lambda g: -g["snr_db"])
    kept = []
    for g in out:
        if not any(abs(g["f_mhz"] - k["f_mhz"]) < 0.25 and g["hits"] <= k["hits"] for k in kept):
            kept.append(g)
    return sorted(kept, key=lambda g: g["f_mhz"])


def synth_bcch(fs, seconds, f_off, snr_db=10.0, seed=0, t0_s=0.0123):
    """Signal de test : porteuse de balise GSM (FCCH au rythme réel, bruit à 200 kHz le reste du temps)."""
    rng = np.random.default_rng(seed)
    n = int(fs * seconds)
    t = np.arange(n) / fs
    x = np.zeros(n, np.complex64)
    # bruit coloré de 200 kHz de large pour les autres salves (GMSK grossièrement imitée)
    w = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    k = int(fs / 200e3)
    w = np.convolve(w, np.ones(k) / k, mode="same") * np.sqrt(k)
    x += (w * np.exp(2j * np.pi * f_off * t)).astype(np.complex64)
    burst = int(0.577e-3 * fs)
    frame = 0
    while True:
        start = t0_s + frame * FRAME_S
        if start + 0.577e-3 > seconds:
            break
        if frame % 51 in (0, 10, 20, 30, 40):
            a = int(start * fs)
            x[a:a + burst] = np.exp(2j * np.pi * (f_off + TONE_HZ) * t[a:a + burst])
        frame += 1
    p = np.mean(np.abs(x) ** 2)
    x += (np.sqrt(p / 10 ** (snr_db / 10) / 2) * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)
    return x
