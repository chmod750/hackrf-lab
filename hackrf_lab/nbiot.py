"""NB-IoT : porteuses des objets connectés (180 kHz), cherchées dans les captures des bandes 4G.

Un NB-IoT se place dans une porteuse 4G (« in-band »), dans sa bande de garde, ou seul. Ses synchronisations
(TS 36.211 § 10.2.7) :
  - NPSS : sous-trame 5 de chaque trame, 11 derniers symboles, 11 sous-porteuses, Zadoff-Chu de longueur 11
    (racine 5) multipliée par un code de couverture ; le même pour toutes les cellules ;
  - NSSS : sous-trame 9 des trames paires, 132 valeurs (12 sous-porteuses × 11 symboles) : Zadoff-Chu de longueur
    131 (racine N_ID mod 126 + 3), ligne de Hadamard (N_ID ÷ 126) et rotation de phase θ_f = 33/132 × (n_f/2 mod 4)
    → identifiant de cellule (504 valeurs).
Recherche : grille de 100 kHz décalée de ±2,5 ou ±7,5 kHz (TS 36.101 § 5.7.3), corrélation du NPSS symbole par
symbole (somme des modules : tolère quelques kHz d'écart), normalisée par l'énergie, répétée toutes les 10 ms.
Le MIB-NB n'est pas lu : la présence, l'identifiant et la place par rapport à la 4G suffisent ici.
"""
from __future__ import annotations

import numpy as np

R = 240e3                 # cadence de travail : 16 échantillons par symbole utile
SC = 15e3
COVER = (1, 1, 1, 1, -1, -1, 1, 1, 1, -1, 1)
ROOT = 5
OFFSETS = (-5e3, 5e3)    # entre les places possibles (±2,5 et ±7,5 kHz) : 2,5 kHz d'écart au plus, perte < 0,5 dB
Q_MEAN = 0.55             # corrélation normalisée moyenne sur les trames, au-delà : NPSS présent
Q_MIN = 0.40              # et à chaque trame au moins (une raie ou une salve isolée ne se répète pas)
PERIOD = int(R * 10e-3)


def sym_start(l):
    """Début (s) de la partie utile du symbole l d'une sous-trame (CP de 10 échantillons à 1,92 Méch/s pour les
    symboles 0 et 7, 9 pour les autres)."""
    slot, k = divmod(l, 7)
    t = slot * 0.5e-3
    for j in range(k + 1):
        t += (10 if j == 0 else 9) / 1.92e6
        if j < k:
            t += 128 / 1.92e6
    return t


def _npss_symbols():
    n = np.arange(11)
    return [COVER[i] * np.exp(-1j * np.pi * ROOT * n * (n + 1) / 11) for i in range(11)]


def _tone(d, n_samp, rate):
    t = np.arange(n_samp) / rate
    return sum(d[k] * np.exp(2j * np.pi * (k - 5.5) * SC * t) for k in range(len(d)))


_REPS = None


def _reps():
    global _REPS
    if _REPS is None:
        out = []
        for i, l in enumerate(range(3, 14)):
            p = _tone(_npss_symbols()[i] * COVER[i], 16, R)          # sans le code de couverture
            out.append((int(round(sym_start(l) * R)), (p / np.linalg.norm(p)).astype(np.complex64)))
        _REPS = out
    return _REPS


def npss_metric(y):
    """Corrélation normalisée (0 … 1) du NPSS pour chaque début de sous-trame possible : corrélation de chaque
    symbole, puis produit avec le symbole précédent (corrélation différentielle : insensible à un écart de fréquence
    de quelques kHz, mais sensible au code de couverture, qui distingue le vrai début des décalages d'un symbole)."""
    y = np.asarray(y, np.complex64)
    reps = _reps()
    L = len(y) - reps[-1][0] - 17
    if L <= 0:
        return np.zeros(0)
    ce = np.cumsum(np.r_[0.0, np.abs(y).astype(np.float64) ** 2])
    cs, es = [], []
    for off, p in reps:
        cs.append(np.correlate(y, p, "valid")[off:off + L] * 1.0)
        es.append(np.sqrt(ce[off + 16:off + 16 + L] - ce[off:off + L]))
    num = np.zeros(L, complex)
    den = np.zeros(L)
    for i in range(1, len(reps)):
        num += COVER[i] * COVER[i - 1] * cs[i] * np.conj(cs[i - 1])
        den += (es[i] ** 2 + es[i - 1] ** 2) / 2    # moyenne arithmétique : un symbole vide compte (fenêtre en partie hors NPSS)
    return np.abs(num) / (den + 1e-12)


