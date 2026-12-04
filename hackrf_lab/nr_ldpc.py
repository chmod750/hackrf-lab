"""5G NR : code LDPC du canal partagé (TS 38.212 § 5.2.2, 5.3.2, 5.4.2, 7.2) — décodage, et codage pour les tests.

Chaîne d'émission d'un bloc de transport (TB) : CRC du TB (24A, ou 16 si A ≤ 3824) → choix du graphe de base
(BG1 ou BG2) → segmentation (ici, les cas courants du SIB1 tiennent en un seul bloc de code) → bits de
remplissage → codage LDPC (les 2·Z premiers bits systématiques ne sont jamais émis) → adaptation de débit
(tampon circulaire, départ k0 selon la version de redondance) → entrelacement par ordre de modulation.
Le décodeur est un min-sum normalisé par couches (une couche = une ligne du graphe de base relevé).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from .lte import crc16, crc24a, crc_bits
from .nr_tables import BG1, BG2, LIFTING

_ILS = {z: i for i, zs in enumerate(LIFTING) for z in zs}
ZS = sorted(_ILS)
_BG = {1: (BG1, 46, 68, 22), 2: (BG2, 42, 52, 10)}     # arêtes, lignes, colonnes, colonnes systématiques max


def crc24b(bits):
    return crc_bits(bits, 0x800063, 24)


def base_graph(A, R):
    """Graphe de base d'après la taille du TB (A bits) et le rendement visé R (§ 7.2.2)."""
    return 2 if A <= 292 or (A <= 3824 and R <= 0.67) or R <= 0.25 else 1


