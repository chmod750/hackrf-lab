"""GSM (2G) : lecture d'une porteuse de balise (BCCH) — synchronisation, identité de station, messages système.

Chaîne : porteuse ramenée en bande de base, filtrée et rééchantillonnée à 4 échantillons par bit
(1,0833 Méch/s) ; dérotation de −67,7 kHz (débit / 4) qui rend le GMSK presque binaire et réel : le FCCH
(tous bits à 0) devient une composante continue, les autres salves des ±1 (le précodage différentiel de
la norme s'annule ainsi). Ensuite :
  - SCH (trame suivant chaque FCCH) : séquence de synchronisation de 64 bits → instant et gain ; 78 bits
    codés → convolutif 1/2 (K = 5) → 25 bits + CRC 10 → BSIC (NCC, BCC) et numéro de trame (T1, T2, T3') ;
  - BCCH (trames 2 à 5 de la multitrame de 51) : 4 salves normales (séquence d'apprentissage TSC = BCC)
    → désentrelacement → convolutif → 184 bits + code de Fire 40 bits → message de 23 octets ;
  - CCCH (autres blocs de l'intervalle 0) : demandes de paging, comptées sans garder d'identité.
Constantes (séquences, polynômes, entrelacement, ordre des bits) : 3GPP TS 45.002 / 45.003 / 44.018,
vérifiées sur les implémentations libres de référence (libosmocore, gr-gsm).
"""
from __future__ import annotations

import re as _re

import numpy as np
from scipy.signal import firwin, lfilter, resample_poly

RATE = 1625e3 / 6                 # 270,833 kbit/s
SPS = 4
FS = RATE * SPS                   # 1,0833 Méch/s (= 13 MHz / 12)
FRAME_BITS = 1250                 # 8 intervalles de 156,25 bits
TS_BITS = 156.25

SYNC_BITS = np.array([1, 0, 1, 1, 1, 0, 0, 1, 0, 1, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1,
                      0, 0, 1, 0, 1, 1, 0, 1, 0, 1, 0, 0, 0, 1, 0, 1, 0, 1, 1, 1, 0, 1, 1, 0, 0, 0, 0, 1, 1, 0, 1, 1])
TSC = np.array([
    [0, 0, 1, 0, 0, 1, 0, 1, 1, 1, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 1, 0, 1, 1, 1],
    [0, 0, 1, 0, 1, 1, 0, 1, 1, 1, 0, 1, 1, 1, 1, 0, 0, 0, 1, 0, 1, 1, 0, 1, 1, 1],
    [0, 1, 0, 0, 0, 0, 1, 1, 1, 0, 1, 1, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1, 1, 1, 0],
    [0, 1, 0, 0, 0, 1, 1, 1, 1, 0, 1, 1, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 1, 1, 1, 0],
    [0, 0, 0, 1, 1, 0, 1, 0, 1, 1, 1, 0, 0, 1, 0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 1],
    [0, 1, 0, 0, 1, 1, 1, 0, 1, 0, 1, 1, 0, 0, 0, 0, 0, 1, 0, 0, 1, 1, 1, 0, 1, 0],
    [1, 0, 1, 0, 0, 1, 1, 1, 1, 1, 0, 1, 1, 0, 0, 0, 1, 0, 1, 0, 0, 1, 1, 1, 1, 1],
    [1, 1, 1, 0, 1, 1, 1, 1, 0, 0, 0, 1, 0, 0, 1, 0, 1, 1, 1, 0, 1, 1, 1, 1, 0, 0],
])
SYNC_POS, TSC_POS = 42, 61        # début de la séquence dans la salve (bits)

# Codes détecteurs (osmocom : polynôme, valeur initiale 0, reste complémenté)
CRC10_POLY, CRC10_REM = 0x175, 0x3FF                # SCH
FIRE_POLY, FIRE_REM = 0x0004820009, 0xFFFFFFFFFF    # xCCH (code de Fire)


# ------------------------------------------------------------------ codage canal

def crc_bits(bits, poly, n, remainder):
    """CRC (registre décalé, init 0) des bits, reste complémenté → n bits, poids fort d'abord."""
    crc, mask, top = 0, (1 << n) - 1, 1 << (n - 1)
    for b in bits:
        crc ^= (int(b) & 1) << (n - 1)
        crc = ((crc << 1) ^ poly) & mask if crc & top else (crc << 1) & mask
    crc ^= remainder
    return np.array([(crc >> (n - 1 - i)) & 1 for i in range(n)], np.uint8)


def conv_encode(u):
    """Code convolutif GSM, rendement 1/2, K = 5 : G0 = 1 + D³ + D⁴, G1 = 1 + D + D³ + D⁴ ; 4 bits de queue."""
    u = np.concatenate([np.asarray(u, np.uint8), np.zeros(4, np.uint8)])
    p = np.concatenate([np.zeros(4, np.uint8), u])
    out = np.empty(2 * len(u), np.uint8)
    for k in range(len(u)):
        c = p[k + 4], p[k + 3], p[k + 1], p[k]     # u(k), u(k−1), u(k−3), u(k−4)
        out[2 * k] = c[0] ^ c[2] ^ c[3]
        out[2 * k + 1] = c[0] ^ c[1] ^ c[2] ^ c[3]
    return out


def _trellis():
    nxt = np.zeros((16, 2), int)
    outs = np.zeros((16, 2, 2), int)
    for s in range(16):                 # état = (u(k−1), u(k−2), u(k−3), u(k−4)) poids fort = u(k−1)
        m1, m2, m3, m4 = (s >> 3) & 1, (s >> 2) & 1, (s >> 1) & 1, s & 1
        for b in (0, 1):
            nxt[s, b] = (b << 3) | (m1 << 2) | (m2 << 1) | m3
            outs[s, b] = (b ^ m3 ^ m4, b ^ m1 ^ m3 ^ m4)
    return nxt, outs


_NXT, _OUT = _trellis()