_HAD = {}


def _hadamard(n):
    if n in _HAD:
        return _HAD[n]
    h = np.array([[1]])
    while h.shape[0] < n:
        h = np.block([[h, h], [h, -h]])
    _HAD[n] = h
    return h


_NSSS = None


def nsss(pci, theta_idx):
    n = np.arange(132)
    u = pci % 126 + 3
    b = _hadamard(128)[(0, 31, 63, 127)[pci // 126]][n % 128]
    n1 = n % 131
    return b * np.exp(-2j * np.pi * 33 / 132 * theta_idx * n) * np.exp(-1j * np.pi * u * n1 * (n1 + 1) / 131)


def _nsss_table():
    global _NSSS
    if _NSSS is None:
        _NSSS = np.conj(np.array([[nsss(p, t) for t in range(4)] for p in range(504)])).astype(np.complex64)
    return _NSSS


def _grid(y, s0):
    """132 valeurs (sous-porteuse d'abord) des 11 derniers symboles d'une sous-trame commençant à s0."""
    fk = (np.arange(12) - 5.5) * SC
    out = []
    for l in range(3, 14):
        t_l = s0 / R + sym_start(l)              # début exact de la partie utile (le CP ne tombe pas sur un échantillon)
        st = int(np.ceil(t_l * R - 1e-9))
        seg = y[st:st + 16]
        if len(seg) < 16 or st < 0:
            return None
        t = (st + np.arange(16)) / R - t_l       # phase de chaque ton rapportée au début du symbole
        out.append(np.exp(-2j * np.pi * np.outer(fk, t)) @ seg)
    return np.array(out).reshape(-1)


def find_pci(y, tau):
    """Identifiant de cellule par le NSSS (sous-trame 9 des trames paires, 4 ms après le NPSS). Deux trames paires
    successives doivent donner le même identifiant, la phase θ avançant de 1 : sinon None."""
    tab = _nsss_table()
    reads = []
    for f in range(8):
        g = _grid(y, tau + int(round((4e-3 + 10e-3 * f) * R)))
        if g is None:
            break
        sc = np.abs(tab @ g) / (np.linalg.norm(g) * np.sqrt(132) + 1e-12)
        p, t = np.unravel_index(int(np.argmax(sc)), sc.shape)
        reads.append((f, int(p), int(t), float(sc[p, t]), float(np.median(sc))))
    best = None
    for a in reads:
        for b in reads:
            if b[0] == a[0] + 2 and a[1] == b[1] and b[2] == (a[2] + 1) % 4:
                s = (a[3] + b[3]) / 2
                if best is None or s > best[1]:
                    best = (a[1], s, (a[4] + b[4]) / 2)
    if best is None:
        return None
    return dict(pci=best[0], score=round(best[1], 3), noise=round(best[2], 3))


def scan(x, fs, fc, f_lo=None, f_hi=None, ppm=0.0, spectrum=None):
    """Porteuses NB-IoT d'une capture → [{f_mhz, q, q_min, pci, pci_score}]."""
    from .lte import Spectrum
    x = np.asarray(x, np.complex64)
    lo = fc - 0.45 * fs if f_lo is None else max(f_lo, fc - 0.45 * fs)
    hi = fc + 0.45 * fs if f_hi is None else min(f_hi, fc + 0.45 * fs)
    sp = spectrum or Spectrum(x, fs)
    found = []
    for f0 in np.arange(np.ceil(lo / 1e5) * 1e5, hi, 1e5):
        best = None
        for off in OFFSETS:
            f = f0 + off
            y = sp.extract(f * (1 + ppm * 1e-6) - fc, R)
            q = npss_metric(y)
            n = len(q) // PERIOD
            if n < 2:
                continue
            fold = q[:n * PERIOD].reshape(n, PERIOD)
            tau = int(np.argmax(fold.mean(axis=0)))
            qm, qn = float(fold[:, tau].mean()), float(fold[:, tau].min())
            if qm >= Q_MEAN and qn >= Q_MIN and (best is None or qm > best[0]):
                best = (qm, qn, f, tau, y)
        if best:
            qm, qn, f, tau, y = best
            # le NSSS fixe aussi la place exacte (±2,5 / ±7,5 kHz) : à 2,5 kHz près, la rampe de phase entre symboles
            # fait lire une autre ligne de Hadamard (même racine, autre identifiant) ; on garde la meilleure lecture
            pc = None
            for g in (f - 2.5e3, f + 2.5e3):
                p = find_pci(sp.extract(g * (1 + ppm * 1e-6) - fc, R), tau)
                if p and (pc is None or p["score"] > pc["score"]):
                    pc, fbest = p, g
            if pc:
                f = fbest
            r = dict(f_mhz=round(f / 1e6, 4), q=round(qm, 2), q_min=round(qn, 2), tau_ms=round(tau / R * 1e3, 3))
            if pc:
                r.update(pci=pc["pci"], pci_score=pc["score"])
            found.append(r)
    # une porteuse voit ses voisines à ±100 kHz (fuite) : on garde la meilleure de chaque groupe
    found.sort(key=lambda r: r["f_mhz"])
    out = []
    for r in found:
        if out and r["f_mhz"] - out[-1]["f_mhz"] < 0.25:
            if r["q"] > out[-1]["q"]:
                out[-1] = r
            continue
        out.append(r)
    return out


def mode_of(f_mhz, lte_cells):
    """Place d'un NB-IoT par rapport aux porteuses 4G reçues : dans une porteuse (in-band), dans sa bande de garde
    (entre les RB occupés et le bord du canal), ou seul. → (mode, cellule 4G hôte ou None)."""
    for c in sorted(lte_cells, key=lambda c: -(c.get("snr_db") or -99)):
        m = c.get("mib") or {}
        if not m.get("n_rb"):
            continue
        f0 = c["f_dl_hz"] / 1e6
        occ = m["n_rb"] * 0.18 / 2
        chan = m["bw_mhz"] / 2
        d = abs(f_mhz - f0)
        if d < occ:
            return "in-band", c
        if d < chan + 0.2:
            return "bande de garde", c
    return "autonome", None


# ------------------------------------------------------------------ émetteur de test

def synth(ms=60, pci=0, fs=1.92e6, nf0=0):
    """NPSS (chaque trame) et NSSS (trames paires) d'une porteuse NB-IoT, à fs (tests)."""
    n = int(fs * ms / 1000)
    x = np.zeros(n, complex)
    syms = _npss_symbols()

    def put(base, l, d):
        cp = 10 if l in (0, 7) else 9
        s0 = base + int(round(sym_start(l) * fs))
        nfft = int(round(fs / SC))
        sym = _tone(d, nfft, fs)
        if s0 + nfft <= n:
            x[s0 - cp:s0] = sym[-cp:]
            x[s0:s0 + nfft] = sym
    for fr in range(ms // 10):
        base5 = int((fr * 10 + 5) * 1e-3 * fs)
        for i, l in enumerate(range(3, 14)):
            put(base5, l, syms[i])
        nf = nf0 + fr
        if nf % 2 == 0:
            d = nsss(pci, (nf // 2) % 4).reshape(11, 12)
            base9 = int((fr * 10 + 9) * 1e-3 * fs)
            for i, l in enumerate(range(3, 14)):
                put(base9, l, d[i])
    return x