def segment(B, bg):
    """Segmentation (§ 5.2.2) d'un bloc de B bits (TB + CRC) → dict(C, K' (bits utiles par bloc), K, Z, L)."""
    kcb = 8448 if bg == 1 else 3840
    if B <= kcb:
        L, C = 0, 1
    else:
        L, C = 24, -(-B // (kcb - 24))
    kp = (B + C * L) // C
    if bg == 1:
        kb = 22
    else:
        kb = 10 if B > 640 else 9 if B > 560 else 8 if B > 192 else 6
    Z = min(z for z in ZS if kb * z >= kp)
    return dict(C=C, Kp=kp, K=(22 if bg == 1 else 10) * Z, Z=Z, L=L)


@lru_cache(maxsize=64)
def _graph(bg, Z):
    """Arêtes du graphe relevé : par ligne de base, (colonnes de base, décalages mod Z)."""
    edges, M, N, _ = _BG[bg]
    i = _ILS[Z]
    rows = [[] for _ in range(M)]
    for e in edges:
        rows[e[0]].append((e[1], e[2 + i] % Z))
    out = []
    for r in rows:
        cols = np.array([c for c, _ in r])
        idx = np.array([c * Z + (np.arange(Z) + s) % Z for c, s in r])      # (degré, Z) : variables de chaque contrôle
        out.append((cols, idx))
    return out


# ------------------------------------------------------------------ codage (tests)

def _gf2_solve(A, b):
    """Résout A·x = b sur GF(2) (A carrée inversible, tableaux uint8)."""
    A = A.copy().astype(bool)
    b = b.copy().astype(bool)
    n = len(A)
    for col in range(n):
        piv = col + int(np.argmax(A[col:, col]))
        if not A[piv, col]:
            raise ValueError("matrice singulière")
        if piv != col:
            A[[col, piv]] = A[[piv, col]]
            b[[col, piv]] = b[[piv, col]]
        rows = np.flatnonzero(A[:, col])
        rows = rows[rows != col]
        A[rows] ^= A[col]
        b[rows] ^= b[col]
    return b.astype(np.uint8)


def encode(c, bg, Z):
    """Bits du bloc de code (K = 22·Z ou 10·Z, remplissage à 0) → mot de code complet (68·Z ou 52·Z bits).
    Parité du cœur (4 premières colonnes de parité) par résolution sur GF(2), puis parité d'extension (identité)."""
    edges, M, N, kb = _BG[bg]
    g = _graph(bg, Z)
    x = np.zeros(N * Z, np.uint8)
    x[:kb * Z] = c

    def syndrome(r, upto):
        cols, idx = g[r]
        s = np.zeros(Z, np.uint8)
        for cc, ii in zip(cols, idx):
            if cc < upto:
                s ^= x[ii]
        return s
    # cœur : lignes 0–3, colonnes kb … kb+3
    core = np.zeros((4 * Z, 4 * Z), np.uint8)
    rhs = np.zeros(4 * Z, np.uint8)
    for r in range(4):
        cols, idx = g[r]
        rhs[r * Z:(r + 1) * Z] = syndrome(r, kb)
        for cc, ii in zip(cols, idx):
            if kb <= cc < kb + 4:
                core[r * Z + np.arange(Z), ii - kb * Z] ^= 1
    x[kb * Z:(kb + 4) * Z] = _gf2_solve(core, rhs)
    for r in range(4, M):                      # chaque ligne d'extension a sa propre colonne de parité (décalage 0)
        x[(kb + r) * Z:(kb + r + 1) * Z] = syndrome(r, kb + 4)
    return x


def check(x, bg, Z):
    return all(not np.any(np.bitwise_xor.reduce(x[idx], axis=0)) for _, idx in _graph(bg, Z))


# ------------------------------------------------------------------ adaptation de débit

def k0(rv, bg, Ncb, Z):
    num = {1: (0, 17, 33, 56), 2: (0, 13, 25, 43)}[bg][rv]
    den = 66 if bg == 1 else 50
    return (num * Ncb // (den * Z)) * Z


def rate_match(d, E, rv, bg, Z, Qm, filler):
    """Mot de code sans les 2·Z premiers bits (d, N = 66·Z ou 50·Z) → E bits émis, entrelacés par Qm.
    filler : masque des bits de remplissage dans d (jamais émis)."""
    N = len(d)
    k, j, e = k0(rv, bg, N, Z), 0, np.empty(E, np.uint8)
    n = 0
    while n < E:
        p = (k + j) % N
        if not filler[p]:
            e[n] = d[p]
            n += 1
        j += 1
    return e.reshape(Qm, E // Qm).T.reshape(-1)


def rate_dematch(llr, rv, bg, Z, Qm, filler, N):
    """Inverse : E LLR reçues → LLR dans le tampon circulaire (N), sommées si un bit est répété."""
    E = len(llr)
    e = np.asarray(llr, float).reshape(E // Qm, Qm).T.reshape(-1)
    pos = np.flatnonzero(~filler)
    k = k0(rv, bg, N, Z)
    start = int(np.searchsorted(pos, k))
    sel = pos[(start + np.arange(E)) % len(pos)]
    out = np.zeros(N)
    np.add.at(out, sel, e)
    return out


# ------------------------------------------------------------------ décodage

def decode(llr_d, bg, Z, Kp, iters=30, alpha=0.75):
    """LLR du tampon (N = 66·Z ou 50·Z, > 0 = bit 0) → bits systématiques décodés (K) et succès du contrôle de parité.
    Les 2·Z premiers bits (jamais émis) partent d'une LLR nulle ; les bits de remplissage (Kp … K−1) sont connus (0)."""
    edges, M, N, kb = _BG[bg]
    g = _graph(bg, Z)
    Lv = np.zeros(N * Z)
    Lv[2 * Z:2 * Z + len(llr_d)] = llr_d
    Lv[Kp:kb * Z] = 1e3                        # remplissage
    R = [np.zeros(idx.shape) for _, idx in g]
    for _ in range(iters):
        for r, (_, idx) in enumerate(g):
            q = Lv[idx] - R[r]
            s = np.where(q < 0, -1.0, 1.0)
            a = np.abs(q)
            o = np.argsort(a, axis=0)
            m1 = np.take_along_axis(a, o[:1], 0)[0]
            m2 = np.take_along_axis(a, o[1:2], 0)[0]
            ps = np.prod(s, axis=0)
            mag = np.where(np.arange(len(idx))[:, None] == o[0][None, :], m2, m1)
            R[r] = alpha * ps * s * mag
            Lv[idx] = q + R[r]
        bits = (Lv < 0).astype(np.uint8)
        if check(bits, bg, Z):
            return bits[:kb * Z], True
    return (Lv < 0).astype(np.uint8)[:kb * Z], False


# ------------------------------------------------------------------ bloc de transport complet

def tb_params(A, G, R, Qm):
    """Paramètres de codage d'un TB de A bits émis sur G bits (rendement visé R)."""
    L = 24 if A > 3824 else 16
    bg = base_graph(A, R)
    seg = segment(A + L, bg)
    return dict(A=A, L_tb=L, bg=bg, G=G, Qm=Qm, **seg)


def _filler(p):
    edges, M, N, kb = _BG[p["bg"]]
    Z = p["Z"]
    f = np.zeros(N * Z, bool)
    f[p["Kp"]:kb * Z] = True
    return f[2 * Z:(N) * Z]


def _cb_lengths(G, C, Qm):
    """Bits émis par bloc de code (§ 5.4.2.1, une couche) : les derniers blocs reçoivent l'arrondi supérieur."""
    lo, hi = Qm * (G // (Qm * C)), Qm * -(-G // (Qm * C))
    cut = C - (G // Qm) % C
    return [lo if r < cut else hi for r in range(C)]


def encode_tb(a, G, R, Qm, rv=0):
    """Bits du TB → G bits émis (avant embrouillage), segmenté en C blocs de code (CRC 24B par bloc si C > 1)."""
    p = tb_params(len(a), G, R, Qm)
    a = np.asarray(a, np.uint8)
    b = np.concatenate([a, crc24a(a) if p["L_tb"] == 24 else crc16(a)])
    edges, M, N, kb = _BG[p["bg"]]
    Z, C, kp = p["Z"], p["C"], p["Kp"]
    out = []
    for r, E in enumerate(_cb_lengths(G, C, Qm)):
        if C == 1:
            cb = b
        else:
            part = b[r * (kp - 24):(r + 1) * (kp - 24)]
            cb = np.concatenate([part, crc24b(part)])
        c = np.zeros(kb * Z, np.uint8)
        c[:len(cb)] = cb
        x = encode(c, p["bg"], Z)
        out.append(rate_match(x[2 * Z:], E, rv, p["bg"], Z, Qm, _filler(p)))
    return np.concatenate(out)


def decode_tb(llr, A, R, Qm, rv=0, acc=None, iters=30):
    """G LLR reçues (désembrouillées) → (bits du TB ou None, tampons cumulés pour combiner plusieurs réceptions).
    Plusieurs blocs de code : chacun est vérifié par son CRC 24B, le TB par le sien."""
    p = tb_params(A, len(llr), R, Qm)
    edges, M, N, kb = _BG[p["bg"]]
    Z, C, kp = p["Z"], p["C"], p["Kp"]
    acc = acc if isinstance(acc, list) and len(acc) == C else [None] * C
    parts, pos, all_ok = [], 0, True
    for r, E in enumerate(_cb_lengths(len(llr), C, Qm)):
        buf = rate_dematch(llr[pos:pos + E], rv, p["bg"], Z, Qm, _filler(p), (N - 2) * Z)
        pos += E
        if acc[r] is not None and len(acc[r]) == len(buf):
            buf = buf + acc[r]
        acc[r] = buf
        bits, ok = decode(buf, p["bg"], Z, kp, iters=iters)
        if C > 1:
            ok = ok and np.array_equal(crc24b(bits[:kp - 24]), bits[kp - 24:kp])
            parts.append(bits[:kp - 24])
        else:
            parts.append(bits[:A + p["L_tb"]])
        all_ok = all_ok and ok
    if not all_ok:
        return None, acc
    b = np.concatenate(parts)[:A + p["L_tb"]]
    crc = crc24a(b[:A]) if p["L_tb"] == 24 else crc16(b[:A])
    return (b[:A] if np.array_equal(crc, b[A:]) else None), acc
