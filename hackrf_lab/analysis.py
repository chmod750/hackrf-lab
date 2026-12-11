"""Analyse hors ligne d'une capture IQ."""
import base64
import io
import threading
import wave
import zipfile

import numpy as np
from scipy import fft as sfft

from . import adsb, calib, dissect, lora, lorawan, lte, lte_rrc, tetra, zigbee, zigbee_sec
from .dsp import Channel, Demodulator, psd_db

MAX_ANALYZE = 40_000_000  # échantillons d'entrée max pour une analyse détaillée
MAX_LORA = 400_000_000  # LoRa : lu par blocs de 8 s (recouvrement 2 s)
MAX_LTE_S = 1.5  # LTE : 0,3 s pour les cellules (MIB, SIB1), jusqu'à 1,5 s pour les autres SIB
MAX_TETRA_S = 3.0  # TETRA : 3 s suffisent (plusieurs salves de synchronisation par seconde)
MAX_ADSB = 400_000_000  # ADS-B : on décode beaucoup plus long (≈ 100 s à 4 MHz) ; seuls les graphiques sont limités
CHUNK = 2_000_000
MAX_RUNS = 300_000  # plages haut/bas examinées au plus par decode_pulses (au-delà : du bruit, pas un code)


class Cancelled(Exception):
    """Analyse arrêtée à la demande (bouton Arrêter, ou nouvelle analyse lancée)."""


class _Guarded:
    """Enveloppe du magasin de captures : chaque lecture vérifie d'abord si l'analyse a été arrêtée.
    Toutes les étapes longues (Zigbee, LoRa, ADS-B, spectrogramme, extraction) lisent par blocs."""

    def __init__(self, store, cancel):
        self._store, self._cancel = store, cancel

    def check(self):
        if self._cancel.is_set():
            raise Cancelled("Analyse arrêtée")

    def read(self, *a, **k):
        self.check()
        return self._store.read(*a, **k)

    def __getattr__(self, name):
        return getattr(self._store, name)


def _range(meta, t0, t1):
    sr, n = meta["sr"], meta["samples"]
    s0 = int(max(0, (t0 or 0) * sr))
    s1 = int(min(n, (t1 if t1 is not None else n / sr) * sr))
    if s1 <= s0:
        s0, s1 = 0, n
    return s0, s1


