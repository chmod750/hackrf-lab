"""5G NR : blocs de synchronisation (SSB) en bande n78 — identifiant de cellule, faisceau, MIB.

Un SSB occupe 240 sous-porteuses (20 blocs de ressources) sur 4 symboles OFDM : PSS (symbole 0), PBCH
(symboles 1 à 3) et SSS (symbole 2). En n78, espacement de 30 kHz (cas C, au plus 8 faisceaux), placés sur
la grille GSCN : SS_REF = 3000 MHz + N × 1,44 MHz (TS 38.104 § 5.4.3).
  - PSS : séquence m de 127 (N_ID2 ∈ 0…2), cherchée par corrélation ;
  - SSS : produit de deux séquences m (N_ID1 ∈ 0…335) → PCI = 3·N_ID1 + N_ID2 (1008 valeurs) ;
  - DMRS du PBCH : séquence de Gold dont l'initialisation dépend du numéro de faisceau (i_SSB, 3 bits) ;
  - PBCH : 864 bits QPSK embrouillés → code polaire (N = 512, K = 56 dont CRC24C) → 32 bits : MIB (24) +
    4 bits de poids faible du numéro de trame, demi-trame, bit de k_SSB.
Constantes : TS 38.211 § 7.4, TS 38.212 § 5.3–5.4 et § 7.1 ; ordre des opérations vérifié sur srsRAN Project.
"""
from __future__ import annotations

from fractions import Fraction
from functools import lru_cache

import numpy as np
import scipy.fft as sfft
from scipy.signal import resample_poly

from . import dsp
from .lte import Spectrum, gold
from .nr_tables import P, PI_IL, Q

SCS = 30e3
NFFT = 256
FS = SCS * NFFT            # 7,68 Méch/s
CP = 18                    # préfixe cyclique normal à cette cadence (les symboles du SSB n'ont jamais le long)
A, K, N_POLAR, E_PBCH = 32, 56, 512, 864
G = (16, 23, 18, 17, 8, 30, 10, 6, 24, 7, 0, 5, 3, 2, 1, 4, 9, 11, 12, 13, 14, 15, 19, 20, 21, 22, 25, 26, 27, 28, 29, 31)
CRC24C = 0x1B2B117


def gscn_ref(f_lo_hz, f_hi_hz):
    """Fréquences SS_REF (Hz) de la grille GSCN entre f_lo et f_hi (plage 3 – 24,25 GHz)."""
    n0 = int(np.ceil((f_lo_hz - 3000e6) / 1.44e6))
    n1 = int(np.floor((f_hi_hz - 3000e6) / 1.44e6))
    return [(3000e6 + n * 1.44e6, 7499 + n) for n in range(max(0, n0), n1 + 1)]


