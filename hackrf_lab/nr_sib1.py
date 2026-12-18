"""5G NR : lecture du SIB1 (opérateur, zone, identité de cellule, réglages) à partir du MIB.

Chaîne (TS 38.213 § 13, 38.211 § 7.3–7.4, 38.212 § 7.2–7.3, 38.214 § 5.1) :
  1. le MIB donne le CORESET#0 (largeur, durée, position par rapport au SSB : tableau 13-4) et l'espace de
     recherche n° 0 (créneaux et symbole de départ : tableau 13-11) ;
  2. dans ces créneaux, le PDCCH porte un DCI 1_0 dont le CRC est masqué par le SI-RNTI (0xFFFF) : REG
     entrelacés par paquets de 6, DMRS sur les sous-porteuses 1, 5, 9 de chaque RB, code polaire ;
  3. le DCI donne les RB, les symboles (table A par défaut), la modulation et la version de redondance du PDSCH ;
  4. PDSCH : DMRS de type 1 (renforcés de 3 dB), embrouillage par le SI-RNTI, code LDPC ; les répétitions
     (toutes les 20 ms, versions de redondance différentes) sont combinées jusqu'au CRC bon ;
  5. le message BCCH-DL-SCH est décodé avec la grammaire RRC 5G de pycrate.
L'émetteur remet la phase à zéro au début utile de chaque symbole (38.211 § 5.4) : la rotation qui en résulte
(2π·f·t) est compensée symbole par symbole, sinon les symboles sans DMRS du PDSCH seraient inexploitables.
Les tables viennent de la norme, vérifiées sur srsRAN Project.
"""
from __future__ import annotations

import json
import math
import threading
from fractions import Fraction
from functools import lru_cache

import numpy as np
from scipy.signal import resample_poly

from . import nr, nr_ldpc
from .lte import gold

FS2 = 30.72e6
N2 = 1024
SCS = 30e3
SLOT2 = 15360                  # 0,5 ms à 30,72 Méch/s
SI_RNTI = 0xFFFF
P_RNTI = 0xFFFE
SSB_SYMBOLS = (2, 8, 16, 22, 30, 36, 44, 50)     # cas C au-delà de 3 GHz

# TS 38.213 tableau 13-4 : {SSB, PDCCH} à {30, 30} kHz, largeur de canal minimale 5 ou 10 MHz (n78)
# → (nombre de RB, nombre de symboles, décalage en RB) ; motif de multiplexage 1 pour tous
CORESET0 = ((24, 2, 0), (24, 2, 1), (24, 2, 2), (24, 2, 3), (24, 2, 4), (24, 3, 0), (24, 3, 1), (24, 3, 2),
            (24, 3, 3), (24, 3, 4), (48, 1, 12), (48, 1, 14), (48, 1, 16), (48, 2, 12), (48, 2, 14), (48, 2, 16))
# TS 38.213 tableau 13-11 (FR1, motif 1) : (O, M, symbole de départ ; None = N_symb du CORESET si i est impair)
SS0 = ((0, 1, (0,)), (0, .5, (0, None)), (2, 1, (0,)), (2, .5, (0, None)), (5, 1, (0,)), (5, .5, (0, None)),
       (7, 1, (0,)), (7, .5, (0, None)), (0, 2, (0,)), (5, 2, (0,)), (0, 1, (1,)), (0, 1, (2,)), (2, 1, (1,)),
       (2, 1, (2,)), (5, 1, (1,)), (5, 1, (2,)))
# TS 38.214 tableau 5.1.2.1.1-2 (table A par défaut, CP normal, DMRS en position 2) : (S, L, type)
TDRA_A = ((2, 12, "A"), (2, 10, "A"), (2, 9, "A"), (2, 7, "A"), (2, 5, "A"), (9, 4, "B"), (4, 4, "B"), (5, 7, "B"),
          (5, 2, "B"), (9, 2, "B"), (12, 2, "B"), (1, 13, "A"), (1, 6, "A"), (2, 4, "A"), (4, 7, "B"), (8, 4, "B"))
# TS 38.214 tableau 5.1.3.1-1 (MCS, 64QAM) : (Qm, R × 1024)
MCS1 = ((2, 120), (2, 157), (2, 193), (2, 251), (2, 308), (2, 379), (2, 449), (2, 526), (2, 602), (2, 679),
        (4, 340), (4, 378), (4, 434), (4, 490), (4, 553), (4, 616), (4, 658), (6, 438), (6, 466), (6, 517),
        (6, 567), (6, 616), (6, 666), (6, 719), (6, 772), (6, 822), (6, 873), (6, 910), (6, 948))
# TS 38.214 tableau 5.1.3.2-1
TBS_TABLE = (24, 32, 40, 48, 56, 64, 72, 80, 88, 96, 104, 112, 120, 128, 136, 144, 152, 160, 168, 176, 184, 192,
             208, 224, 240, 256, 272, 288, 304, 320, 336, 352, 368, 384, 408, 432, 456, 480, 504, 528, 552, 576,
             608, 640, 672, 704, 736, 768, 808, 848, 888, 928, 984, 1032, 1064, 1128, 1160, 1192, 1224, 1256, 1288,
             1320, 1352, 1416, 1480, 1544, 1608, 1672, 1736, 1800, 1864, 1928, 2024, 2088, 2152, 2216, 2280, 2408,
             2472, 2536, 2600, 2664, 2728, 2792, 2856, 2976, 3104, 3240, 3368, 3496, 3624, 3752, 3824)
PDCCH_DATA_SC = np.array([0, 2, 3, 4, 6, 7, 8, 10, 11])
PDCCH_DMRS_SC = np.array([1, 5, 9])


# ------------------------------------------------------------------ tables et paramètres

def tdra(row, dmrs_pos):
    S, L, typ = TDRA_A[row]
    if dmrs_pos == 3:
        if row < 5:
            S, L = S + 1, L - 1
        elif row == 5:
            S += 1
        elif row == 6:
            S += 2
    return S, L, typ


def dmrs_symbols(S, L, typ, dmrs_pos):
    """Symboles des DMRS du PDSCH (TS 38.211 tableau 7.4.1.1.2-3, position supplémentaire pos2 par défaut)."""
    if typ == "A":
        ld = S + L
        add = [] if ld < 8 else [7] if ld < 10 else [6, 9] if ld < 13 else [7, 11]
        out = [dmrs_pos] + add
    else:
        ld = L
        out = [0] if ld < 5 else [0, 4] if ld < 8 else [0, 4, 8] if ld < 10 else [0, 4, 8]
        out = [S + x for x in out]
    return [l for l in out if S <= l < S + L]


