"""LTE (4G) en réception passive : cellules, MIB et SIB1.

Chaîne (3GPP TS 36.211 / 36.212 / 36.213, FDD, préfixe cyclique normal) :
  1. recherche des porteuses : corrélation du PSS (3 racines Zadoff-Chu) sur
     une grille de 100 kHz et de décalages de fréquence ;
  2. SSS → identité de cellule (PCI = 3·N_ID1 + N_ID2) et début de trame ;
  3. PBCH → MIB (largeur, PHICH, numéro de trame), avec 1, 2 ou 4 antennes
     (diversité d'émission SFBC) ;
  4. sous-trame 5 des trames paires : PCFICH (CFI), PDCCH (DCI 1A / 1C
     brouillée par SI-RNTI), PDSCH (QPSK, turbo-code) → SIB1 : opérateur
     (MCC/MNC), code de zone (TAC), identité de cellule sur 28 bits.

Rien n'est émis : on ne lit que ce que les antennes diffusent à tous.
Le décalage mesuré par rapport au raster de 100 kHz donne aussi l'erreur
d'horloge du HackRF (les stations de base sont précises à 0,05 ppm).
"""
from __future__ import annotations

import math
from collections import OrderedDict
from fractions import Fraction
from functools import lru_cache

import numpy as np
from scipy import fft as sfft

from . import lte_rrc

FFT_WORKERS = -1     # fils des grandes FFT ; 1 dans un processus de décodage (les autres cœurs sont déjà occupés)

SC = 15e3
NRB_LIST = (6, 15, 25, 50, 75, 100)
NFFT = {6: 128, 15: 256, 25: 512, 50: 1024, 75: 1536, 100: 2048}
FS_SEARCH = 1.92e6
PERM = (1, 17, 9, 25, 5, 21, 13, 29, 3, 19, 11, 27, 7, 23, 15, 31,
        0, 16, 8, 24, 4, 20, 12, 28, 2, 18, 10, 26, 6, 22, 14, 30)      # code convolutif (tab. 5.1.4-2)
PERM_TC = (0, 16, 8, 24, 4, 20, 12, 28, 2, 18, 10, 26, 6, 22, 14, 30,
           1, 17, 9, 25, 5, 21, 13, 29, 3, 19, 11, 27, 7, 23, 15, 31)  # turbo-code (tab. 5.1.4-1)
SI_RNTI = 0xFFFF
P_RNTI = 0xFFFE      # appels de recherche (paging)
BIG = 50.0


# ---------------------------------------------------------------- séquences

def _lfsr(init, taps, total):
    x = np.zeros(total, np.uint8)
    x[:31] = init
    n = 0
    while n + 31 < total:
        m = min(28, total - 31 - n)
        acc = x[n:n + m].copy()
        for t in taps:
            acc ^= x[n + t:n + t + m]
        x[n + 31:n + 31 + m] = acc
        n += m
    return x


@lru_cache(maxsize=1)
def _x1(total=1600 + 40000):
    init = np.zeros(31, np.uint8)
    init[0] = 1
    return _lfsr(init, (3,), total)


@lru_cache(maxsize=512)
def gold(c_init: int, n: int) -> np.ndarray:
    """Séquence pseudo-aléatoire de longueur 31 (§ 7.2), n bits."""
    total = 1600 + n + 31
    init = np.array([(c_init >> i) & 1 for i in range(31)], np.uint8)
    x2 = _lfsr(init, (1, 2, 3), total)
    x1 = _x1()
    if len(x1) < total:
        x1 = _lfsr(np.r_[1, np.zeros(30, np.uint8)].astype(np.uint8), (3,), total)
    return (x1[1600:1600 + n] ^ x2[1600:1600 + n]).astype(np.uint8)


def pss_seq(nid2: int) -> np.ndarray:
    u = (25, 29, 34)[nid2]
    n = np.arange(62)
    return np.where(n < 31, np.exp(-1j * np.pi * u * n * (n + 1) / 63),
                    np.exp(-1j * np.pi * u * (n + 1) * (n + 2) / 63))


def _mseq(taps):
    x = [0, 0, 0, 0, 1]
    for i in range(26):
        x.append(sum(x[i + t] for t in taps) % 2)
    return 1 - 2 * np.array(x)


_S = _mseq((2, 0))
_C = _mseq((3, 0))
_Z = _mseq((4, 2, 1, 0))