def gscn_ref_low(f_lo_hz, f_hi_hz):
    """Grille GSCN sous 3 GHz (TS 38.104 § 5.4.3.1) : SS_REF = N × 1,2 MHz + M × 50 kHz, M ∈ {1, 3, 5},
    GSCN = 3 N + (M − 3) / 2. → [(SS_REF Hz, GSCN)]."""
    out = []
    for n in range(max(1, int(f_lo_hz // 1.2e6) - 1), int(f_hi_hz // 1.2e6) + 2):
        for m in (1, 3, 5):
            f = n * 1.2e6 + m * 50e3
            if f_lo_hz <= f <= f_hi_hz:
                out.append((f, 3 * n + (m - 3) // 2))
    return out


# Bandes 5G sous 3 GHz utilisées en France (souvent partagées avec la 4G, DSS) : SSB à 15 kHz, cas A (4 faisceaux
# au plus) ; plage descendante (MHz)
LOW_BANDS = {"n28": (758, 803), "n20": (791, 821), "n8": (925, 960), "n3": (1805, 1880), "n1": (2110, 2170),
             "n7": (2620, 2690)}


# ------------------------------------------------------------------ séquences

def pss(nid2):
    x = [0, 1, 1, 0, 1, 1, 1]
    for i in range(120):
        x.append((x[i + 4] + x[i]) % 2)
    return np.array([1 - 2 * x[(n + 43 * nid2) % 127] for n in range(127)], float)


def _mseq(taps):
    x = [1, 0, 0, 0, 0, 0, 0]
    for i in range(120):
        x.append(sum(x[i + t] for t in taps) % 2)
    return np.array(x)


_X0, _X1 = _mseq((4, 0)), _mseq((1, 0))


def sss(nid1, nid2):
    m0 = 15 * (nid1 // 112) + 5 * nid2
    m1 = nid1 % 112
    n = np.arange(127)
    return (1 - 2 * _X0[(n + m0) % 127]) * (1 - 2 * _X1[(n + m1) % 127]).astype(float)


_SSS_TABLE = {nid2: np.array([sss(i, nid2) for i in range(336)]) for nid2 in range(3)}


@lru_cache(maxsize=4096)
def dmrs(pci, issb):
    c_init = ((issb + 1) * (pci // 4 + 1) << 11) + ((issb + 1) << 6) + (pci % 4)
    c = gold(c_init, 288).astype(float)
    return ((1 - 2 * c[0::2]) + 1j * (1 - 2 * c[1::2])) / np.sqrt(2)


def dmrs_positions(pci):
    """(symbole, sous-porteuse) des 144 DMRS du PBCH, dans l'ordre de la séquence."""
    v = pci % 4
    pos = [(1, v + 4 * i) for i in range(60)]
    pos += [(2, v + 4 * i) for i in range(12)] + [(2, 192 + v + 4 * i) for i in range(12)]
    pos += [(3, v + 4 * i) for i in range(60)]
    return pos


def pbch_positions(pci):
    """(symbole, sous-porteuse) des 432 symboles de données du PBCH, k croissant puis l."""
    v = pci % 4
    pos = []
    for l, ks in ((1, range(240)), (2, list(range(48)) + list(range(192, 240))), (3, range(240))):
        pos += [(l, k) for k in ks if k % 4 != v]
    return pos


# ------------------------------------------------------------------ code polaire (N = 512, K = 56)

_INFO = np.array(sorted([q for q in Q if q < N_POLAR][-K:]))   # les K positions les plus fiables
_FROZEN = np.ones(N_POLAR, bool)
_FROZEN[_INFO] = False
_J = np.array([P[(32 * n) // N_POLAR] * (N_POLAR // 32) + n % (N_POLAR // 32) for n in range(N_POLAR)])
_IL = [p - (164 - K) for p in PI_IL if p >= 164 - K]          # c'(k) = c(_IL[k])


def crc24c(bits):
    crc, mask, top = 0, (1 << 24) - 1, 1 << 23
    for b in bits:
        crc ^= (int(b) & 1) << 23
        crc = ((crc << 1) ^ CRC24C) & mask if crc & top else (crc << 1) & mask
    return np.array([(crc >> (23 - i)) & 1 for i in range(24)], np.uint8)


def polar_encode(u):
    u = np.asarray(u, np.uint8)
    if len(u) == 1:
        return u.copy()
    h = len(u) // 2
    a, b = polar_encode(u[:h]), polar_encode(u[h:])
    return np.concatenate([a ^ b, b])


def _sc(L, frozen):
    """Décodage par annulation successive (LLR > 0 = bit 0) → (u, x)."""
    if len(L) == 1:
        u = np.array([0 if frozen[0] else int(L[0] < 0)], np.uint8)
        return u, u
    h = len(L) // 2
    L1, L2 = L[:h], L[h:]
    f = np.sign(L1) * np.sign(L2) * np.minimum(np.abs(L1), np.abs(L2))
    ua, xa = _sc(f, frozen[:h])
    g = L2 + (1 - 2 * xa.astype(float)) * L1
    ub, xb = _sc(g, frozen[h:])
    return np.concatenate([ua, ub]), np.concatenate([xa ^ xb, xb])


def _scl(L, frozen, list_size=8):
    """Décodage par liste (SCL, max-log) : garde les list_size chemins les plus probables. → liste de u."""
    n_tot = len(L)
    paths = [(0.0, [])]                      # (métrique de pénalité, bits u décidés)
    for i in range(n_tot):
        new = []
        for pm, u in paths:
            llr = _bit_llr(L, u, i)
            for b in ((0,) if frozen[i] else (0, 1)):
                pen = 0.0 if (llr >= 0) == (b == 0) else abs(llr)
                new.append((pm + pen, u + [b]))
        new.sort(key=lambda t: t[0])
        paths = new[:list_size]
    return [np.array(u, np.uint8) for _, u in paths]


def _bit_llr(L, u, i):
    """LLR du bit u_i sachant u_0…u_{i−1} (récursion directe, suffisant pour N = 512 et une liste courte)."""
    n_tot = len(L)
    if n_tot == 1:
        return float(L[0])
    h = n_tot // 2
    L1, L2 = L[:h], L[h:]
    if i < h:
        f = np.sign(L1) * np.sign(L2) * np.minimum(np.abs(L1), np.abs(L2))
        return _bit_llr(f, u, i)
    xa = polar_encode(np.array(u[:h], np.uint8))
    g = L2 + (1 - 2 * xa.astype(float)) * L1
    return _bit_llr(g, u[h:], i - h)


# ------------------------------------------------------------------ code polaire du DCI (TS 38.212 § 7.3, 5.3.1, 5.4.1)

@lru_cache(maxsize=64)
def polar_dci(K, E):
    """Construction pour K bits (charge + CRC 24) émis sur E bits → (N, positions d'information, J, mode)."""
    import math
    n1 = math.ceil(math.log2(E))
    if E <= 9 / 8 * 2 ** (n1 - 1) and K / E < 9 / 16:
        n1 -= 1
    n2 = math.ceil(math.log2(K * 8))
    n = max(min(n1, n2, 9), 5)
    N = 2 ** n
    J = np.array([P[(32 * i) // N] * (N // 32) + i % (N // 32) for i in range(N)])
    frozen = set()
    if E < N:
        if K / E <= 7 / 16:                    # poinçonnage
            mode = "punct"
            frozen |= {int(J[i]) for i in range(N - E)}
            t = math.ceil(3 * N / 4 - E / 2) if E >= 3 * N / 4 else math.ceil(9 * N / 16 - E / 4)
            frozen |= set(range(t))
        else:                                  # raccourcissement
            mode = "short"
            frozen |= {int(J[i]) for i in range(E, N)}
    else:
        mode = "rep"
    rel = [q for q in Q if q < N and q not in frozen]
    info = np.array(sorted(rel[-K:]))
    il = [p - (164 - K) for p in PI_IL if p >= 164 - K]
    return N, info, J, mode, il


def _dci_crc(a, rnti):
    p = crc24c(np.concatenate([np.ones(24, np.uint8), a]))
    p[8:] ^= np.array([(rnti >> (15 - i)) & 1 for i in range(16)], np.uint8)
    return p


def dci_encode(a, rnti, E):
    """Charge du DCI (A bits) → E bits codés (avant embrouillage)."""
    a = np.asarray(a, np.uint8)
    K = len(a) + 24
    N, info, J, mode, il = polar_dci(K, E)
    c = np.concatenate([a, _dci_crc(a, rnti)])
    u = np.zeros(N, np.uint8)
    u[info] = c[il]
    y = polar_encode(u)[J]
    if mode == "rep":
        return y[np.arange(E) % N]
    return y[N - E:] if mode == "punct" else y[:E]


def dci_decode(llr, A, rnti, list_size=8):
    """E LLR (désembrouillées, > 0 = bit 0) → charge du DCI (A bits) si le CRC masqué par le RNTI est bon, sinon None."""
    E = len(llr)
    K = A + 24
    N, info, J, mode, il = polar_dci(K, E)
    ly = np.zeros(N)
    if mode == "rep":
        np.add.at(ly, np.arange(E) % N, llr)
    elif mode == "punct":
        ly[N - E:] = llr
    else:
        ly[:E] = llr
        ly[E:] = 1e3                           # bits raccourcis : connus (0)
    ld = np.zeros(N)
    ld[J] = ly
    frozen = np.ones(N, bool)
    frozen[info] = False

    def cands():
        yield _sc(ld, frozen)[0]
        if list_size > 1:
            yield from _scl(ld, frozen, list_size)
    for u in cands():
        c = np.zeros(K, np.uint8)
        c[il] = u[info]
        if np.array_equal(_dci_crc(c[:A], rnti), c[A:]):
            return c[:A]
    return None


# ------------------------------------------------------------------ PBCH : codage (tests) et décodage

def mib_bits(sfn, scs_common_30=True, k_ssb=0, dmrs_pos3=False, pdcch_sib1=0, barred=False, intra_freq_allowed=True):
    """24 bits du message BCCH-BCH (choix « mib » + MIB), poids fort d'abord."""
    w = 0
    w |= ((sfn >> 4) & 0x3F) << 25
    w |= int(scs_common_30) << 24
    w |= (k_ssb & 0xF) << 20
    w |= int(dmrs_pos3) << 19
    w |= (pdcch_sib1 & 0xFF) << 11
    w |= int(not barred) << 10
    w |= int(not intra_freq_allowed) << 9
    return [(w >> (31 - i)) & 1 for i in range(24)]


def pbch_encode(mib24, sfn, hrf, k_ssb, issb, pci):
    """Bits codés du PBCH (864, avant l'embrouillage de la couche physique) — chemin inverse du décodeur."""
    a = np.zeros(A, np.uint8)
    j_sfn, j_other = 0, 14
    for i in range(24):
        if 1 <= i <= 6:
            a[G[j_sfn]] = mib24[i]
            j_sfn += 1
        else:
            a[G[j_other]] = mib24[i]
            j_other += 1
    for b in (3, 2, 1, 0):
        a[G[j_sfn]] = (sfn >> b) & 1
        j_sfn += 1
    a[G[10]] = hrf
    a[G[11]] = (k_ssb >> 4) & 1
    v = 2 * int(a[G[7]]) + int(a[G[8]])
    c = gold(pci, 29 * v + A)[29 * v:]
    ap, j = a.copy(), 0
    for i in range(A):
        if i in (G[10], G[7], G[8]):
            continue
        ap[i] ^= c[j]
        j += 1
    cbits = np.concatenate([ap, crc24c(ap)])
    cp = cbits[_IL]
    u = np.zeros(N_POLAR, np.uint8)
    u[_INFO] = cp
    d = polar_encode(u)
    y = d[_J]
    return y[np.arange(E_PBCH) % N_POLAR]


def pbch_descramble(llr, pci, issb):
    """Retire l'embrouillage de la couche physique (propre au faisceau : décalage de 864 × i_SSB)."""
    c = gold(pci, E_PBCH * ((issb & 7) + 1))[E_PBCH * (issb & 7):].astype(float)
    return np.asarray(llr, float) * (1 - 2 * c)


def pbch_decode_soft(llr_d, pci, list_size=8):
    """864 LLR désembrouillées (éventuellement somme de plusieurs faisceaux) → dict MIB ou None."""
    ly = np.zeros(N_POLAR)
    np.add.at(ly, np.arange(E_PBCH) % N_POLAR, llr_d)
    ld = np.zeros(N_POLAR)
    ld[_J] = ly

    def cands():
        yield _sc(ld, _FROZEN)[0]
        if list_size > 1:                    # liste seulement si le décodage simple échoue (plus coûteux)
            yield from _scl(ld, _FROZEN, list_size)
    for u in cands():
        cb = np.zeros(K, np.uint8)
        cb[_IL] = u[_INFO]
        ap = cb[:A]
        if np.array_equal(crc24c(ap), cb[A:]):
            return _unpack_payload(ap, pci)
    return None


def pbch_decode(llr, pci, issb, list_size=8):
    """864 LLR (> 0 = bit 0) du PBCH d'un faisceau → dict (MIB, trame…) ou None si le CRC échoue."""
    return pbch_decode_soft(pbch_descramble(llr, pci, issb), pci, list_size)


def _unpack_payload(ap, pci):
    v = 2 * int(ap[G[7]]) + int(ap[G[8]])
    c = gold(pci, 29 * v + A)[29 * v:]
    a, j = ap.copy(), 0
    for i in range(A):
        if i in (G[10], G[7], G[8]):
            continue
        a[i] ^= c[j]
        j += 1
    payload = [0] * 24
    payload[0] = a[G[14]]
    for i in range(1, 7):
        payload[i] = a[G[i - 1]]
    for i in range(7, 24):
        payload[i] = a[G[i + 8]]
    sfn_lsb = (a[G[6]] << 3) | (a[G[7]] << 2) | (a[G[8]] << 1) | a[G[9]]
    bits = [int(b) for b in payload]

    def val(i, n):
        return int("".join(map(str, bits[i:i + n])), 2)
    pdcch = val(13, 8)
    return dict(sfn=(val(1, 6) << 4) | int(sfn_lsb), half_frame=int(a[G[10]]),
                scs_common_khz=30 if bits[7] else 15, k_ssb=(int(a[G[11]]) << 4) | val(8, 4),
                dmrs_typeA_pos=3 if bits[12] else 2, pdcch_config_sib1=pdcch, coreset0=pdcch >> 4,
                search_space0=pdcch & 0xF, cell_barred=bits[21] == 0, intra_freq_reselection=bits[22] == 0)


# ------------------------------------------------------------------ réception

def to_ssb_rate(x, fs, f_rel, rate=FS):
    """Capture → porteuse SS_REF ramenée à 0 et rééchantillonnée à rate (7,68 Méch/s à 30 kHz, 3,84 à 15 kHz)."""
    y = x * np.exp(-2j * np.pi * f_rel * np.arange(len(x)) / fs).astype(np.complex64)
    r = Fraction(rate / fs).limit_denominator(1000)
    return resample_poly(y, r.numerator, r.denominator)


def _pss_replica(nid2):
    f = np.zeros(NFFT, complex)
    f[(np.arange(56, 183) - 120) % NFFT] = pss(nid2)
    return np.fft.ifft(f) * np.sqrt(NFFT)


_PSS_T = [_pss_replica(i) for i in range(3)]


@lru_cache(maxsize=12)
def _pss_fft(nid2, n):
    """Spectre conjugué de la réplique PSS normalisée (corrélation par FFT de taille n)."""
    ref = _PSS_T[nid2]
    return np.conj(sfft.fft(ref / np.linalg.norm(ref), n)).astype(np.complex64)


def pss_peaks(y, min_q=0.4, max_peaks=24):
    """Pics PSS (normalisés 0…1) : [(indice du début utile du symbole, N_ID2, qualité)]."""
    y = np.asarray(y, np.complex64)
    ce = np.cumsum(np.r_[0.0, np.abs(y).astype(np.float64) ** 2])
    e = np.sqrt(np.maximum(ce[NFFT:] - ce[:-NFFT], 0)) + 1e-12          # énergie glissante sur NFFT
    n = sfft.next_fast_len(len(y) + NFFT, real=False)
    Y = sfft.fft(y, n, workers=-1)       # une FFT du signal, une corrélation par racine (sans repliement)
    out = []
    for nid2 in range(3):
        c = np.abs(sfft.ifft(Y * _pss_fft(nid2, n), workers=-1)[:len(e)])
        q = c / e
        idx = np.flatnonzero(q > min_q)
        for i in idx[np.argsort(-q[idx])]:
            if all(abs(i - p[0]) > NFFT for p in out):
                out.append((int(i), nid2, float(q[i])))
            if len(out) >= max_peaks:
                break
    return sorted(out)


def ssb_grid(y, t0):
    """4 × 240 sous-porteuses du SSB dont le PSS commence (partie utile) à t0."""
    g = np.zeros((4, 240), complex)
    for l in range(4):
        s = t0 + l * (NFFT + CP)
        if s < 0 or s + NFFT > len(y):
            return None
        f = np.fft.fft(y[s:s + NFFT]) / np.sqrt(NFFT)
        g[l] = f[(np.arange(240) - 120) % NFFT]
    return g


def cp_cfo(y, t0, rate=FS):
    """Écart de fréquence résiduel (Hz) par le préfixe cyclique des 4 symboles du SSB (±15 kHz)."""
    acc = 0j
    for l in range(4):
        s = t0 + l * (NFFT + CP)
        if s - CP < 0 or s + NFFT > len(y):
            continue
        acc += np.vdot(y[s - CP:s], y[s + NFFT - CP:s + NFFT])
    return float(np.angle(acc)) * rate / (2 * np.pi * NFFT) if acc != 0 else 0.0


T_SYM = (NFFT + CP) / FS     # durée d'un symbole (hors CP long, absent des symboles du SSB)


def _grid_at(y, t0, df, f_rf=None, rate=FS):
    """Grille du SSB après correction de fréquence df ; f_rf (Hz) : fréquence radio du centre (SS_REF). L'émetteur
    remet la phase à zéro au début utile de chaque symbole (TS 38.211 § 5.4) : vu du récepteur, la phase tourne de
    −2π·f_rf·T d'un symbole à l'autre (180° pour certaines fréquences), compensé ici."""
    lo, hi = max(0, t0 - 2 * (NFFT + CP)), min(len(y), t0 + 6 * (NFFT + CP))
    yy = y[lo:hi] * np.exp(-2j * np.pi * df * np.arange(hi - lo) / rate)
    g = ssb_grid(yy, t0 - lo)
    if g is not None and f_rf:
        g = g * np.exp(2j * np.pi * ((f_rf * (NFFT + CP) / rate) % 1.0) * np.arange(4))[:, None]
    return g


def _best_beam(g, pci):
    pos = dmrs_positions(pci)
    rx = np.array([g[l, k] for l, k in pos])
    best = None
    for issb in range(8):
        r = rx * np.conj(dmrs(pci, issb))
        sc = sum(abs(r[i:i + 12].sum()) ** 2 for i in range(0, 144, 12))
        if best is None or sc > best[0]:
            best = (sc, issb, r)
    return best


def read_ssb(y, t0, nid2, list_size=8, decode=True, f_rf=None, rate=FS, lmax=8):
    """Un SSB : SSS → PCI ; DMRS → faisceau et fréquence fine ; PBCH → LLR et MIB. → dict ou None.
    rate : cadence de y (NFFT × espacement) ; lmax : faisceaux au plus (4 sous 3 GHz, cas A : le DMRS porte alors
    2 bits du numéro de faisceau et le bit de demi-trame ; l'embrouillage du PBCH, 2 bits seulement)."""
    g = _grid_at(y, t0, 0.0, f_rf, rate)
    if g is None:
        return None
    h_pss = g[0, 56:183] * pss(nid2)                     # canal sur les sous-porteuses du PSS
    z = g[2, 56:183] * np.conj(h_pss)
    scores = _SSS_TABLE[nid2] @ z.real
    nid1 = int(np.argmax(scores))
    srt = np.sort(scores)
    sss_conf = float((srt[-1] - srt[-2]) / (abs(srt[-1]) + 1e-12))
    sss_ratio = float(srt[-1] / max(srt[-2], 1e-12 * abs(srt[-1]) + 1e-30)) if srt[-1] > 0 else 0.0
    pci = 3 * nid1 + nid2
    # fréquence : recherche grossière (−4 … +4 kHz, pas de 500 Hz) sur l'énergie de corrélation des DMRS
    # (meilleur faisceau), puis affinage par la phase entre les DMRS des symboles 1 et 3 (mêmes sous-porteuses)
    best_df, best_e = 0.0, -1.0
    for cand in np.arange(-4000.0, 4001.0, 500.0):
        gc = _grid_at(y, t0, cand, f_rf, rate)
        if gc is None:
            continue
        e = _best_beam(gc, pci)[0]
        if e > best_e:
            best_df, best_e = float(cand), e
    df = best_df
    g = _grid_at(y, t0, df, f_rf, rate)
    for _ in range(2):
        _, issb, hr = _best_beam(g, pci)
        acc = np.vdot(hr[:60], hr[84:144])
        df += float(np.angle(acc)) * rate / (2 * np.pi * 2 * (NFFT + CP))
        g = _grid_at(y, t0, df, f_rf, rate)
        if g is None:
            return None
    _, issb, hr = _best_beam(g, pci)
    pos = dmrs_positions(pci)
    hk = {}
    for l in (1, 2, 3):
        ks = np.array([k for (ll, k) in pos if ll == l])
        hv = np.array([hr[i] for i, (ll, k) in enumerate(pos) if ll == l])
        w = 5 if len(hv) > 24 else 3
        sm = np.convolve(hv, np.ones(w) / w, mode="same")
        hk[l] = (ks, sm, float(np.mean(np.abs(hv - sm) ** 2)) * w / (w - 1) + 1e-12)
    sig = np.mean([np.mean(np.abs(v[1]) ** 2) for v in hk.values()])
    noise = np.mean([v[2] for v in hk.values()])
    dpos = pbch_positions(pci)
    sym = np.empty(len(dpos), complex)
    for i, (l, k) in enumerate(dpos):
        ks, sm, _ = hk[l]
        h = np.interp(k, ks, sm.real) + 1j * np.interp(k, ks, sm.imag)
        sym[i] = g[l, k] * np.conj(h) / (abs(h) ** 2 + noise)
    llr = np.empty(2 * len(sym))
    llr[0::2] = sym.real * np.sqrt(2) * 4 * sig / noise
    llr[1::2] = sym.imag * np.sqrt(2) * 4 * sig / noise
    nu = issb % 4 if lmax == 4 else issb
    mib = pbch_decode(llr, pci, nu, list_size=list_size) if decode else None
    if lmax == 4:
        issb = issb % 4
    return dict(pci=pci, nid1=nid1, nid2=nid2, ssb_index=issb, sss_conf=round(sss_conf, 3), sss_ratio=round(sss_ratio, 2),
                snr_db=round(10 * np.log10(sig / noise), 1), cfo_hz=round(df, 1), mib=mib, llr=llr)


SSS_UNAMBIGUOUS = 2.0      # 1er score SSS / 2e : en dessous, plusieurs cellules synchronisées se superposent


def scan(x, fs, fc, f_lo=None, f_hi=None, ppm=0.0, min_q=0.4, list_size=8, clean=True, scs=30e3, cand=None):
    """SSB NR d'une capture (IQ, fs, centre fc) sur la grille GSCN → une entrée par fréquence SSB :
    {ss_ref_mhz, gscn, nid2, ssb (instants, faisceaux), beams, period_ms, cells: [{pci, ssb_indices, snr_db, mib}],
    ambiguous}. En TDD, les cellules d'un opérateur sont synchronisées : leurs SSB tombent au même instant ; si
    aucune ne domine, le SSS reste ambigu (ambiguous) et seul le signal de synchronisation est attesté.
    scs : 30 kHz (n78, grille de 1,44 MHz) ou 15 kHz (bandes sous 3 GHz, grille de 1,2 MHz, cas A) ; cand :
    positions SS_REF imposées [(Hz, GSCN)]."""
    x = np.asarray(x, np.complex64)
    rate = scs * NFFT
    half = 4e6 if scs == 30e3 else 2e6           # moitié du SSB (20 RB) et marge du filtre
    lo = (fc - fs / 2 + half) if f_lo is None else max(f_lo, fc - fs / 2 + half)
    hi = (fc + fs / 2 - half) if f_hi is None else min(f_hi, fc + fs / 2 - half)
    lmax = 8 if scs == 30e3 else 4
    out = []
    if cand is None:
        cand = gscn_ref(lo, hi) if scs == 30e3 else gscn_ref_low(lo, hi)
    else:
        cand = [c for c in cand if lo <= c[0] <= hi]
    if clean and cand:
        # raies parasites du HackRF dans la bande des SSB candidats : retirées (sinon, mesure de fréquence faussée)
        x, _ = dsp.remove_spurs(x, fs, band=(lo - fc - 3.7e6, hi - fc + 3.7e6))
    spec = Spectrum(x, fs) if len(cand) > 1 else None   # une FFT pour toutes les positions SSB candidates
    for ss_ref, gscn in cand:
        f_rel = ss_ref * (1 + ppm * 1e-6) - fc
        y = to_ssb_rate(x, fs, f_rel, rate) if spec is None else spec.extract(f_rel, rate)
        peaks = pss_peaks(y, min_q=min_q)
        if not peaks:
            continue
        entry = dict(ss_ref_mhz=round(ss_ref / 1e6, 2), gscn=gscn, nid2=sorted({p[1] for p in peaks}),
                     pss_q=round(max(p[2] for p in peaks), 3), ssb=[], cells=[])
        cells = {}
        for t0, nid2, q in peaks:
            r = read_ssb(y, t0, nid2, list_size=list_size, f_rf=ss_ref, rate=rate, lmax=lmax)
            if r is None:
                continue
            ok = r["sss_ratio"] >= SSS_UNAMBIGUOUS or r["mib"] is not None
            entry["ssb"].append(dict(t_ms=round(t0 / rate * 1e3, 3), nid2=nid2, pss_q=round(q, 3), sss_ratio=r["sss_ratio"],
                                     pci=r["pci"] if ok else None, index=r["ssb_index"] if ok else None))
            if not ok:
                continue
            c = cells.setdefault(r["pci"], dict(pci=r["pci"], ssb=[], mib=None, snr_db=-99.0, _soft=[]))
            c["ssb"].append(dict(index=r["ssb_index"], t_ms=round(t0 / rate * 1e3, 3), snr_db=r["snr_db"]))
            c["snr_db"] = max(c["snr_db"], r["snr_db"])
            c.setdefault("_cfo", []).append(r["cfo_hz"])
            if r["mib"] and not c["mib"]:      # repère de temps : début utile du PSS de ce SSB et son numéro
                c["mib"] = dict(r["mib"], t_ms=round(t0 / rate * 1e3, 6), ssb_index=r["ssb_index"])
            c["_soft"].append((t0, r["ssb_index"], r["llr"]))
        for c in cells.values():
            soft = c.pop("_soft")
            # écart de fréquence : médiane des SSB de la cellule ; erreur type robuste (horloge, vigie)
            cf = np.array(c.pop("_cfo"), float)
            c["cfo_hz"] = round(float(np.median(cf)), 1)
            c["cfo_n"] = len(cf)
            c["cfo_err_hz"] = (round(float(1.4826 * np.median(np.abs(cf - np.median(cf))) / np.sqrt(len(cf) - 1)), 1)
                               if len(cf) >= 3 else None)
            if c["mib"] is None and len(soft) >= 2:
                # même salve (moins de 5 ms) : même MIB ; embrouillage propre à chaque faisceau retiré avant la somme
                soft.sort(key=lambda t: t[0])
                for i in range(len(soft)):
                    grp = [t for t in soft if 0 <= t[0] - soft[i][0] < 0.005 * rate]
                    if len(grp) >= 2:
                        mib = pbch_decode_soft(sum(pbch_descramble(l, c["pci"], b % 4 if lmax == 4 else b) for _, b, l in grp),
                                               c["pci"], list_size)
                        if mib:
                            c["mib"] = dict(mib, t_ms=round(grp[0][0] / rate * 1e3, 6), ssb_index=grp[0][1])
                            c["mib_combined"] = len(grp)
                            break
            c["ssb_indices"] = sorted({s["index"] for s in c["ssb"]})
            entry["cells"].append(c)
        # faisceaux par salve et période, d'après les instants des SSB (salve = SSB à moins de 5 ms les uns des autres)
        ts = sorted(s["t_ms"] for s in entry["ssb"])
        bursts = []
        for t in ts:
            if bursts and t - bursts[-1][0] < 5.0:
                bursts[-1].append(t)
            else:
                bursts.append([t])
        entry["beams"] = max((len(b) for b in bursts), default=0)
        starts = [b[0] for b in bursts]
        entry["period_ms"] = round(float(np.median(np.diff(starts))), 1) if len(starts) >= 2 else None
        entry["ambiguous"] = not entry["cells"]
        out.append(entry)
    return out
