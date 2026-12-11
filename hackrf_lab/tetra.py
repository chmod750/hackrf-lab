"""TETRA (EN 300 392-2) en réception : identité des relais lue dans leur bloc de synchronisation.

Un relais TETRA émet en continu sur sa porteuse principale (π/4-DQPSK, 18 000 symboles/s, canaux de 25 kHz,
4 créneaux de 255 symboles par trame). Ses salves de synchronisation portent, en clair pour tous les terminaux,
le message SYNC : indicatif de pays (MCC), numéro de réseau (MNC), code de couleur, numéros de créneau, de trame
et de multitrame. Chaque salve descendante porte aussi l'AACH (30 bits, code de Reed-Muller (30,14)) : l'usage du
créneau (contrôle, trafic, libre), lu ici pour suivre l'occupation du relais. Les communications elles-mêmes, et
les messages de signalisation (dont les SDS), ne sont jamais lus.

Chaîne de réception du bloc SB1 (120 bits) : désembrouillage (code de couleur nul pour le BSCH), désentrelacement
(K = 120, a = 11), dépoinçonnage du rendement 2/3, Viterbi du code mère 1/4 (longueur de contrainte 5),
CRC-16 CCITT. Un émetteur synthétique (pour les tests) fait le chemin inverse.
"""
from fractions import Fraction

import numpy as np
from scipy.signal import resample_poly

SYM = 18000
SPS = 8                                  # échantillons par symbole après rééchantillonnage (144 kHz)
FS = SYM * SPS
CH_BW = 25e3
BANDS = [(380e6, 400e6), (410e6, 430e6), (450e6, 470e6)]   # bandes TETRA usuelles en Europe

# séquence d'apprentissage de synchronisation y (38 bits) et correction de fréquence f (80 bits)
Y = np.array([1, 1, 0, 0, 0, 0, 0, 1, 1, 0, 0, 1, 1, 1, 0, 0, 1, 1, 1, 0, 1, 0, 0, 1, 1, 1, 0, 0, 0, 0, 0, 1, 1, 0, 0, 1, 1, 1],
             np.uint8)
F_BITS = np.array([1] * 8 + [0] * 64 + [1] * 8, np.uint8)
# π/4-DQPSK : paire de bits → saut de phase
DPHI = {(0, 0): np.pi / 4, (0, 1): 3 * np.pi / 4, (1, 1): -3 * np.pi / 4, (1, 0): -np.pi / 4}
_K2BITS = [(0, 0), (0, 1), (1, 1), (1, 0)]       # +π/4, +3π/4, −3π/4, −π/4
G = (0b10011, 0b11101, 0b10111, 0b11011)          # 1+D+D⁴, 1+D²+D³+D⁴, 1+D+D²+D⁴, 1+D+D³+D⁴
PUNCT_23 = (1, 2, 5)
SYNC_FIELDS = [("system_code", 4), ("colour_code", 6), ("timeslot", 2), ("frame", 5), ("multiframe", 6),
               ("sharing_mode", 2), ("ts_reserved", 3), ("u_plane_dtx", 1), ("frame18_ext", 1), ("reserved", 1),
               ("mcc", 10), ("mnc", 14), ("neigh_bcast", 2), ("cell_load", 2), ("late_entry", 1)]
NTS = np.array([1, 1, 0, 1, 0, 0, 0, 0, 1, 1, 1, 0, 1, 0, 0, 1, 1, 1, 0, 1, 0, 0], np.uint8)   # séquence normale 1
PTS = np.array([0, 1, 1, 1, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 1, 1, 1, 0], np.uint8)   # séquence normale 2
# Reed-Muller (30,14), § 8.2.3.2 : 14 bits d'information puis 16 de parité (matrice P de la norme)
RM_P = np.array([[1, 0, 0, 1, 1, 0, 1, 1, 0, 1, 1, 0, 0, 0, 0, 0], [0, 0, 1, 0, 1, 1, 0, 1, 1, 1, 1, 0, 0, 0, 0, 0],
                 [1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0], [1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 0, 0],
                 [1, 0, 0, 1, 1, 0, 0, 0, 0, 0, 1, 1, 1, 0, 1, 0], [0, 1, 0, 1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 1, 0],
                 [0, 0, 1, 0, 1, 1, 0, 0, 0, 0, 1, 0, 1, 1, 1, 0], [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1],
                 [1, 0, 0, 0, 0, 0, 1, 1, 0, 0, 1, 1, 1, 0, 0, 1], [0, 1, 0, 0, 0, 0, 1, 0, 1, 0, 1, 1, 0, 1, 0, 1],
                 [0, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 1, 0, 1], [0, 0, 0, 1, 0, 0, 1, 0, 0, 1, 1, 1, 0, 0, 1, 1],
                 [0, 0, 0, 0, 1, 0, 0, 1, 0, 1, 1, 0, 1, 0, 1, 1], [0, 0, 0, 0, 0, 1, 0, 0, 1, 1, 1, 0, 0, 1, 1, 1]], np.uint8)