def viterbi(soft, n_info):
    """Décodage (valeurs souples : > 0 pour un bit 0) d'un bloc terminé (4 bits de queue) → n_info bits."""
    soft = np.asarray(soft, float)
    steps = n_info + 4
    metric = np.full(16, -1e18)
    metric[0] = 0.0
    back = np.zeros((steps, 16), int)
    bit = np.zeros((steps, 16), int)
    sgn = 1 - 2 * _OUT          # (16, 2, 2) : +1 pour un bit codé 0
    for k in range(steps):
        r = soft[2 * k:2 * k + 2]
        new = np.full(16, -1e18)
        for s in range(16):
            if metric[s] <= -1e17:
                continue
            for b in ((0,) if k >= n_info else (0, 1)):
                t = _NXT[s, b]
                m = metric[s] + sgn[s, b, 0] * r[0] + sgn[s, b, 1] * r[1]
                if m > new[t]:
                    new[t], back[k, t], bit[k, t] = m, s, b
        metric = new
    s = 0
    out = np.zeros(steps, np.uint8)
    for k in range(steps - 1, -1, -1):
        out[k] = bit[k, s]
        s = back[k, s]
    return out[:n_info]


def xcch_interleave_index():
    """k (0…455) → (salve B, position j) : B = k mod 4, j = 2·((49k) mod 57) + ((k mod 8) div 4)."""
    k = np.arange(456)
    return k % 4, 2 * ((49 * k) % 57) + ((k % 8) // 4)


def pack_lsb(bits):
    """Bits → octets, bit de poids faible d'abord (convention des blocs L2 sur l'interface radio)."""
    bits = np.asarray(bits, np.uint8)
    return bytes(int(sum(int(bits[8 * i + b]) << b for b in range(8))) for i in range(len(bits) // 8))


def unpack_lsb(data):
    return np.array([(byte >> b) & 1 for byte in data for b in range(8)], np.uint8)


def sch_info_bits(bsic, fn):
    """25 bits d'information du SCH (ordre de la norme) pour un BSIC (6 bits) et un numéro de trame."""
    t1, t2, t3 = fn // (26 * 51), fn % 26, fn % 51
    t3p = (t3 - 1) // 10
    c = np.zeros(25, np.uint8)
    ncc, bcc = bsic >> 3, bsic & 7
    c[7], c[6], c[5] = (ncc >> 2) & 1, (ncc >> 1) & 1, ncc & 1
    c[4], c[3], c[2] = (bcc >> 2) & 1, (bcc >> 1) & 1, bcc & 1
    t1b = [(t1 >> i) & 1 for i in range(11)]          # t1b[0] = poids faible
    c[1], c[0] = t1b[10], t1b[9]
    for i, pos in enumerate(range(15, 7, -1)):        # c15 … c8 = t1 bits 8 … 1
        c[pos] = t1b[8 - i]
    c[23] = t1b[0]
    for i, pos in enumerate(range(22, 17, -1)):       # c22 … c18 = t2 bits 4 … 0
        c[pos] = (t2 >> (4 - i)) & 1
    c[17], c[16], c[24] = (t3p >> 2) & 1, (t3p >> 1) & 1, t3p & 1
    return c


def sch_parse(c):
    c = [int(v) for v in c]
    ncc = (c[7] << 2) | (c[6] << 1) | c[5]
    bcc = (c[4] << 2) | (c[3] << 1) | c[2]
    t1 = (c[1] << 10) | (c[0] << 9) | (c[15] << 8) | (c[14] << 7) | (c[13] << 6) | (c[12] << 5) | (c[11] << 4) | \
         (c[10] << 3) | (c[9] << 2) | (c[8] << 1) | c[23]
    t2 = (c[22] << 4) | (c[21] << 3) | (c[20] << 2) | (c[19] << 1) | c[18]
    t3p = (c[17] << 2) | (c[16] << 1) | c[24]
    t3 = 10 * t3p + 1
    fn = 51 * 26 * t1 + 51 * ((t3 - t2) % 26) + t3
    return dict(ncc=int(ncc), bcc=int(bcc), bsic=int(ncc * 8 + bcc), t1=int(t1), t2=int(t2), t3=int(t3), fn=int(fn))


def sch_decode(soft78):
    u = viterbi(soft78, 35)
    if not np.array_equal(crc_bits(u[:25], CRC10_POLY, 10, CRC10_REM), u[25:35]):
        return None
    return sch_parse([int(b) for b in u[:25]])


def xcch_decode(soft_bursts):
    """4 × 114 valeurs souples (bits de données de 4 salves normales) → 23 octets ou None."""
    B, j = xcch_interleave_index()
    iB = np.asarray(soft_bursts, float).reshape(4, 114)
    cB = iB[B, j]
    u = viterbi(cB, 224)
    if not np.array_equal(crc_bits(u[:184], FIRE_POLY, 40, FIRE_REM), u[184:224]):
        return None
    return pack_lsb(u[:184])


# ------------------------------------------------------------------ démodulation

def _ref(bits):
    """Séquence connue → forme attendue après dérotation (±1 par bit, 4 échantillons par bit)."""
    return np.repeat(1.0 - 2.0 * np.asarray(bits, float), SPS)


def baseband(x, fs, f_rel, cutoff=90e3):
    """Porteuse à f_rel (Hz, relatif au centre de capture) → 4 éch./bit, filtrée à ±cutoff, puis dérotée."""
    n = np.arange(len(x))
    y = x * np.exp(-2j * np.pi * f_rel * n / fs).astype(np.complex64)
    from fractions import Fraction
    r = Fraction(FS / fs).limit_denominator(1000)
    y = resample_poly(y, r.numerator, r.denominator)
    h = firwin(129, cutoff, fs=FS)      # filtre de canal raide : voisines à ±200 kHz rejetées
    y = lfilter(h, 1.0, y)[64:]
    k = np.arange(len(y))
    return y * np.exp(-1j * np.pi / 2 * k / SPS)


def fcch_positions(w, win=256):
    """Salves FCCH dans le signal dérotation faite (composante continue de 148 bits) → débuts approchés.

    Rapport (puissance de la moyenne glissante) / (puissance moyenne) sur 64 bits : proche de 1 dans un FCCH,
    faible ailleurs. Maxima locaux au-dessus de 5 fois la médiane (0,15 au moins), espacés de 30 ms au moins
    (les FCCH reviennent toutes les 46 ou 51 ms) ; le début est estimé à ± 10 bits (le SCH qui suit, protégé
    par un CRC, tranche)."""
    sm = np.convolve(w, np.ones(win) / win, mode="same")
    r = np.abs(sm) ** 2 / (np.convolve(np.abs(w) ** 2, np.ones(win) / win, mode="same") + 1e-20)
    thr = max(0.15, 5 * float(np.median(r)))
    cand = np.flatnonzero((r[1:-1] > r[:-2]) & (r[1:-1] >= r[2:]) & (r[1:-1] > thr)) + 1
    kept = []
    gap = int(0.03 * FS)
    for i in sorted(cand, key=lambda i: -r[i]):
        if all(abs(i - k) > gap for k in kept):
            kept.append(int(i))
    return sorted(max(0, k - 74 * SPS) for k in kept)


def _corr_peak(w, ref, lo, hi):
    """Corrélation complexe de ref sur w[lo:hi] → (indice, gain complexe, qualité 0…1)."""
    lo, hi = max(0, lo), min(len(w) - len(ref), hi)
    if hi <= lo:
        return None
    seg = w[lo:hi + len(ref)]
    c = np.correlate(seg, ref, mode="valid")
    i = int(np.argmax(np.abs(c)))
    e = np.sqrt(np.sum(np.abs(seg[i:i + len(ref)]) ** 2) * np.sum(ref ** 2)) + 1e-20
    return lo + i, c[i] / np.sum(ref ** 2), float(np.abs(c[i]) / e)


CH_LEN = 5          # canal estimé sur 5 bits (impulsion GMSK et trajets multiples)
_ST = 1 << (CH_LEN - 1)


def _states():
    """État = 4 derniers symboles (±1) ; poids fort = le plus récent."""
    sym = np.array([[1.0 - 2.0 * ((s >> (CH_LEN - 2 - k)) & 1) for k in range(CH_LEN - 1)] for s in range(_ST)])
    return sym                                    # sym[s, 0] = a(n−1), …, sym[s, 3] = a(n−4)


_SYM = _states()


def equalize(w, start, known):
    """Égaliseur à maximum de vraisemblance (BCJR max-log, 16 états) d'une salve de 148 bits.

    known : {position: bit} (séquence d'apprentissage ou de synchro, bits de queue). Le canal (5 coefficients
    complexes) est estimé par moindres carrés sur la partie connue, pour chacune des 4 phases
    d'échantillonnage ; on garde la meilleure. → valeurs souples (> 0 = bit 0, en unités de log-vraisemblance)."""
    best = None
    pos = sorted(k for k in known if k >= CH_LEN - 1 and all((k - j) in known for j in range(CH_LEN)))
    if len(pos) < 2 * CH_LEN:
        return None
    a_known = {k: 1.0 - 2.0 * v for k, v in known.items()}
    for ph in range(-SPS // 2, SPS + SPS // 2):        # autour du centre des bits (début + 2)
        idx = start + ph + SPS * np.arange(148)
        if start < 0 or idx[-1] >= len(w):
            continue
        y = w[idx]
        A = np.array([[a_known[k - j] for j in range(CH_LEN)] for k in pos])
        h, *_ = np.linalg.lstsq(A, y[pos], rcond=None)
        res = y[pos] - A @ h
        err = float(np.mean(np.abs(res) ** 2)) + 1e-12
        snr = float(np.sum(np.abs(h) ** 2)) / err
        if best is None or snr > best[0]:
            best = (snr, y, h, err)
    if best is None:
        return None
    _, y, h, sig2 = best
    n = len(y)
    # branche : état s (a(n−1)…a(n−4)), symbole b ∈ {+1 (bit 0), −1 (bit 1)} → état suivant
    nxt = np.zeros((_ST, 2), int)
    pred = np.zeros((_ST, 2), complex)
    for st in range(_ST):
        for bi, bv in enumerate((1.0, -1.0)):
            nxt[st, bi] = ((bi << (CH_LEN - 2)) | (st >> 1)) & (_ST - 1)
            pred[st, bi] = h[0] * bv + np.dot(h[1:], _SYM[st])
    gamma = -np.abs(y[:, None, None] - pred[None, :, :]) ** 2 / sig2          # (n, état, bit)
    for k, v in known.items():                                                # bits connus imposés
        if 0 <= k < n:
            gamma[k, :, 1 - v if v in (0, 1) else 0] = -1e9
    alpha = np.full((n + 1, _ST), -1e18)
    alpha[0, :] = 0.0
    for k in range(n):
        cand = alpha[k][:, None] + gamma[k]
        nxt_m = np.full(_ST, -1e18)
        np.maximum.at(nxt_m, nxt.ravel(), cand.ravel())
        alpha[k + 1] = nxt_m - nxt_m.max()
    beta = np.zeros((n + 1, _ST))
    for k in range(n - 1, -1, -1):
        v = gamma[k] + beta[k + 1][nxt]
        beta[k] = v.max(axis=1)
        beta[k] -= beta[k].max()
    llr = np.empty(n)
    for k in range(n):
        tot = alpha[k][:, None] + gamma[k] + beta[k + 1][nxt]
        llr[k] = tot[:, 0].max() - tot[:, 1].max()
    return llr


def burst_soft(w, start, h, known=None):
    """Valeurs souples (> 0 = bit 0) des 148 bits d'une salve commençant à l'échantillon start :
    égaliseur à maximum de vraisemblance si la partie connue est fournie, sinon décision simple."""
    if known is not None:
        llr = equalize(w, start, known)
        if llr is not None:
            return llr
    idx = start + SPS // 2 + SPS * np.arange(148)
    if idx[-1] >= len(w) or start < 0:
        return None
    z = w[idx] * np.conj(h) / (abs(h) + 1e-20)
    return z.real


def _known_sch():
    k = {i: 0 for i in range(3)}
    k.update({145 + i: 0 for i in range(3)})
    k.update({SYNC_POS + i: int(b) for i, b in enumerate(SYNC_BITS)})
    return k


def _known_normal(tsc):
    k = {i: 0 for i in range(3)}
    k.update({145 + i: 0 for i in range(3)})
    k.update({TSC_POS + i: int(b) for i, b in enumerate(TSC[tsc])})
    return k


def read_sch(w, fcch_start):
    """SCH de la trame suivant un FCCH commençant à fcch_start → dict (BSIC, trame…) et début de salve."""
    exp = fcch_start + int(round((FRAME_BITS - 3) * SPS)) + SYNC_POS * SPS   # séquence de synchro attendue
    pk = _corr_peak(w, _ref(SYNC_BITS), exp - 64 * SPS, exp + 64 * SPS)
    if pk is None or pk[2] < 0.35:      # le CRC du SCH écarte les fausses détections
        return None
    i, h, q = pk
    start = i - SYNC_POS * SPS
    s = burst_soft(w, start, h, _known_sch())
    if s is None:
        return None
    soft = np.concatenate([s[3:42], s[106:145]])
    info = sch_decode(soft)
    if info is None:
        return None
    info.update(start=int(start), quality=round(q, 3))
    return info


def read_normal_burst(w, approx_start, tsc, search_bits=6):
    """Salve normale (séquence d'apprentissage tsc) autour de approx_start → 114 valeurs souples, début."""
    exp = approx_start + TSC_POS * SPS
    pk = _corr_peak(w, _ref(TSC[tsc]), exp - search_bits * SPS, exp + search_bits * SPS)
    if pk is None:
        return None, None, 0.0
    i, h, q = pk
    start = i - TSC_POS * SPS
    s = burst_soft(w, start, h, _known_normal(tsc))
    if s is None:
        return None, None, q
    return np.concatenate([s[3:60], s[88:145]]), start, q


def frame_start_of(sch, fn):
    """Début (échantillon) de l'intervalle 0 de la trame fn, d'après un SCH décodé (instant, trame)."""
    return sch["start"] + int(round((fn - sch["fn"]) * FRAME_BITS * SPS))


def read_block(w, sch, fn0, tsc, keep_soft=False):
    """Bloc de 4 salves de l'intervalle 0, trames fn0 … fn0+3 → 23 octets ou None, qualité moyenne
    (et, si keep_soft, les valeurs souples normalisées, pour combiner des répétitions)."""
    soft, qs = [], []
    for k in range(4):
        s, _, q = read_normal_burst(w, frame_start_of(sch, fn0 + k), tsc)
        if s is None:
            return (None, 0.0, None) if keep_soft else (None, 0.0)
        soft.append(s / (np.mean(np.abs(s)) + 1e-12))
        qs.append(q)
    soft = np.concatenate(soft)
    data = xcch_decode(soft)
    return (data, float(np.mean(qs)), soft) if keep_soft else (data, float(np.mean(qs)))


SAME_BCCH = ((2, 6), (3, 7))    # TC dont les messages sont identiques (SI3, SI4 : TS 45.002 § 6.3.1.3)


# ------------------------------------------------------------------ lecture d'une porteuse

CCCH_BLOCKS = (6, 12, 16, 22, 26, 32, 36, 42, 46)     # début des blocs CCCH (combinaison non combinée)


def decode_carrier(x, fs, f_rel, max_blocks=40):
    """Une porteuse de balise dans une capture (IQ, fs ; f_rel = place exacte de la porteuse, Hz, relative
    au centre) → dict : SCH (BSIC, trames), messages BCCH (octets), comptes de paging du CCCH."""
    w = baseband(np.asarray(x, np.complex64), fs, f_rel)
    out = dict(sch=[], bcch=[], ccch=dict(blocks=0, decoded=0, paging=[]), fcch=0)
    # écart de fréquence résiduel (horloge du HackRF, de la station) mesuré sur les FCCH (tons purs, devenus
    # continus après dérotation) : quelques centaines de hertz tourneraient la phase de plusieurs radians
    # au cours d'une salve
    for _ in range(2):
        starts = fcch_positions(w)
        acc, lag = 0j, 40 * SPS
        for a in starts:
            seg = w[a + 20 * SPS:a + 130 * SPS]
            if len(seg) > lag:
                acc += np.vdot(seg[:-lag], seg[lag:])
        if acc == 0:
            break
        df = float(np.angle(acc)) * FS / (2 * np.pi * lag)
        w = w * np.exp(-2j * np.pi * df * np.arange(len(w)) / FS)
        out["f_residual_hz"] = round(out.get("f_residual_hz", 0.0) + df, 1)
    starts = fcch_positions(w)
    out["fcch"] = len(starts)
    schs = []
    for a in starts:
        s = read_sch(w, a)
        if s:
            schs.append(s)
    out["sch"] = [{k: v for k, v in s.items() if k != "start"} for s in schs]
    if not schs:
        return out
    ref = schs[len(schs) // 2]
    tsc = ref["bcc"]
    first = ref["fn"] - int(ref["start"] / (FRAME_BITS * SPS)) - 1
    last = ref["fn"] + int((len(w) - ref["start"]) / (FRAME_BITS * SPS))
    failed = {}                          # TC → valeurs souples des blocs BCCH non décodés
    for fn in range(max(0, first), last):
        t3 = fn % 51
        if t3 == 2:                          # BCCH (normal), trames 2–5
            data, q, soft = read_block(w, ref, fn, tsc, keep_soft=True)
            tc = (fn // 51) % 8
            if data is not None:
                out["bcch"].append(dict(fn=fn, tc=tc, hex=data.hex(), quality=round(q, 3)))
            elif soft is not None:
                failed.setdefault(tc, []).append(soft)
        elif t3 in CCCH_BLOCKS and out["ccch"]["blocks"] < max_blocks:
            data, q = read_block(w, ref, fn, tsc)
            out["ccch"]["blocks"] += 1
            if data is not None:
                out["ccch"]["decoded"] += 1
                out["ccch"]["paging"].append(data.hex())
    # répétitions d'un même message (même TC, ou SI3 en TC 2 et 6, SI4 en 3 et 7) : valeurs souples
    # additionnées (gain ≈ 3 dB par doublement), seulement pour les messages pas encore lus
    got = {b["tc"] for b in out["bcch"]}
    for grp in [(tc,) for tc in range(8)] + list(SAME_BCCH):
        if any(tc in got for tc in grp):
            continue
        softs = [s for tc in grp for s in failed.get(tc, [])]
        if len(softs) >= 2:
            data = xcch_decode(np.sum(softs, axis=0))
            if data is not None:
                out["bcch"].append(dict(fn=None, tc=grp[0], hex=data.hex(), quality=None, combined=len(softs)))
                got.update(grp)
    out.update(_read_cbch(w, ref, out["bcch"], first, last))
    out["seconds"] = round(len(w) / FS, 2)
    return out


def _read_cbch(w, ref, bcch, first, last):
    """CBCH annoncé par le SI4, s'il est sur la porteuse de balise (sans saut de fréquence) : blocs lus et pages
    de diffusion cellulaire décodées."""
    desc = None
    for b in bcch:
        m = parse_l3(bytes.fromhex(b["hex"]))
        if m.get("type") == "SI4" and m.get("cbch"):
            desc = m["cbch"]
            break
    if desc is None or desc.get("hopping") or cbch_frames(desc) is None:
        return {}
    t0 = cbch_frames(desc)
    shift = int(round(desc["tn"] * TS_BITS * SPS))
    sub = dict(ref, start=ref["start"] + shift)
    blocks, read, ok = [], 0, 0
    for fn in range(max(0, first), last - 3):
        if fn % 51 != t0 or ((fn // 51) % 8) >= 4:          # blocs TB 0–3 : CBCH de base
            continue
        data, _ = read_block(w, sub, fn, desc["tsc"])
        read += 1
        ok += data is not None
        blocks.append(data)
    pages, null = assemble_cbch(blocks)
    return dict(cbch_rx=dict(blocks=read, decoded=ok, null=null, pages=[p.hex() for p in pages]))


# ------------------------------------------------------------------ contenu des messages (TS 44.018)

SI_NAMES = {0x19: "SI1", 0x1A: "SI2", 0x1B: "SI3", 0x1C: "SI4", 0x02: "SI2bis", 0x03: "SI2ter", 0x07: "SI2quater",
            0x00: "SI13", 0x01: "SI8", 0x1D: "SI5", 0x1E: "SI6", 0x1F: "SI7", 0x04: "SI9", 0x40: "SI2n"}
PAGING = {0x21: 1, 0x22: 2, 0x24: 3}
_PAD = np.array([0, 0, 1, 0, 1, 0, 1, 1])        # 0x2B : remplissage des octets de reste (bits L/H)


def _lai(b):
    mcc = f"{b[0] & 0xF}{b[0] >> 4}{b[1] & 0xF}"
    mnc = f"{b[2] & 0xF}{b[2] >> 4}" + ("" if (b[1] >> 4) == 0xF else f"{b[1] >> 4}")
    return mcc, mnc, (b[3] << 8) | b[4]


def _cell_sel(b):
    return dict(reselect_hysteresis_db=2 * (b[0] >> 5), ms_txpwr_max_cch=b[0] & 0x1F, acs=bool(b[1] >> 7),
                neci=bool((b[1] >> 6) & 1), rxlev_access_min_dbm=-110 + (b[1] & 0x3F))


def _rach(b):
    return dict(cell_barred=bool((b[0] >> 1) & 1), reestablish_allowed=not bool(b[0] & 1),
                max_retrans=(1, 2, 4, 7)[b[0] >> 6])


# ------------------------------------------------------------------ CBCH (diffusion cellulaire, TS 44.012, 23.041)

def channel_description(b):
    """Description de canal (TS 44.018 § 10.5.2.5, 3 octets) → type, intervalle, sous-canal, TSC, fréquence."""
    ct, tn = b[0] >> 3, b[0] & 7
    out = dict(tn=tn, tsc=b[1] >> 5, hopping=bool((b[1] >> 4) & 1))
    if ct >> 3 == 1:
        out.update(kind="SDCCH/8", sub=ct & 7)
    elif ct >> 2 == 1:
        out.update(kind="SDCCH/4", sub=ct & 3)
    elif ct >> 1 == 1:
        out.update(kind="TCH/H", sub=ct & 1)
    else:
        out.update(kind="TCH/F" if ct == 1 else f"type {ct}", sub=0)
    if out["hopping"]:
        out.update(maio=((b[1] & 0x0F) << 2) | (b[2] >> 6), hsn=b[2] & 0x3F)
    else:
        out["arfcn"] = ((b[1] & 3) << 8) | b[2]
    return out


def _si4_optional(data):
    """IE facultatifs d'un SI4 (après le RACH, jusqu'à la longueur L2) : description du CBCH (0x64) et son
    allocation de saut (0x72)."""
    out = {}
    end = min(len(data), 1 + (data[0] >> 2))
    i = 13
    while i < end:
        iei = data[i]
        if iei == 0x64 and i + 4 <= len(data):
            out["cbch"] = channel_description(data[i + 1:i + 4])
            i += 4
        elif iei == 0x72 and i + 2 <= len(data):
            out.setdefault("cbch", {})["mobile_allocation"] = data[i + 2:i + 2 + data[i + 1]].hex()
            i += 2 + data[i + 1]
        else:
            break
    return out


def cbch_frames(desc):
    """Trames (modulo 51) du bloc CBCH : sous-canal 2 du SDCCH/4 (configuration combinée, intervalle 0) ou du
    SDCCH/8 (TS 45.002 § 6.4, tableau 3)."""
    if desc.get("kind") == "SDCCH/4":
        return (22, 26, 32, 36)[desc["sub"]]
    if desc.get("kind") == "SDCCH/8":
        return 4 * desc["sub"]
    return None


CB_IDS = {50: "information de zone (nom de la cellule)", 4370: "alerte publique : niveau national (présidentiel)",
          4371: "alerte publique : extrême", 4372: "alerte publique : extrême", 4373: "alerte publique : grave",
          4374: "alerte publique : grave", 4375: "alerte publique : grave", 4376: "alerte publique : grave",
          4377: "alerte publique : grave", 4378: "alerte publique : grave", 4379: "alerte enlèvement (AMBER)",
          4380: "test d'alerte mensuel", 4381: "exercice d'alerte", 4382: "alerte réservée (opérateur)"}


def cb_id_name(mid):
    if mid in CB_IDS:
        return CB_IDS[mid]
    if 4383 <= mid <= 4395:
        return "alerte publique (langue supplémentaire)"
    if 4352 <= mid <= 4359:
        return "alerte séisme ou tsunami (ETWS)"
    return None


# alphabet GSM 7 bits (TS 23.038, tableau de base), en UTF-8
GSM7 = bytes.fromhex(
    "40c2a324c2a5c3a8c3a9c3b9c3acc3b2c3870ac398c3b80dc385c3a5ce945fcea6ce93ce9bcea9cea0cea8cea3ce98ce"
    "9e1bc386c3a6c39fc38920212223c2a425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3fc2a1414243"
    "4445464748494a4b4c4d4e4f505152535455565758595ac384c396c391c39cc2a7c2bf6162636465666768696a6b6c6d"
    "6e6f707172737475767778797ac3a4c3b6c3b1c3bcc3a0"
).decode()


def _gsm7(data, nchar):
    """Alphabet GSM 7 bits, caractères tassés (TS 23.038), tableau de base seulement."""
    bits = int.from_bytes(bytes(data)[::-1], "big")
    return "".join(GSM7[(bits >> (7 * k)) & 0x7F] for k in range(nchar))


def pack_gsm7(text):
    v = 0
    for k, ch in enumerate(text):
        v |= GSM7.index(ch) << (7 * k)
    n = (7 * len(text) + 7) // 8
    return v.to_bytes(n, "little")


def parse_cb_message(page):
    """Page de diffusion cellulaire (88 octets : en-tête de 6 et 82 de contenu, TS 23.041 § 9.4.1)."""
    page = bytes(page)
    sn = int.from_bytes(page[0:2], "big")
    mid = int.from_bytes(page[2:4], "big")
    dcs, pp = page[4], page[5]
    out = dict(serial=sn, geo_scope=sn >> 14, code=(sn >> 4) & 0x3FF, update=sn & 0xF, message_id=mid,
               dcs=dcs, page=pp >> 4, pages=pp & 0xF, id_name=cb_id_name(mid))
    body = page[6:88]
    group = dcs >> 4
    if dcs == 0x48 or dcs == 0x11 or (group in (4, 5, 6, 7) and (dcs >> 2) & 3 == 2):     # UCS2
        raw = body[2:] if dcs == 0x11 else body
        out["text"] = raw.decode("utf-16-be", "replace").rstrip("\r\x00")
        out["alphabet"] = "UCS2"
    elif group in (0, 1, 2, 3) or (group in (4, 5, 6, 7) and (dcs >> 2) & 3 == 0) or group == 0xF:
        txt = _gsm7(body, 93)
        if dcs == 0x10:
            txt = txt[3:]                               # langue en tête du message
        out["text"] = txt.rstrip("\r\n").rstrip()
        out["alphabet"] = "GSM 7 bits"
    else:
        out["alphabet"] = f"DCS {dcs:#04x} (non lu)"
    return out


def assemble_cbch(blocks):
    """Blocs CBCH (23 octets : en-tête de bloc puis 22 octets) dans l'ordre de réception → pages de 88 octets.
    En-tête : numéro de séquence (4 bits, 0–3 ; 0x0F = bloc vide), bit LB de dernier bloc (TS 44.012 § 3.3)."""
    pages, cur = [], {}
    null = 0
    for b in blocks:
        if b is None:
            cur = {}
            continue
        seq = b[0] & 0x0F
        if seq == 0x0F:
            null += 1
            cur = {}
            continue
        if seq == 0:
            cur = {}
        if seq in (0, 1, 2, 3):
            cur[seq] = bytes(b[1:23])
            if seq == 3 and len(cur) == 4:
                pages.append(b"".join(cur[k] for k in range(4)))
                cur = {}
    return pages, null


def _rest_selection(rest):
    """Octets de reste d'un SI3/SI4 : paramètres de sélection facultatifs (CSN.1, bit L/H puis valeurs)."""
    bits = np.unpackbits(np.frombuffer(bytes(rest), np.uint8))
    if not len(bits):
        return None
    if bits[0] == _PAD[0]:                 # « L » : absents
        return None
    v = [int(x) for x in bits[1:16]]
    if len(v) < 15:
        return None
    cro = int("".join(map(str, v[1:7])), 2)
    to = int("".join(map(str, v[7:10])), 2)
    return dict(cbq=v[0], cell_reselect_offset_db=2 * cro, temporary_offset_db=None if to == 7 else 10 * to,
                penalty_time_s=20 * int("".join(map(str, v[10:15])), 2) + 20)


def _csn(mod, name, data):
    """Octets de reste (CSN.1) décodés par pycrate → texte de l'arbre (repr), ou None. Les champs sont relevés
    par leur nom : la forme de la liste de valeurs (get_val) change avec chaque option présente."""
    try:
        import importlib
        o = getattr(importlib.import_module(f"pycrate_csn1dir.{mod}"), name).clone()
        o.from_bytes(bytes(data))
        return o.repr()
    except Exception:
        return None


def _csn_ints(rep, field):
    return [int(v) for v in _re.findall(rf"<{field} \(CSN1Bit\): (\d+)>", rep or "")]


def _si3_rest(rest):
    """SI3 : indicateurs du reste (TS 44.018 § 10.5.2.34) : GPRS (SI13 diffusé) et SI2quater diffusé."""
    rep = _csn("si3_rest_octet", "si3_rest_octet", rest)
    if rep is None:
        return {}
    return dict(gprs_ind="<gprs_indicator" in rep, si2quater_ind="<si2quater_indicator" in rep)


def _si2quater(rest):
    """SI2quater (TS 44.018 § 10.5.2.33b) : porteuses 4G (EARFCN, priorité, seuils) et 3G (UARFCN) vers
    lesquelles la cellule 2G renvoie les téléphones, et priorité de la 2G elle-même. Sans les identifiants
    des cellules voisines (codes d'embrouillage 3G, PCI 4G)."""
    rep = _csn("si2quater_rest_octets", "si2quater_rest_octets", rest)
    if rep is None:
        return dict(error="SI2quater illisible")
    from .lte_rrc import earfcn_dl
    out = dict(index=(_csn_ints(rep, "si2quater_index") or [None])[0], count=(_csn_ints(rep, "si2quater_count") or [None])[0])
    # chaque groupe « repeated_e_utran_neighbour_cells » : EARFCN (et largeur de mesure), puis priorité et seuils
    eu = []
    for grp in rep.split("<repeated_e_utran_neighbour_cells ")[1:]:
        grp = grp.split("<repeated_e_utran_neighbour_cells ")[0]
        prio = (_csn_ints(grp, "e_utran_priority") or [None])[0]
        hi = (_csn_ints(grp, "thresh_e_utran_high") or [None])[0]
        qrx = (_csn_ints(grp, "e_utran_qrxlevmin") or [None])[0]
        for n in _csn_ints(grp, "earfcn"):
            f = earfcn_dl(n) or {}
            eu.append(dict(earfcn=n, f_mhz=f.get("f_mhz"), band=f.get("band"), priority=prio,
                           thresh_high_db=None if hi is None else 2 * hi,
                           q_rxlevmin_dbm=None if qrx is None else -140 + 2 * qrx))
    out["eutran"] = eu
    out["utran"] = [dict(uarfcn=u, **{k: v for k, v in (_uarfcn(u) or {}).items()}) for u in _csn_ints(rep, "fdd_arfcn")]
    out["utran_priority"] = (_csn_ints(rep, "utran_priority") or [None])[0]
    out["geran_priority"] = (_csn_ints(rep, "geran_priority") or [None])[0]
    return out


def _uarfcn(u):
    from .lte_rrc import uarfcn_dl
    return uarfcn_dl(u)


def _neighbours(b16):
    """Liste de fréquences de 16 octets (TS 44.018 § 10.5.2.13) → ARFCN. Formats « bitmap 0 » (canaux 1–124)
    et « bitmap variable » (canal d'origine + 111 suivants) décodés ici ; formats à plages (1024, 512, 256,
    128) par pycrate. None si illisible."""
    b = bytes(b16)
    fmt = b[0] >> 6
    if fmt == 0:                                   # bitmap 0
        out = [124 - k for k in range(4) if (b[0] >> (3 - k)) & 1]
        for i in range(1, 16):
            out += [120 - 8 * (i - 1) - (7 - bit) for bit in range(7, -1, -1) if (b[i] >> bit) & 1]
        return sorted(out)
    if fmt == 2 and (b[0] >> 1) & 7 == 7:          # bitmap variable
        orig = ((b[0] & 1) << 9) | (b[1] << 1) | (b[2] >> 7)
        out = [orig]
        n = 1
        for i in range(2, 16):
            for bit in (range(6, -1, -1) if i == 2 else range(7, -1, -1)):
                if (b[i] >> bit) & 1:
                    out.append((orig + n) % 1024)
                n += 1
        return sorted(out)
    try:
        import pycrate_mobile.TS44018_IE as IE
        o = IE.NeighbourCellChan()
        o.from_bytes(b)
        return sorted(int(a) for a in o[3].get_alt().decode())
    except Exception:
        return None


def _mobile_ids(data, start):
    """Identités d'un message de paging : seulement leur type (IMSI, TMSI), jamais leur valeur."""
    kinds = []
    i = start
    if i < len(data):
        ln = data[i]
        if 0 < ln <= 9 and i + 1 + ln <= len(data):
            t = data[i + 1] & 7
            kinds.append({1: "imsi", 4: "tmsi"}.get(t, "aucune" if t == 0 else "autre"))
            i += 1 + ln
    if i + 1 < len(data) and data[i] == 0x17:          # identité 2 (IEI 0x17)
        ln = data[i + 1]
        if 0 < ln <= 9 and i + 2 + ln <= len(data):
            t = data[i + 2] & 7
            kinds.append({1: "imsi", 4: "tmsi"}.get(t, "autre"))
    return kinds


def parse_l3(data):
    """Message de 23 octets (BCCH ou CCCH) → dict lisible (type, opérateur, zone, voisines…)."""
    data = bytes(data)
    if len(data) < 3:
        return dict(type="?")
    if data[1] & 0x0F != 0x06:                          # pas un message RR (bourrage L2, etc.)
        return dict(type="bourrage" if data[1:3] == b"\x03\x01" or data[0] == 0x01 else "?")
    mt = data[2]
    if mt in PAGING:
        kinds = []
        if mt == 0x21:
            kinds = _mobile_ids(data, 4)
        elif mt == 0x22:
            kinds = ["tmsi", "tmsi"] + _mobile_ids(data, 12)[:1]
        elif mt == 0x24:
            kinds = ["tmsi"] * 4
        kinds = [k for k in kinds if k != "aucune"]
        return dict(type=f"paging{PAGING[mt]}", ids=kinds)
    if mt == 0x3F:
        return dict(type="immediate_assignment")
    if mt == 0x39:
        return dict(type="immediate_assignment_ext")
    if mt == 0x3A:
        return dict(type="immediate_assignment_reject")
    name = SI_NAMES.get(mt, f"RR 0x{mt:02x}")
    out = dict(type=name)
    try:
        if mt == 0x1B:                                   # SI3
            out["cell_id"] = (data[3] << 8) | data[4]
            out["mcc"], out["mnc"], out["lac"] = _lai(data[5:10])
            out["ccch_conf"] = data[10] & 7
            out["bs_ag_blks_res"] = (data[10] >> 3) & 7
            out["bs_pa_mfrms"] = (data[11] & 7) + 2          # multitrames entre deux appels d'un même groupe
            out["t3212_min"] = 6 * data[12]
            out.update(_cell_sel(data[14:16]))
            out.update(_rach(data[16:19]))
            sel = _rest_selection(data[19:23])
            if sel:
                out.update(sel)
            out.update(_si3_rest(data[19:23]))
        elif mt == 0x1C:                                 # SI4
            out["mcc"], out["mnc"], out["lac"] = _lai(data[3:8])
            out.update(_cell_sel(data[8:10]))
            out.update(_rach(data[10:13]))
            out.update(_si4_optional(data))
        elif mt in (0x1A, 0x02, 0x03):                   # SI2, SI2bis, SI2ter : voisines
            nb = _neighbours(data[3:19])
            out["neighbours"] = nb
            out["ba_ext"] = bool((data[3] >> 5) & 1)     # EXT-IND : la liste se poursuit dans d'autres messages
            if mt == 0x1A:
                out["ncc_permitted"] = [i for i in range(8) if (data[19] >> i) & 1]
                out.update(_rach(data[20:23]))
        elif mt == 0x07:                                 # SI2quater : 4G et 3G annoncées
            out.update(_si2quater(data[3:23]))
        elif mt == 0x19:                                 # SI1 : canaux de la cellule
            out["cell_channels"] = _neighbours(data[3:19])
            out.update(_rach(data[19:22]))
    except (IndexError, ValueError):
        out["error"] = "message tronqué"
    return out


def summarize(dec):
    """Résultat de decode_carrier → résumé de la cellule (identité, réseau, resélection, voisines, paging)."""
    msgs = [parse_l3(bytes.fromhex(b["hex"])) for b in dec.get("bcch", [])]
    cell = dict(bsic=None, si=sorted({m["type"] for m in msgs if m["type"].startswith("SI")}))
    if dec.get("sch"):
        bs = [s["bsic"] for s in dec["sch"]]
        cell["bsic"] = max(set(bs), key=bs.count)
        cell["sch_ok"] = len(dec["sch"])
    for m in msgs:
        for k in ("cell_id", "mcc", "mnc", "lac", "cell_reselect_offset_db", "temporary_offset_db", "penalty_time_s",
                  "rxlev_access_min_dbm", "reselect_hysteresis_db", "cell_barred", "t3212_min", "ccch_conf",
                  "bs_ag_blks_res", "bs_pa_mfrms"):
            if k in m and k not in cell:
                cell[k] = m[k]
        if m["type"] in ("SI2", "SI2bis", "SI2ter") and m.get("neighbours") is not None:
            cell["neighbours"] = sorted(set(cell.get("neighbours", [])) | set(m["neighbours"]))
        if m["type"] == "SI2" and "ba_ext" in m:
            cell["ba_ext"] = m["ba_ext"]
        if m["type"] == "SI3":
            for k in ("gprs_ind", "si2quater_ind"):
                if k in m:
                    cell[k] = m[k]
        if m["type"] == "SI2quater" and "eutran" in m:
            q = cell.setdefault("si2quater", dict(eutran=[], utran=[], parts=[]))
            if m.get("index") not in q["parts"]:
                q["parts"].append(m.get("index"))
                q["eutran"] += [e for e in m["eutran"] if e["earfcn"] not in {x["earfcn"] for x in q["eutran"]}]
                q["utran"] += [u for u in m["utran"] if u["uarfcn"] not in {x["uarfcn"] for x in q["utran"]}]
            q["count"] = m.get("count")
            for k in ("geran_priority", "utran_priority"):
                if m.get(k) is not None:
                    q[k] = m[k]
        if m["type"] == "SI1" and m.get("cell_channels"):
            cell["cell_channels"] = m["cell_channels"]
        if m["type"] == "SI4" and m.get("cbch") and "cbch" not in cell:
            cell["cbch"] = dict(m["cbch"])
    rx = dec.get("cbch_rx")
    if rx:
        cb = cell.setdefault("cbch", {})
        cb.update(blocks=rx["blocks"], decoded=rx["decoded"], null=rx["null"])
        msgs, seen = [], set()
        for h in rx["pages"]:
            msg = parse_cb_message(bytes.fromhex(h))
            key = (msg["serial"], msg["message_id"], msg["page"])
            if key not in seen:
                seen.add(key)
                msgs.append(msg)
        cb["messages"] = msgs
    if "mcc" in cell:
        from .lte_rrc import operator_name
        cell["operator"] = operator_name(cell["mcc"], cell["mnc"])
    pg = [parse_l3(bytes.fromhex(h)) for h in dec.get("ccch", {}).get("paging", [])]
    ids = [k for p in pg if p["type"].startswith("paging") for k in p.get("ids", [])]
    cell["ccch"] = dict(blocks=dec.get("ccch", {}).get("blocks", 0), decoded=len(pg),
                        paging_msgs=sum(1 for p in pg if p["type"].startswith("paging")),
                        paging_ids=len(ids), imsi=ids.count("imsi"), tmsi=ids.count("tmsi"),
                        assignments=sum(1 for p in pg if p["type"].startswith("immediate_assignment")),
                        seconds=dec.get("seconds"))
    return cell


# ------------------------------------------------------------------ voie montante : salves des téléphones

ACCESS_US = (230.0, 420.0)       # salve d'accès (RACH) : 88 bits utiles ≈ 325 µs
NORMAL_US = (450.0, 650.0)       # salve normale : 148 bits ≈ 546 µs


def uplink_bursts(x, fs, f_rel, thr_db=8.0):
    """Salves reçues sur un canal montant (téléphones vers la station), comptées sans rien décoder.

    Un téléphone qui s'inscrit, envoie un SMS ou répond à un appel commence par une salve d'accès (RACH,
    ≈ 325 µs) ; les échanges qui suivent utilisent des salves normales (≈ 546 µs). On ne mesure que la durée
    et le niveau des salves : ni identité, ni contenu. → dict(seconds, access, normal, access_per_s,
    normal_per_s, floor_db) ; floor_db : bruit du canal (relatif, pour comparer deux canaux)."""
    w = baseband(np.asarray(x, np.complex64), fs, f_rel)
    p = np.abs(w) ** 2
    k = 8                                       # ≈ 7,4 µs : lisse le bruit sans écraser les fronts
    p = np.convolve(p, np.ones(k) / k, mode="same")
    floor = float(np.median(p)) + 1e-20
    on = p > floor * 10 ** (thr_db / 10)
    seconds = len(p) / FS
    d = np.diff(np.concatenate([[0], on.astype(np.int8), [0]]))
    starts, ends = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
    # trous de moins de 15 µs (creux de la modulation) : même salve
    runs = []
    for a, b in zip(starts, ends):
        if runs and (a - runs[-1][1]) / FS < 15e-6:
            runs[-1][1] = b
        else:
            runs.append([a, b])
    n_acc = n_norm = 0
    for a, b in runs:
        us = (b - a) / FS * 1e6
        if ACCESS_US[0] <= us <= ACCESS_US[1]:
            n_acc += 1
        elif NORMAL_US[0] <= us <= NORMAL_US[1]:
            n_norm += 1
    return dict(seconds=round(seconds, 2), access=n_acc, normal=n_norm,
                access_per_s=round(n_acc / max(seconds, 1e-3), 2), normal_per_s=round(n_norm / max(seconds, 1e-3), 2),
                floor_db=round(float(10 * np.log10(floor)), 1))


def uplink_mhz(f_dl_mhz):
    """Fréquence montante associée à une balise : 45 MHz plus bas en 900, 95 MHz en 1800."""
    return round(f_dl_mhz - (95.0 if f_dl_mhz > 1500 else 45.0), 1)