def tbs(n_prb, L, n_dmrs, mcs, scale=1.0):
    """Taille du bloc de transport (TS 38.214 § 5.1.3.2), une couche, sans surcoût ; scale : facteur d'échelle
    du DCI 1_0 pour le paging (1, 0,5 ou 0,25)."""
    qm, r = MCS1[mcs]
    R = r / 1024
    nre = min(156, 12 * L - 12 * n_dmrs) * n_prb
    ninfo = scale * nre * R * qm
    if ninfo <= 3824:
        n = max(3, int(math.floor(math.log2(ninfo))) - 6)
        nip = max(24, 2 ** n * int(ninfo // 2 ** n))
        return next(t for t in TBS_TABLE if t >= nip)
    n = int(math.floor(math.log2(ninfo - 24))) - 5
    nip = max(3840, 2 ** n * round((ninfo - 24) / 2 ** n))
    if R <= 0.25:
        C = -(-(nip + 24) // 3816)
    else:
        C = -(-(nip + 24) // 8424) if nip > 8424 else 1
    return 8 * C * (-(-(nip + 24) // (8 * C))) - 24


def dci_size(n_rb):
    return math.ceil(math.log2(n_rb * (n_rb + 1) / 2)) + 4 + 1 + 5 + 2 + 1 + 15


def parse_dci(bits, n_rb):
    nf = math.ceil(math.log2(n_rb * (n_rb + 1) / 2))
    v = lambda a, n: int("".join(map(str, bits[a:a + n])), 2)
    return dict(riv=v(0, nf), tdra=v(nf, 4), vrb_interleaved=v(nf + 4, 1), mcs=v(nf + 5, 5), rv=v(nf + 10, 2),
                si=v(nf + 12, 1))


TB_SCALE = (1.0, 0.5, 0.25, None)


def parse_dci_paging(bits, n_rb):
    """DCI 1_0 au P-RNTI (TS 38.212 § 7.3.1.2.1) : indicateur (01 = paging seul, 10 = message court seul,
    11 = les deux), message court (modification des SI, alerte ETWS/CMAS, arrêt du paging), allocation."""
    nf = math.ceil(math.log2(n_rb * (n_rb + 1) / 2))
    v = lambda a, n: int("".join(map(str, bits[a:a + n])), 2)
    short = v(2, 8)
    return dict(indicator=v(0, 2), short=short, si_change=bool(short & 0x80), etws_cmas=bool(short & 0x40),
                stop_paging=bool(short & 0x20), riv=v(10, nf), tdra=v(10 + nf, 4), vrb_interleaved=v(14 + nf, 1),
                mcs=v(15 + nf, 5), rv=0, scale=TB_SCALE[v(20 + nf, 2)])


def riv_decode(riv, N):
    for L in range(1, N + 1):
        for s in range(N - L + 1):
            r = N * (L - 1) + s if L - 1 <= N // 2 else N * (N - L + 1) + (N - 1 - s)
            if r == riv:
                return s, L
    return None


def riv_encode(s, L, N):
    return N * (L - 1) + s if L - 1 <= N // 2 else N * (N - L + 1) + (N - 1 - s)


def vrb_to_prb(vrbs, N, interleaved):
    """VRB → PRB (TS 38.211 § 7.3.1.6, paquets de 2 RB alignés sur le CORESET#0)."""
    if not interleaved:
        return list(vrbs)
    nb = -(-N // 2)
    C = nb // 2

    def f(j):
        return j if j == nb - 1 else (j % 2) * C + j // 2
    return [2 * f(v // 2) + v % 2 for v in vrbs]


def cce_regs(cces, n_rb, n_sym, L=6, R=2, shift=0, interleaved=True):
    """CCE → REG (indice de RB dans le CORESET, symbole), TS 38.211 § 7.3.2.2 : REG numérotés d'abord dans le
    temps ; paquets de L REG ; entrelacés (R lignes, décalage shift) ou non (L = 6)."""
    nreg = n_rb * n_sym
    nb = nreg // L
    C = nreg // (L * R) if interleaved else 0
    out = []
    for j in cces:
        for i in range(6 // L):
            x = 6 * j // L + i
            b = ((x % R) * C + x // R + shift) % nb if interleaved else x
            out += [(g // n_sym, g % n_sym) for g in range(L * b, L * b + L)]
    return out


def cce_to_rbs(cces, n_rb, n_sym, pci):
    """CCE du CORESET#0 → REG (RB, symbole) : paquets de 6 REG entrelacés (R = 2, décalage = PCI)."""
    return cce_regs(cces, n_rb, n_sym, 6, 2, pci, True)


TYPE0_CANDIDATES = ((4, 4), (8, 2), (16, 1))


def candidates(n_cce, table=TYPE0_CANDIDATES):
    """Candidats PDCCH d'un espace de recherche commun (Y = 0) : (agrégation, premier CCE)."""
    out = []
    for L, M in table:
        if n_cce < L:
            continue
        for m in range(M):
            s = L * ((m * n_cce) // (L * M) % (n_cce // L))
            if (L, s) not in out:
                out.append((L, s))
    return out


def gold_qpsk(c_init, n):
    c = gold(c_init, 2 * n).astype(float)
    return ((1 - 2 * c[0::2]) + 1j * (1 - 2 * c[1::2])) / np.sqrt(2)


def dmrs_cinit(slot, l, nid):
    return ((1 << 17) * (14 * slot + l + 1) * (2 * nid + 1) + 2 * nid) % (1 << 31)


def pdsch_cinit(pci, rnti=SI_RNTI):
    return (rnti << 15) + pci


def qam(bits, qm):
    b = 1 - 2 * np.asarray(bits, float).reshape(-1, qm)
    if qm == 2:
        return (b[:, 0] + 1j * b[:, 1]) / np.sqrt(2)
    if qm == 4:
        return (b[:, 0] * (2 - b[:, 2]) + 1j * b[:, 1] * (2 - b[:, 3])) / np.sqrt(10)
    return (b[:, 0] * (4 - b[:, 2] * (2 - b[:, 4])) + 1j * b[:, 1] * (4 - b[:, 3] * (2 - b[:, 5]))) / np.sqrt(42)


def llr_qam(z, nvar, qm):
    """Symboles égalisés z (variance de bruit nvar par symbole) → LLR max-log (> 0 = bit 0)."""
    pts = np.arange(2 ** qm)
    bits = ((pts[:, None] >> np.arange(qm - 1, -1, -1)) & 1).astype(np.uint8)
    const = qam(bits.reshape(-1), qm)
    d = np.abs(z[:, None] - const[None, :]) ** 2 / np.maximum(nvar, 1e-9)[:, None]
    out = np.empty((len(z), qm))
    for i in range(qm):
        out[:, i] = d[:, bits[:, i] == 1].min(1) - d[:, bits[:, i] == 0].min(1)
    return out.reshape(-1)


def geometry(ss_ref, mib):
    """Position du CORESET#0 : fréquence (Hz) de la sous-porteuse 0 de son premier RB, centre, taille."""
    n_rb, n_sym, off = CORESET0[mib["coreset0"]]
    f0 = ss_ref - 120 * SCS - mib["k_ssb"] * 15e3 - off * 12 * SCS
    return dict(n_rb=n_rb, n_sym=n_sym, offset=off, f0=f0, f_center=f0 + n_rb * 6 * SCS,
                ssb_sc0=off * 12 + mib["k_ssb"] // 2)


def occasions(ss0, issb, n_sym):
    """Créneaux (dans une période de 2 trames commençant par une trame paire… ou impaire) et symbole de départ."""
    O, M, firsts = SS0[ss0]
    v = int(O * 2 + math.floor(issb * M))
    n0, parity = v % 20, (v // 20) % 2
    first = firsts[0] if len(firsts) == 1 else (0 if issb % 2 == 0 else n_sym)
    return n0, parity, first


def sym_offset(l):
    """Début utile du symbole l (0…13) dans un créneau, en échantillons à 30,72 Méch/s."""
    return 88 if l == 0 else 1112 + (l - 1) * 1096 + 72


# ------------------------------------------------------------------ démodulation

class Demod:
    """Capture → symboles OFDM de la grille du CORESET#0, à des instants vrais (horloge de l'émetteur).
    k = 1 + ppm·1e-6 : fréquences apparentes = vraies × k, durées en échantillons = vraies × fs / k."""

    def __init__(self, x, fs, fc, f_center, n_sc, ppm, sc_shift=0):
        """sc_shift : grille de n_sc sous-porteuses décalée de sc_shift par rapport à une grille centrée sur
        f_center (autre CORESET, plus large que le #0) ; la phase des symboles reste repérée sur f_center."""
        self.k = 1 + ppm * 1e-6
        self.f_center, self.n_sc = f_center, n_sc
        f_sh = f_center * self.k - fc
        n = np.arange(len(x))
        y = x * np.exp(-2j * np.pi * ((f_sh / fs * n) % 1.0)).astype(np.complex64)
        r = Fraction(FS2 / fs).limit_denominator(1000)
        self.y = resample_poly(y, r.numerator, r.denominator).astype(np.complex64)
        self.b = np.arange(n_sc) - n_sc // 2 + sc_shift
        self.bins = self.b % N2

    def symbol(self, t_u):
        """Symbole dont le début utile (temps vrai depuis le début de la capture) est t_u → n_sc sous-porteuses."""
        p = t_u * FS2 / self.k - 36                       # fenêtre avancée de la moitié du CP
        n = int(np.floor(p))
        if n < 0 or n + N2 > len(self.y):
            return None
        X = np.fft.fft(self.y[n:n + N2])[self.bins] / np.sqrt(N2)
        X *= np.exp(2j * np.pi * self.b * (p - n + 36) / N2)
        X *= np.exp(2j * np.pi * ((self.f_center * t_u) % 1.0))
        return X

    def slot(self, t_slot, symbols):
        out = {}
        for l in symbols:
            s = self.symbol(t_slot + sym_offset(l) / FS2)
            if s is None:
                return None
            out[l] = s
        return out


# ------------------------------------------------------------------ PDCCH

def _fit(h_pos, h_val, pos):
    """Canal (complexe) ajusté linéairement sur h_pos, évalué en pos ; variance du résidu."""
    A = np.vstack([np.ones(len(h_pos)), h_pos - h_pos.mean()]).T
    co, *_ = np.linalg.lstsq(A, h_val, rcond=None)
    res = h_val - A @ co
    nv = float(np.mean(np.abs(res) ** 2)) * len(h_pos) / max(len(h_pos) - 2, 1)
    return co[0] + co[1] * (pos - h_pos.mean()), nv


def pdcch_try(sym, slot_nr, first, geo, pci, A, list_size=1, rnti=SI_RNTI, cs=None):
    """Grille des symboles du CORESET → DCI (bits, CRC masqué par rnti : SI-RNTI par défaut) ou None, avec
    l'agrégation et le RSB. cs : autre CORESET que le #0 (coreset_view) ; sinon CORESET#0 (geo)."""
    if cs is None:
        n_rb, n_sym, nid = geo["n_rb"], geo["n_sym"], pci
        grid_rb, dm_rb = list(range(n_rb)), list(range(n_rb))     # DMRS repérés depuis le début du CORESET#0
        regmap = lambda cc: cce_to_rbs(cc, n_rb, n_sym, pci)      # noqa: E731
        cands = candidates(n_rb * n_sym // 6)
    else:
        n_rb, n_sym, nid = len(cs["rbs"]), cs["n_sym"], cs["nid"]
        grid_rb, dm_rb = cs["rbs"], cs["crbs"]                     # DMRS repérés depuis le RB commun 0
        regmap = lambda cc: cce_regs(cc, n_rb, n_sym, cs["L"], cs["R"], cs["shift"], cs["interleaved"])  # noqa: E731
        cands = candidates(n_rb * n_sym // 6, cs["candidates"])
    n_ref = 3 * (max(dm_rb) + 1)
    ref = {l: gold_qpsk(dmrs_cinit(slot_nr, first + i, nid), n_ref) for i, l in enumerate(range(first, first + n_sym))}
    for L, s in cands:
        regs = [(grid_rb[r], li, dm_rb[r]) for r, li in regmap(range(s, s + L))]
        # canal par paquet de 6 REG et par symbole
        z, nv_all, re = {}, [], []
        bsz = 6 if cs is None else cs["L"]
        for i in range(0, len(regs), bsz):
            bundle = regs[i:i + bsz]
            for li in sorted({b[1] for b in bundle}):
                l = first + li
                pairs = sorted((b[0], b[2]) for b in bundle if b[1] == li)
                rbs = np.array([p[0] for p in pairs])
                drb = np.array([p[1] for p in pairs])
                kd = (12 * rbs[:, None] + PDCCH_DMRS_SC).reshape(-1)
                h = sym[l][kd] * np.conj(ref[l][(3 * drb[:, None] + np.arange(3)).reshape(-1)])
                kk = (12 * rbs[:, None] + PDCCH_DATA_SC).reshape(-1)
                hk, nv = _fit(kd.astype(float), h, kk.astype(float))
                nv_all.append(nv)
                for k, hh in zip(kk, hk):
                    z[(l, int(k))] = (sym[l][k], hh)
        nv = float(np.median(nv_all))
        order = sorted(z)                                   # k croissant, puis l
        y = np.array([z[o][0] for o in order])
        h = np.array([z[o][1] for o in order])
        e = y * np.conj(h) / nv * 2 * np.sqrt(2)
        llr = np.empty(2 * len(e))
        llr[0::2], llr[1::2] = e.real, e.imag
        llr *= 1 - 2 * gold(nid, len(llr)).astype(float)
        bits = nr.dci_decode(llr, A, rnti, list_size=list_size)
        if bits is not None:
            snr = 10 * np.log10(max(np.mean(np.abs(h) ** 2) / nv, 1e-6))
            return bits, L, round(float(snr), 1)
    return None


# ------------------------------------------------------------------ PDSCH

def sliv(v):
    """startSymbolAndLength (TS 38.214 § 5.1.2.1) → (S, L)."""
    for L in range(1, 15):
        for S in range(0, 15 - L):
            if (14 * (L - 1) + S if L - 1 <= 7 else 14 * (14 - L + 1) + (14 - 1 - S)) == v:
                return S, L
    return None


def pdsch_llr(sym, slot_nr, geo, pci, dci, dmrs_pos, ssb_rbs=(), tdra_list=None, crb0=0, rnti=SI_RNTI, scale=1.0,
              rb_start=0):
    """Symboles du créneau → LLR du PDSCH (désembrouillées), paramètres du bloc de transport.
    tdra_list : allocations en temps du SIB1 (pdsch-ConfigCommon, [(S, L, type)]) pour les autres SI ; sinon table A.
    crb0 : RB commun du début du CORESET#0. La séquence des DMRS part du CORESET#0 pour le SIB1 (espace de type 0),
    du RB commun 0 (point A) pour les autres messages système (TS 38.211 § 7.4.1.1.2).
    rb_start : RB de la grille où commence le CORESET qui a porté le DCI (les RB du PDSCH en partent, sur la largeur
    du CORESET#0 : TS 38.214 § 5.1.2.2.2) ; crb0 est alors le RB commun du RB 0 de la grille."""
    n_rb = geo["n_rb"]
    s_l = riv_decode(dci["riv"], n_rb)
    if s_l is None or dci["mcs"] > 28:
        return None
    rb0, nrb = s_l
    if tdra_list:
        if dci["tdra"] >= len(tdra_list):
            return None
        S, L, typ = tdra_list[dci["tdra"]]
    else:
        S, L, typ = tdra(dci["tdra"], dmrs_pos)
    dm = dmrs_symbols(S, L, typ, dmrs_pos)
    if not dm:
        return None
    prbs = [p + rb_start for p in vrb_to_prb(range(rb0, rb0 + nrb), n_rb, dci["vrb_interleaved"])]
    if min(prbs) < 0 or 12 * (max(prbs) + 1) > len(next(iter(sym.values()))):
        return None                                   # PDSCH hors de la grille (hors de la capture)
    cdm2 = not (typ == "B" and L == 2)
    # canal sur les DMRS (sous-porteuses paires, renforcées de 3 dB si 2 groupes CDM sans données)
    beta = np.sqrt(2) if cdm2 else 1.0
    prb_sorted = np.array(sorted(prbs))
    kd = (12 * prb_sorted[:, None] + np.arange(0, 12, 2)).reshape(-1)
    hs, nvs = {}, []
    for l in dm:
        r = gold_qpsk(dmrs_cinit(slot_nr, l, pci), int(kd.max()) // 2 + 6 * crb0 + 1)
        h = sym[l][kd] * np.conj(r[kd // 2 + 6 * crb0]) / beta
        # lissage sur 3 DMRS voisins dans chaque groupe de RB contigus, puis interpolation
        sm = np.convolve(h, np.ones(3) / 3, mode="same")
        sm[0], sm[-1] = h[:2].mean(), h[-2:].mean()
        nvs.append(float(np.mean(np.abs(h - sm) ** 2)) * 1.5)
        hs[l] = sm
    nv = float(np.median(nvs)) + 1e-12
    allk = (12 * prb_sorted[:, None] + np.arange(12)).reshape(-1)
    H = {}
    for l, sm in hs.items():
        H[l] = np.interp(allk, kd, sm.real) + 1j * np.interp(allk, kd, sm.imag)
    dml = sorted(H)
    kpos = {int(k): i for i, k in enumerate(allk)}

    def h_at(l):
        if len(dml) == 1:
            return H[dml[0]]
        # interpolation linéaire en temps (phase résiduelle), extrapolation aux bords
        i = max(0, min(len(dml) - 2, int(np.searchsorted(dml, l)) - 1))
        a, b = dml[i], dml[i + 1]
        w = (l - a) / (b - a)
        return H[a] * (1 - w) + H[b] * w
    ys, hs_, = [], []
    for l in range(S, S + L):
        if l in dm and cdm2:
            continue
        hl = h_at(l)
        for v in range(rb0, rb0 + nrb):
            p = prbs[v - rb0]
            if l in ssb_rbs and p in ssb_rbs[l]:
                continue
            ks = 12 * p + (np.arange(1, 12, 2) if l in dm else np.arange(12))
            ys.append(sym[l][ks])
            hs_.append(hl[[kpos[int(k)] for k in ks]])
    y = np.concatenate(ys)
    h = np.concatenate(hs_)
    qm, _ = MCS1[dci["mcs"]]
    z = y * np.conj(h) / (np.abs(h) ** 2 + 1e-12)
    llr = llr_qam(z, nv / (np.abs(h) ** 2 + 1e-12), qm)
    llr *= 1 - 2 * gold(pdsch_cinit(pci, rnti), len(llr)).astype(float)
    A = tbs(nrb, L, len(dm), dci["mcs"], scale)
    snr = 10 * np.log10(max(np.mean(np.abs(h) ** 2) / nv, 1e-6))
    return dict(llr=llr, A=A, qm=qm, R=MCS1[dci["mcs"]][1] / 1024, rb=(rb0, nrb), symbols=(S, L), dmrs=dm,
                snr_db=round(float(snr), 1))


# ------------------------------------------------------------------ RRC

_ASN_LOCK = threading.Lock()


def parse_sib1(data: bytes) -> dict | None:
    """BCCH-DL-SCH 5G → résumé du SIB1 (pycrate). None si absent ou illisible."""
    try:
        from pycrate_asn1dir import RRCNR
    except Exception:
        return None
    m = RRCNR.NR_RRC_Definitions.BCCH_DL_SCH_Message
    try:
        with _ASN_LOCK:
            m.from_uper(bytes(data))
            v = m.get_val()
        c1 = v["message"][1]
        if c1[0] != "systemInformationBlockType1":
            return dict(message=c1[0])
        s = c1[1]
    except Exception as e:
        return dict(error=f"{type(e).__name__}: {e}")
    out = dict(message="SIB1", plmn=[])
    for info in (s.get("cellAccessRelatedInfo") or {}).get("plmn-IdentityInfoList") or []:
        tac = info.get("trackingAreaCode")
        cid = info.get("cellIdentity")
        for p in info.get("plmn-IdentityList") or []:
            mcc = "".join(map(str, p.get("mcc") or [])) or None
            mnc = "".join(map(str, p.get("mnc") or []))
            out["plmn"].append(dict(mcc=mcc, mnc=mnc, tac=tac[0] if tac else None,
                                    nci=cid[0] if cid else None,
                                    reserved=str(info.get("cellReservedForOperatorUse")) == "reserved"))
    csi = s.get("cellSelectionInfo") or {}
    if "q-RxLevMin" in csi:
        out["q_rxlevmin_dbm"] = 2 * csi["q-RxLevMin"]
    scc = s.get("servingCellConfigCommon") or {}
    dl = (scc.get("downlinkConfigCommon") or {}).get("frequencyInfoDL") or {}
    for c in dl.get("scs-SpecificCarrierList") or []:
        out["carrier_prb"] = c.get("carrierBandwidth")
        out["carrier_scs_khz"] = {"kHz15": 15, "kHz30": 30, "kHz60": 60}.get(str(c.get("subcarrierSpacing")))
    for c in dl.get("scs-SpecificCarrierList") or []:
        out["offset_to_carrier"] = c.get("offsetToCarrier")
    if "offsetToPointA" in dl:
        out["offset_to_point_a"] = dl["offsetToPointA"]
    out["bands"] = [b.get("freqBandIndicatorNR") for b in dl.get("frequencyBandList") or []]
    if "ss-PBCH-BlockPower" in scc:
        out["ssb_power_dbm"] = scc["ss-PBCH-BlockPower"]
    if "ssb-PositionsInBurst" in scc:
        b = scc["ssb-PositionsInBurst"].get("inOneGroup")
        if b:
            out["ssb_beams"] = bin(b[0]).count("1")
            out["ssb_positions"] = [i for i in range(b[1]) if (b[0] >> (b[1] - 1 - i)) & 1]
    tdd = scc.get("tdd-UL-DL-ConfigurationCommon")
    if tdd:
        p1 = tdd.get("pattern1") or {}
        def pat(p):
            per = p.get("dl-UL-TransmissionPeriodicity-v1530") or p.get("dl-UL-TransmissionPeriodicity")
            return dict(period=str(per), dl_slots=p.get("nrofDownlinkSlots"), ul_slots=p.get("nrofUplinkSlots"),
                        dl_symbols=p.get("nrofDownlinkSymbols"), ul_symbols=p.get("nrofUplinkSymbols"))
        out["tdd"] = pat(p1)
        out["tdd"]["ref_scs_khz"] = int(str(tdd.get("referenceSubcarrierSpacing") or "kHz30")[3:] or 30)
        p2 = tdd.get("pattern2")
        if p2:       # second motif : suit le premier (TS 38.213 § 11.1), période totale ≤ 20 ms
            out["tdd"]["pattern2"] = pat(p2)
    si = (s.get("si-SchedulingInfo") or {}).get("schedulingInfoList") or []
    out["sibs"] = sorted({int(str(m.get("type", "")).replace("sibType", "")) for x in si
                          for m in x.get("sib-MappingInfo") or [] if str(m.get("type", "")).startswith("sibType")
                          and str(m.get("type"))[7:].isdigit()})
    if si:
        out["si_window_slots"] = int(str((s.get("si-SchedulingInfo") or {}).get("si-WindowLength", "s0"))[1:] or 0)
        out["si_messages"] = [dict(n=i + 1, period_rf=int(str(x.get("si-Periodicity", "rf0"))[2:] or 0),
                                   broadcasting=str(x.get("si-BroadcastStatus", "broadcasting")) == "broadcasting",
                                   sibs=sorted(int(str(m.get("type"))[7:]) for m in x.get("sib-MappingInfo") or []
                                               if str(m.get("type", "")).startswith("sibType") and str(m.get("type"))[7:].isdigit()))
                              for i, x in enumerate(si)]
    bwp = (scc.get("downlinkConfigCommon") or {}).get("initialDownlinkBWP") or {}
    pc = bwp.get("pdcch-ConfigCommon")
    pc = pc[1] if isinstance(pc, tuple) and pc[0] == "setup" else {}
    def space(ss_id):
        """Espace de recherche commun : 0 (celui du SIB1) ou {id, coreset, period, offset, duration, symbols}."""
        if ss_id == 0:
            return 0
        for sp in pc.get("commonSearchSpaceList") or []:
            if sp.get("searchSpaceId") == ss_id:
                per, off = sp.get("monitoringSlotPeriodicityAndOffset") or ("sl1", 0)
                bm, n = sp.get("monitoringSymbolsWithinSlot") or (1 << 13, 14)
                nc = sp.get("nrofCandidates") or {}
                cands = tuple((L, int(str(nc.get(f"aggregationLevel{L}", "n0"))[1:] or 0)) for L in (1, 2, 4, 8, 16))
                return dict(id=ss_id, coreset=sp.get("controlResourceSetId", 0), period=int(per[2:]), offset=int(off or 0),
                            duration=sp.get("duration", 1), symbols=[i for i in range(n) if (bm >> (n - 1 - i)) & 1],
                            candidates=[[L, M] for L, M in cands if M])
        return None
    # CORESET commun autre que le #0 (TS 38.331 ControlResourceSet) et partie de bande initiale
    cs = pc.get("commonControlResourceSet")
    if cs:
        v, nb = cs.get("frequencyDomainResources") or (0, 45)
        mt = cs.get("cce-REG-MappingType") or ("nonInterleaved", None)
        il = mt[1] if mt[0] == "interleaved" and isinstance(mt[1], dict) else {}
        out["coreset1"] = dict(id=cs.get("controlResourceSetId"), groups=[i for i in range(nb) if (v >> (nb - 1 - i)) & 1],
                               n_sym=cs.get("duration", 1), interleaved=mt[0] == "interleaved",
                               L=int(str(il.get("reg-BundleSize", "n6"))[1:]) if il else 6,
                               R=int(str(il.get("interleaverSize", "n2"))[1:]) if il else 1,
                               shift=il.get("shiftIndex"), nid=cs.get("pdcch-DMRS-ScramblingID"))
    loc = (bwp.get("genericParameters") or {}).get("locationAndBandwidth")
    if loc is not None:
        se = riv_decode(loc, 275)
        if se:
            out["bwp"] = list(se)
    ss_id = pc.get("searchSpaceOtherSystemInformation")
    if ss_id is not None:
        sp = space(ss_id)
        if sp is not None:
            out["si_search_space"] = sp
    pd = bwp.get("pdsch-ConfigCommon")
    pd = pd[1] if isinstance(pd, tuple) and pd[0] == "setup" else {}
    tl = []
    for t in pd.get("pdsch-TimeDomainAllocationList") or []:
        sl = sliv(t.get("startSymbolAndLength", -1))
        if sl is None or t.get("k0", 0) != 0:
            tl = []
            break
        tl.append((sl[0], sl[1], "A" if str(t.get("mappingType")) == "typeA" else "B"))
    if tl:
        out["pdsch_tdra"] = tl
    out["ims_emergency"] = "ims-EmergencySupport" in s
    # paging : espace de recherche et cycle (TS 38.304 § 7.1)
    if pc.get("pagingSearchSpace") is not None:
        out["paging_search_space"] = space(pc["pagingSearchSpace"])
    pcch = (scc.get("downlinkConfigCommon") or {}).get("pcch-Config") or {}
    if pcch:
        nf = pcch.get("nAndPagingFrameOffset") or ("oneT", 0)
        out["paging"] = dict(cycle_rf=int(str(pcch.get("defaultPagingCycle", "rf128"))[2:] or 128),
                             n=str(nf[0]), offset=int(nf[1] or 0), ns=dict(four=4, two=2, one=1).get(str(pcch.get("ns")), 1))
    if "uac-BarringInfo" in s:
        out["access_barring"] = True
    return out


def nr_arfcn_mhz(n):
    """NR-ARFCN → fréquence (MHz), TS 38.104 § 5.4.2.1."""
    if n is None:
        return None
    if n < 600000:
        return round(n * 0.005, 3)
    if n < 2016667:
        return round(3000 + 0.015 * (n - 600000), 3)
    return round(24250.08 + 0.06 * (n - 2016667), 3)


def _sub(v):
    return {"oDot2": 0.2, "oDot4": 0.4, "oDot6": 0.6, "oDot8": 0.8}.get(str(v)) if v is not None else None


def parse_si(data: bytes) -> dict | None:
    """Message SI 5G (BCCH-DL-SCH, SystemInformation) → résumé des SIB2 à SIB5 et du SIB9 (heure) (pycrate). None si illisible."""
    try:
        from pycrate_asn1dir import RRCNR
        from .lte_rrc import earfcn_dl
    except Exception:
        return None
    m = RRCNR.NR_RRC_Definitions.BCCH_DL_SCH_Message
    try:
        with _ASN_LOCK:
            m.from_uper(bytes(data))
            v = m.get_val()
        c1 = v["message"][1]
        if c1[0] != "systemInformation":
            return dict(message=c1[0])
        items = c1[1]["criticalExtensions"][1].get("sib-TypeAndInfo") or []
    except Exception as e:
        return dict(error=f"{type(e).__name__}: {e}")
    out = dict(message="SI", present=[])
    for name, body in items:
        out["present"].append(name)
        body = body or {}
        if name == "sib2":
            cr = body.get("cellReselectionInfoCommon") or {}
            sv = body.get("cellReselectionServingFreqInfo") or {}
            ia = body.get("intraFreqCellReselectionInfo") or {}
            q = str(cr.get("q-Hyst", "dB0"))[2:]
            out["sib2"] = dict(priority=sv.get("cellReselectionPriority"), sub_priority=_sub(sv.get("cellReselectionSubPriority")),
                               q_hyst_db=int(q) if q.isdigit() else None,
                               thresh_serving_low_db=2 * sv["threshServingLowP"] if "threshServingLowP" in sv else None,
                               s_nonintra_search_db=2 * sv["s-NonIntraSearchP"] if "s-NonIntraSearchP" in sv else None,
                               q_rxlevmin_dbm=2 * ia["q-RxLevMin"] if "q-RxLevMin" in ia else None,
                               s_intra_search_db=2 * ia["s-IntraSearchP"] if "s-IntraSearchP" in ia else None,
                               t_reselection_s=ia.get("t-ReselectionNR"))
        elif name == "sib3":
            out["sib3"] = dict(neighbours=sorted(n.get("physCellId") for n in body.get("intraFreqNeighCellList") or []),
                               excluded=len(body.get("intraFreqBlackCellList") or body.get("intraFreqExcludedCellList") or []))
        elif name == "sib4":
            out["sib4"] = [dict(arfcn=c.get("dl-CarrierFreq"), f_mhz=nr_arfcn_mhz(c.get("dl-CarrierFreq")),
                                bands=[b.get("freqBandIndicatorNR") for b in c.get("frequencyBandList") or []],
                                priority=c.get("cellReselectionPriority"), sub_priority=_sub(c.get("cellReselectionSubPriority")),
                                q_rxlevmin_dbm=2 * c["q-RxLevMin"] if "q-RxLevMin" in c else None)
                           for c in body.get("interFreqCarrierFreqList") or []]
        elif name == "sib5":
            eu = []
            for c in body.get("carrierFreqListEUTRA") or []:
                f = earfcn_dl(c.get("carrierFreq")) or {}
                eu.append(dict(earfcn=c.get("carrierFreq"), f_mhz=f.get("f_mhz"), band=f.get("band"),
                               priority=c.get("cellReselectionPriority"),
                               q_rxlevmin_dbm=2 * c["q-RxLevMin"] if "q-RxLevMin" in c else None))
            out["sib5"] = eu
        elif name == "sib9":
            from .lte_rrc import time_info
            ti = body.get("timeInfo") or {}
            out["sib9"] = time_info(ti.get("timeInfoUTC"), leap=ti.get("leapSeconds"),
                                    local_15min=ti.get("localTimeOffset"), dst=ti.get("dayLightSavingTime"))
            if body.get("referenceTimeInfo-r16"):
                out["sib9"]["precise_r16"] = True
    return out


# ------------------------------------------------------------------ lecture complète

def carrier_span(ss_ref, k_ssb, sib1):
    """Bords de la porteuse (MHz) d'après le SIB1 : point A = RB commun du SSB − offsetToPointA × 180 kHz."""
    if not sib1 or sib1.get("offset_to_point_a") is None or not sib1.get("carrier_prb"):
        return None
    scs = (sib1.get("carrier_scs_khz") or 30) * 1e3
    point_a = ss_ref - 120 * SCS - k_ssb * 15e3 - sib1["offset_to_point_a"] * 180e3
    lo = point_a + (sib1.get("offset_to_carrier") or 0) * 12 * scs
    hi = lo + sib1["carrier_prb"] * 12 * scs
    return round(lo / 1e6, 2), round(hi / 1e6, 2)


def _timing(x, fs, fc, ss_ref, cell, ppm):
    """Repère de temps d'une capture d'après le MIB de la cellule (nr.scan) → dict, ou dict(why=…)."""
    mib = cell.get("mib") or {}
    if "coreset0" not in mib or mib.get("t_ms") is None:
        return dict(why="MIB sans repère de temps")
    if mib["coreset0"] >= len(CORESET0):
        return dict(why=f"CORESET#0 {mib['coreset0']} hors du tableau 13-4")
    if mib.get("k_ssb", 0) > 23:
        return dict(why="k_SSB > 23 : pas de SIB1 associé à ce SSB")
    ppm_eff = ppm + (cell.get("cfo_hz") or 0.0) / ss_ref * 1e6
    k = 1 + ppm_eff * 1e-6
    geo = geometry(ss_ref, mib)
    n_sc = 12 * geo["n_rb"]
    if abs(geo["f_center"] * k - fc) + n_sc * SCS / 2 > fs / 2:
        return dict(why="CORESET#0 hors de la capture", geo=geo)
    i0 = mib["ssb_index"]
    L0 = SSB_SYMBOLS[i0]
    t_pss = mib["t_ms"] * 1e-3 * k
    # début (temps vrai) de la trame du SSB qui a donné le MIB
    t_frame = t_pss - ((L0 // 14) * SLOT2 + sym_offset(L0 % 14)) / FS2 - mib["half_frame"] * 5e-3
    def wide(lo, hi):
        """Grille des RB lo … hi − 1 (relatifs au début du CORESET#0 ; autre CORESET), réduite à ce que contient la
        capture → (Demod, lo, hi) ou None."""
        f_rb = lambda r: (geo["f_center"] + (12 * r - n_sc // 2) * SCS) * k - fc          # noqa: E731 (bord bas du RB r)
        lim = fs / 2 - 0.3e6
        while lo < hi and f_rb(lo) < -lim:
            lo += 1
        while hi > lo and f_rb(hi) > lim:
            hi -= 1
        if hi - lo < 1:
            return None
        n2 = 12 * (hi - lo)
        return Demod(x, fs, fc, geo["f_center"], n2, ppm_eff, 12 * lo - n_sc // 2 + n2 // 2), lo, hi
    return dict(geo=geo, dm=Demod(x, fs, fc, geo["f_center"], n_sc, ppm_eff), t_frame=t_frame, sfn0=mib["sfn"],
                t_end=len(x) / fs * k, mib=mib, wide=wide)


def _ssb_rbs(T, cell, fr, slot, period_ms):
    """RB occupés par les SSB dans un créneau (le PDSCH les évite) : {symbole: {RB}}."""
    geo, mib = T["geo"], T["mib"]
    every = max(1, int(round(period_ms / 10)))
    out = {}
    if not ((T["sfn0"] + fr) % every == 0 and slot // 10 == mib["half_frame"]):
        return out
    for j in cell.get("ssb_indices") or []:
        Ls = SSB_SYMBOLS[j]
        if Ls // 14 == slot % 10:
            rbs = set(range(geo["ssb_sc0"] // 12, (geo["ssb_sc0"] + 239) // 12 + 1))
            for l in range(Ls % 14, Ls % 14 + 4):
                out.setdefault(l, set()).update(rbs)
    return out


def read_sib1(x, fs, fc, ss_ref, cell, ppm, max_tries=40, period_ms=20.0, list_size=1, si=True, paging=True,
              load=True):
    """SIB1 d'une cellule dont le MIB est lu (nr.scan : cell["mib"] avec t_ms et index du SSB) → dict ; si si,
    puis les autres messages système (SIB2 à 5) présents dans la capture (res["si"], voir read_si).
    ppm : erreur du HackRF utilisée par nr.scan (fréquences apparentes = vraies × (1 + ppm·1e-6))."""
    T = _timing(x, fs, fc, ss_ref, cell, ppm)
    if "dm" not in T:
        return dict(ok=False, why=T["why"], **({"geometry": T["geo"]} if "geo" in T else {}))
    geo, dm, mib, t_frame, sfn0, t_end = T["geo"], T["dm"], T["mib"], T["t_frame"], T["sfn0"], T["t_end"]
    i0 = mib["ssb_index"]
    beams = sorted(cell.get("ssb_indices") or [i0], key=lambda i: -max((s["snr_db"] for s in cell.get("ssb", [])
                                                                        if s["index"] == i), default=-99))
    A_dci = dci_size(geo["n_rb"])
    acc, tried, pdcch_seen, res = {}, 0, [], dict(ok=False, geometry=geo, pdcch=0, pdsch=0)
    for i in beams:
        n0, parity, first = occasions(mib["search_space0"], i, geo["n_sym"])
        for fr in range(-200, 200):
            sfn = sfn0 + fr
            if sfn % 2 != parity:
                continue
            for slot in (n0, n0 + 1):
                t_slot = t_frame + fr * 10e-3 + slot * 0.5e-3
                if t_slot < 0 or t_slot + 0.5e-3 > t_end:
                    continue
                if tried >= max_tries:
                    break
                tried += 1
                sym = dm.slot(t_slot, range(14))
                if sym is None:
                    continue
                slot_nr = slot % 20
                got = pdcch_try(sym, slot_nr, first, geo, pci=cell["pci"], A=A_dci, list_size=list_size)
                if got is None:
                    continue
                bits, al, snr = got
                d = parse_dci(bits, geo["n_rb"])
                res["pdcch"] += 1
                pdcch_seen.append(dict(beam=i, slot=slot_nr, al=al, snr_db=snr, **d))
                if d["si"] != 0:
                    continue
                p = pdsch_llr(sym, slot_nr, geo, cell["pci"], d, mib.get("dmrs_typeA_pos", 2),
                              _ssb_rbs(T, cell, fr, slot, period_ms))
                if p is None:
                    continue
                res["pdsch"] += 1
                key = (p["A"], d["mcs"], p["rb"], p["symbols"])
                bits_tb, acc[key] = nr_ldpc.decode_tb(p["llr"], p["A"], p["R"], p["qm"], rv=d["rv"], acc=acc.get(key))
                if bits_tb is not None:
                    data = np.packbits(bits_tb).tobytes()
                    sib1 = parse_sib1(data)
                    res.update(ok=True, hex=data.hex(), tbs=p["A"], mcs=d["mcs"], rb=list(p["rb"]),
                               symbols=list(p["symbols"]), pdsch_snr_db=p["snr_db"], beam=i, combined=None,
                               dci=pdcch_seen[-1], sib1=sib1, carrier_mhz=carrier_span(ss_ref, mib["k_ssb"], sib1))
                    res["combined"] = sum(1 for q in pdcch_seen if q["si"] == 0 and q["beam"] == i)
                    res["pdcch_list"] = pdcch_seen[-8:]
                    if si and sib1 and sib1.get("si_messages"):
                        res["si"] = _read_si(T, cell, sib1, period_ms)
                    if paging and sib1 and sib1.get("message") == "SIB1":
                        res["paging"] = _read_paging(T, cell, sib1, period_ms)
                    if load and sib1 and sib1.get("message") == "SIB1":
                        res["load"] = read_load(T, cell, sib1, period_ms)
                    return res
    res["pdcch_list"] = pdcch_seen[-8:]
    res["why"] = "aucun DCI SI-RNTI" if not pdcch_seen else "PDSCH non décodé (CRC)"
    res["tries"] = tried
    return res


SI_MAX_SLOTS = 600          # créneaux essayés au plus pour les autres SI (≈ 25 ms chacun)
PAGING_MAX_SLOTS = 160      # créneaux essayés au plus pour le paging (le faisceau le mieux reçu)
PAGING_N = {"oneT": 1.0, "halfT": 0.5, "quarterT": 0.25, "oneEighthT": 0.125, "oneSixteenthT": 1 / 16}


def parse_pcch(data: bytes) -> dict:
    """Message de paging (PCCH) → comptes seulement : enregistrements, par identité temporaire (5G-S-TMSI) ou
    par identité de reprise (I-RNTI, téléphone en veille « inactive »). Aucune identité n'est gardée."""
    try:
        from pycrate_asn1dir import RRCNR
    except ImportError:
        return dict(error="pycrate absent")
    m = RRCNR.NR_RRC_Definitions.PCCH_Message
    try:
        with _ASN_LOCK:
            m.from_uper(bytes(data))
            v = m.get_val()
        c1 = v["message"][1]
        if c1[0] != "paging":
            return dict(message=c1[0])
        recs = c1[1].get("pagingRecordList") or []
    except Exception as e:
        return dict(error=f"{type(e).__name__}: {e}")
    kinds = [str((r.get("ue-Identity") or ("?",))[0]) for r in recs]
    return dict(records=len(recs), tmsi=kinds.count("ng-5G-S-TMSI"), irnti=kinds.count("fullI-RNTI"))


NR_LOAD_REL = 1.0          # RB occupé : plus de (1 + 1) × son plancher, soit +3 dB


def _period_ms(per):
    """« ms2p5 » → 2,5 ; « ms0p625 » → 0,625 ; illisible → None."""
    try:
        return float(str(per or "")[2:].replace("p", "."))
    except ValueError:
        return None


def tdd_symbols(tdd):
    """Motif TDD (TS 38.213 § 11.1) à 30 kHz, symbole par symbole, sur sa période totale : chaîne de « D »
    (descendant), « U » (montant), « F » (flexible). Motif 1 puis motif 2 s'il existe ; les nombres de créneaux et de
    symboles sont donnés à l'espacement de référence (15, 30 ou 60 kHz) et convertis. Illisible → None."""
    if not tdd:
        return None
    ref = tdd.get("ref_scs_khz") or 30
    out = ""
    for p in [tdd] + ([tdd["pattern2"]] if tdd.get("pattern2") else []):
        ms = _period_ms(p.get("period"))
        if not ms:
            return None
        n = int(round(ms * 2 * 14))                       # symboles à 30 kHz dans la période
        f = 30 / ref                                      # symboles à 30 kHz par symbole de référence
        n_ref_slot = 14 * f
        d = int(round(((p.get("dl_slots") or 0) * n_ref_slot) + (p.get("dl_symbols") or 0) * f))
        u = int(round(((p.get("ul_slots") or 0) * n_ref_slot) + (p.get("ul_symbols") or 0) * f))
        if d + u > n or n % 14:
            return None
        out += "D" * d + "F" * (n - d - u) + "U" * u
    total_ms = len(out) / 28
    if total_ms <= 0 or (20 / total_ms) % 1 > 1e-9:       # la période totale doit diviser 20 ms
        return None
    return out


@lru_cache(maxsize=64)
def _tdd_cached(key):
    return tdd_symbols(json.loads(key)) or ""


def _slot_kind(sib1, slot, sfn=0):
    """Symboles (14 lettres D/U/F) du créneau `slot` (0–19) de la trame `sfn` ; sans motif connu : tout D."""
    pat = _tdd_cached(json.dumps(sib1.get("tdd"), sort_keys=True))
    if not pat:
        return "D" * 14
    g = ((sfn % 1024) * 20 + slot) % (len(pat) // 14)    # le motif repart au début de chaque trame paire
    return pat[g * 14:(g + 1) * 14]


def _dl_slot(sib1, slot, sfn=0):
    """Créneau entièrement descendant (DL) du motif TDD annoncé ; sans motif connu, tous le sont."""
    return _slot_kind(sib1, slot, sfn) == "D" * 14


def read_load(T, cell, sib1, period_ms):
    """Charge 5G descendante, vue partielle : part des RB occupés sur la largeur du CORESET#0 (≈ 17 MHz de
    la porteuse), symboles 2 à 13 de chaque créneau descendant, SSB masqués. Énergie seulement, rien n'est décodé.
    Plancher de chaque RB : le plus bas entre son 10e centile en DL et sa médiane dans les créneaux montants (UL :
    seules y émettent les téléphones, faibles vus d'ici : c'est le bruit) ; occupé à +3 dB au-dessus.
    Le PDSCH étant orienté vers chaque téléphone (faisceaux), ce qui part dans une autre direction est moins vu."""
    geo, dm = T["geo"], T["dm"]
    n_rb = geo["n_rb"]
    dl, ul = [], []
    n_frames = int(T["t_end"] / 10e-3) + 2
    fr_lo = int(np.floor(-T["t_frame"] / 10e-3))
    for fr in range(fr_lo, fr_lo + n_frames):
        for slot in range(20):
            t_slot = T["t_frame"] + fr * 10e-3 + slot * 0.5e-3
            if t_slot < 0 or t_slot + 0.5e-3 > T["t_end"]:
                continue
            down, up = _dl_slot(sib1, slot, T["sfn0"] + fr), _ul_slot(sib1, slot, T["sfn0"] + fr)
            if not (down or up):
                continue                       # créneau mixte (S)
            sym = dm.slot(t_slot, range(2, 14))
            if sym is None:
                continue
            e = np.array([np.abs(sym[l]) ** 2 for l in range(2, 14)]).reshape(12, n_rb, 12).mean(axis=2)
            for l, rbs in _ssb_rbs(T, cell, fr, slot, period_ms).items():
                if 2 <= l < 14:
                    e[l - 2, [r for r in rbs if r < n_rb]] = np.nan
            p = np.nanmean(e, axis=0)
            (dl if down else ul).append(p)
    if len(dl) < 20:
        return dict(ok=False, why="trop peu de créneaux descendants dans la capture")
    D = np.array(dl)
    floor = np.nanquantile(D, 0.1, axis=0)
    if len(ul) >= 5:
        floor = np.minimum(floor, np.nanmedian(np.array(ul), axis=0))
    busy = D > floor * (1 + NR_LOAD_REL)
    occ = np.nanmean(np.where(np.isnan(D), np.nan, busy), axis=1)
    return dict(ok=True, load_pct=round(100 * float(np.nanmean(occ)), 1), peak_pct=round(100 * float(np.nanmax(occ)), 1),
                slots=len(dl), ul_slots=len(ul), rb=n_rb, carrier_rb=sib1.get("carrier_prb"))


def _ul_slot(sib1, slot, sfn=0):
    """Créneau entièrement montant (UL) du motif TDD annoncé."""
    return _slot_kind(sib1, slot, sfn) == "U" * 14


def _hits_ul(sib1, slot, sfn, first, n_sym):
    """L'occasion de surveillance (symboles first … first + n_sym − 1) touche-t-elle un symbole montant ? Une telle
    occasion n'est pas comptée (TS 38.304 § 7.1)."""
    return "U" in _slot_kind(sib1, slot, sfn)[first:first + n_sym]


def _read_paging(T, cell, sib1, period_ms):
    """Appels de recherche 5G (TS 38.304 § 7.1) dans la capture du SIB1 : DCI 1_0 au P-RNTI aux occasions de
    l'espace de recherche du paging (celui du SIB1 s'il vaut 0 ; sinon ses créneaux), sur le faisceau le mieux
    reçu (le paging est émis sur tous), puis PDSCH (DMRS repérés depuis le point A) et message PCCH.
    Comptes seulement : messages, enregistrements, messages courts (modification des SI, alerte ETWS/CMAS)."""
    geo, dm, mib = T["geo"], T["dm"], T["mib"]
    out = dict(slots=0, dci=0, messages=0, records=0, tmsi=0, irnti=0, undecoded=0, short=0, si_change=0, etws_cmas=0,
               seconds=round(float(T["t_end"]), 2), cycle_rf=(sib1.get("paging") or {}).get("cycle_rf"))
    sp = sib1.get("paging_search_space")
    if sp is None:
        out["why"] = "espace de recherche du paging non annoncé"
        return out
    if isinstance(sp, dict) and sp.get("coreset", 0) != 0:
        out["why"] = "CORESET propre au paging (non pris en charge)"
        return out
    if sib1.get("offset_to_point_a") is None:
        out["why"] = "point A inconnu"
        return out
    crb0 = sib1["offset_to_point_a"] // 2 - geo["offset"]
    tl = sib1.get("pdsch_tdra")
    A_dci = dci_size(geo["n_rb"])
    beam = max(cell.get("ssb_indices") or [mib["ssb_index"]],
               key=lambda i: max((s["snr_db"] for s in cell.get("ssb", []) if s["index"] == i), default=-99))
    pg = sib1.get("paging") or {}
    T_rf = pg.get("cycle_rf") or 128
    N = max(1, int(T_rf * PAGING_N.get(pg.get("n"), 1.0)))
    ns, pf_off = pg.get("ns") or 1, pg.get("offset") or 0
    n_frames = int(T["t_end"] / 10e-3) + 2
    fr_lo = int(np.floor(-T["t_frame"] / 10e-3))
    # trames de paging, tous téléphones confondus : (SFN + décalage) mod (T / N) = 0
    pfs = [fr for fr in range(fr_lo, fr_lo + n_frames) if ((T["sfn0"] + fr) % 1024 + pf_off) % (T_rf // N) == 0]
    slots = []
    if sp == 0:      # mêmes occasions que le SIB1, dans chaque trame de paging ; 2 demi-trames si Ns = 2
        n0, _, first = occasions(mib["search_space0"], beam, geo["n_sym"])
        rel = [n0, n0 + 1] + ([n0 + 10, n0 + 11] if ns == 2 and n0 < 10 else [])
        firsts = [first]
        for fr in pfs:
            for r in rel:
                slots.append(divmod(fr * 20 + r, 20))
    else:
        # occasions de surveillance numérotées depuis le début de la trame de paging ; une occasion de paging
        # (Ns par trame) = une occasion par faisceau SSB émis, dans l'ordre : celle du faisceau le mieux reçu
        firsts = sp["symbols"][:1] or [0]
        pos = sib1.get("ssb_positions") or sorted(cell.get("ssb_indices") or [beam])
        S_ = len(pos)
        k = pos.index(beam) if beam in pos else 0
        for fr in pfs:
            mon = [divmod(fr * 20 + j, 20) for j in range(20 * 2)
                   if ((((T["sfn0"] + fr + j // 20) % 1024) * 20 + j % 20 - sp["offset"]) % sp["period"]) < sp["duration"]
                   and not _hits_ul(sib1, j % 20, T["sfn0"] + fr + j // 20, firsts[0], geo["n_sym"])]
            for i_s in range(ns):
                m = i_s * S_ + k
                if m < len(mon):
                    slots.append(mon[m])
    for f2, slot in slots:
        t_slot = T["t_frame"] + f2 * 10e-3 + slot * 0.5e-3
        if t_slot < 0 or t_slot + 0.5e-3 > T["t_end"]:
            continue
        if out["slots"] >= PAGING_MAX_SLOTS:
            break
        out["slots"] += 1
        sym = dm.slot(t_slot, range(14))
        if sym is None:
            continue
        for first in firsts:
            r = pdcch_try(sym, slot, first, geo, pci=cell["pci"], A=A_dci, rnti=P_RNTI)
            if r is None:
                continue
            d = parse_dci_paging(r[0], geo["n_rb"])
            out["dci"] += 1
            if d["indicator"] in (2, 3):
                out["short"] += 1
                out["si_change"] += d["si_change"]
                out["etws_cmas"] += d["etws_cmas"]
            if d["indicator"] in (1, 3) and d["scale"]:
                p = pdsch_llr(sym, slot, geo, cell["pci"], d, mib.get("dmrs_typeA_pos", 2),
                              _ssb_rbs(T, cell, f2, slot, period_ms), tdra_list=tl, crb0=crb0, rnti=P_RNTI, scale=d["scale"])
                bits = None if p is None else nr_ldpc.decode_tb(p["llr"], p["A"], p["R"], p["qm"], rv=0)[0]
                if bits is None:
                    out["undecoded"] += 1
                else:
                    pg = parse_pcch(np.packbits(bits).tobytes())
                    out["messages"] += 1
                    for k in ("records", "tmsi", "irnti"):
                        out[k] += pg.get(k, 0)
            break
    return out


def si_capture_s(sib1):
    """Durée de capture qui contient sûrement une fenêtre de chaque message SI (s), d'après le SIB1."""
    msgs = [m for m in (sib1 or {}).get("si_messages") or [] if m["broadcasting"]]
    if not msgs:
        return None
    w = (sib1.get("si_window_slots") or 0) * 0.5e-3
    return round(max(m["period_rf"] for m in msgs) * 10e-3 + w + 0.03, 3)


def read_si(x, fs, fc, ss_ref, cell, ppm, sib1, period_ms=20.0):
    """Autres messages système (SIB2 à 5) d'une capture, le SIB1 de la cellule étant déjà lu."""
    T = _timing(x, fs, fc, ss_ref, cell, ppm)
    if "dm" not in T:
        return dict(ok=False, why=T["why"])
    return _read_si(T, cell, sib1, period_ms)


def coreset_view(sib1, geo, pci, sp):
    """CORESET des SI quand ce n'est pas le #0 → (cs pour pdcch_try, lo, hi, rb_start) en RB relatifs au début du
    CORESET#0 ; lo … hi : grille qui couvre les deux CORESET et le PDSCH (largeur du CORESET#0 depuis le début du
    CORESET qui porte le DCI). Ou (None, raison)."""
    c1 = sib1.get("coreset1")
    if not c1 or c1.get("id") != sp.get("coreset"):
        return None, f"CORESET {sp.get('coreset')} non décrit dans le SIB1"
    if sib1.get("bwp") is None or sib1.get("offset_to_point_a") is None:
        return None, "partie de bande initiale ou point A inconnus"
    crb_c0 = sib1["offset_to_point_a"] // 2 - geo["offset"]          # RB commun du début du CORESET#0
    g0 = 6 * -(-sib1["bwp"][0] // 6)                                 # groupes de 6 RB alignés dans la BWP
    crbs = [g0 + 6 * g + i for g in c1["groups"] for i in range(6)]
    if not crbs or c1["n_sym"] not in (1, 2, 3) or (len(crbs) * c1["n_sym"]) % (c1["L"] * c1["R"]):
        return None, "CORESET des SI incohérent"
    rel = [c - crb_c0 for c in crbs]
    lo = min(0, rel[0])
    hi = max(geo["n_rb"], rel[-1] + 1, rel[0] + geo["n_rb"])
    cs = dict(rbs=[r - lo for r in rel], crbs=crbs, n_sym=c1["n_sym"], L=c1["L"], R=c1["R"],
              shift=pci if c1.get("shift") is None else c1["shift"], interleaved=c1["interleaved"],
              nid=pci if c1.get("nid") is None else c1["nid"],
              candidates=tuple(tuple(x) for x in sp.get("candidates") or TYPE0_CANDIDATES))
    return (cs, lo, hi, rel[0] - lo), None


def _read_si(T, cell, sib1, period_ms):
    """Fenêtres SI (TS 38.331 § 5.2.2.3.2) : message n → x = (n − 1)·w ; début au créneau x mod 20 de la trame
    où SFN mod T = ⌊x / 20⌋, pendant w créneaux. PDCCH dans l'espace de recherche des SI (CORESET#0), DCI SI-RNTI
    avec l'indicateur « autre SI », PDSCH (allocations du SIB1, DMRS repérés depuis le point A), répétitions
    (faisceaux, versions) combinées."""
    geo, dm, mib = T["geo"], T["dm"], T["mib"]
    out = dict(ok=False, messages=[], windows=0, pdcch=0)
    w = sib1.get("si_window_slots") or 0
    sp = sib1.get("si_search_space")
    if sp is None:
        out["why"] = "espace de recherche des SI non annoncé"
        return out
    if sib1.get("offset_to_point_a") is None:
        out["why"] = "point A inconnu"
        return out
    crb0 = sib1["offset_to_point_a"] // 2 - geo["offset"]
    cs, rb_start, shift_ssb = None, 0, 0
    if isinstance(sp, dict) and sp.get("coreset", 0) != 0:
        # autre CORESET (TS 38.213 § 10.1) : grille élargie si besoin, DMRS du PDCCH repérés depuis le point A
        view, why = coreset_view(sib1, geo, cell["pci"], sp)
        if view is None:
            out["why"] = why
            return out
        cs, lo, hi, rb_start = view
        wd = T["wide"](lo, hi)
        rel = [r + lo for r in cs["rbs"]]
        if wd is None or min(rel) < wd[1] or max(rel) >= wd[2]:
            out["why"] = "CORESET des SI hors de la capture"
            return out
        dm, lo2, _ = wd
        cs = dict(cs, rbs=[r - lo2 for r in rel])
        rb_start += lo - lo2
        crb0, shift_ssb = crb0 + lo2, -lo2
        out["coreset"] = sp["coreset"]
    tl = sib1.get("pdsch_tdra")
    A_dci = dci_size(geo["n_rb"])
    if isinstance(sp, dict):
        firsts = sp["symbols"] or [0]
    else:
        firsts = sorted({occasions(mib["search_space0"], i, geo["n_sym"])[2] for i in cell.get("ssb_indices") or [0]})
    budget = SI_MAX_SLOTS
    n_frames = int(T["t_end"] / 10e-3) + 2
    fr_lo = int(np.floor(-T["t_frame"] / 10e-3))
    for m in sib1.get("si_messages") or []:
        if not m["broadcasting"] or not m["period_rf"]:
            continue
        x0 = (m["n"] - 1) * w
        a, fmod = x0 % 20, x0 // 20
        got, acc, cnt, inside, why = None, {}, {}, 0, None
        for fr in range(fr_lo, fr_lo + n_frames):
            if ((T["sfn0"] + fr) % 1024) % m["period_rf"] != fmod % m["period_rf"]:
                continue
            for j in range(w):
                fslot = fr * 20 + a + j
                f2, slot = divmod(fslot, 20)
                t_slot = T["t_frame"] + f2 * 10e-3 + slot * 0.5e-3
                if t_slot < 0 or t_slot + 0.5e-3 > T["t_end"]:
                    continue
                if isinstance(sp, dict):
                    abs_slot = ((T["sfn0"] + f2) % 1024) * 20 + slot
                    if (abs_slot - sp["offset"]) % sp["period"] >= sp["duration"]:
                        continue
                inside += 1
                if budget <= 0:
                    break
                budget -= 1
                sym = dm.slot(t_slot, range(14))
                if sym is None:
                    continue
                for first in firsts:
                    r = pdcch_try(sym, slot, first, geo, pci=cell["pci"], A=A_dci, cs=cs)
                    if r is None:
                        continue
                    d = parse_dci(r[0], geo["n_rb"])
                    if d["si"] != 1:
                        continue
                    out["pdcch"] += 1
                    ssb = {l: {b + shift_ssb for b in rbs} for l, rbs in _ssb_rbs(T, cell, f2, slot, period_ms).items()}
                    p = pdsch_llr(sym, slot, geo, cell["pci"], d, mib.get("dmrs_typeA_pos", 2), ssb, tdra_list=tl,
                                  crb0=crb0, rb_start=rb_start)
                    if p is None:
                        why = "allocation du PDSCH non prise en charge"
                        continue
                    key = (p["A"], d["mcs"], p["rb"][1], p["symbols"])
                    bits, acc[key] = nr_ldpc.decode_tb(p["llr"], p["A"], p["R"], p["qm"], rv=d["rv"], acc=acc.get(key))
                    cnt[key] = cnt.get(key, 0) + 1
                    if bits is not None:
                        data = np.packbits(bits).tobytes()
                        got = dict(n=m["n"], ok=True, sibs=m["sibs"], tbs=p["A"], mcs=d["mcs"], pdsch_snr_db=p["snr_db"],
                                   combined=cnt[key], hex=data.hex(),
                                   content=parse_si(data))
                        break
                    why = "PDSCH non décodé (CRC)"
                if got:
                    break
            if got:
                break
        out["windows"] += 1 if inside else 0
        if got:
            out["messages"].append(got)
        else:
            out["messages"].append(dict(n=m["n"], ok=False, sibs=m["sibs"],
                                        why="fenêtre hors de la capture" if not inside else why or "aucun DCI dans la fenêtre"))
    out["ok"] = any(x.get("ok") for x in out["messages"])
    if not out["ok"]:
        out["why"] = out["messages"][0]["why"] if out["messages"] else "aucun message SI annoncé"
    # contenu fusionné (SIB2 à 5)
    merged = {}
    for x in out["messages"]:
        for k, v in ((x.get("content") or {}).items()):
            if k.startswith("sib"):
                merged[k] = v
    out["sibs"] = merged
    return out