SHARING = {0: "porteuse continue", 1: "porteuse partagée", 2: "créneaux MCCH partagés", 3: "porteuse partagée en commun"}
LOAD = {0: "non indiquée", 1: "faible", 2: "moyenne", 3: "forte"}


# ---------------------------------------------------------------- couche physique
def rrc(sps=SPS, beta=0.35, span=8):
    t = np.arange(-span * sps, span * sps + 1) / sps
    h = np.empty_like(t)
    for i, x in enumerate(t):
        if abs(x) < 1e-9:
            h[i] = 1 - beta + 4 * beta / np.pi
        elif abs(abs(x) - 1 / (4 * beta)) < 1e-9:
            h[i] = beta / np.sqrt(2) * ((1 + 2 / np.pi) * np.sin(np.pi / (4 * beta)) + (1 - 2 / np.pi) * np.cos(np.pi / (4 * beta)))
        else:
            h[i] = (np.sin(np.pi * x * (1 - beta)) + 4 * beta * x * np.cos(np.pi * x * (1 + beta))) / (np.pi * x * (1 - (4 * beta * x) ** 2))
    return (h / np.sqrt(np.sum(h ** 2))).astype(np.float32)


_RRC = rrc()


def _ratio(fs):
    r = Fraction(FS / fs).limit_denominator(2000)
    return r.numerator, r.denominator


def channel(x, fs, fc, f):
    """Canal centré sur f (Hz absolus) → échantillons à 144 kHz filtrés en racine de cosinus surélevé."""
    n = np.arange(len(x))
    y = x * np.exp(-2j * np.pi * (f - fc) / fs * n).astype(np.complex64)
    up, down = _ratio(fs)
    y = resample_poly(y, up, down)
    return np.convolve(y, _RRC, mode="same").astype(np.complex64)


def demod(z):
    """Meilleure phase d'échantillonnage et écart de fréquence (d⁴ = −1 pour une π/4-DQPSK)
    → (sauts de phase par symbole, qualité 0–1, écart en Hz)."""
    best = None
    for ph in range(SPS):
        s = z[ph::SPS]
        d = s[1:] * np.conj(s[:-1])
        m = np.mean((d / (np.abs(d) + 1e-12)) ** 4)
        if best is None or abs(m) > best[0]:
            best = (abs(m), ph, m)
    q, ph, m = best
    rot = np.angle(-m) / 4
    s = z[ph::SPS]
    d = s[1:] * np.conj(s[:-1]) * np.exp(-1j * rot)
    return np.angle(d), float(q), float(rot * SYM / (2 * np.pi))


def bits_from(dphi):
    k = np.round((np.asarray(dphi) - np.pi / 4) / (np.pi / 2)).astype(int) % 4
    return np.array([_K2BITS[i] for i in k], np.uint8).reshape(-1)