@lru_cache(maxsize=2048)
def sss_seq(nid1: int, nid2: int, sf: int) -> np.ndarray:
    qp = nid1 // 30
    q = (nid1 + qp * (qp + 1) // 2) // 30
    mp = nid1 + q * (q + 1) // 2
    m0 = mp % 31
    m1 = (m0 + mp // 31 + 1) % 31
    n = np.arange(31)
    s0, s1 = _S[(n + m0) % 31], _S[(n + m1) % 31]
    c0, c1 = _C[(n + nid2) % 31], _C[(n + nid2 + 3) % 31]
    z0, z1 = _Z[(n + m0 % 8) % 31], _Z[(n + m1 % 8) % 31]
    d = np.empty(62)
    if sf == 0:
        d[0::2], d[1::2] = s0 * c0, s1 * c1 * z0
    else:
        d[0::2], d[1::2] = s1 * c0, s0 * c1 * z1
    return d


def sss_table(nid2: int) -> np.ndarray:
    """(2, 168, 62) : sous-trame 0 puis 5."""
    return np.array([[sss_seq(n1, nid2, sf) for n1 in range(168)] for sf in (0, 5)])


# ---------------------------------------------------------------- grille OFDM

def cp_lengths(n):
    return 160 * n // 2048, 144 * n // 2048


@lru_cache(maxsize=16)
def sym_starts(n: int) -> np.ndarray:
    """Début de la partie utile des 14 symboles d'une sous-trame (en échantillons)."""
    cp0, cp = cp_lengths(n)
    out, pos = [], 0
    for l in range(14):
        pos += cp0 if l % 7 == 0 else cp
        out.append(pos)
        pos += n
    return np.array(out)


def k_to_bin(k, n_rb, n):
    kr = np.asarray(k) - 6 * n_rb
    return np.where(kr < 0, kr + n, kr + 1)


def ofdm_demod(y, start, n_rb, n=None, backoff=None):
    """Grille (14, 12·N_RB) d'une sous-trame commençant à l'échantillon start."""
    n = n or NFFT[n_rb]
    cp0, cp = cp_lengths(n)
    bo = cp // 3 if backoff is None else backoff
    st = sym_starts(n)
    idx = start + st[:, None] - bo + np.arange(n)[None, :]
    if idx.min() < 0 or idx.max() >= len(y):
        return None
    f = np.fft.fft(y[idx], axis=1)
    # le recul de « bo » échantillons tourne la phase de exp(-2jπ·bin·bo/n) : on le retire
    bins = k_to_bin(np.arange(12 * n_rb), n_rb, n)
    ramp = np.exp(2j * np.pi * np.where(bins >= n // 2, bins - n, bins) * bo / n)
    return f[:, bins] * ramp[None, :] / np.sqrt(n)


def ofdm_mod(grid_sf, n_rb, n=None):
    """Sous-trame (14, 12·N_RB) → échantillons (avec préfixes cycliques)."""
    n = n or NFFT[n_rb]
    cp0, cp = cp_lengths(n)
    bins = k_to_bin(np.arange(12 * n_rb), n_rb, n)
    out = []
    for l in range(14):
        f = np.zeros(n, complex)
        f[bins] = grid_sf[l]
        t = np.fft.ifft(f) * np.sqrt(n)
        c = cp0 if l % 7 == 0 else cp
        out.append(np.r_[t[-c:], t])
    return np.concatenate(out)


# ---------------------------------------------------------------- CRS et canal

@lru_cache(maxsize=4096)
def crs_values(cell: int, ns: int, l: int, n_rb: int) -> np.ndarray:
    c_init = (1 << 10) * (7 * (ns + 1) + l + 1) * (2 * cell + 1) + 2 * cell + 1
    c = gold(c_init, 440).astype(float)
    r = ((1 - 2 * c[0::2]) + 1j * (1 - 2 * c[1::2])) / math.sqrt(2)
    return r[np.arange(2 * n_rb) + 110 - n_rb]


def crs_k(port, l, ns, cell, n_rb):
    if port in (0, 1):
        nu = (0 if port == 0 else 3) if l == 0 else (3 if port == 0 else 0)
    else:
        nu = 3 * (ns % 2) if port == 2 else 3 + 3 * (ns % 2)
    return 6 * np.arange(2 * n_rb) + (nu + cell % 6) % 6


def crs_symbols(port):
    """Symboles (dans la sous-trame) portant le CRS d'un port."""
    return (0, 4, 7, 11) if port < 2 else (1, 8)


def crs_mask(n_rb, cell, ports, nsym=14):
    m = np.zeros((nsym, 12 * n_rb), bool)
    for p in range(ports):
        for l in crs_symbols(p):
            m[l, crs_k(p, l % 7, l // 7, cell, n_rb)] = True
    return m


def channel_estimate(grid, cell, n_rb, ports, sf_slot0=0):
    """Estimation par port : LS sur le CRS, lissage, interpolation fréquence puis temps.

    Renvoie H (ports, 14, K), la puissance moyenne du CRS et un RSB estimé (dB)."""
    K = 12 * n_rb
    H = np.zeros((ports, 14, K), complex)
    kk = np.arange(K)
    pw, nz = [], []
    for p in range(ports):
        syms = crs_symbols(p)
        est = []
        for l in syms:
            ns = sf_slot0 + l // 7
            k = crs_k(p, l % 7, ns, cell, n_rb)
            ls = grid[l, k] * np.conj(crs_values(cell, ns, l % 7, n_rb))
            if len(ls) >= 3:
                sm = np.convolve(ls, [0.25, 0.5, 0.25], mode="same")
                sm[0], sm[-1] = ls[0] * 0.5 + ls[1] * 0.5, ls[-1] * 0.5 + ls[-2] * 0.5
            else:
                sm = ls
            pw.append(np.mean(np.abs(ls) ** 2))
            nz.append(np.mean(np.abs(ls - sm) ** 2) / (1 - 0.375) if len(ls) >= 3 else 0)
            est.append(np.interp(kk, k, sm.real) + 1j * np.interp(kk, k, sm.imag))
        est = np.array(est)
        sy = np.array(syms, float)
        for l in range(14):
            if l <= sy[0]:
                H[p, l] = est[0] if len(sy) == 1 else est[0] + (est[1] - est[0]) * (l - sy[0]) / (sy[1] - sy[0])
            elif l >= sy[-1]:
                H[p, l] = est[-1] if len(sy) == 1 else est[-1] + (est[-1] - est[-2]) * (l - sy[-1]) / (sy[-1] - sy[-2])
            else:
                j = np.searchsorted(sy, l) - 1
                a = (l - sy[j]) / (sy[j + 1] - sy[j])
                H[p, l] = est[j] * (1 - a) + est[j + 1] * a
    total = float(np.mean(pw))
    noise = float(np.mean(nz)) + 1e-12
    power = max(total - noise, 1e-12)        # puissance du CRS seul (le bruit retiré)
    snr = 10 * math.log10(power / noise)
    return H, power, snr


def txd_decode(r, h, ports):
    """Égalisation (filtre adapté) + décodage SFBC. r (M,), h (ports, M)."""
    if ports == 1:
        return np.conj(h[0]) * r
    out = np.zeros(len(r), complex)
    if ports == 2:
        pairs = [(0, 1, 0)]
        step = 2
    else:
        pairs = [(0, 2, 0), (1, 3, 2)]
        step = 4
    for pa, pb, off in pairs:
        i0 = np.arange(off, len(r) - 1, step)
        i1 = i0 + 1
        h0 = 0.5 * (h[pa, i0] + h[pa, i1])
        h1 = 0.5 * (h[pb, i0] + h[pb, i1])
        r0, r1 = r[i0], r[i1]
        out[i0] = np.conj(h0) * r0 + h1 * np.conj(r1)
        out[i1] = np.conj(h0) * r1 - h1 * np.conj(r0)
    return out * math.sqrt(2)


def txd_encode(x, ports):
    """Précodage SFBC (émetteur de test) : x (M,) → y (ports, M)."""
    M = len(x)
    y = np.zeros((ports, M), complex)
    if ports == 1:
        y[0] = x
        return y
    s = 1 / math.sqrt(2)
    if ports == 2:
        a, b = x[0::2], x[1::2]
        y[0, 0::2], y[1, 0::2] = a, -np.conj(b)
        y[0, 1::2], y[1, 1::2] = b, np.conj(a)
        return y * s
    a, b, c, d = x[0::4], x[1::4], x[2::4], x[3::4]
    y[0, 0::4], y[2, 0::4] = a, -np.conj(b)
    y[0, 1::4], y[2, 1::4] = b, np.conj(a)
    y[1, 2::4], y[3, 2::4] = c, -np.conj(d)
    y[1, 3::4], y[3, 3::4] = d, np.conj(c)
    return y * s


def qpsk_llr(sym):
    return np.ravel(np.column_stack([sym.real, sym.imag]))


def qpsk_mod(bits):
    b = np.asarray(bits, float).reshape(-1, 2)
    return ((1 - 2 * b[:, 0]) + 1j * (1 - 2 * b[:, 1])) / math.sqrt(2)


# ---------------------------------------------------------------- CRC

def crc_bits(bits, poly: int, width: int) -> np.ndarray:
    reg = 0
    top = 1 << width
    for b in bits:
        reg = (reg << 1) | int(b)
        if reg & top:
            reg ^= poly | top
    for _ in range(width):
        reg <<= 1
        if reg & top:
            reg ^= poly | top
    return np.array([(reg >> (width - 1 - i)) & 1 for i in range(width)], np.uint8)


def crc16(bits):
    return crc_bits(bits, 0x1021, 16)


def crc24a(bits):
    return crc_bits(bits, 0x864CFB, 24)


def int_bits(v, n):
    return np.array([(v >> (n - 1 - i)) & 1 for i in range(n)], np.uint8)


# ---------------------------------------------------------------- code convolutif

_G = (0o133, 0o171, 0o165)


@lru_cache(maxsize=1)
def _conv_tables():
    out = np.zeros((64, 2, 3), np.int8)
    for s in range(64):
        for b in range(2):
            reg = (b << 6) | s
            for i, g in enumerate(_G):
                out[s, b, i] = bin(reg & g).count("1") & 1
    return out


def conv_encode(bits):
    """Code convolutif 1/3 à queue circulaire (§ 5.1.3.1) → (3, K)."""
    c = np.asarray(bits, np.uint8)
    K = len(c)
    s = 0
    for j in range(1, 7):
        s |= int(c[K - j]) << (6 - j)
    out = _conv_tables()
    d = np.zeros((3, K), np.uint8)
    for k in range(K):
        b = int(c[k])
        d[:, k] = out[s, b]
        s = ((b << 6) | s) >> 1
    return d


def viterbi_tb(llr):
    """Décodage de Viterbi d'un code à queue circulaire. llr (3, K), > 0 = bit 0."""
    K = llr.shape[1]
    L = np.concatenate([llr, llr, llr], axis=1).T            # (3K, 3)
    exp = 1.0 - 2.0 * _conv_tables()                          # (64, 2, 3)
    ns = np.arange(64)
    b = ns >> 5
    p0 = (ns & 31) << 1
    p1 = p0 | 1
    e0 = exp[p0, b]                                           # (64, 3)
    e1 = exp[p1, b]
    bm0 = L @ e0.T                                            # (3K, 64)
    bm1 = L @ e1.T
    metric = np.zeros(64)
    T = 3 * K
    dec = np.zeros((T, 64), bool)
    for t in range(T):
        m0 = metric[p0] + bm0[t]
        m1 = metric[p1] + bm1[t]
        ch = m1 > m0
        metric = np.where(ch, m1, m0)
        metric -= metric.max()
        dec[t] = ch
    s = int(np.argmax(metric))
    bits = np.zeros(T, np.uint8)
    for t in range(T - 1, -1, -1):
        bits[t] = s >> 5
        s = ((s & 31) << 1) | int(dec[t, s])
    return bits[K:2 * K]


def _subblock(D: int, stream2: bool = False, perm=PERM) -> np.ndarray:
    """Sortie de l'entrelaceur de sous-bloc à 32 colonnes : indices, -1 = vide."""
    R = -(-D // 32)
    nd = 32 * R - D
    y = np.r_[-np.ones(nd, int), np.arange(D)]
    if not stream2:
        return y.reshape(R, 32)[:, list(perm)].T.reshape(-1)
    Kpi = 32 * R
    k = np.arange(Kpi)
    pi = (np.array(perm)[k // R] + 32 * (k % R) + 1) % Kpi
    return y[pi]


@lru_cache(maxsize=64)
def conv_rm_map(D: int):
    v = _subblock(D)
    st, pos = [], []
    for i in range(3):
        for j in v:
            if j >= 0:
                st.append(i)
                pos.append(j)
    return np.array(st), np.array(pos)


def conv_rate_match(d, E):
    st, pos = conv_rm_map(d.shape[1])
    w = d[st, pos]
    return w[np.arange(E) % len(w)]


def conv_rate_dematch(e_llr, D):
    st, pos = conv_rm_map(D)
    out = np.zeros((3, D))
    idx = np.arange(len(e_llr)) % len(st)
    np.add.at(out, (st[idx], pos[idx]), e_llr)
    return out


# ---------------------------------------------------------------- turbo-code

_CB_K = ([40 + 8 * i for i in range(60)] + [512 + 16 * i for i in range(1, 33)]
         + [1024 + 32 * i for i in range(1, 33)] + [2048 + 64 * i for i in range(1, 65)])
# Entrelaceur QPP (TS 36.212, tableau 5.1.3-3) : f1, f2 pour chaque taille K
_F1 = (3, 7, 19, 7, 7, 11, 5, 11, 7, 41, 103, 15, 9, 17, 9, 21, 101, 21, 57, 23, 13, 27, 11, 27, 85, 29, 33, 15,
       17, 33, 103, 19, 19, 37, 19, 21, 21, 115, 193, 21, 133, 81, 45, 23, 243, 151, 155, 25, 51, 47, 91, 29, 29,
       247, 29, 89, 91, 157, 55, 31, 17, 35, 227, 65, 19, 37, 41, 39, 185, 43, 21, 155, 79, 139, 23, 217, 25, 17,
       127, 25, 239, 17, 137, 215, 29, 15, 147, 29, 59, 65, 55, 31, 17, 171, 67, 35, 19, 39, 19, 199, 21, 211, 21,
       43, 149, 45, 49, 71, 13, 17, 25, 183, 55, 127, 27, 29, 29, 57, 45, 31, 59, 185, 113, 31, 17, 171, 209, 253,
       367, 265, 181, 39, 27, 127, 143, 43, 29, 45, 157, 47, 13, 111, 443, 51, 51, 451, 257, 57, 313, 271, 179, 331,
       363, 375, 127, 31, 33, 43, 33, 477, 35, 233, 357, 337, 37, 71, 71, 37, 39, 127, 39, 39, 31, 113, 41, 251, 43,
       21, 43, 45, 45, 161, 89, 323, 47, 23, 47, 263)
_F2 = (10, 12, 42, 16, 18, 20, 22, 24, 26, 84, 90, 32, 34, 108, 38, 120, 84, 44, 46, 48, 50, 52, 36, 56, 58, 60, 62,
       32, 198, 68, 210, 36, 74, 76, 78, 120, 82, 84, 86, 44, 90, 46, 94, 48, 98, 40, 102, 52, 106, 72, 110, 168,
       114, 58, 118, 180, 122, 62, 84, 64, 66, 68, 420, 96, 74, 76, 234, 80, 82, 252, 86, 44, 120, 92, 94, 48, 98,
       80, 102, 52, 106, 48, 110, 112, 114, 58, 118, 60, 122, 124, 84, 64, 66, 204, 140, 72, 74, 76, 78, 240, 82,
       252, 86, 88, 60, 92, 846, 48, 28, 80, 102, 104, 954, 96, 110, 112, 114, 116, 354, 120, 610, 124, 420, 64, 66,
       136, 420, 216, 444, 456, 468, 80, 164, 504, 172, 88, 300, 92, 188, 96, 28, 240, 204, 104, 212, 192, 220, 336,
       228, 232, 236, 120, 244, 248, 168, 64, 130, 264, 134, 408, 138, 280, 142, 480, 146, 444, 120, 152, 462, 234,
       158, 80, 96, 902, 166, 336, 170, 86, 174, 176, 178, 120, 182, 184, 186, 94, 190, 480)


def cb_size(B: int) -> int:
    for K in _CB_K:
        if K >= B:
            return K
    raise ValueError("bloc trop long (segmentation non gérée)")


@lru_cache(maxsize=64)
def qpp(K: int) -> np.ndarray:
    i = _CB_K.index(K)
    f1, f2 = _F1[i], _F2[i]
    n = np.arange(K, dtype=np.int64)
    return (f1 * n + f2 * n * n) % K


@lru_cache(maxsize=1)
def _rsc():
    nxt = np.zeros((8, 2), int)
    par = np.zeros((8, 2), int)
    for s in range(8):
        s1, s2, s3 = (s >> 2) & 1, (s >> 1) & 1, s & 1
        for u in range(2):
            a = u ^ s2 ^ s3
            par[s, u] = a ^ s1 ^ s3
            nxt[s, u] = (a << 2) | (s1 << 1) | s2
    # deux transitions entrantes par état
    prev = [[] for _ in range(8)]
    for s in range(8):
        for u in range(2):
            prev[nxt[s, u]].append((s, u))
    ps = np.array([[p[0][0], p[1][0]] for p in prev])
    pu = np.array([[p[0][1], p[1][1]] for p in prev])
    return nxt, par, ps, pu


def _rsc_encode(c):
    nxt, par, _, _ = _rsc()
    s = 0
    z = np.zeros(len(c) + 3, np.uint8)
    x = np.zeros(len(c) + 3, np.uint8)
    for k, u in enumerate(c):
        x[k], z[k] = u, par[s, u]
        s = nxt[s, u]
    for k in range(len(c), len(c) + 3):
        s1, s2, s3 = (s >> 2) & 1, (s >> 1) & 1, s & 1
        u = s2 ^ s3
        x[k], z[k] = u, par[s, u]
        s = nxt[s, u]
    return x, z


def turbo_encode(c):
    """Turbo-code 1/3 (§ 5.1.3.2) → d (3, K+4)."""
    K = len(c)
    x, z = _rsc_encode(c)
    xp, zp = _rsc_encode(np.asarray(c)[qpp(K)])
    d = np.zeros((3, K + 4), np.uint8)
    d[0, :K], d[1, :K], d[2, :K] = x[:K], z[:K], zp[:K]
    d[0, K:], d[1, K:], d[2, K:] = (x[K], z[K + 1], xp[K], zp[K + 1]), (z[K], x[K + 2], zp[K], xp[K + 2]), \
        (x[K + 1], z[K + 2], xp[K + 1], zp[K + 2])
    return d


def _bcjr(Lu, Lp):
    """Max-log-MAP d'un codeur RSC terminé. Lu, Lp (T,) avec T = K+3. → LLR a posteriori (T,)."""
    nxt, par, ps, pu = _rsc()
    T = len(Lu)
    # gamma[t, s, u]
    su = 1.0 - 2.0 * np.arange(2)
    g = 0.5 * (Lu[:, None, None] * su[None, None, :] + Lp[:, None, None] * (1.0 - 2.0 * par[None, :, :]))
    gin = g[:, ps, pu]                       # (T, 8, 2) transitions entrantes de chaque état
    alpha = np.full((T + 1, 8), -1e9)
    alpha[0, 0] = 0
    for t in range(T):
        a = alpha[t][ps] + gin[t]
        alpha[t + 1] = a.max(axis=1)
        alpha[t + 1] -= alpha[t + 1].max()
    beta = np.full((T + 1, 8), -1e9)
    beta[T, 0] = 0
    for t in range(T - 1, -1, -1):
        b = g[t] + beta[t + 1][nxt]
        beta[t] = b.max(axis=1)
        beta[t] -= beta[t].max()
    tot = alpha[:T, :, None] + g + beta[1:][:, nxt]   # (T, 8, 2)
    return tot[:, :, 0].max(axis=1) - tot[:, :, 1].max(axis=1)


def turbo_decode(L, K, F, check, iters=8):
    """L (3, K+4) LLR des flux d0, d1, d2. check(bits) → bool (CRC). → bits ou None."""
    pi = qpp(K)
    d0, d1, d2 = L
    ls = d0[:K].copy()
    lp1 = d1[:K].copy()
    ls[:F] = BIG
    lp1[:F] = BIG
    lu1 = np.r_[ls, d0[K], d2[K], d1[K + 1]]
    lpa = np.r_[lp1, d1[K], d0[K + 1], d2[K + 1]]
    lsi = ls[pi]
    lu2t = np.r_[d0[K + 2], d2[K + 2], d1[K + 3]]
    lpb = np.r_[d2[:K], d1[K + 2], d0[K + 3], d2[K + 3]]
    la = np.zeros(K)
    for _ in range(iters):
        app1 = _bcjr(np.r_[ls + la, lu1[K:]], lpa)[:K]
        le1 = 0.75 * (app1 - ls - la)
        la2 = le1[pi]
        app2 = _bcjr(np.r_[lsi + la2, lu2t], lpb)[:K]
        le2 = 0.75 * (app2 - lsi - la2)
        la = np.zeros(K)
        la[pi] = le2
        post = np.zeros(K)
        post[pi] = app2
        bits = (post < 0).astype(np.uint8)
        if check(bits):
            return bits
    return None


@lru_cache(maxsize=64)
def turbo_rm_map(K: int, F: int):
    """Tampon circulaire (§ 5.1.4.1) : (flux, position) de chaque case, -1 = vide."""
    D = K + 4
    v0 = _subblock(D, perm=PERM_TC)
    v2 = _subblock(D, stream2=True, perm=PERM_TC)
    st = np.empty(3 * len(v0), int)
    pos = np.empty(3 * len(v0), int)
    n = len(v0)
    st[:n], pos[:n] = 0, v0
    st[n::2], pos[n::2] = 1, v0
    st[n + 1::2], pos[n + 1::2] = 2, v2
    null = pos < 0
    null |= (st < 2) & (pos < F) & (pos >= 0)
    R = -(-D // 32)
    return st, pos, ~null, R


def _turbo_positions(K, F, rv, E):
    st, pos, valid, R = turbo_rm_map(K, F)
    ncb = len(st)
    k0 = R * (2 * math.ceil(ncb / (8 * R)) * rv + 2)
    order = (k0 + np.arange(ncb)) % ncb
    order = order[valid[order]]
    sel = order[np.arange(E) % len(order)]
    return st[sel], pos[sel]


def turbo_rate_match(d, F, rv, E):
    K = d.shape[1] - 4
    s, p = _turbo_positions(K, F, rv, E)
    return d[s, p]


def turbo_rate_dematch(e_llr, K, F, rv, acc=None):
    s, p = _turbo_positions(K, F, rv, len(e_llr))
    out = np.zeros((3, K + 4)) if acc is None else acc
    np.add.at(out, (s, p), e_llr)
    return out


# ---------------------------------------------------------------- tailles de bloc (TS 36.213)

# Tableau 7.1.7.2.1-1, colonnes N_PRB = 2 et 3 (DCI 1A avec SI-RNTI)
TBS_1A = {
    2: (32, 56, 72, 104, 120, 144, 176, 224, 256, 296, 328, 376, 440, 488, 552, 600, 632, 696, 776, 840, 904,
        1000, 1064, 1128, 1192, 1256, 1384),
    3: (56, 88, 144, 176, 208, 224, 256, 328, 392, 456, 504, 584, 680, 744, 840, 904, 968, 1064, 1160, 1288, 1384,
        1480, 1608, 1736, 1800, 1864, 1992),
}
TBS_1C = (40, 56, 72, 120, 136, 144, 176, 208, 224, 256, 280, 296, 328, 336, 392, 488, 552, 600, 632, 696, 776,
          840, 904, 1000, 1064, 1128, 1224, 1288, 1384, 1480, 1608, 1736)


def rbg_size(n_rb):
    return 1 if n_rb <= 10 else 2 if n_rb <= 26 else 3 if n_rb <= 63 else 4


def n_gap(n_rb, gap1=True):
    if n_rb <= 10:
        return -(-n_rb // 2)
    if n_rb == 11:
        return 4
    if n_rb <= 19:
        return 8
    if n_rb <= 26:
        return 12
    if n_rb <= 44:
        return 18
    if n_rb <= 49:
        return 27
    if n_rb <= 63:
        return 27 if gap1 else 9
    if n_rb <= 79:
        return 32 if gap1 else 16
    return 48 if gap1 else 16


def n_vrb_dl(n_rb, gap1=True):
    g = n_gap(n_rb, gap1)
    return 2 * min(g, n_rb - g) if gap1 else (n_rb // (2 * g)) * 2 * g


def riv_bits(n):
    return math.ceil(math.log2(n * (n + 1) / 2))


def from_riv(riv, n, n_vrb):
    L, start = riv // n + 1, riv % n
    if L > n_vrb - start:
        L, start = n - riv // n + 1, n - riv % n - 1
    return L, start


def to_riv(L, start, n):
    return n * (L - 1) + start if (L - 1) <= n // 2 else n * (n - L + 1) + n - 1 - start


def dci_sizes(n_rb):
    s1a = 15 + riv_bits(n_rb)
    if s1a in (12, 14, 16, 20, 24, 26, 32, 40, 44, 56):
        s1a += 1
    step = 2 if n_rb < 50 else 4
    nv = n_vrb_dl(n_rb) // step
    s1c = (1 if n_rb >= 50 else 0) + riv_bits(nv) + 5
    return s1a, s1c


def distributed_prbs(n_rb, L, start, gap1=True):
    """Blocs virtuels distribués → blocs physiques des deux tranches (§ 6.2.3.2)."""
    P = rbg_size(n_rb)
    Ng = n_gap(n_rb, gap1)
    Nt = n_vrb_dl(n_rb, True) if gap1 else 2 * Ng
    n_row = -(-Nt // (4 * P)) * P
    n_null = 4 * n_row - Nt
    s0, s1 = [], []
    for i in range(L):
        v = i + start
        t = v % Nt
        blk = Nt * (v // Nt)
        a = 2 * n_row * (t % 2) + t // 2 + blk
        b = n_row * (t % 4) + t // 4 + blk
        if n_null and t >= Nt - n_null and t % 2 == 1:
            odd = a - n_row
        elif n_null and t >= Nt - n_null and t % 2 == 0:
            odd = a - n_row + n_null // 2
        elif n_null and t < Nt - n_null and t % 4 >= 2:
            odd = b - n_null // 2
        else:
            odd = b
        even = (odd + Nt // 2) % Nt + blk
        for val, lst in ((odd, s0), (even, s1)):
            lst.append(val if val < Nt // 2 else val + Ng - Nt // 2)
    return sorted(s0), sorted(s1)


def parse_dci(bits, n_rb, fmt):
    b = list(bits)
    pos = 0

    def u(n):
        nonlocal pos
        v = 0
        for x in b[pos:pos + n]:
            v = (v << 1) | int(x)
        pos += n
        return v

    if fmt == "1A":
        if u(1) != 1:
            return None
        dist = u(1)
        riv = u(riv_bits(n_rb))
        mcs, _harq, ndi, rv, tpc = u(5), u(3), u(1), u(2), u(2)
        gap1 = not (dist and n_rb >= 50 and ndi)
        nv = n_vrb_dl(n_rb, gap1) if dist else n_rb
        L, start = from_riv(riv, n_rb, nv)
        if start + L > (nv if dist else n_rb) or mcs > 26:
            return None
        nprb = 3 if tpc & 1 else 2
        tbs = TBS_1A[nprb][mcs]
        if dist:
            prb = distributed_prbs(n_rb, L, start, gap1)
        else:
            prb = (list(range(start, start + L)),) * 2
        return {"format": "1A", "distributed": bool(dist), "L": L, "start": start, "mcs": mcs,
                "rv": rv, "tbs": tbs, "prb": prb}
    step = 2 if n_rb < 50 else 4
    gap1 = True
    if n_rb >= 50:
        gap1 = u(1) == 0
    nv = n_vrb_dl(n_rb, gap1) // step
    riv = u(riv_bits(nv))
    itbs = u(5)
    L, start = from_riv(riv, nv, nv)
    L, start = L * step, start * step
    if L <= 0 or start + L > n_vrb_dl(n_rb, gap1):
        return None
    return {"format": "1C", "distributed": True, "L": L, "start": start, "mcs": itbs, "rv": None,
            "tbs": TBS_1C[itbs], "prb": distributed_prbs(n_rb, L, start, gap1)}


# ---------------------------------------------------------------- canaux de contrôle

@lru_cache(maxsize=256)
def control_layout(n_rb, cell, ports, ng, ext_phich, cfi):
    """REG du PCFICH, du PHICH et du PDCCH (ordre des quadruplets après entrelacement)."""
    max_sym = 4 if n_rb <= 10 else 3
    vo = cell % 3
    nper = [2, 2 if ports == 4 else 3, 3, 3][:max_sym]
    regs = []                     # (l, [k0..k3], k_first)
    for prb in range(n_rb):
        for jm in range(3):
            for l in range(max_sym):
                if nper[l] == 3:
                    k0 = prb * 12 + jm * 4
                    regs.append((l, [k0, k0 + 1, k0 + 2, k0 + 3], k0))
                elif jm != 1:
                    k0 = prb * 12 + (0 if jm == 0 else 6)
                    ks = [k0 + i for i in range(6) if i % 3 != vo]
                    regs.append((l, ks, k0))
    assigned = [False] * len(regs)
    find = {(r[0], r[2]): i for i, r in enumerate(regs)}
    khat = 6 * (cell % (2 * n_rb))
    pcfich = []
    for i in range(4):
        k = (khat + (i * n_rb // 2) * 6) % (12 * n_rb)
        j = find[(0, k)]
        pcfich.append(j)
        assigned[j] = True
    ngroups = math.ceil(ng * n_rb / 8)
    n = [0, 0, 0]
    lists = [[], [], []]
    for i, r in enumerate(regs):
        if r[0] < 3 and not assigned[i]:
            lists[r[0]].append(i)
    n = [len(x) for x in lists]
    phich = []
    for mi in range(ngroups):
        grp = []
        for i in range(3):
            li = i if ext_phich else 0
            ni = ((cell * n[li] // n[0]) + mi + i * n[li] // 3) % n[li]
            j = lists[li][ni]
            assigned[j] = True
            grp.append(j)
        phich.append(grp)
    nsym = cfi + 1 if n_rb <= 10 else cfi
    tmp = [i for i, r in enumerate(regs) if r[0] < nsym and not assigned[i]]
    M = len(tmp)
    nrows = (M - 1) // 32 + 1
    nd = 32 * nrows - M
    quad = [0] * M
    k = 0
    for j in range(32):
        for i in range(nrows):
            idx = i * 32 + PERM[j]
            if idx >= nd:
                quad[idx - nd] = tmp[(k - cell) % M]
                k += 1
    n_cce = M // 9
    return regs, pcfich, phich, quad[:n_cce * 9], n_cce


def reg_symbols(grid, H, regs, idx, ports):
    """Symboles décodés (SFBC) des REG idx, dans l'ordre → (4·len(idx),)."""
    if not idx:
        return np.zeros(0, complex)
    ls = np.repeat([regs[i][0] for i in idx], 4)
    ks = np.concatenate([regs[i][1] for i in idx])
    return txd_decode(grid[ls, ks], H[:, ls, ks], ports)


CFI_CW = [np.array(([0, 1, 1], [1, 0, 1], [1, 1, 0])[i] * 11)[:32] for i in range(3)]


def read_cfi(grid, H, cell, sf, n_rb, ports):
    regs, pcf, _, _, _ = control_layout(n_rb, cell, ports, 1, False, 1)
    sym = reg_symbols(grid, H, regs, pcf, ports)
    llr = qpsk_llr(sym)
    c = gold((sf + 1) * (2 * cell + 1) * (1 << 9) + cell, 32)
    llr = llr * (1 - 2.0 * c)
    scores = [float(np.sum(llr * (1 - 2.0 * cw))) for cw in CFI_CW]
    i = int(np.argmax(scores))
    srt = sorted(scores)
    return i + 1, (srt[-1] - srt[-2]) / (np.sum(np.abs(llr)) + 1e-12)


def pdcch_candidates(n_cce):
    out = []
    for L in (4, 8):
        for m in range(min(16, n_cce) // L):
            out.append((m * L, L))
    return out


def decode_dci(llr_all, n_cce, n_rb, rnti=SI_RNTI):
    """Espace de recherche commun : DCI 1A puis 1C brouillées par le RNTI."""
    s1a, s1c = dci_sizes(n_rb)
    found = []
    for start, L in pdcch_candidates(n_cce):
        e = llr_all[72 * start:72 * (start + L)]
        for fmt, A in (("1A", s1a), ("1C", s1c)):
            d = conv_rate_dematch(e, A + 16)
            bits = viterbi_tb(d)
            crc = crc16(bits[:A]) ^ int_bits(rnti, 16)
            if np.array_equal(crc, bits[A:]):
                # vérification : ré-encodage et corrélation avec les bits reçus
                re = conv_rate_match(conv_encode(bits), len(e))
                agree = float(np.mean((e > 0) == (re == 0)))
                info = parse_dci(bits[:A], n_rb, fmt)
                if info and agree > 0.7:
                    info.update(cce=start, agg=L, agree=round(agree, 3), bits=A)
                    found.append(info)
        if found:
            break
    return found


def pdsch_res(n_rb, cell, ports, prb_slots, l0, sf):
    """Positions (l, k) du PDSCH dans l'ordre de placement."""
    crs = crs_mask(n_rb, cell, ports)
    sync = np.zeros((14, 12 * n_rb), bool)
    c0 = 6 * n_rb - 36
    if sf in (0, 5):
        sync[5:7, c0:c0 + 72] = True
    if sf == 0:
        sync[7:11, c0:c0 + 72] = True
    out_l, out_k = [], []
    for l in range(l0, 14):
        prbs = prb_slots[l // 7]
        ks = np.concatenate([np.arange(p * 12, p * 12 + 12) for p in sorted(prbs)])
        ks = ks[~crs[l, ks] & ~sync[l, ks]]
        out_l.append(np.full(len(ks), l))
        out_k.append(ks)
    return np.concatenate(out_l), np.concatenate(out_k)


def sib1_rv(sfn):
    k = (sfn // 2) % 4
    return math.ceil(3 * k / 2) % 4


# ---------------------------------------------------------------- échantillonnage

@lru_cache(maxsize=8)
def _fft_index(nb):
    j = np.fft.fftfreq(nb, 1 / nb).astype(np.int64)
    j.setflags(write=False)
    return j


class Spectrum:
    """Spectre d'un bloc d'échantillons : extraction rapide (décalage + rééchantillonnage)
    de n'importe quelle sous-bande, par découpage du spectre."""

    def __init__(self, x, fs):
        self.fs = float(fs)
        q = Fraction(FS_SEARCH / self.fs).limit_denominator(100000).denominator
        n = len(x)
        m = sfft.next_fast_len(-(-n // q))
        self.L = q * m
        self.n = n
        buf = np.zeros(self.L, np.complex64)
        buf[:n] = x
        self.X = sfft.fft(buf, workers=FFT_WORKERS)

    def _wrap(self, start, count):
        """count cases de X à partir de start, en revenant au début après la fin (count ≤ L)."""
        start %= self.L
        end = start + count
        if end <= self.L:
            return self.X[start:end]
        return np.concatenate((self.X[start:], self.X[:end - self.L]))

    def extract(self, f_shift, fs_out, full=True):
        nb = int(round(self.L * fs_out / self.fs))
        b = f_shift * self.L / self.fs
        sh = int(round(b))
        res = (b - sh) * self.fs / self.L
        if nb <= self.L:
            # mêmes cases que X[(sh + fftfreq) % L], prises par tranches contiguës (2 à 4) au lieu d'un index
            # par case : fréquences positives depuis sh, puis négatives jusqu'à sh
            npos = (nb + 1) // 2
            Y = np.concatenate((self._wrap(sh, npos), self._wrap(sh - nb // 2, nb // 2)))
        else:
            j = _fft_index(nb)
            Y = self.X[(sh + j) % self.L]
            Y[np.abs(j) >= self.L // 2] = 0
        y = sfft.ifft(Y, workers=FFT_WORKERS, overwrite_x=True)
        y *= np.float32(nb / self.L)
        if res:   # |res| < fs/(2L) : moins d'un demi-tour sur le bloc, la simple précision suffit
            y *= np.exp(np.arange(nb, dtype=np.float32) * np.float32(-2 * np.pi * res / fs_out) * np.complex64(1j))
        if not full:
            return y
        return y[:int(self.n * fs_out / self.fs)]


# ---------------------------------------------------------------- recherche de cellules

@lru_cache(maxsize=4)
def _pss_time(n=128):
    out = []
    for nid2 in range(3):
        f = np.zeros(n, complex)
        f[k_to_bin(np.arange(62) - 31 + 36, 6, n)] = pss_seq(nid2)
        out.append(np.fft.ifft(f) * np.sqrt(n))
    return np.array(out)


@lru_cache(maxsize=4)
def _pss_halves(nb):
    """Spectres conjugués des deux demi-PSS (64 échantillons chacune) des trois racines, taille nb."""
    pt = _pss_time()
    out = np.zeros((6, nb), np.complex64)
    for r in range(3):
        for h in range(2):
            t = np.zeros(nb, complex)
            t[h * 64:(h + 1) * 64] = pt[r, h * 64:(h + 1) * 64]
            out[2 * r + h] = np.conj(np.fft.fft(t))
    out.setflags(write=False)
    return out


def pss_search(spec: Spectrum, f_offsets, cfo_grid, dur=0.02, min_score=0.1, min_ratio=8.0):
    """Corrélation PSS (deux demi-symboles, non cohérente) aux décalages donnés.

    → meilleure détection par (porteuse, racine) : (f_off, cfo, nid2, τ, score, pic/médiane)."""
    nb = int(round(spec.L * FS_SEARCH / spec.fs))
    M = min(int(dur * FS_SEARCH), int(spec.n * FS_SEARCH / spec.fs) - 128)
    period = 9600
    nper = M // period
    if nper < 2:
        return []
    M = nper * period
    halves = _pss_halves(nb)               # simple précision : il ne s'agit que de repérer un pic
    j = _fft_index(nb)
    out = {}
    for fo in f_offsets:
        E = None
        for cfo in cfo_grid:
            sh = int(round((fo + cfo) * spec.L / spec.fs))
            Y = spec.X[(sh + j) % spec.L]
            corr = sfft.ifft(Y[None, :] * halves, axis=1, workers=FFT_WORKERS)[:, :M]
            if E is None:   # |y| ne dépend pas d'un décalage entier de cases : calculé une fois
                y = sfft.ifft(Y, workers=FFT_WORKERS)[:M + 128]
                ce = np.cumsum(np.r_[0, np.abs(y) ** 2])
                E = (ce[128:128 + M] - ce[:M]) + 1e-12
            for r in range(3):
                m = (np.abs(corr[2 * r]) ** 2 + np.abs(corr[2 * r + 1]) ** 2) / (E * 128)
                fold = m.reshape(nper, period).mean(axis=0)
                t = int(np.argmax(fold))
                score = float(fold[t])
                ratio = score / (float(np.median(fold)) + 1e-12)
                key = (fo, r)
                if score >= min_score and ratio >= min_ratio and (key not in out or score > out[key][4]):
                    out[key] = (fo, cfo, r, t, score, ratio)
    return sorted(out.values(), key=lambda h: -h[4])


def _cp_cfo(y, slot0, n=128, count=None):
    """Décalage fin par le préfixe cyclique (± 7,5 kHz) à partir d'un début de tranche."""
    cp0, cp = cp_lengths(n)
    st = sym_starts(n)[:7]
    slot = 15 * n // 2
    acc = 0j
    s = slot0 % slot
    while s + slot <= len(y):
        for l in range(7):
            u = s + st[l]
            c = cp0 if l == 0 else cp
            if u - c >= 0:
                acc += np.vdot(y[u - c:u], y[u + n - c:u + n])
        s += slot
    return float(np.angle(acc)) / (2 * np.pi) * SC


def sss_detect(y, tau, nid2, n=128):
    """N_ID1 et sous-trame de la première occurrence du PSS (à τ)."""
    period = 9600
    bins = k_to_bin(np.arange(62) - 31 + 36, 6, n)
    pss = pss_seq(nid2)
    tab = sss_table(nid2)        # (2, 168, 62)
    acc = np.zeros((2, 168))
    occ = []
    t = tau
    while t + n <= len(y):
        s0 = t - (n + 9)
        if s0 >= 0:
            P = np.fft.fft(y[t:t + n])[bins]
            S = np.fft.fft(y[s0:s0 + n])[bins]
            h = P * np.conj(pss)
            z = S * np.conj(h)
            occ.append(z)
        t += period
    for j, z in enumerate(occ):
        par = j % 2
        # première occurrence = sous-trame 0 (a=0) ou 5 (a=1)
        for a in range(2):
            sf_idx = (a + par) % 2
            acc[a] += np.real(tab[sf_idx] @ z)
    a, nid1 = np.unravel_index(np.argmax(acc), acc.shape)
    flat = np.sort(acc.ravel())
    conf = float((flat[-1] - flat[-2]) / (abs(flat[-1]) + 1e-12))
    first_tau = tau if tau - (n + 9) >= 0 else tau + period
    first_sf = int(a) if tau - (n + 9) >= 0 else int(1 - a)
    pss_off = sym_starts(n)[6]
    frame_start = first_tau - pss_off - (0 if first_sf == 0 else period)
    return int(nid1), int(frame_start), conf


PCI_TWIN_GUARD = 120   # échantillons à 1,92 MHz (62 µs) : lobes de corrélation et trajets multiples exclus


def pci_twins(y, tau, nid2, nid1, max_periods=40, min_rel_db=-20.0):
    """Autres émetteurs de MÊME identité (PCI) sur la même porteuse, à un autre instant de trame.

    y : porteuse ramenée à 1,92 Méch/s ; tau : position du PSS de la cellule. On cumule (non cohérent)
    |corrélation PSS|² sur des périodes de 5 ms ; hors de ±62 µs du pic principal (lobes, échos et
    trajets multiples), un autre pic est soit une autre cellule de même racine PSS (cas courant), soit — si son
    SSS donne le même N_ID1 — un second émetteur de même PCI : jamais dans un réseau planifié à portée d'un
    même point, typique d'une copie de cellule. → liste {dt_us, rel_db, sss_conf}."""
    period, n = 9600, 128
    pt = _pss_time()[nid2]
    m = min(len(y) - n, max_periods * period)
    if m < 2 * period:
        return []
    k = m // period * period
    c = np.abs(np.convolve(y[:k + n - 1], np.conj(pt[::-1]), mode="valid")[:k]) ** 2
    P = c.reshape(-1, period).sum(axis=0)
    t0 = tau % period
    idx = np.arange(period)
    dist = np.minimum(np.abs(idx - t0), period - np.abs(idx - t0))
    main = P[max(0, t0 - 2):t0 + 3].max()
    Q = np.where(dist > PCI_TWIN_GUARD, P, 0.0)
    out = []
    floor = np.median(P)
    for _ in range(6):
        j = int(np.argmax(Q))
        rel = 10 * np.log10(Q[j] / main + 1e-20)
        if rel < min_rel_db or Q[j] < 4 * floor:
            break
        Q[max(0, j - PCI_TWIN_GUARD):j + PCI_TWIN_GUARD + 1] = 0.0
        nid1_b, _, conf = sss_detect(y, j, nid2)
        if nid1_b == nid1 and conf >= 0.15:
            dt = (j - t0) % period
            dt = dt - period if dt > period // 2 else dt
            out.append({"dt_us": round(dt / FS_SEARCH * 1e6, 1), "rel_db": round(float(rel), 1),
                        "sss_conf": round(conf, 3)})
    return out


def _pbch_res(cell, n_rb=6):
    """Positions (l, k) du PBCH (sous-trame 0, tranche 1, symboles 0-3)."""
    c0 = 6 * n_rb - 36
    vs = cell % 3
    ls, ks = [], []
    for l in range(7, 11):
        for i in range(72):
            k = c0 + i
            if l in (7, 8) and k % 3 == vs:
                continue
            ls.append(l)
            ks.append(k)
    return np.array(ls), np.array(ks)


PBCH_MASK = {1: 0x0000, 2: 0xFFFF, 4: 0x5555}


def decode_mib(grid, cell, n_rb_grid=6):
    """PBCH d'une trame : essaie 1, 2 et 4 ports et les 4 positions dans le cycle de 40 ms."""
    ls, ks = _pbch_res(cell, n_rb_grid)
    c = gold(cell, 1920).astype(float)
    for ports in (1, 2, 4):
        H, pw, snr = channel_estimate(grid, cell, n_rb_grid, ports)
        sym = txd_decode(grid[ls, ks], H[:, ls, ks], ports)
        llr = qpsk_llr(sym)
        llr = llr / (np.mean(np.abs(llr)) + 1e-12)
        for i in range(4):
            e = llr * (1 - 2 * c[480 * i:480 * i + 480])
            d = conv_rate_dematch(e, 40)
            bits = viterbi_tb(d)
            crc = crc16(bits[:24]) ^ int_bits(PBCH_MASK[ports], 16)
            if np.array_equal(crc, bits[24:]):
                mib = lte_rrc.parse_mib(bits[:24])
                mib.update(ports=ports, sfn=(mib["sfn_hi"] << 2) | i, snr_db=round(snr, 1))
                return mib, pw
    return None, None


def decode_bcch_sf(grid, H, cell, n_rb, ports, mib, sf, rv_default, soft=None, rnti=SI_RNTI):
    """Une sous-trame : DCI SI-RNTI puis PDSCH (SIB1 ou message SI) → (info, état de cumul ou None).

    rv_default : version de redondance si le DCI n'en donne pas (format 1C). Les transmissions ratées
    sont cumulées (soft) tant que la taille de bloc ne change pas."""
    ng = mib["phich_ng"]
    ext = mib["phich_duration"] != "normale"
    cfi, _q = read_cfi(grid, H, cell, sf, n_rb, ports)
    regs, _, _, quad, n_cce = control_layout(n_rb, cell, ports, ng, ext, cfi)
    sym = reg_symbols(grid, H, regs, quad, ports)
    llr = qpsk_llr(sym)
    llr = llr / (np.mean(np.abs(llr)) + 1e-12)
    llr = llr * (1 - 2.0 * gold(sf * (1 << 9) + cell, len(llr)))
    dcis = decode_dci(llr, n_cce, n_rb, rnti=rnti)
    if not dcis:
        return {"cfi": cfi, "dci": None}, None
    dci = dcis[0]
    l0 = cfi + 1 if n_rb <= 10 else cfi
    ls, ks = pdsch_res(n_rb, cell, ports, dci["prb"], l0, sf)
    if ports == 4 and len(ls) % 4:
        ls, ks = ls[:len(ls) - len(ls) % 4], ks[:len(ks) - len(ks) % 4]
    sym = txd_decode(grid[ls, ks], H[:, ls, ks], ports)
    e = qpsk_llr(sym)
    e = e / (np.mean(np.abs(e)) + 1e-12)
    e = e * (1 - 2.0 * gold((rnti << 14) + (sf << 9) + cell, len(e)))
    tbs = dci["tbs"]
    K = cb_size(tbs + 24)
    F = K - tbs - 24
    rv = dci["rv"] if dci["rv"] is not None else rv_default
    acc = soft["L"].copy() if soft is not None and soft.get("tbs") == tbs else None
    L = turbo_rate_dematch(e, K, F, rv, acc)

    def check(bits):
        return np.array_equal(crc24a(bits[F:F + tbs]), bits[F + tbs:F + tbs + 24])

    info = {"cfi": cfi, "dci": {k: v for k, v in dci.items() if k != "prb"}, "rv": rv, "G": len(e)}
    bits = turbo_decode(L, K, F, check)
    if bits is None:
        return info, {"tbs": tbs, "L": L}
    info["bytes"] = np.packbits(bits[F:F + tbs]).tobytes()
    return info, None


def decode_sib1_sf(grid, H, cell, n_rb, ports, mib, sfn, soft=None):
    """Sous-trame 5 d'une trame paire : SIB1."""
    return decode_bcch_sf(grid, H, cell, n_rb, ports, mib, 5, sib1_rv(sfn), soft)


# segments rééchantillonnés partagés par les mesures d'une même capture (horloge, centre, charge, SIB, paging) :
# chacune créait sa FullRate et refaisait le même calcul. 4 segments de 0,12 s : ≈ 120 Mo au plus à 20 MHz.
SEGMENT_CACHE = 4
_SEGMENTS: "OrderedDict" = OrderedDict()


class FullRate:
    """Une porteuse à pleine cadence (15 kHz × NFFT), extraite par morceaux pour borner la mémoire,
    avec recalage du début de trame sur le PSS : l'horloge du HackRF dérive (−2,4 ppm ≈ 3 µs par seconde,
    soit une centaine d'échantillons à 30,72 Méch/s, bien plus que la marge du préfixe cyclique)."""
    CHUNK_S = 0.12
    MARGIN_S = 0.002

    def __init__(self, x, fs, f_shift, n_rb, nid2):
        self.x, self.fs, self.f = x, float(fs), f_shift
        self.n_rb, self.nfft = n_rb, NFFT[n_rb]
        self.fso = SC * self.nfft
        self.r = self.fso / self.fs
        self.q = Fraction(self.fso / self.fs).limit_denominator(100000).denominator
        self.n_out = int(len(x) * self.r)
        self.sub = 15 * self.nfft
        self.frame = 10 * self.sub
        self.seg = None          # (début, échantillons, premier valide, dernier valide)
        self._fp = None
        f = np.zeros(self.nfft, complex)
        f[k_to_bin(np.arange(62) - 31 + 6 * n_rb, n_rb, self.nfft)] = pss_seq(nid2)
        self.pss = np.fft.ifft(f) * np.sqrt(self.nfft)

    def get(self, a, n):
        a = int(a)
        if a < 0 or a + n > self.n_out:
            return None
        s = self.seg
        if s is None or a < s[2] or a + n > s[3]:
            m_in = int(self.MARGIN_S * self.fs)
            a_in = max(0, (int(a / self.r) - m_in) // self.q * self.q)
            n_in = max(int(self.CHUNK_S * self.fs), int(n / self.r) + 2 * m_in + 2 * self.q)
            key = (self._print(), self.fs, self.f, self.fso, a_in, n_in)
            s = _SEGMENTS.get(key)
            if s is None:
                chunk = self.x[a_in:a_in + n_in]
                y = Spectrum(chunk, self.fs).extract(self.f, self.fso)
                a0 = int(round(a_in * self.r))
                m = int(m_in * self.r)
                lo = a0 + (0 if a_in == 0 else m)
                hi = a0 + len(y) - (0 if a_in + n_in >= len(self.x) else m)
                s = (a0, y, lo, hi)
                _SEGMENTS[key] = s
                while len(_SEGMENTS) > SEGMENT_CACHE:
                    _SEGMENTS.popitem(last=False)
            else:
                _SEGMENTS.move_to_end(key)
            self.seg = s
            if a < s[2] or a + n > s[3]:
                return None
        return s[1][a - s[0]:a - s[0] + n]

    def _print(self):
        """Empreinte de la capture (adresse, longueur, quelques échantillons) : deux captures successives
        peuvent occuper la même adresse mémoire, leur contenu les distingue."""
        if self._fp is None:
            x = self.x
            step = max(1, len(x) // 64)
            self._fp = (x.__array_interface__["data"][0], len(x), hash(np.ascontiguousarray(x[::step]).tobytes()))
        return self._fp

    def refine(self, frame_pos, span=4):
        """Début de trame (sous-trame 0) recalé sur le PSS, à ± span échantillons."""
        p0 = int(round(frame_pos)) + sym_starts(self.nfft)[6]
        y = self.get(p0 - span, self.nfft + 2 * span + 1)
        if y is None:
            return int(round(frame_pos))
        best = max(range(2 * span + 1), key=lambda d: abs(np.vdot(self.pss, y[d:d + self.nfft])))
        return int(round(frame_pos)) + best - span

    def subframe(self, frame_pos, sf):
        pad = 64
        y = self.get(frame_pos + sf * self.sub - pad, self.sub + 2 * pad)
        return None if y is None else ofdm_demod(y, pad, self.n_rb)

    def frames(self, frame0, sfn0):
        """Parcourt les trames entières : (sfn, début recalé)."""
        pos = self.refine(frame0, span=int(3 * self.fso / FS_SEARCH) + 3)
        k = 0
        while pos + self.frame <= self.n_out:
            yield (sfn0 + k) % 1024, pos
            k += 1
            pos = self.refine(pos + self.frame)


def analyze_cell(spec: Spectrum, fc, hit, want_sib1=True, max_frames=12, x=None):
    """Une détection PSS → PCI, MIB, SIB1. x : échantillons de la capture (pour la pleine cadence)."""
    fo, cfo0, nid2, tau, score, ratio = hit
    y = spec.extract(fo + cfo0, FS_SEARCH)
    # décalage fin : PSS (deux moitiés), puis préfixe cyclique
    pt = _pss_time()[nid2]
    c1 = np.vdot(pt[:64], y[tau:tau + 64])
    c2 = np.vdot(pt[64:], y[tau + 64:tau + 128])
    d1 = float(np.angle(c2 * np.conj(c1))) / (2 * np.pi) * FS_SEARCH / 64
    cfo = cfo0 + d1
    y = spec.extract(fo + cfo, FS_SEARCH)
    slot0 = tau - sym_starts(128)[6]
    cfo += _cp_cfo(y, slot0)
    y = spec.extract(fo + cfo, FS_SEARCH)
    nid1, frame0, conf = sss_detect(y, tau, nid2)
    try:
        twins = pci_twins(y, tau, nid2, nid1)
    except Exception:   # contrôle annexe : ne doit jamais empêcher le décodage
        twins = []
    cell = 3 * nid1 + nid2
    f_dl = fc + fo
    out = {"f_dl_hz": f_dl, "pci": cell, "nid1": nid1, "nid2": nid2, "pss_score": round(score, 3),
           "sss_conf": round(conf, 3), "cfo_hz": round(cfo, 1),
           "ppm": round(cfo / f_dl * 1e6, 2), "band": lte_rrc.band_of(f_dl)}
    if twins:
        out["pci_twins"] = twins
    frame_len = 19200
    mibs = []
    f = frame0 % frame_len
    starts = []
    while f + frame_len <= len(y):
        starts.append(f)
        f += frame_len
    pw_list = []
    for fs0 in starts[:max_frames]:
        g = ofdm_demod(y, fs0, 6)
        if g is None:
            continue
        mib, pw = decode_mib(g, cell)
        if mib:
            mibs.append((fs0, mib))
            pw_list.append(pw)
    out["mib_frames"] = f"{len(mibs)}/{min(len(starts), max_frames)}"
    if not mibs:
        return out
    fs0, mib = mibs[0]
    out["mib"] = {k: v for k, v in mib.items() if k != "sfn_hi"}
    out["rsrp_dbfs"] = round(10 * math.log10(np.mean(pw_list) + 1e-15) - 10 * math.log10(128), 1)
    out["snr_db"] = round(float(np.median([m["snr_db"] for _, m in mibs])), 1)
    n_rb = mib["n_rb"]
    # pour relire la cellule plus tard (autres SIB) : décalage et première trame lue
    out["_sync"] = {"f_shift": fo + cfo, "frame_1920": int(fs0), "sfn": int(mib["sfn"])}
    if not want_sib1:
        return out
    half_bw = n_rb * 6 * SC + SC
    if abs(fo) + half_bw > spec.fs / 2 * 0.98:
        out["sib1_error"] = (f"porteuse de {lte_rrc.BW_MHZ[n_rb]} MHz pas entièrement dans la capture "
                             f"(il faudrait centrer sur {f_dl / 1e6:.1f} MHz)")
        out["sib1_status"] = "hors capture"
        return out
    if x is None:
        raise ValueError("analyze_cell : échantillons de la capture requis pour le SIB1")
    fr = FullRate(x, spec.fs, fo + cfo, n_rb, nid2)
    frame_full = fs0 * fr.fso / FS_SEARCH
    tries = []
    soft = None
    for sfn, pos in fr.frames(frame_full, mib["sfn"]):
        if sfn % 2:
            continue
        g = fr.subframe(pos, 5)
        if g is None:
            continue
        H, _, _ = channel_estimate(g, cell, n_rb, mib["ports"], sf_slot0=10)
        info, soft_new = decode_sib1_sf(g, H, cell, n_rb, mib["ports"], mib, sfn, soft)
        info["sfn"] = sfn
        tries.append(info)
        if "bytes" in info:
            try:
                out["sib1"] = lte_rrc.parse_bcch_dlsch(info["bytes"])
            except (ValueError, IndexError) as e:
                out["sib1"] = {"type": "illisible", "error": str(e)}
            out["sib1_hex"] = info["bytes"].hex()
            break
        soft = soft_new if soft_new else soft
        if len(tries) >= 16:
            break
    out["sib1_tries"] = [{k: v for k, v in t.items() if k != "bytes"} for t in tries]
    n_dci = sum(1 for t in tries if t.get("dci"))
    if "sib1" in out:
        out["sib1_status"] = "lu"
    elif not tries:
        out["sib1_status"] = "capture trop courte"
    elif n_dci:
        out["sib1_status"] = (f"annonce (DCI) lue {n_dci} fois sur {len(tries)}, données illisibles : "
                              "probablement brouillées par une cellule voisine sur la même porteuse")
    else:
        out["sib1_status"] = f"aucune annonce (DCI) trouvée en {len(tries)} essais : signal trop faible ?"
    return out


def si_windows(sib1):
    """Fenêtres des messages SI d'après le SIB1 (TS 36.331 § 5.2.3) :
    → [(n, période en trames, trame de début modulo la période, sous-trame de début, SIB contenus)]."""
    w = sib1.get("si_window_ms")
    out = []
    for n, s in enumerate(sib1.get("scheduling") or []):
        x = n * w
        out.append((n, s["period_frames"], x // 10, x % 10, s["sibs"]))
    return out, w


def fine_cfo(x, fs, cell, max_frames=30):
    """Écart de fréquence fin d'une cellule (Hz), mesuré sur son CRS (propre à son PCI) à pleine cadence.

    Rotation de phase du CRS entre symboles d'une même trame (extraite d'un seul tenant) :
      - symbole 0 → symbole 4 (0,285 ms ; sous-porteuses décalées de 3, CRS ramené aux mêmes places par
        interpolation) : sert seulement à choisir le bon repli de la mesure suivante (ambiguïté ±7 kHz) ;
      - symbole 0 du créneau 0 → du créneau 1 (0,5 ms, mêmes sous-porteuses) : repli tous les 2 kHz ;
      - sous-trame 0 → sous-trame 9 (9,5 ms) : 19 fois plus précis, repli levé par la précédente.
    L'estimation grossière (PSS, préfixe cyclique) peut se tromper de plus de 1 kHz quand plusieurs cellules
    se superposent ; le CRS, lui, n'appartient qu'à cette cellule.
    → {"resid_hz", "std_hz", "frames"} ou None : l'écart total de la cellule vaut cell["cfo_hz"] + resid_hz."""
    mib, sync = cell.get("mib"), cell.get("_sync")
    if not mib or not sync:
        return None
    n_rb, ports, pci = mib["n_rb"], mib["ports"], cell["pci"]
    fr = FullRate(x, fs, sync["f_shift"], n_rb, cell["nid2"])
    frame_full = sync["frame_1920"] * fr.fso / FS_SEARCH
    st = sym_starts(fr.nfft)
    tau04, tau07 = (st[4] - st[0]) / fr.fso, (st[7] - st[0]) / fr.fso
    use = [p for p in (0, 1) if p < ports]
    s04, s07, per_frame = 0j, 0j, []

    def ls(g, p, l, sf):
        ns = 2 * sf + l // 7
        k = crs_k(p, l % 7, ns, pci, n_rb)
        return k, g[l, k] * np.conj(crs_values(pci, ns, l % 7, n_rb))

    for n_fr, (sfn, pos) in enumerate(fr.frames(frame_full, sync["sfn"])):
        if n_fr >= max_frames:
            break
        first, last = {}, {}
        for sf in range(10):
            g = fr.subframe(pos, sf)
            if g is None:
                continue
            for p in use:
                ka, a = ls(g, p, 0, sf)
                _, b7 = ls(g, p, 7, sf)
                kb, b4 = ls(g, p, 4, sf)
                b4i = np.interp(ka, kb, b4.real) + 1j * np.interp(ka, kb, b4.imag)
                s04 += np.vdot(a, b4i)
                s07 += np.vdot(a, b7)
                if sf == 0:
                    first[p] = a
                if sf == 9:
                    last[p] = b7
        if first and last:
            per_frame.append(sum(np.vdot(first[p], last[p]) for p in first if p in last))
    if not per_frame or s07 == 0:
        return None
    # 0,5 ms : un écart par repli de 2 kHz ; le bon repli est celui qu'explique aussi la mesure à 0,285 ms
    base = float(np.angle(s07)) / (2 * np.pi * tau07)
    cands = [base + n / tau07 for n in range(-3, 4)]      # ±7 kHz : au-delà, la mesure à 0,285 ms se replie
    df1 = max(cands, key=lambda f: (s04 * np.exp(-2j * np.pi * f * tau04)).real)
    lag = 9.5e-3
    df2 = float(np.angle(np.sum(per_frame))) / (2 * np.pi * lag)
    df2 += round((df1 - df2) * lag) / lag                    # repli de 1/9,5 ms ≈ 105 Hz
    each = np.array([float(np.angle(v * np.exp(-2j * np.pi * df2 * lag))) / (2 * np.pi * lag) for v in per_frame]) + df2
    std = float(np.std(each) / np.sqrt(len(each))) if len(each) > 1 else None
    return {"resid_hz": round(df2, 3), "std_hz": None if std is None else round(std, 3), "frames": len(each)}


def dc_leak(x, fs, cell, max_frames=20):
    """Énergie sur la sous-porteuse centrale (DC) d'une cellule, que la norme laisse vide.

    Une station de base n'y émet rien (il n'y reste que le bruit) ; une station logicielle y laisse souvent
    la fuite de son oscillateur local (raie). On compare la puissance moyenne du bin central à la puissance
    des 12 sous-porteuses de chaque côté, et au bruit attendu d'après le RSB de la cellule.
    → {"dc_rel_db" (bin central / sous-porteuse moyenne), "excess_db" (bin central / bruit attendu)} ou None."""
    mib, sync = cell.get("mib"), cell.get("_sync")
    if not mib or not sync or cell.get("snr_db") is None:
        return None
    n_rb = mib["n_rb"]
    fr = FullRate(x, fs, sync["f_shift"], n_rb, cell["nid2"])
    n = fr.nfft
    st = sym_starts(n)
    bo = cp_lengths(n)[1] // 3
    side = np.r_[1:13, n - 12:n]
    p0 = pn = 0.0
    cnt = 0
    for n_fr, (sfn, pos) in enumerate(fr.frames(sync["frame_1920"] * fr.fso / FS_SEARCH, sync["sfn"])):
        if n_fr >= max_frames:
            break
        for sf in range(10):
            y = fr.get(pos + sf * fr.sub, fr.sub)
            if y is None:
                continue
            idx = st[:, None] - bo + np.arange(n)[None, :]
            P = np.abs(np.fft.fft(y[idx], axis=1)) ** 2
            p0 += float(P[:, 0].sum())
            pn += float(P[:, side].mean(axis=1).sum())
            cnt += P.shape[0]
    if not cnt or pn <= 0:
        return None
    rel = p0 / pn
    snr = 10 ** (cell["snr_db"] / 10)
    noise = 1.0 / (1.0 + snr)             # bruit d'un bin, rapporté à une sous-porteuse (signal + bruit)
    return {"dc_rel_db": round(10 * np.log10(rel + 1e-12), 1),
            "excess_db": round(10 * np.log10(rel / noise + 1e-12), 1), "symbols": cnt}


LOAD_REL = 0.25          # un RB est occupé s'il dépasse son plancher d'au moins ¼ (−6 dB) du CRS local
LOAD_FLOOR_CAP = 3.0     # plancher d'un RB plafonné à 3 × le bruit estimé (cellule pleine en permanence)
LOAD_MIN_RATIO = 1.5     # RB exploitable : CRS local au moins 1,5 × son plancher (sinon creux, bord filtré)
LOAD_CLEAN = 10.0        # CRS ≥ 10 × bruit : signal propre, un RB jamais au repos est une cellule pleine
LOAD_FOREIGN = 5.0       # énergie des RB occupés > 5 × CRS d'un port : impossible pour la cellule seule
LOAD_MIN_SNR_DB = 0.0
LOAD_CFI_EVERY = 5       # CFI et bruit estimés sur une sous-trame sur 5


def rb_load(x, fs, cell, max_frames=50):
    """Charge descendante d'une cellule : part des blocs de ressources (RB) du canal de données qui portent
    du signal, sous-trame par sous-trame, et taille de la zone de contrôle (CFI, 1 à 3 symboles : plus il y a
    de téléphones servis à l'instant, plus elle grandit). Énergie seulement : rien n'est décodé, aucun
    téléphone n'est distingué.

    Mesurée sur 500 ms : le trafic vient par rafales, 200 ms ne suffisent pas (réel :
    la même cellule à 6 % puis 72 % à cinq minutes d'écart). Les données sont prises après 3 symboles (zone
    de contrôle la plus grande), pour toutes les sous-trames.

    Chaque RB est jugé par rapport à lui-même, car le canal et le filtre du HackRF font varier le niveau
    d'un facteur 10 d'un bout à l'autre de la porteuse : plancher = 10e centile de sa puissance (hors CRS,
    après la zone de contrôle) au fil des sous-trames, plafonné à LOAD_FLOOR_CAP × le bruit estimé sur le
    CRS ; il est occupé s'il dépasse ce plancher de LOAD_REL × la puissance du CRS local. Les RB trop
    faibles (creux, bords) et les 6 RB centraux des sous-trames 0 et 5 (synchronisation, PBCH) sont exclus.
    Une cellule voisine sur la même porteuse ajoute son énergie : la mesure est un majorant ; "foreign" le
    signale quand l'énergie des RB occupés dépasse LOAD_FOREIGN × celle du CRS d'un port. Une donnée reçue
    cumule les ports d'émission (2 × ρA × CRS, ρA ≤ +3 dB : au plus ≈ 4) ; au-delà, le surplus vient d'ailleurs.
    → {"load_pct" (moyenne), "peak_pct" (sous-trame la plus chargée), "cfi_mean", "subframes", "rb_used"
    (RB exploitables sur le total)} ou None (signal trop faible)."""
    mib, sync = cell.get("mib"), cell.get("_sync")
    if not mib or not sync or cell.get("snr_db") is None or cell["snr_db"] < LOAD_MIN_SNR_DB:
        return None
    n_rb, ports, pci = mib["n_rb"], mib["ports"], cell["pci"]
    fr = FullRate(x, fs, sync["f_shift"], n_rb, cell["nid2"])
    K = 12 * n_rb
    crs = crs_mask(n_rb, pci, ports)
    data = ~crs
    data[:3 + (n_rb <= 10)] = False          # zone de contrôle la plus grande : la même pour toutes les sous-trames
    rb_of = np.arange(K) // 12
    # matrices de regroupement par RB : énergie moyenne des données et du CRS de chaque RB, en un produit
    Md = np.zeros((K, n_rb))
    Md[np.arange(K), rb_of] = 1
    nd = data.sum(axis=0) @ Md
    nc = crs.sum(axis=0) @ Md
    c0 = K // 2 - 36
    centre = np.unique(rb_of[c0:c0 + 72])
    P, S, cfis, noises = [], [], [], []
    for n_fr, (sfn, pos) in enumerate(fr.frames(sync["frame_1920"] * fr.fso / FS_SEARCH, sync["sfn"])):
        if n_fr >= max_frames:
            break
        for sf in range(10):
            g = fr.subframe(pos, sf)
            if g is None:
                continue
            e = np.abs(g) ** 2
            prb = ((e * data).sum(axis=0) @ Md) / np.maximum(nd, 1)
            if sf in (0, 5):
                prb[centre] = np.nan
            P.append(prb)
            S.append(((e * crs).sum(axis=0) @ Md) / np.maximum(nc, 1))
            if len(P) % LOAD_CFI_EVERY == 1:     # CFI et bruit : une sous-trame sur LOAD_CFI_EVERY suffit
                H, pw, snr = channel_estimate(g, pci, n_rb, ports, sf_slot0=2 * sf)
                cfis.append(read_cfi(g, H, pci, sf, n_rb, ports)[0])
                noises.append(pw / 10 ** (snr / 10))
    if len(P) < 20:
        return None
    noise = float(np.median(noises))
    P, S = np.array(P), np.maximum(np.median(np.array(S), axis=0) - noise, 1e-12)
    q10 = np.nanquantile(P, 0.1, axis=0)
    # RB vu au repos : son plancher est mesuré. Jamais au repos : cellule pleine si le signal est propre
    # (plancher = bruit, plafonné), sinon énergie des voisines ou bruit trop fort → RB écarté.
    idle = S >= LOAD_MIN_RATIO * q10
    full = ~idle & (S >= LOAD_CLEAN * noise)
    floor = np.where(idle, q10, np.minimum(q10, LOAD_FLOOR_CAP * noise))
    good = idle | full
    if good.sum() < max(3, n_rb // 2):
        return None
    P, floor, S = P[:, good], floor[good], S[good]
    busy = P > floor + LOAD_REL * S
    occ = np.array([float(np.mean(b[~np.isnan(p)])) for b, p in zip(busy, P)])
    rel = ((P - floor) / S)[busy]
    rel = float(np.median(rel)) if rel.size else 0.0
    return {"load_pct": round(100 * float(occ.mean()), 1), "peak_pct": round(100 * float(occ.max()), 1),
            "cfi_mean": round(float(np.mean(cfis)), 2), "subframes": len(occ), "rb_used": f"{int(good.sum())}/{n_rb}",
            "rel_power": round(rel, 2), "foreign": rel > LOAD_FOREIGN}


PAGING_NB = {"fourT": 4.0, "twoT": 2.0, "oneT": 1.0, "halfT": 0.5, "quarterT": 0.25, "oneEighthT": 0.125,
             "oneSixteenthT": 1 / 16, "oneThirtySecondT": 1 / 32}
PO_SUBFRAMES = {1: (9,), 2: (4, 9), 4: (0, 4, 5, 9)}      # TS 36.304, FDD


def paging_occasions(nb="oneT", t_frames=128):
    """Trames et sous-trames où un appel de recherche peut tomber (pour tous les téléphones) :
    → (pas entre trames porteuses, sous-trames)."""
    r = PAGING_NB.get(str(nb), 1.0)
    n = max(1, int(t_frames * min(r, 1.0)))      # N = min(T, nB)
    ns = max(1, int(r))                          # Ns = max(1, nB/T)
    return max(1, t_frames // n), PO_SUBFRAMES.get(ns, (9,))


def read_paging(x, fs, cell, nb="oneT", t_frames=128, max_frames=60):
    """Appels de recherche (P-RNTI) d'une cellule : DCI puis message Paging, sous-trame par sous-trame.
    → {"occasions", "dci", "messages", "hex": [...]} (le contenu est lu par lte_rrc.parse_paging)."""
    mib, sync = cell.get("mib"), cell.get("_sync")
    if not mib or not sync:
        return None
    n_rb, ports, pci = mib["n_rb"], mib["ports"], cell["pci"]
    step, sfs = paging_occasions(nb, t_frames)
    fr = FullRate(x, fs, sync["f_shift"], n_rb, cell["nid2"])
    out = {"occasions": 0, "dci": 0, "messages": 0, "frames": 0, "hex": []}
    for n_fr, (sfn, pos) in enumerate(fr.frames(sync["frame_1920"] * fr.fso / FS_SEARCH, sync["sfn"])):
        if n_fr >= max_frames:
            break
        out["frames"] += 1
        if sfn % step:
            continue
        for sf in sfs:
            g = fr.subframe(pos, sf)
            if g is None:
                continue
            out["occasions"] += 1
            Hh, _, _ = channel_estimate(g, pci, n_rb, ports, sf_slot0=2 * sf)
            info, _ = decode_bcch_sf(g, Hh, pci, n_rb, ports, mib, sf, 0, None, rnti=P_RNTI)
            if info.get("dci"):
                out["dci"] += 1
            if "bytes" in info:
                out["messages"] += 1
                out["hex"].append(info["bytes"].hex())
    return out


def read_si(x, fs, cell, max_windows=3):
    """Messages SI (SIB2 et suivants) d'une cellule dont le SIB1 a été lu (capture centrée, assez longue).

    Pour chaque message : sa fenêtre (planifiée dans le SIB1), les sous-trames où le DCI SI-RNTI apparaît,
    cumul des transmissions (versions de redondance) jusqu'à un CRC juste. → liste de messages."""
    sib1, mib, sync = cell.get("sib1") or {}, cell["mib"], cell["_sync"]
    wins, w = si_windows(sib1)
    if not wins or not w:
        return []
    n_rb, ports, pci = mib["n_rb"], mib["ports"], cell["pci"]
    fr = FullRate(x, fs, sync["f_shift"], n_rb, cell["nid2"])
    frame_full = sync["frame_1920"] * fr.fso / FS_SEARCH
    res = {n: dict(index=n, period_frames=T, scheduled_sibs=sibs, windows=0, attempts=0, dci_seen=0)
           for n, T, _, _, sibs in wins}
    soft = {n: None for n in res}
    frames = list(fr.frames(frame_full, sync["sfn"]))
    by_sfn = {sfn: pos for sfn, pos in frames}
    for sfn, pos in frames:
        for n, T, f_off, a, _ in wins:
            r = res[n]
            if "bytes" in r or r["windows"] >= max_windows or (sfn - f_off) % T:
                continue
            r["windows"] += 1     # le cumul continue d'une fenêtre à l'autre (contenu inchangé)
            for j in range(w):
                sf_abs = a + j
                s_sfn, s_sf = (sfn + sf_abs // 10) % 1024, sf_abs % 10
                if s_sf == 5 and s_sfn % 2 == 0:
                    continue              # réservé au SIB1
                p = by_sfn.get(s_sfn)
                if p is None:
                    break
                g = fr.subframe(p, s_sf)
                if g is None:
                    break
                H, _, _ = channel_estimate(g, pci, n_rb, ports, sf_slot0=2 * s_sf)
                info, sn = decode_bcch_sf(g, H, pci, n_rb, ports, mib, s_sf, math.ceil(3 * (j % 4) / 2) % 4,
                                          soft[n])
                r["attempts"] += 1
                if info.get("dci"):
                    r["dci_seen"] += 1
                if "bytes" in info:
                    r["bytes"] = info["bytes"]
                    r["hex"] = info["bytes"].hex()
                    r["at"] = {"sfn": s_sfn, "subframe": s_sf, "dci": info["dci"]}
                    try:
                        r["message"] = lte_rrc.parse_si_full(info["bytes"])
                    except (ValueError, IndexError) as e:
                        r["message"] = {"type": "illisible", "error": str(e)}
                    break
                if sn is not None:
                    soft[n] = sn
    out = []
    for n in sorted(res):
        r = res[n]
        r.pop("bytes", None)
        r["status"] = ("lu" if "hex" in r else "fenêtre hors capture" if not r["windows"]
                       else "annonce vue, données illisibles" if r["dci_seen"] else "aucune annonce trouvée")
        out.append(r)
    return out


def _snap_raster(hits, fc, ppm=None):
    """Les porteuses sont sur un raster de 100 kHz : une détection « 2662,4 MHz + 90 kHz » est la
    porteuse de 2662,5 MHz vue avec 10 kHz d'erreur d'horloge. On recale (fréquence absolue moins
    l'erreur connue du HackRF, arrondie à 100 kHz), puis on garde la meilleure par (porteuse, racine)."""
    best = {}
    for fo, cfo, r, t, score, ratio in hits:
        f = fc + fo + cfo
        e = (ppm or 0.0) * 1e-6 * f
        fr = round((f - e) / 1e5) * 1e5
        h = (fr - fc, f - fr, r, t, score, ratio)
        key = (fr, r)
        if key not in best or score > best[key][4]:
            best[key] = h
    return sorted(best.values(), key=lambda h: -h[4])


def _drop_echoes(hits):
    """Un PSS décalé de quelques sous-porteuses ressemble au même PSS décalé dans le temps :
    autour d'une vraie cellule, les candidats voisins (même racine, même instant à quelques
    échantillons près, moins de 1 MHz) sont des échos. On garde le plus fort."""
    kept = []
    for h in sorted(hits, key=lambda h: -h[4]):
        echo = False
        for k in kept:
            dt = abs(h[3] - k[3]) % 9600
            dt = min(dt, 9600 - dt)
            if h[2] == k[2] and abs((h[0] + h[1]) - (k[0] + k[1])) < 1e6 and dt <= 40:
                echo = True
                break
        if not echo:
            kept.append(h)
    return kept


def scan(iq, fs, fc, *, f_lo=None, f_hi=None, ppm=None, ppm_max=30.0, want_sib1=True,
         max_cells=12, progress=None, min_score=0.02, min_ratio=10.0, x_full=None):
    """Cherche les cellules LTE d'une capture (IQ complexes, fs, fréquence centrale fc).

    ppm : erreur d'horloge connue du HackRF (sinon recherche sur ± ppm_max)."""
    x = np.asarray(iq, np.complex64)
    dur_needed = 0.02
    head = x[:int(min(len(x), fs * dur_needed + fs * 0.002))]
    spec0 = Spectrum(head, fs)
    lo = fc - fs / 2 + 0.7e6 if f_lo is None else max(f_lo, fc - fs / 2 + 0.7e6)
    hi = fc + fs / 2 - 0.7e6 if f_hi is None else min(f_hi, fc + fs / 2 - 0.7e6)
    cands = np.arange(math.ceil(lo / 1e5), math.floor(hi / 1e5) + 1) * 1e5
    # toutes les fréquences du raster sont essayées : un filtre sur l'énergie échoue quand la capture
    # entière est couverte de porteuses (le « plancher » est alors lui-même une porteuse)
    keep = list(cands)
    f_err = ppm_max * 1e-6 * fc
    if ppm is not None:
        center = ppm * 1e-6 * fc
        cfo_grid = [center - 7.5e3, center, center + 7.5e3]
    else:
        nstep = int(math.ceil(f_err / 15e3))
        cfo_grid = [i * 15e3 for i in range(-nstep, nstep + 1)]
    hits = []
    offsets = [f - fc for f in keep]
    for i in range(0, len(offsets), 8):
        hits += pss_search(spec0, offsets[i:i + 8], cfo_grid, min_score=min_score, min_ratio=min_ratio)
        if progress:
            progress(min(1.0, (i + 8) / max(1, len(offsets))) * 0.4)
    hits = _drop_echoes(_snap_raster(hits, fc, ppm))
    del spec0
    spec = Spectrum(x, fs)
    cells = []
    for h in hits:
        if len(cells) >= max_cells:
            break
        f_hit = fc + h[0] + h[1]
        # écho d'une cellule déjà confirmée (même racine, à moins de 1 MHz) : ignoré
        if any(c.get("mib") and c["nid2"] == h[2] and 1e3 < abs(f_hit - c["f_dl_hz"] - c["cfo_hz"]) < 1e6
               for c in cells):
            continue
        try:
            c = analyze_cell(spec, fc, h, want_sib1=want_sib1, x=x if x_full is None else x_full)
        except Exception as e:  # une cellule illisible ne doit pas arrêter le balayage
            c = {"f_dl_hz": fc + h[0], "pci": None, "nid2": h[2], "cfo_hz": h[1],
                 "error": f"{type(e).__name__}: {e}"}
        c["confirmed"] = bool(c.get("mib"))
        cells.append(c)
        if progress:
            progress(0.4 + 0.6 * len(cells) / max(1, min(len(hits), max_cells)))
    seen = set()
    out = []
    for c in sorted(cells, key=lambda c: (not c["confirmed"], c["f_dl_hz"])):
        key = (round(c["f_dl_hz"] / 1e5), c.get("pci"))
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    ppms = [c["ppm"] for c in out if c["confirmed"]]
    return {"fc": fc, "fs": fs, "candidates": len(keep), "pss_hits": len(hits), "cells": out,
            "ppm": float(np.median(ppms)) if ppms else None}