# ---------------------------------------------------------------- vue d'ensemble
def _frames_power(x, nfft):
    """Puissance (linéaire, normalisée dBFS) de chaque fenêtre FFT de x : tableau (n, nfft)."""
    n = max(1, len(x) // nfft)
    if len(x) < nfft:
        x = np.pad(x, (0, nfft - len(x)))
    w = _window(nfft)
    # complexe 64 bits ; tous les cœurs pour les grands blocs (pour les petits, coordonner les fils coûte plus)
    f = sfft.fft(x[: n * nfft].reshape(n, nfft) * w, axis=1, workers=-1 if n * nfft >= 1 << 18 else 1)
    p = f.real ** 2 + f.imag ** 2
    return np.fft.fftshift(p, axes=1) / (w.sum() ** 2)


_WIN = {}


def _window(nfft):
    if nfft not in _WIN:
        from scipy.signal import windows
        _WIN[nfft] = windows.blackmanharris(nfft).astype(np.float32)
    return _WIN[nfft]


MAX_FFT_PER_ROW = 512


def spectro_db(store, meta, t0=None, t1=None, nfft=1024, rows=500, agg="mean"):
    """Spectrogramme en dBFS : tableau (rows, nfft), plus les bornes en échantillons.

    Chaque ligne couvre une tranche de temps ; on calcule toutes les fenêtres FFT de la tranche
    (jusqu'à MAX_FFT_PER_ROW, au-delà on en prélève autant, réparties régulièrement).
    agg = "mean" (moyenne : niveau typique) ou "max" (crête : aucune salve brève ne passe inaperçue).
    """
    s0, s1 = _range(meta, t0, t1)
    total = s1 - s0
    nfft = int(min(nfft, max(64, total)))
    rows = int(max(1, min(rows, total // nfft)))
    seg = total / rows
    # assez de fenêtres pour couvrir toute la tranche (elles se chevauchent si besoin), dans la limite fixée
    k = int(max(1, min(MAX_FFT_PER_ROW, np.ceil(seg / nfft))))
    out = np.empty((rows, nfft), np.float32)
    for r in range(rows):
        start = s0 + int(r * seg)
        span = max(nfft, int(min(seg, s1 - start)))  # jamais plus court qu'une fenêtre : décalages toujours ≥ 0
        offs = (np.arange(k) * ((span - nfft) / max(k - 1, 1))).astype(np.int64) if k > 1 else np.zeros(1, np.int64)
        if k * nfft >= seg * 0.9:  # tranche entièrement couverte : une seule lecture
            block = store.read(meta, start, span)
            x = np.concatenate([block[o:o + nfft] for o in offs])
        else:  # sinon on prélève k fenêtres réparties dans la tranche
            x = np.concatenate([store.read(meta, start + o, nfft) for o in offs])
        pw = _frames_power(x, nfft)
        v = pw.max(axis=0) if agg == "max" else pw.mean(axis=0)
        out[r] = 10 * np.log10(v + 1e-20)
    return out, s0, s1


def coverage(meta, t0=None, t1=None, nfft=1024, rows=500):
    s0, s1 = _range(meta, t0, t1)
    total = s1 - s0
    nfft = int(min(nfft, max(64, total)))
    rows = int(max(1, min(rows, total // nfft)))
    seg = total / rows
    k = int(max(1, min(MAX_FFT_PER_ROW, np.ceil(seg / nfft))))
    return min(1.0, k * nfft / seg)


def activity(store, meta, t0=None, t1=None, margin_db=12, max_regions=40):
    """Repère les zones (temps × fréquence) où un signal dépasse le bruit de fond."""
    sr, fc = meta["sr"], meta["fc"]
    s0_, s1_ = _range(meta, t0, t1)
    rows = int(np.clip((s1_ - s0_) / sr / 0.005, 400, 4000))  # résolution ≈ 5 ms, quelle que soit la durée
    out, s0, s1 = spectro_db(store, meta, t0, t1, nfft=512, rows=rows)
    rows, nfft = out.shape
    dt = (s1 - s0) / sr / rows
    floor = np.median(out, axis=0)  # bruit de fond propre à chaque fréquence
    hot = out > (floor + margin_db)
    c, w = nfft // 2, max(1, nfft // 256)
    hot[:, c - w : c + w + 1] = False  # pic DC
    # on ignore les fréquences actives en permanence (porteuses continues, signalées à part)
    continuous = hot.mean(axis=0) > 0.9
    hot[:, continuous] = False
    active_rows = hot.any(axis=1)
    # on comble les trous < 30 ms : les paquets répétés d'un même appui forment une seule région
    gap = max(1, int(0.03 / dt))
    idx = np.flatnonzero(active_rows)
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= gap:
            active_rows[a:b] = True
    regions, r = [], 0
    while r < rows:
        if not active_rows[r]:
            r += 1
            continue
        r0 = r
        while r < rows and active_rows[r]:
            r += 1
        cols = np.flatnonzero(hot[r0:r].any(axis=0))
        sub = out[r0:r, cols]
        regions.append(dict(  # une ligne de marge de chaque côté pour ne pas rogner la salve
            t0=round(max(s0 / sr, s0 / sr + (r0 - 1) * dt), 5), t1=round(min(s1 / sr, s0 / sr + (r + 1) * dt), 5),
            f_low_hz=round(fc + (cols.min() - nfft / 2) * sr / nfft),
            f_high_hz=round(fc + (cols.max() + 1 - nfft / 2) * sr / nfft),
            f_peak_hz=round(fc + (cols[np.argmax(sub.max(axis=0))] - nfft / 2 + 0.5) * sr / nfft),
            # centre pondéré par la puissance (au-dessus du bruit) : pour une FSK, le milieu des deux tons
            f_center_hz=round(fc + (float(np.average(cols, weights=np.maximum(0, 10 ** (sub.max(axis=0) / 10) - 10 ** (floor[cols] / 10)) + 1e-30)) - nfft / 2 + 0.5) * sr / nfft),
            peak_db=round(float(sub.max()), 1),
            above_floor_db=round(float((sub - floor[cols]).max()), 1),
        ))
    regions.sort(key=lambda g: -g["above_floor_db"])
    cont = [dict(f_hz=round(fc + (i - nfft / 2 + 0.5) * sr / nfft), level_db=round(float(np.median(out[:, i])), 1))
            for i in np.flatnonzero(continuous)]
    return dict(
        t0=s0 / sr, t1=s1 / sr, resolution_hz=sr / nfft, time_step_s=dt,
        noise_floor_db=round(float(np.median(floor)), 1),
        n_regions=len(regions), regions=sorted(regions[:max_regions], key=lambda g: g["t0"]),
        continuous_carriers=cont[:20],
    )


def overview(store, meta, t0=None, t1=None, nfft=1024, rows=500, agg="mean"):
    sr = meta["sr"]
    out, s0, s1 = spectro_db(store, meta, t0, t1, nfft, rows, agg)
    rows, nfft = out.shape
    total = s1 - s0
    lin = 10 ** (out / 10)
    avg = 10 * np.log10(lin.mean(axis=0) + 1e-20)
    mx = out.max(axis=0)
    # recherche du pic en ignorant le « pic DC » du HackRF au centre
    nodc = avg.copy()
    c, w = nfft // 2, max(2, nfft // 256)
    nodc[c - w : c + w + 1] = nodc.min()
    lo = float(np.percentile(out, 5))
    hi = float(out.max())
    q = np.clip((out - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)

    # statistiques de niveau sur tout le fichier (64 extraits répartis) : saturation = gain trop fort
    n_chunks, chunk = 64, 32768
    if total <= n_chunks * chunk:
        parts = [store.read(meta, s0, total)]
    else:
        pos = s0 + (np.arange(n_chunks) * ((total - chunk) / (n_chunks - 1))).astype(np.int64)
        parts = [store.read(meta, p, chunk) for p in pos]
    sample = np.concatenate(parts) if parts else np.zeros(0, np.complex64)
    peak = np.maximum(np.abs(sample.real), np.abs(sample.imag))
    clip = float(np.mean(peak > 0.98)) * 100 if len(sample) else 0.0
    rms = float(10 * np.log10(np.mean(np.abs(sample) ** 2) + 1e-20)) if len(sample) else -120
    # saturation pendant les salves : plus parlant quand le signal n'est présent que par moments
    strong = np.abs(sample) > 0.3
    clip_burst = float(np.mean(peak[strong] > 0.98)) * 100 if strong.sum() > 100 else 0.0

    return dict(
        t0=s0 / sr, t1=s1 / sr, fc=meta["fc"], sr=sr, nfft=nfft, rows=rows, agg=agg,
        row_ms=round((s1 - s0) / sr / rows * 1e3, 3), coverage_pct=round(coverage(meta, t0, t1, nfft, rows) * 100, 1),
        lo=lo, hi=hi, data=base64.b64encode(q.tobytes()).decode(),
        avg=np.round(avg, 2).tolist(), max=np.round(mx, 2).tolist(),
        stats=dict(clip_pct=round(clip, 3), clip_burst_pct=round(clip_burst, 1), rms_dbfs=round(rms, 1),
                   noise_floor_db=round(float(np.median(avg)), 1),
                   peak_db=round(float(nodc.max()), 1),
                   peak_offset_hz=float((np.argmax(nodc) - nfft / 2) * sr / nfft)),
    )


# ---------------------------------------------------------------- extraction de canal
def extract(store, meta, s0, s1, f_off, bw):
    sr = meta["sr"]
    if s1 - s0 > MAX_ANALYZE:
        s1 = s0 + MAX_ANALYZE
    if not bw or bw >= sr * 0.9:
        ch = Channel(sr, f_off, sr, sr)  # pas de filtrage
    else:
        ch = Channel(sr, f_off, bw / 2, bw * 2.5)
    parts = []
    for p in range(s0, s1, CHUNK):
        parts.append(ch(store.read(meta, p, min(CHUNK, s1 - p))))
    y = np.concatenate(parts) if parts else np.zeros(0, np.complex64)
    return y, ch.rate, s1


def _minmax(v, npts):
    n = len(v)
    if n <= npts * 2:
        return v.tolist(), v.tolist()
    b = n // npts
    m = v[: b * npts].reshape(npts, b)
    return m.min(axis=1).tolist(), m.max(axis=1).tolist()


def _runs(b):
    """Tableau booléen -> liste (niveau, longueur) des plages consécutives."""
    if len(b) == 0:
        return []
    idx = np.flatnonzero(np.diff(b.astype(np.int8))) + 1
    starts = np.concatenate(([0], idx))
    lens = np.diff(np.concatenate((starts, [len(b)])))
    return list(zip(b[starts].tolist(), lens.tolist(), starts.tolist()))


def _clusters(values, tol=0.35):
    """Regroupe des durées proches (1D) : utile pour trouver « court » et « long »."""
    if not values:
        return []
    v = sorted(values)
    groups, tot = [[v[0]]], v[0]  # somme du groupe courant : moyenne en O(1) (sinon O(n²) sur du bruit)
    for x in v[1:]:
        if x > tot / len(groups[-1]) * (1 + tol):
            groups.append([x])
            tot = x
        else:
            groups[-1].append(x)
            tot += x
    total = len(v)
    # on ignore les groupes très minoritaires (bruit), sauf s'il n'y a qu'eux
    keep = [g for g in groups if len(g) >= max(2, total * 0.04)] or groups
    return [dict(us=round(float(np.median(g)), 1), count=len(g)) for g in keep]


def _nearest(x, clusters):
    return int(np.argmin([abs(x - c["us"]) for c in clusters]))


def _bits_to_hex(bits):
    if not bits:
        return ""
    pad = bits + "0" * (-len(bits) % 4)
    return "".join(f"{int(pad[i:i+4], 2):X}" for i in range(0, len(pad), 4))


def _gap_limit(lows, highs):
    """Durée de silence au-delà de laquelle on considère qu'un nouveau paquet commence.

    On cherche un « saut » net (×3) dans les durées de silence triées : les silences
    entre bits sont regroupés, les pauses entre répétitions sont bien plus longues.
    """
    floor = max(2.5 * float(np.percentile(highs, 95)), 500.0)
    v = np.unique(np.round(np.array([x for x in lows if x > floor]) if lows else np.zeros(0), -1))
    v = np.concatenate(([floor], v))
    for a, b in zip(v[:-1], v[1:]):
        if b >= 3 * a and b >= 2000:
            return float(np.sqrt(a * b))
    return 20000.0


def otsu_threshold(env):
    """Seuil optimal entre « bruit » et « signal » (méthode d'Otsu sur l'enveloppe en dB)."""
    l = 20 * np.log10(env + 1e-9)
    hist, edges = np.histogram(l, bins=256)
    centers = (edges[:-1] + edges[1:]) / 2
    w = np.cumsum(hist).astype(float)
    m = np.cumsum(hist * centers)
    wt, mt = w[-1], m[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mt * w / wt - m) ** 2 / (w * (wt - w))
    between[~np.isfinite(between)] = 0
    i = int(np.argmax(between))
    t = centers[i]
    lo = l[l <= t].mean() if (l <= t).any() else t
    hi = l[l > t].mean() if (l > t).any() else t
    return float(10 ** (t / 20)), float(hi - lo), float(10 ** (lo / 20)), float(10 ** (hi / 20))


def decode_pulses(b, rate, min_us=0, check=None):
    """Mesure les impulsions d'un signal binaire et tente des décodages classiques.
    Au-delà de MAX_RUNS plages (bruit qui scintille autour du seuil, Wi-Fi…), seul le début est examiné."""
    us = 1e6 / rate
    runs = _runs(b)
    runs_total = len(runs)
    if runs_total > MAX_RUNS:
        runs = runs[:MAX_RUNS]
    if check:
        check()
    # anti-rebond : on fusionne les plages trop courtes avec leurs voisines
    min_len = max(2, int(min_us / us)) if min_us else 2
    merged = []
    for lvl, n, st in runs:
        if merged and (n < min_len or merged[-1][0] == lvl):
            pl, pn, ps = merged[-1]
            merged[-1] = (pl, pn + n, ps)
        else:
            merged.append((lvl, n, st))
    runs = [(l, n * us, s * us) for l, n, s in merged]
    highs = [d for l, d, _ in runs if l]
    if not highs:
        return dict(pulses=0, packets=[], high_clusters=[], low_clusters=[], unit_us=None)
    if check:
        check()

    # les plages aux bords sont tronquées par la sélection : on les ignore
    gap_limit = _gap_limit([d for l, d, _ in runs[1:-1] if not l], highs)

    packets, cur = [], None
    for lvl, d, st in runs:
        if lvl:
            if cur is None:
                cur = dict(start_us=st, items=[])
            cur["items"].append(["H", d])
        elif cur is not None:
            if d > gap_limit:
                cur["end_us"] = st
                packets.append(cur)
                cur = None
            else:
                cur["items"].append(["L", d])
    if cur is not None:
        cur["end_us"] = runs[-1][2] + runs[-1][1]
        packets.append(cur)

    all_h = [d for p in packets for k, d in p["items"] if k == "H"]
    all_l = [d for p in packets for k, d in p["items"] if k == "L"]
    hc, lc = _clusters(all_h), _clusters(all_l)
    unit = min([c["us"] for c in hc + lc]) if hc + lc else None

    out_packets = []
    for p in packets:
        items = p["items"]
        h = [d for k, d in items if k == "H"]
        lows = [d for k, d in items if k == "L"]
        res = dict(start_ms=round(p["start_us"] / 1000, 3),
                   dur_ms=round((p["end_us"] - p["start_us"]) / 1000, 3),
                   n_pulses=len(h), decodes={})
        if len(hc) >= 2:  # largeur d'impulsion (PWM) : longue = 1
            long_i = int(np.argmax([c["us"] for c in hc]))
            bits = "".join("1" if _nearest(d, hc) == long_i else "0" for d in h)
            res["decodes"]["PWM"] = dict(bits=bits, hex=_bits_to_hex(bits))
        if len(hc) == 1 and len(lc) >= 2:  # position d'impulsion (PPM) : grand silence = 1
            long_i = int(np.argmax([c["us"] for c in lc]))
            bits = "".join("1" if _nearest(d, lc) == long_i else "0" for d in lows)
            res["decodes"]["PPM"] = dict(bits=bits, hex=_bits_to_hex(bits))
        if unit:
            sym, n_sym = [], 0
            for k, d in items:  # 2048 bits au plus : inutile de construire le reste
                c = min(max(1, int(round(d / unit))), 2048 - n_sym)
                sym.append(("1" if k == "H" else "0") * c)
                n_sym += c
                if n_sym >= 2048:
                    break
            sym = "".join(sym)
            res["decodes"]["NRZ"] = dict(bits=sym, hex=_bits_to_hex(sym))
        res["raw"] = [[k, round(d, 1)] for k, d in items[:400]]
        out_packets.append(res)

    # repérer les paquets identiques (une télécommande répète souvent son code)
    seen = {}
    for p in out_packets:
        key = next(iter(p["decodes"].values()), {}).get("bits", "")
        seen[key] = seen.get(key, 0) + 1
    for p in out_packets:
        key = next(iter(p["decodes"].values()), {}).get("bits", "")
        p["repeats"] = seen.get(key, 1)

    return dict(pulses=len(all_h), packets=out_packets[:100], n_packets=len(out_packets),
                high_clusters=hc, low_clusters=lc, unit_us=unit,
                gap_limit_us=round(gap_limit, 1),
                runs_truncated=runs_total > MAX_RUNS, runs_total=runs_total,
                runs_end_ms=round((runs[-1][2] + runs[-1][1]) / 1000, 3) if runs_total > MAX_RUNS else None)


def zigbee_scan(store, meta, s0, s1, centers):
    """Décode les trames Zigbee sur chaque canal, par blocs qui se chevauchent."""
    sr, fc = meta["sr"], meta["fc"]
    step, overlap = int(0.2 * sr), int(0.01 * sr)  # 200 ms + 10 ms (> trame la plus longue : 4,3 ms)
    acc = {f: dict(frames=[], bursts=0, failed=0) for f in centers}
    for start in range(s0, s1, step):   # une lecture et une FFT par bloc, partagées par tous les canaux
        x = store.read(meta, start, min(step + overlap, s1 - start))
        if len(x) < 1000:
            continue
        chan = zigbee.Channelizer(x, sr)
        limit = (start + step) / sr * 1e3
        for f in centers:
            r = zigbee.decode(x, sr, f - fc, t0_s=start / sr, chan=chan)
            a = acc[f]
            a["frames"] += [fr for fr in r["frames"] if fr["t_ms"] < limit]
            a["bursts"] += r["bursts"]
            a["failed"] += r["failed"]
    out = [dict(channel=zigbee.channel_of(f), freq_hz=f, bursts=acc[f]["bursts"], failed=acc[f]["failed"],
                frames=acc[f]["frames"], fcs_ok=sum(fr["fcs_ok"] for fr in acc[f]["frames"])) for f in centers]
    # déchiffrement de la couche réseau si la clé du réseau est disponible (.env : ZIGBEE_NETWORK_KEY)
    dec = zigbee_sec.Decryptor()
    if dec:
        for c in out:
            for fr in sorted(c["frames"], key=lambda x: x["t_ms"]):
                if fr["fcs_ok"]:
                    app = dec.frame(bytes.fromhex(fr["psdu_hex"].replace(" ", "")))
                    if app:
                        fr["app"] = app
        # noms des appareils (connus seulement après avoir vu leur adresse IEEE)
        for c in out:
            for fr in c["frames"]:
                if fr.get("app"):
                    fr["app"]["src_name"] = dec.name_of(fr["app"]["nwk_src"])
                    fr["app"]["dst_name"] = dec.name_of(fr["app"]["nwk_dst"])
        for c in out:
            c["decrypt"] = dict(enabled=True, ok=dec.ok, failed=dec.fail)
    else:
        for c in out:
            c["decrypt"] = dict(enabled=False)
    # dissection champ par champ (noms des appareils connus par leur adresse réseau)
    names = {}
    for c in out:
        for fr in c["frames"]:
            a = fr.get("app") or {}
            if a.get("src_name") and a.get("nwk_src"):
                names[int(a["nwk_src"], 16)] = a["src_name"]
    for c in out:
        for fr in c["frames"]:
            fr["dissect"] = dissect.zigbee(bytes.fromhex(fr["psdu_hex"].replace(" ", "")), fr["fcs_ok"], fr.get("app"), names)
    return out


def lora_scan(store, meta, s0, s1, sel=None):
    """Salves LoRa : amas d'activité (spectrogramme) → identification + décodage + en-tête LoRaWAN.
    sel = (f_off, bw) : ne garde que les amas dans cette bande. Lecture par blocs de 8 s (recouvrement 1 s)."""
    sr = meta["sr"]
    blk, ov = int(8 * sr), int(1 * sr)
    found, n_cand = [], 0
    a = s0
    while a < s1:
        n = min(blk + ov, s1 - a)
        x = store.read(meta, a, n)
        for c in lora.find_candidates(x, sr):
            if sel and abs(c["f"] - sel[0]) > sel[1] / 2 + 50e3:
                continue
            if not lora.plausible(c):
                continue
            n_cand += 1
            r = lora.identify_candidate(x, sr, c)
            if not r:
                continue
            r["t_s"] = round(a / sr + r["t_start_s"], 4)
            if any(abs(r["t_s"] - o["t_s"]) < 0.05 and abs(r["f_hz"] - o["f_hz"]) < 30e3 for o in found):
                continue
            r["f_mhz"] = round((meta["fc"] + r["f_hz"]) / 1e6, 4)
            r["peak_db"] = c["peak_db"]
            r.pop("symbols", None)
            r.pop("others", None)
            pk = r.get("packet") or {}
            if pk.get("payload") and r.get("sync") == 0x34:
                lw = lorawan.parse(bytes.fromhex(pk["payload"]))
                r["lorawan"] = lw
                r["lorawan_text"] = lorawan.summary(lw)
            r["dissect"] = dissect.lora(pk, r.get("sync") if r.get("frame_valid") else None, r.get("sync_name", ""))
            found.append(r)
        if a + n >= s1:
            break
        a += blk
    found = lora.dedup(found)
    found.sort(key=lambda r: r["t_s"])
    by = {}
    for r in found:
        k = f"0x{r['sync']:02X} ({r['sync_name']})" if r.get("frame_valid") else "non confirmée"
        by[k] = by.get(k, 0) + 1
    return dict(bursts=found, n=len(found), by_sync=by, candidates=n_cand,
                n_header_ok=sum(1 for r in found if (r.get("packet") or {}).get("header_ok")),
                n_crc_ok=sum(1 for r in found if (r.get("packet") or {}).get("crc_ok")))


LORA_BANDS = [(433.05e6, 434.79e6), (863e6, 870e6), (902e6, 928e6)]  # bandes ISM où l'on trouve du LoRa


def _band(meta, f_off, bw):
    """Bande examinée (Hz absolus) : la sélection si elle existe, sinon toute la capture."""
    fc, sr = meta["fc"], meta["sr"]
    return (fc + f_off - bw / 2, fc + f_off + bw / 2) if bw else (fc - sr / 2, fc + sr / 2)


def _run_lora(store, meta, s0, s1, f_off, bw):
    s1_lo = min(s1, s0 + MAX_LORA)
    lo = lora_scan(store, meta, s0, s1_lo, (f_off, bw) if bw else None)
    lo["truncated"] = s1_lo < s1
    if lo["bursts"]:   # graphiques : la première salve
        f_off, bw = lo["bursts"][0]["f_hz"], min(meta["sr"], 2.5 * lo["bursts"][0]["bw"])
    elif not bw:
        bw = min(meta["sr"], 500e3)
    return lo, f_off, bw


def lte_overlaps(f_lo, f_hi):
    return any(f_hi >= a * 1e6 and f_lo <= b * 1e6 for a, b, tag, _ in lte_rrc.DL_RANGES if tag != "n78")


def _run_lte(store, meta, s0, s1, f_off, bw):
    sr, fc = meta["sr"], meta["fc"]
    if sr < 1.92e6:
        raise ValueError("LTE : il faut une capture échantillonnée à 2 MHz ou plus (signaux de synchro de 1,08 MHz).")
    n = min(s1 - s0, int(MAX_LTE_S * sr))
    x = store.read(meta, s0, n)
    f_lo, f_hi = (fc + f_off - bw / 2, fc + f_off + bw / 2) if bw else (None, None)
    hint = calib.residual_ppm(store.root, meta)
    head = x[:int(0.3 * sr)]
    res = lte.scan(head, sr, fc, f_lo=f_lo, f_hi=f_hi, ppm=hint, x_full=x)
    if hint is not None and not any(c.get("confirmed") for c in res["cells"]):
        res = lte.scan(head, sr, fc, f_lo=f_lo, f_hi=f_hi, x_full=x)
    res["truncated"] = n < s1 - s0
    for c in res["cells"]:
        if c.get("sib1") and c.get("_sync") and len(x) > 0.35 * sr:
            try:
                c["si"] = lte.read_si(x, sr, c)
            except Exception as e:  # noqa: BLE001 — une lecture ratée n'empêche pas l'affichage des cellules
                c["si_error"] = f"{type(e).__name__}: {e}"
        c.pop("sib1_tries", None)
        c.pop("_sync", None)
    res["n_confirmed"] = sum(1 for c in res["cells"] if c.get("confirmed"))
    first = next((c for c in res["cells"] if c.get("confirmed")), None)
    if first:
        f_off = first["f_dl_hz"] - fc
        bw = min(sr, (first["mib"]["bw_mhz"] * 0.9e6) or 1.4e6)
    elif not bw:
        bw = min(sr, 1.4e6)
    return res, f_off, bw


def tetra_overlaps(f_lo, f_hi):
    return any(f_hi >= a and f_lo <= b for a, b in tetra.BANDS)


def _run_tetra(store, meta, s0, s1, f_off, bw):
    sr, fc = meta["sr"], meta["fc"]
    n = min(s1 - s0, int(MAX_TETRA_S * sr))
    x = store.read(meta, s0, n)
    f_lo, f_hi = (fc + f_off - bw / 2, fc + f_off + bw / 2) if bw else (None, None)
    res = tetra.scan(x, sr, fc, f_lo, f_hi)
    res["truncated"] = n < s1 - s0
    if res["carriers"]:
        f_off, bw = res["carriers"][0]["f_hz"] - fc, tetra.CH_BW
    elif not bw:
        bw = min(sr, tetra.CH_BW)
    return res, f_off, bw


def _adsb_check(meta):
    fc, sr = meta["fc"], meta["sr"]
    if sr < 2e6:
        raise ValueError("ADS-B : il faut une capture échantillonnée à 2 MHz ou plus (impulsions de 0,5 µs).")
    f_ab = adsb.FREQ - fc
    if abs(f_ab) > sr / 2 - 0.8e6 and not (sr < 3e6 and abs(f_ab) < 1e3):
        raise ValueError(f"1090 MHz n'est pas dans la bande de cette capture ({(fc - sr / 2) / 1e6:.1f}–{(fc + sr / 2) / 1e6:.1f} MHz), "
                         "ou trop près du bord.")
    return f_ab


def _run_adsb(store, meta, s0, s1):
    sr = meta["sr"]
    f_ab = _adsb_check(meta)
    s1_ab = min(s1, s0 + MAX_ADSB)
    ab = adsb.scan(lambda a, n: store.read(meta, a, n), sr, s0, s1_ab, f_ab)
    for m in ab["messages"]:
        m["dissect"] = dissect.adsb_msg(bytes.fromhex(m["hex"]))
    ab["truncated"] = s1_ab < s1
    return ab, f_ab, min(sr, 2.4e6)  # pour les graphiques


def _zigbee_centers(meta, f_off, bw):
    fc, sr = meta["fc"], meta["sr"]
    if sr < 6e6:
        raise ValueError("Zigbee : il faut une capture échantillonnée à 8 MHz ou plus (2 Mchip/s, 2 MHz de large).")
    if bw:  # une sélection : on se cale sur le canal Zigbee le plus proche
        fsel = fc + f_off
        ch = zigbee.channel_of(fsel)
        centers = [zigbee.channel_freq(ch) if ch else fsel]
    else:  # pas de sélection : tous les canaux Zigbee présents dans la bande capturée
        centers = [zigbee.channel_freq(n) for n in range(11, 27)
                   if abs(zigbee.channel_freq(n) - fc) <= sr / 2 - 1.1e6]
    if not centers:
        raise ValueError("Aucun canal Zigbee (2405–2480 MHz) dans la bande de cette capture.")
    return centers


def _run_zigbee(store, meta, s0, s1, f_off, bw):
    centers = _zigbee_centers(meta, f_off, bw)
    s1 = min(s1, s0 + MAX_ANALYZE)
    zb = zigbee_scan(store, meta, s0, s1, centers)
    return zb, s1, centers[0] - meta["fc"], 2.4e6  # pour les graphiques : le premier canal


def fsk_or_ook(finst, active):
    """FSK si l'histogramme de la fréquence instantanée (pendant le signal) a deux pics vers les bords
    et un creux au milieu ; OOK s'il n'a qu'une bosse (une seule porteuse allumée / éteinte).
    Pour une FSK rapide, les transitions laissent un plancher plat (≈ 15 % du pic) entre les deux tons.
    → (mode, rapport creux / plus petit des deux pics)."""
    fa = finst[active] if active.sum() > 200 else finst
    lo_f, hi_f = np.percentile(fa, [1, 99])
    if hi_f <= lo_f:
        return "ook", 1.0
    h, _ = np.histogram(fa, 30, (lo_f, hi_f))
    h = np.convolve(h, np.ones(3) / 3, mode="same")
    edge = min(h[:8].max(), h[-8:].max())
    dip = float(h[9:21].mean() / (edge + 1e-12))
    return ("fsk" if edge > 0.3 * h.max() and dip < 0.4 else "ook"), round(dip, 3)


def _zone_band(store, meta, g, below_db=25):
    """Canal d'une zone active : bins à moins de 25 dB du pic de la zone (spectre moyen sur sa durée).
    La zone de activity() (12 dB au-dessus du bruit) est bien trop large pour un signal fort (débordements)."""
    sr, fc = meta["sr"], meta["fc"]
    a = int(g["t0"] * sr)
    x = store.read(meta, a, max(4096, min(int((g["t1"] - g["t0"]) * sr), int(0.5 * sr))))
    nfft = 4096
    spec = psd_db(x, nfft)
    fr = fc + (np.arange(nfft) - nfft / 2 + 0.5) * sr / nfft
    inside = (fr >= g["f_low_hz"]) & (fr <= g["f_high_hz"])
    c, w = nfft // 2, max(1, nfft // 256)
    inside[c - w: c + w + 1] = False  # pic DC
    if not inside.any():
        return g["f_center_hz"] - fc, min(sr, max(50e3, 1.3 * (g["f_high_hz"] - g["f_low_hz"])))
    idx = np.flatnonzero(inside & (spec >= spec[inside].max() - below_db))
    f0, f1 = fr[idx.min()], fr[idx.max()]
    return (f0 + f1) / 2 - fc, min(sr, max(50e3, 1.3 * (f1 - f0 + sr / nfft)))


def auto_choose(store, meta, s0, s1, t0, t1, f_off, bw):
    """Mode « auto » : essaie les décodeurs spécialisés que la bande permet (ADS-B, Zigbee, LoRa, TETRA, LTE),
    garde le premier qui trouve quelque chose ; sinon se cale sur la zone active la plus forte (OOK/FSK
    décidé plus tard sur la fréquence instantanée). → (mode, f_off, bw, s1, résultat, étapes)."""
    f_lo, f_hi = _band(meta, f_off, bw)
    steps = []
    try:
        _adsb_check(meta)
        if f_lo - 1.5e6 <= adsb.FREQ <= f_hi + 1.5e6:
            ab, fo, b = _run_adsb(store, meta, s0, s1)
            steps.append(dict(mode="adsb", found=ab["n_messages"], what="messages"))
            if ab["n_messages"]:
                return "adsb", fo, b, s1, ab, steps
    except ValueError:
        pass
    try:
        _zigbee_centers(meta, f_off, bw)
        if f_hi >= 2404e6 and f_lo <= 2481e6:
            zb, s1z, fo, b = _run_zigbee(store, meta, s0, s1, f_off, bw)
            n = sum(len(c["frames"]) for c in zb)
            steps.append(dict(mode="zigbee", found=n, what="trames"))
            if n:
                return "zigbee", fo, b, s1z, zb, steps
    except ValueError:
        pass
    if meta["sr"] >= 250e3 and any(f_hi >= a and f_lo <= b for a, b in LORA_BANDS):
        lo, fo, b = _run_lora(store, meta, s0, s1, f_off, bw)
        steps.append(dict(mode="lora", found=lo["n"], what="salves"))
        if lo["n"]:
            return "lora", fo, b, s1, lo, steps
    if meta["sr"] >= 50e3 and tetra_overlaps(f_lo, f_hi):
        te, fo, b = _run_tetra(store, meta, s0, s1, f_off, bw)
        steps.append(dict(mode="tetra", found=te["n"], what="relais identifiés"))
        if te["n"]:
            return "tetra", fo, b, s1, te, steps
    if meta["sr"] >= 1.92e6 and lte_overlaps(f_lo, f_hi):
        lt, fo, b = _run_lte(store, meta, s0, s1, f_off, bw)
        steps.append(dict(mode="lte", found=lt["n_confirmed"], what="cellules"))
        if lt["n_confirmed"]:
            return "lte", fo, b, s1, lt, steps
    if not bw:  # pas de sélection : la zone active la plus forte, sur toute la plage de temps
        act = activity(store, meta, t0, t1)
        if act["regions"]:
            g = max(act["regions"], key=lambda g: g["above_floor_db"])
            f_off, bw = _zone_band(store, meta, g)
            steps.append(dict(mode="zone", f_hz=round(meta["fc"] + f_off), bw_hz=round(bw)))
    return None, f_off, bw, s1, None, steps


def analyze(store, meta, t0, t1, f_off=0.0, bw=None, mode="ook", threshold=None, min_us=0, cancel=None):
    """cancel : threading.Event ; s'il est levé, l'analyse s'arrête (exception Cancelled) à la prochaine lecture."""
    store = _Guarded(store, cancel or threading.Event())
    s0, s1 = _range(meta, t0, t1)
    s1_req = s1  # pour signaler une analyse tronquée (limite MAX_ANALYZE)
    zb = ab = lo = lt = te = None
    auto = None
    if mode == "auto":
        m, f_off, bw, s1, res, steps = auto_choose(store, meta, s0, s1, t0, t1, f_off, bw)
        auto = dict(steps=steps)
        mode = m or "ook"  # OOK ou FSK : tranché plus bas, sur la fréquence instantanée
        if m == "lora":
            lo = res
        elif m == "adsb":
            ab = res
        elif m == "zigbee":
            zb = res
        elif m == "lte":
            lt = res
        elif m == "tetra":
            te = res
        else:
            auto["pending"] = True
    elif mode == "lora":
        lo, f_off, bw = _run_lora(store, meta, s0, s1, f_off, bw)
    elif mode == "adsb":
        ab, f_off, bw = _run_adsb(store, meta, s0, s1)
    elif mode == "zigbee":
        zb, s1, f_off, bw = _run_zigbee(store, meta, s0, s1, f_off, bw)
    elif mode == "lte":
        lt, f_off, bw = _run_lte(store, meta, s0, s1, f_off, bw)
    elif mode == "tetra":
        te, f_off, bw = _run_tetra(store, meta, s0, s1, f_off, bw)
    y, rate, s1 = extract(store, meta, s0, s1, f_off, bw)
    if len(y) < 16:
        raise ValueError("Sélection trop courte")
    env = np.abs(y)
    # petit lissage de l'enveloppe (≈ 1/8 de la bande) pour limiter le bruit
    k = max(1, int(rate / (bw or rate) / 2))
    if k > 1:
        env = np.convolve(env, np.ones(k) / k, mode="same")
    thr_auto, sep_db, noise, peak = otsu_threshold(env)
    always_on = sep_db < 8  # pas de vrai silence dans la sélection (FSK continu…)
    if always_on:
        thr_auto = float(env.min()) * 0.99
    thr = float(threshold) if threshold else thr_auto
    active = env > thr
    snr = sep_db if not always_on else None

    finst = np.angle(y[1:] * np.conj(y[:-1])) * rate / (2 * np.pi)
    finst = np.concatenate(([0.0], finst))
    kf = max(1, int(rate / 50e3))
    if kf > 1:
        finst = np.convolve(finst, np.ones(kf) / kf, mode="same")

    if auto is not None:
        if auto.pop("pending", False):
            mode, auto["dip"] = fsk_or_ook(finst, active)
        auto["chosen"] = mode

    if mode == "lora":
        dec = dict(pulses=0, packets=[], n_packets=0, high_clusters=[], low_clusters=[], unit_us=None, lora=lo)
    elif mode == "adsb":
        dec = dict(pulses=0, packets=[], n_packets=0, high_clusters=[], low_clusters=[], unit_us=None, adsb=ab)
    elif mode == "zigbee":
        dec = dict(pulses=0, packets=[], n_packets=0, high_clusters=[], low_clusters=[], unit_us=None, zigbee=zb)
    elif mode == "lte":
        dec = dict(pulses=0, packets=[], n_packets=0, high_clusters=[], low_clusters=[], unit_us=None, lte=lt)
    elif mode == "tetra":
        dec = dict(pulses=0, packets=[], n_packets=0, high_clusters=[], low_clusters=[], unit_us=None, tetra=te)
    elif mode == "fsk":
        fa = finst[active] if active.any() else finst
        lo_f, hi_f = np.percentile(fa, 5), np.percentile(fa, 95)
        mid = (lo_f + hi_f) / 2
        b = (finst > mid) & active
        dec = decode_pulses(b, rate, min_us, store.check)
        dec["fsk"] = dict(f_low=float(lo_f), f_high=float(hi_f), shift=float(hi_f - lo_f), mid=float(mid))
    else:
        dec = decode_pulses(active, rate, min_us, store.check)

    npts = 1500
    emin, emax = _minmax(env.astype(np.float32), npts)
    fdisp = np.where(active, finst, np.nan)
    if len(fdisp) > npts * 2:
        bsz = len(fdisp) // npts
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fmean = np.nanmean(fdisp[: bsz * npts].reshape(npts, bsz), axis=1)
    else:
        fmean = fdisp
    fmean = [None if not np.isfinite(v) else round(float(v), 1) for v in fmean]

    # nuage IQ (constellation) sur les zones actives
    src = y[active] if active.sum() > 100 else y
    idx = np.linspace(0, len(src) - 1, min(3000, len(src))).astype(int)
    iq = src[idx]
    iq = iq / (np.max(np.abs(iq)) + 1e-12)

    nfft = 1024 if len(y) >= 1024 else 256
    spec = psd_db(y, nfft)

    return dict(
        rate=rate, t0=s0 / meta["sr"], t1=s1 / meta["sr"], n=len(y), f_off=f_off, bw=bw,
        truncated=s1 < s1_req, t1_requested=s1_req / meta["sr"], max_analyze_s=MAX_ANALYZE / meta["sr"],
        threshold=thr, threshold_auto=thr_auto, noise=noise, peak=peak,
        snr_db=round(snr, 1) if snr is not None else None, always_on=always_on,
        active_pct=round(float(active.mean()) * 100, 2),
        env_min=emin, env_max=emax, freq=fmean,
        iq_i=np.round(iq.real, 4).tolist(), iq_q=np.round(iq.imag, 4).tolist(),
        spectrum=np.round(spec, 2).tolist(), mode=mode, decode=dec, auto=auto,
    )


# ---------------------------------------------------------------- audio
def demod_wav(store, meta, t0, t1, f_off, mode):
    s0, s1 = _range(meta, t0, t1)
    s1 = min(s1, s0 + int(meta["sr"] * 600))
    dm = Demodulator(mode, meta["sr"], f_off)
    parts = []
    for p in range(s0, s1, CHUNK):
        a, _ = dm.process(store.read(meta, p, min(CHUNK, s1 - p)))
        parts.append(a)
    a = np.concatenate(parts) if parts else np.zeros(1, np.float32)
    a = a / max(float(np.max(np.abs(a))), 1e-3) * 0.9  # normalisation
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(round(dm.audio_rate)))
        w.writeframes((a * 32767).astype("<i2").tobytes())
    return buf.getvalue()


# ---------------------------------------------------------------- export
def export(store, meta, t0, t1, fmt):
    s0, s1 = _range(meta, t0, t1)
    x = store.read(meta, s0, s1 - s0)
    base = "".join(c for c in meta["name"] if c.isalnum() or c in "-_")[:20] or "capture"
    if fmt == "mayhem":
        # PortaPack Mayhem : fichier .C16 (int16 I/Q) + .TXT de même nom
        a = np.empty(len(x) * 2, np.int16)
        a[0::2] = np.clip(x.real * 32767, -32768, 32767)
        a[1::2] = np.clip(x.imag * 32767, -32768, 32767)
        txt = f"center_frequency={int(meta['fc'])}\nsample_rate={int(meta['sr'])}\n"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{base.upper()}.C16", a.tobytes())
            z.writestr(f"{base.upper()}.TXT", txt)
        return buf.getvalue(), f"{base}.zip", "application/zip"
    a = np.empty(len(x) * 2, np.int8)
    a[0::2] = np.clip(np.round(x.real * 127), -128, 127)
    a[1::2] = np.clip(np.round(x.imag * 127), -128, 127)
    name = f"{base}_{int(meta['fc'])}Hz_{int(meta['sr'])}sps.cs8"
    return a.tobytes(), name, "application/octet-stream"