def phases_from(bits):
    b = np.asarray(bits, np.uint8)
    return np.array([DPHI[(int(b[2 * i]), int(b[2 * i + 1]))] for i in range(len(b) // 2)])


# ---------------------------------------------------------------- codage du canal
def scramble(bits, init):
    """Embrouillage (§ 8.2.5) : LFSR de 32 bits ; ou exclusif, donc identique dans les deux sens."""
    lf = init
    out = np.array(bits, np.uint8).copy()
    for i in range(len(out)):
        b = ((lf >> 0) ^ (lf >> 6) ^ (lf >> 9) ^ (lf >> 10) ^ (lf >> 16) ^ (lf >> 20) ^ (lf >> 21) ^ (lf >> 22)
             ^ (lf >> 24) ^ (lf >> 25) ^ (lf >> 27) ^ (lf >> 28) ^ (lf >> 30) ^ (lf >> 31)) & 1
        lf = (lf >> 1) | (b << 31)
        out[i] ^= b
    return out


def scramble_init(mcc=0, mnc=0, colour=0):
    return ((((colour & 0x3F) | ((mnc & 0x3FFF) << 6) | ((mcc & 0x3FF) << 20)) << 2) | 3) & 0xFFFFFFFF


def interleave(bits, K, a):
    out = np.zeros(K, np.asarray(bits).dtype)
    for i in range(1, K + 1):
        out[(a * i) % K] = bits[i - 1]
    return out


def deinterleave(bits, K, a):
    return np.array([bits[(a * i) % K] for i in range(1, K + 1)])


def crc16(bits):
    r = 0xFFFF
    for b in bits:
        top = ((r >> 15) & 1) ^ int(b)
        r = (r << 1) & 0xFFFF
        if top:
            r ^= 0x1021
    return r


def crc_ok(bits):
    return crc16(bits) == 0x1D0F


def _out_table():
    t = np.zeros((16, 2, 4), np.float32)
    for s in range(16):
        for b in range(2):
            reg = (s << 1) | b
            for g in range(4):
                t[s, b, g] = 1 - 2 * (bin(reg & G[g]).count("1") & 1)
    return t


_OUT = _out_table()
_NEXT = np.array([[((s << 1) | b) & 0xF for b in range(2)] for s in range(16)])


def conv_encode(bits):
    reg, out = 0, []
    for b in bits:
        reg = ((reg << 1) | int(b)) & 0x1F
        out += [bin(reg & g).count("1") & 1 for g in G]
    return np.array(out, np.uint8)


def puncture_23(mother):
    n = len(mother) // 4
    return np.array([mother[8 * ((i - 1) // 3) + PUNCT_23[(i - 1) % 3] - 1] for i in range(1, n * 3 // 2 + 1)], np.uint8)


def depuncture_23(soft, n_type2):
    m = np.zeros(4 * n_type2, np.float32)       # 0 = bit effacé
    for i in range(1, len(soft) + 1):
        m[8 * ((i - 1) // 3) + PUNCT_23[(i - 1) % 3] - 1] = soft[i - 1]
    return m


def viterbi(mother, n):
    """Code mère 1/4, entrées souples ±1 (0 = effacé) ; la trame finit à l'état 0 (4 bits de queue)."""
    metric = np.full(16, -1e9, np.float32)
    metric[0] = 0
    hist = np.zeros((n, 16), np.int8)
    for t in range(n):
        r = mother[4 * t: 4 * t + 4]
        branch = metric[:, None] + _OUT @ r                       # (état, bit)
        new = np.full(16, -1e9, np.float32)
        prev = np.zeros(16, np.int8)
        for b in range(2):
            ns = _NEXT[:, b]
            for s in range(16):
                if branch[s, b] > new[ns[s]]:
                    new[ns[s]] = branch[s, b]
                    prev[ns[s]] = s
        metric, hist[t] = new, prev
    s, bits = 0, np.zeros(n, np.uint8)
    for t in range(n - 1, -1, -1):
        bits[t] = s & 1
        s = int(hist[t, s])
    return bits


# ---------------------------------------------------------------- AACH (usage du créneau)
def rm_encode(info14):
    u = np.asarray(info14, np.uint8)
    return np.concatenate([u, (u @ RM_P) % 2]).astype(np.uint8)


def _rm_table():
    u = ((np.arange(1 << 14)[:, None] >> np.arange(13, -1, -1)) & 1).astype(np.uint8)
    cw = np.concatenate([u, (u @ RM_P) % 2], 1).astype(np.uint32)
    return (cw << np.arange(29, -1, -1, dtype=np.uint32)).sum(1).astype(np.uint32)


_RM_WORDS = None
_RM_CACHE = {}


def rm_decode(bits30):
    """Mot le plus proche (distance minimale du code : 8) → (14 bits, erreurs corrigées), ou (None, d) au-delà de 3."""
    global _RM_WORDS
    if _RM_WORDS is None:
        _RM_WORDS = _rm_table()
    w = int(sum(int(b) << (29 - i) for i, b in enumerate(bits30)))
    if w not in _RM_CACHE:
        d = np.bitwise_count(_RM_WORDS ^ np.uint32(w))
        k = int(np.argmin(d))
        _RM_CACHE[w] = (k, int(d[k]))
    k, d = _RM_CACHE[w]
    return ((np.array([(k >> (13 - i)) & 1 for i in range(14)], np.uint8), d) if d <= 3 else (None, d))


def aach_info(usage, marker=40):
    """Usage d'un créneau (trames 1 à 17) → 14 bits ACCESS-ASSIGN (pour l'émetteur synthétique)."""
    f = lambda v: [(v >> (5 - i)) & 1 for i in range(6)]
    h, f1, f2 = {"control": ((0, 0), 2, 2), "free": ((1, 1), 0, 0), "traffic": ((1, 0), marker, 2),
                 "assigned": ((1, 0), 1, 2)}[usage]
    return np.array(list(h) + f(f1) + f(f2), np.uint8)


def aach_usage(info):
    """ACCESS-ASSIGN, trames 1 à 17 : en-tête 00 = contrôle commun ; sinon le champ 1 est le marqueur d'usage
    descendant (0 libre, 1 contrôle assigné, 2 contrôle commun, 3 réservé, 4 à 63 trafic)."""
    if info[0] == 0 and info[1] == 0:
        return "control"
    m = int("".join(map(str, info[2:8])), 2)
    return {0: "free", 1: "assigned", 2: "control", 3: "reserved"}.get(m, "traffic")


_N_PH = None


def slot_usage(dphi, h, sync, scr_init, max_changes=20):
    """Parcourt tous les créneaux à partir d'une salve de synchronisation lue (y à l'indice h) :
    séquence d'apprentissage recalée à ±2 symboles, AACH désembrouillé et décodé.
    → dict(slots : {créneau : {usage : nombre}}, changes, n_read, n_bad)."""
    global _N_PH
    if _N_PH is None:
        _N_PH = [(np.exp(1j * phases_from(b)), off, kind) for b, off, kind in
                 ((Y, 107, "y"), (NTS, 122, "n"), (PTS, 122, "p"))]
    e = np.exp(1j * dphi)
    h = int(h)
    slot0 = h - 107
    k = -(slot0 // 255)
    pos = slot0 + k * 255
    counts, last, pend, changes, n_read, n_bad = {}, {}, {}, [], 0, 0
    while pos + 255 < len(dphi):
        tn = int((sync["timeslot"] + k) % 4 + 1)
        fr = (sync["frame"] - 1 + (sync["timeslot"] + k) // 4) % 18 + 1
        best = (0.0, None, 0)
        for d in (-2, -1, 0, 1, 2):
            for ph, off, kind in _N_PH:
                i = pos + d + off
                if 0 <= i and i + len(ph) <= len(e):
                    v = abs(np.vdot(ph, e[i:i + len(ph)])) / len(ph)
                    if v > best[0]:
                        best = (v, kind, d)
        v, kind, d = best
        if v > 0.75 and fr != 18:              # trame 18 : l'AACH a un autre sens
            pos += d
            if kind == "y":
                bb = bits_from(dphi[pos + 126: pos + 141])
            else:
                bb = np.concatenate([bits_from(dphi[pos + 115: pos + 122]), bits_from(dphi[pos + 133: pos + 141])])
            info, _ = rm_decode(scramble(bb, scr_init))
            if info is None:
                n_bad += 1
            else:
                n_read += 1
                u = aach_usage(info)
                c = counts.setdefault(tn, {})
                c[u] = c.get(u, 0) + 1
                # un changement n'est retenu que s'il se confirme au passage suivant sur ce créneau
                if tn not in last:
                    last[tn] = u
                elif u == last[tn]:
                    pend.pop(tn, None)
                elif pend.get(tn, (None,))[0] == u:
                    if len(changes) < max_changes:
                        changes.append(dict(t_s=pend[tn][1], slot=tn, before=last[tn], after=u))
                    last[tn] = u
                    pend.pop(tn)
                else:
                    pend[tn] = (u, round((pos + 107) / SYM, 2))
        k += 1
        pos += 255
    return dict(slots={t: dict(sorted(c.items(), key=lambda kv: -kv[1])) for t, c in sorted(counts.items())},
                changes=changes, n_read=n_read, n_bad=n_bad)


# ---------------------------------------------------------------- message SYNC
def sync_fields(bits):
    out, a = {}, 0
    for k, n in SYNC_FIELDS:
        v = 0
        for b in bits[a:a + n]:
            v = (v << 1) | int(b)
        out[k] = v
        a += n
    return out


def sync_bits(**f):
    bits = []
    for k, n in SYNC_FIELDS:
        v = int(f.get(k, 0))
        bits += [(v >> (n - 1 - i)) & 1 for i in range(n)]
    return np.array(bits, np.uint8)


def encode_sb1(sync60):
    """SYNC (60 bits) → 120 bits émis dans SB1."""
    c = crc16(sync60) ^ 0xFFFF
    t2 = np.concatenate([sync60, [(c >> (15 - i)) & 1 for i in range(16)], np.zeros(4, np.uint8)]).astype(np.uint8)
    t3 = puncture_23(conv_encode(t2))
    return scramble(interleave(t3, 120, 11), scramble_init())


def decode_sb1(sb1):
    """120 bits reçus → (SYNC 60 bits, CRC correct)."""
    t3 = deinterleave(scramble(sb1, scramble_init()), 120, 11)
    t2 = viterbi(depuncture_23(1 - 2 * t3.astype(np.float32), 80), 80)
    return t2[:60], crc_ok(t2[:76])


def schd_encode(bits124, init):
    """124 bits MAC → 216 bits type-4 d'un demi-bloc SCH/HD (pour l'émetteur synthétique)."""
    c = crc16(bits124) ^ 0xFFFF
    t2 = np.concatenate([bits124, [(c >> (15 - i)) & 1 for i in range(16)], np.zeros(4, np.uint8)]).astype(np.uint8)
    return scramble(interleave(puncture_23(conv_encode(t2)), 216, 101), init)


def sysinfo_bits(main_carrier=0, freq_band=4, location_area=0, subscriber_class=0, services=(), offset=0):
    """124 bits d'un SYSINFO : en-tête de diffusion, paramètres de cellule, TM-SDU en fin (pour les tests)."""
    b = np.zeros(124, np.uint8)
    put = lambda a, n, v: b.__setitem__(slice(a, a + n), [(int(v) >> (n - 1 - i)) & 1 for i in range(n)])
    put(0, 2, 2)                                 # type MAC = diffusion
    put(2, 2, 0)                                 # type diffusion = SYSINFO
    put(4, 12, main_carrier)
    put(16, 4, freq_band)
    put(20, 2, offset)
    put(82, 14, location_area)
    put(96, 16, subscriber_class)
    put(112, 12, sum(1 << (11 - i) for i, n in enumerate(SERVICES) if n in services))
    return b


def sync_burst_bits(sync60, rng, bb=None, bkn2=None):
    """Salve de synchronisation continue descendante (510 bits) : q, ha, f, SB1, y, BB, BKN2, hb, q."""
    r = lambda n: rng.integers(0, 2, n).astype(np.uint8)
    return np.concatenate([r(12), r(2), F_BITS, encode_sb1(sync60), Y, r(30) if bb is None else bb,
                           r(216) if bkn2 is None else bkn2, r(2), r(10)])


def normal_burst_bits(bb, rng):
    """Salve normale continue descendante (510 bits) : q, ha, BKN1, BB1 (14), séquence normale 1, BB2 (16), BKN2, hb, q."""
    r = lambda n: rng.integers(0, 2, n).astype(np.uint8)
    return np.concatenate([r(12), r(2), r(216), bb[:14], NTS, bb[14:], r(216), r(2), r(10)])


# ---------------------------------------------------------------- canal de contrôle (SCH/F, SCH/HD)
# Les salves du créneau de contrôle portent des PDU MAC. On ne détaille QUE les messages de DIFFUSION
# (SYSINFO, émis vers tous les terminaux) ; les PDU adressées sont seulement comptées par type, jamais
# ouvertes : leur contenu et leur destinataire sont de la correspondance privée (art. 226-15 CP).
MAC_TYPE = {0: "addressed", 1: "frag", 2: "broadcast", 3: "u_signal"}
BROADCAST_TYPE = {0: "SYSINFO", 1: "ACCESS-DEFINE", 2: "reserved", 3: "D-NWRK-BROADCAST"}
# D-MLE-SYSINFO, « BS service details » (12 bits, § 18.5.2), de gauche à droite
SERVICES = ["registration", "deregistration", "priority_cell", "minimum_mode", "migration", "wide_services",
            "voice", "circuit_data", "reserved", "packet_data", "air_encryption", "advanced_link"]


def decode_schf(sym_a, sym_b, init):
    """BKN1 + BKN2 (2 × 108 symboles) → (268 bits MAC, CRC correct) : SCH/F pleine capacité."""
    t3 = scramble(np.concatenate([bits_from(sym_a), bits_from(sym_b)]), init)
    t2 = deinterleave(t3, 432, 103)
    t1 = viterbi(depuncture_23(1 - 2 * t2.astype(np.float32), 288), 288)
    return t1[:268], crc_ok(t1[:284])


def decode_schd(sym, init):
    """1 bloc (108 symboles) → (124 bits MAC, CRC correct) : SCH/HD demi-créneau (porte le BNCH)."""
    t3 = scramble(bits_from(sym), init)
    t2 = deinterleave(t3, 216, 101)
    t1 = viterbi(depuncture_23(1 - 2 * t2.astype(np.float32), 144), 144)
    return t1[:124], crc_ok(t1[:140])


# MAC-RESOURCE (PDU adressée, § 21.4.3.1) : type (2), remplissage (1), position d'allocation (1),
# MODE DE CHIFFREMENT (2), accès aléatoire (1), longueur (6), TYPE D'ADRESSE (3), puis l'adresse.
# On ne lit que ces deux champs d'en-tête, situés AVANT l'adresse : ni l'adresse ni le contenu ne sont lus.
ENC_MODE = {0: "clear"}                          # 1 à 3 : chiffré (classe de clé selon le réseau)


def addressed_kind(bits):
    """PDU adressée → « null » (remplissage, sans destinataire), « clear » ou « encrypted », sans l'ouvrir."""
    if bits[13] == 0 and bits[14] == 0 and bits[15] == 0:
        return "null"
    return ENC_MODE.get(bits[4] * 2 + bits[5], "encrypted")


def mac_resource_bits(enc_mode=0, address_type=1, rng=None):
    """268 bits d'un MAC-RESOURCE synthétique (pour les tests) : mode de chiffrement et type d'adresse
    choisis, adresse et contenu aléatoires."""
    rng = rng or np.random.default_rng(0)
    b = rng.integers(0, 2, 268).astype(np.uint8)
    b[0:2] = 0
    b[4:6] = [(enc_mode >> 1) & 1, enc_mode & 1]
    b[13:16] = [(address_type >> (2 - i)) & 1 for i in range(3)]
    return b


def schf_encode(bits268, init):
    """268 bits MAC → 432 bits type-4 d'un bloc SCH/F (BKN1 = 216 premiers, BKN2 = 216 suivants)."""
    c = crc16(bits268) ^ 0xFFFF
    t2 = np.concatenate([bits268, [(c >> (15 - i)) & 1 for i in range(16)], np.zeros(4, np.uint8)]).astype(np.uint8)
    return scramble(interleave(puncture_23(conv_encode(t2)), 432, 103), init)


def mac_pdu_type(bits):
    """Type d'une PDU du canal de contrôle, sans l'ouvrir : « broadcast/SYSINFO », « addressed »…"""
    mt = MAC_TYPE[bits[0] * 2 + bits[1]]
    return f"broadcast/{BROADCAST_TYPE[bits[2] * 2 + bits[3]]}" if mt == "broadcast" else mt


def sysinfo_fields(bits):
    """Champs d'un SYSINFO (124 bits). Paramètres de cellule en tête ; le TM-SDU D-MLE-SYSINFO
    (zone, classe d'abonné, services) occupe les 42 derniers bits — lu depuis la fin, car un champ
    optionnel de longueur variable sépare les deux. Tout est diffusé vers tous les terminaux."""
    f = lambda a, n: int("".join(map(str, bits[a:a + n])), 2)
    sv = f(112, 12)
    mc, band, off = f(4, 12), f(16, 4), f(20, 2)
    return dict(main_carrier=mc, freq_band=band, offset=off, main_carrier_hz=carrier_hz(band, mc, off),
                location_area=f(82, 14), subscriber_class=f(96, 16),
                services={n: (sv >> (11 - i)) & 1 for i, n in enumerate(SERVICES)})


# décalage de la porteuse (EN 300 392-2 § 21.4.4.1) : 0, +6,25, −6,25, +12,5 kHz
OFFSET_HZ = (0.0, 6250.0, -6250.0, 12500.0)


def carrier_hz(freq_band, main_carrier, offset):
    """Fréquence descendante d'une porteuse : bande × 100 MHz + numéro × 25 kHz + décalage."""
    return freq_band * 100e6 + main_carrier * 25e3 + OFFSET_HZ[offset & 3]


def control_scan(dphi, hits, sync, init, max_sysinfo=16, max_slots=100):
    """Canal de contrôle (créneau 1) : SYSINFO diffusés (champs, par vote majoritaire) et décompte des
    PDU par type. Les PDU adressées ne sont jamais ouvertes. → dict(sysinfo, services, pdu, n_blocks)."""
    e = np.exp(1j * dphi)
    votes, pdu, adr, nsi, nblk = {}, {}, {}, 0, 0
    # SYSINFO : BNCH = BKN2 de chaque salve de synchronisation (trame 18, créneau 1)
    for h in hits:
        if nsi >= max_sysinfo or h + 142 > len(dphi):
            break
        hb, ok = decode_schd(dphi[h + 34:h + 142], init)
        if ok and mac_pdu_type(hb).startswith("broadcast"):
            pdu[mac_pdu_type(hb)] = pdu.get(mac_pdu_type(hb), 0) + 1
            if hb[2] == 0 and hb[3] == 0:
                nsi += 1
                fld = sysinfo_fields(hb)
                key = (fld["main_carrier"], fld["freq_band"], fld["offset"], fld["location_area"], fld["subscriber_class"],
                       tuple(fld["services"].items()))
                votes[key] = (votes.get(key, (0, None))[0] + 1, fld)
    # décompte des PDU du créneau de contrôle (hors trame 18), par type seulement
    h0 = hits[0]
    slot0 = h0 - 107
    k = -(slot0 // 255)
    pos = slot0 + k * 255
    npos = _N_PH[1][0] if _N_PH else np.exp(1j * phases_from(NTS))
    while pos + 249 < len(dphi) and nblk < max_slots:
        tn = (sync["timeslot"] + k) % 4 + 1
        fr = (sync["frame"] - 1 + (sync["timeslot"] + k) // 4) % 18 + 1
        if tn == 1 and fr != 18 and pos + 7 >= 0:
            best = max((abs(np.vdot(npos, e[pos + 122 + d: pos + 133 + d])) / 11, d) for d in (-2, -1, 0, 1, 2))
            if best[0] > 0.7:
                p = pos + best[1]
                bits, ok = decode_schf(dphi[p + 7:p + 115], dphi[p + 141:p + 249], init)
                if ok:
                    nblk += 1
                    t = mac_pdu_type(bits)
                    pdu[t] = pdu.get(t, 0) + 1
                    if t == "addressed":     # mode de chiffrement et type d'adresse seulement
                        a = addressed_kind(bits)
                        adr[a] = adr.get(a, 0) + 1
        k += 1
        pos += 255
    best_si = max(votes.values(), key=lambda v: v[0])[1] if votes else None
    return dict(sysinfo=best_si, n_sysinfo=nsi, pdu=dict(sorted(pdu.items())), addressed=adr, n_blocks=nblk)


# ---------------------------------------------------------------- recherche et lecture
_Y_PH = np.exp(1j * phases_from(Y))


def read_carrier(x, fs, fc, f, max_sync=60, control=False):
    """Messages SYNC d'une porteuse (identité, usage des créneaux). Avec control=True, lit aussi les
    SYSINFO diffusés et compte les PDU du canal de contrôle. → dict(f_hz, quality, …, usage, broadcast)."""
    dphi, q, cfo = demod(channel(x, fs, fc, f))
    c = np.abs(np.correlate(np.exp(1j * dphi), _Y_PH, mode="valid")) / len(_Y_PH)
    ids, slots, ok, bad, last, first, hits, capped = {}, {}, 0, 0, None, None, [], False
    for h in np.flatnonzero(c > 0.75):
        if h < 60 or c[h - 1] >= c[h] or (h + 1 < len(c) and c[h + 1] > c[h]):
            continue
        b, good = decode_sb1(bits_from(dphi[h - 60:h]))
        if not good:
            bad += 1
            continue
        ok += 1
        s = sync_fields(b)
        if first is None:
            first = (int(h), s)
        hits.append(int(h))
        k = (s["mcc"], s["mnc"], s["colour_code"])
        ids.setdefault(k, dict(mcc=s["mcc"], mnc=s["mnc"], colour_code=s["colour_code"], system_code=s["system_code"],
                               sharing=SHARING.get(s["sharing_mode"]), cell_load=LOAD.get(s["cell_load"]),
                               late_entry=bool(s["late_entry"]), count=0))["count"] += 1
        slots[s["timeslot"] + 1] = slots.get(s["timeslot"] + 1, 0) + 1
        last = dict(t_s=round(h / SYM, 3), frame=s["frame"], multiframe=s["multiframe"], timeslot=s["timeslot"] + 1)
        if ok >= max_sync and not control:
            capped = True
            break
    usage = broadcast = None
    if first:
        h, s = first
        init = scramble_init(s["mcc"], s["mnc"], s["colour_code"])
        usage = slot_usage(dphi, h, s, init)
        if control:
            broadcast = control_scan(dphi, hits, s, init)
    return dict(f_hz=round(f), quality=round(q, 2), cfo_hz=round(cfo), n_sync=ok, n_bad=bad, capped=capped,
                identities=sorted(ids.values(), key=lambda d: -d["count"]), timeslots=dict(sorted(slots.items())), last=last,
                usage=usage, broadcast=broadcast)


def find_carriers(x, fs, fc, f_lo=None, f_hi=None, min_db=6.0, max_n=16):
    """Porteuses d'au moins 6 dB (spectre lissé sur 25 kHz), à 20 kHz l'une de l'autre au moins."""
    n = 1 << 14
    while n > 256 and fs / n < 500:
        n //= 2
    seg = x[: len(x) // n * n][: 64 * n].reshape(-1, n) * np.hanning(n).astype(np.float32)
    p = np.mean(np.abs(np.fft.fftshift(np.fft.fft(seg, axis=1), axes=1)) ** 2, axis=0)
    fr = fc + np.fft.fftshift(np.fft.fftfreq(n, 1 / fs))
    pd = 10 * np.log10(p + 1e-20)
    k = max(1, int(CH_BW / (fs / n)))
    sm = np.convolve(pd - np.median(pd), np.ones(k) / k, mode="same")
    lo = max(f_lo or -np.inf, fc - fs / 2 + CH_BW)
    hi = min(f_hi or np.inf, fc + fs / 2 - CH_BW)
    c = n // 2
    sm[c - max(1, n // 512): c + max(1, n // 512) + 1] = -99     # pic central de la radio
    out = []
    for i in np.argsort(sm)[::-1]:
        if sm[i] < min_db or len(out) >= max_n:
            break
        if not (lo <= fr[i] <= hi) or any(abs(fr[i] - o) < 20e3 for o, _ in out):
            continue
        w = slice(max(0, i - k // 2), i + k // 2 + 1)
        out.append((float(np.sum(fr[w] * p[w]) / np.sum(p[w])), round(float(sm[i]), 1)))
    return out


def scan(x, fs, fc, f_lo=None, f_hi=None, control=True):
    """Toutes les porteuses de la bande (ou de [f_lo, f_hi]) → dict(candidates, carriers : celles qui ont un SYNC lu)."""
    if fs < 50e3:
        raise ValueError("TETRA : il faut une capture échantillonnée à 50 kHz ou plus (canaux de 25 kHz).")
    if f_lo is not None and f_hi is not None and f_hi - f_lo < 2 * CH_BW:   # sélection étroite : une seule porteuse
        cand = find_carriers(x, fs, fc, f_lo - 5e3, f_hi + 5e3, min_db=3.0, max_n=1) or [((f_lo + f_hi) / 2, None)]
    else:
        cand = find_carriers(x, fs, fc, f_lo, f_hi)
    carriers = []
    for f, lvl in cand:
        r = read_carrier(x, fs, fc, f, control=control)
        r["level_db"] = lvl
        if r["n_sync"]:
            carriers.append(r)
    carriers.sort(key=lambda r: r["f_hz"])
    return dict(candidates=len(cand), carriers=carriers, n=len(carriers),
                networks=sorted({(i["mcc"], i["mnc"]) for r in carriers for i in r["identities"]}))


# ---------------------------------------------------------------- émetteur synthétique (tests)
def modulate(bits, fs, f_off=0.0, phase0=0.0):
    ph = phase0 + np.concatenate([[0.0], np.cumsum(phases_from(bits))])
    up = np.zeros(len(ph) * SPS, np.complex64)
    up[::SPS] = np.exp(1j * ph)
    y = np.convolve(up, _RRC, mode="same") * np.sqrt(SPS)
    down, upr = _ratio(fs)                   # 144 kHz → fs
    y = resample_poly(y, upr, down).astype(np.complex64)
    return y * np.exp(2j * np.pi * f_off / fs * np.arange(len(y))).astype(np.complex64)


def synth_downlink(fs, seconds, f_off=0.0, mcc=1, mnc=1, colour=1, seed=0, usage=None, sysinfo=None, control=None):
    """Porteuse principale synthétique : salves normales (créneaux 1 à 3) et de synchronisation (créneau 4),
    AACH codé selon usage = {créneau : "control" | "traffic" | "free" | "assigned"} (par défaut : 1 contrôle,
    les autres libres), SYSINFO optionnel diffusé dans le BNCH, compteurs cohérents. control = liste de blocs
    MAC de 268 bits émis à tour de rôle en SCH/F sur le créneau 1 (hors trame 18)."""
    rng = np.random.default_rng(seed)
    usage = usage or {1: "control"}
    init = scramble_init(mcc, mnc, colour)
    bkn2 = schd_encode(sysinfo_bits(**sysinfo), init) if sysinfo else None
    n_slots = int(seconds * SYM / 255) + 1
    bits, fn, mn, ci = [], 1, 1, 0
    for k in range(n_slots):
        tn = k % 4
        bb = scramble(rm_encode(aach_info(usage.get(tn + 1, "free"))), init)
        if tn == 3:
            s = sync_bits(system_code=1, colour_code=colour, timeslot=tn, frame=fn, multiframe=mn, mcc=mcc, mnc=mnc,
                          late_entry=1)
            bits.append(sync_burst_bits(s, rng, bb, bkn2))
            fn = fn % 18 + 1
            mn = mn % 60 + 1 if fn == 1 else mn
        elif tn == 0 and control and fn != 18:
            blk = schf_encode(control[ci % len(control)], init)
            ci += 1
            nb = normal_burst_bits(bb, rng)
            nb[14:230], nb[282:498] = blk[:216], blk[216:]
            bits.append(nb)
        else:
            bits.append(normal_burst_bits(bb, rng))
    return modulate(np.concatenate(bits), fs, f_off)
