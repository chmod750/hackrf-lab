"""3G (UMTS FDD, W-CDMA) : recherche des cellules et lecture du MIB, en réception seule.

Chaîne (3GPP TS 25.211 à 25.214, 25.331) :
  1. synchronisation primaire (P-SCH, 256 chips, même code pour toutes les cellules, en tête de chaque créneau
     de 2560 chips) : instants des créneaux ;
  2. code d'embrouillage primaire (512 codes de Gold, 38 400 chips par trame de 10 ms) : essayé sur le canal
     pilote (CPICH, code OVSF 0, symboles 1+j) pour les 15 débuts de trame possibles. Le code secondaire (S-SCH)
     n'est pas nécessaire : 512 × 15 essais ne coûtent que quelques dizaines de millions d'opérations ;
  3. Ec/Io et RSCP du pilote ;
  4. canal de diffusion (P-CCPCH, code OVSF 256/1, 18 bits par créneau hors des 256 premiers chips), canal de
     transport BCH (TTI de 20 ms : 2e entrelaceur de 30 colonnes, 1er de 2 colonnes, code convolutif 1/2 K = 9,
     CRC 16) → bloc de 246 bits : SFN′ (11 bits) et message BCCH-BCH, dont le MIB (opérateur, PLMN) et le
     plan des autres SIB, décodés avec pycrate.

Comme en 4G, on ne lit que ce que la station diffuse à tous ; aucun canal adressé à un téléphone.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import resample_poly

CHIP = 3.84e6
SLOT = 2560
FRAME = 15 * SLOT          # 38 400 chips
N_CODES = 512

# ------------------------------------------------------------------ codes (TS 25.213)
_A = np.array([1, 1, 1, 1, 1, 1, -1, -1, 1, -1, 1, -1, 1, -1, -1, 1])
_PSC_SIGNS = np.array([1, 1, 1, -1, -1, 1, -1, -1, 1, 1, 1, -1, 1, -1, 1, 1])
PSC = np.concatenate([s * _A for s in _PSC_SIGNS]).astype(np.float32)        # × (1 + j)


def _gold_xy():
    n = 2 ** 18 - 1
    x = np.zeros(n + 18, np.uint8)
    y = np.zeros(n + 18, np.uint8)
    x[0] = 1
    y[:18] = 1
    for i in range(n):
        x[i + 18] = x[i + 7] ^ x[i]
        y[i + 18] = y[i + 10] ^ y[i + 7] ^ y[i + 5] ^ y[i]
    return x[:n], y[:n]


_XY = None


def _xy():
    global _XY
    if _XY is None:
        _XY = _gold_xy()
    return _XY


def scrambling_code(k: int, n_chips: int = FRAME) -> np.ndarray:
    """Code d'embrouillage primaire k (0–511) : n = 16 k ; S(i) = Z(i) + j Z(i + 131072), i < 38 400."""
    x, y = _xy()
    L = len(x)
    n = 16 * k
    i = np.arange(n_chips)
    zi = x[(i + n) % L] ^ y[i]
    zq = x[(i + 131072 + n) % L] ^ y[(i + 131072) % L]
    return ((1 - 2 * zi.astype(np.float32)) + 1j * (1 - 2 * zq.astype(np.float32))).astype(np.complex64)


_CODES = None


def all_codes():
    """Les 512 codes primaires (512 × 38 400, complexes) : 157 Mo en complex64 ; calculés une fois."""
    global _CODES
    if _CODES is None:
        x, y = _xy()
        L = len(x)
        i = np.arange(FRAME)
        yi = y[i]
        yq = y[(i + 131072) % L]
        out = np.empty((N_CODES, FRAME), np.complex64)
        for k in range(N_CODES):
            n = 16 * k
            zi = x[(i + n) % L] ^ yi
            zq = x[(i + 131072 + n) % L] ^ yq
            out[k].real = 1 - 2 * zi.astype(np.float32)
            out[k].imag = 1 - 2 * zq.astype(np.float32)
        _CODES = out
    return _CODES


def ovsf(sf: int, k: int) -> np.ndarray:
    """Code OVSF C(sf, k) (arbre de TS 25.213 § 4.3.1)."""
    c = np.array([1.0])
    bits = [(k >> b) & 1 for b in reversed(range(int(np.log2(sf))))]
    for b in bits:
        c = np.concatenate([c, -c if b else c])
    return c.astype(np.float32)


# ------------------------------------------------------------------ réception

def to_chips(x, fs, f_rel=0.0, sps=2):
    """Capture (fs) → bande de base à sps échantillons par chip (filtre en racine de cosinus surélevé omis : le
    rééchantillonnage polyphase suffit pour la recherche et le BCH, à 3,84 MHz de large)."""
    x = np.asarray(x, np.complex64)
    if f_rel:
        x = x * np.exp(-2j * np.pi * f_rel * np.arange(len(x)) / fs).astype(np.complex64)
    from fractions import Fraction
    r = Fraction(sps * CHIP / fs).limit_denominator(2000)
    return resample_poly(x, r.numerator, r.denominator).astype(np.complex64)


def psc_peaks(w, sps=2, slots=None):
    """Corrélation avec le P-SCH, cumulée en module sur les créneaux → (phase du créneau en échantillons, rapport
    pic / moyenne)."""
    ref = np.repeat(PSC * (1 + 1j), sps).astype(np.complex64)
    n_slot = SLOT * sps
    n = (len(w) - len(ref)) // n_slot
    if slots:
        n = min(n, slots)
    if n < 1:
        return None, 0.0
    from scipy.signal import fftconvolve
    c = np.abs(fftconvolve(w[:n * n_slot + len(ref)], np.conj(ref[::-1]), mode="valid")[:n * n_slot]) ** 2
    acc = c.reshape(n, n_slot).sum(axis=0)
    p = int(np.argmax(acc))
    return p, float(acc[p] / (np.median(acc) + 1e-12))


def cpich_search(w, slot0, sps=2, n_slots=3):
    """Code primaire et début de trame : pour chacun des 15 créneaux possibles, corrélation du pilote (code 0 ×
    code d'embrouillage, symboles de 256 chips, sommés en module) sur n_slots créneaux.
    → liste triée de (énergie relative, code, créneau du début de capture dans la trame)."""
    codes = all_codes()
    chips = w[slot0::sps][: n_slots * SLOT]
    if len(chips) < n_slots * SLOT:
        return []
    P = np.mean(np.abs(chips) ** 2) + 1e-12
    res = []
    cc = np.conj(codes)
    for s in range(15):
        idx = (s * SLOT + np.arange(n_slots * SLOT)) % FRAME
        seg = cc[:, idx] * chips[None, :]                     # 512 × chips
        sym = seg.reshape(N_CODES, -1, 256).sum(axis=2)       # symboles du pilote (code OVSF 0)
        e = (np.abs(sym) ** 2).mean(axis=1) / (256 * 256 * 2 * P)
        k = int(np.argmax(e))
        res.append((float(e[k]), k, s, float(np.median(e))))
    res.sort(reverse=True)
    return res


# ------------------------------------------------------------------ canal de transport BCH (TS 25.212)
G_CONV = (0o561, 0o753)          # code convolutif 1/2, longueur de contrainte 9
K_CONV = 9
CRC16 = (16, 12, 5, 0)
P2 = (0, 20, 10, 5, 15, 25, 3, 13, 23, 8, 18, 28, 1, 11, 21, 6, 16, 26, 4, 14, 24, 19, 9, 29, 12, 2, 7, 22, 27, 17)
TB_BITS = 246


def _taps(g):
    """Prises d'un générateur (octal, bit de poids fort = entrée courante) → liste de 0/1 de longueur 9."""
    return [(g >> (K_CONV - 1 - i)) & 1 for i in range(K_CONV)]


def conv_encode(u):
    """Bits → 2 (n + 8) bits codés (8 bits de queue à 0 ajoutés), sortie 0 puis 1 pour chaque bit."""
    u = list(u) + [0] * (K_CONV - 1)
    reg = [0] * K_CONV
    out = []
    t = [_taps(g) for g in G_CONV]
    for b in u:
        reg = [b] + reg[:-1]
        for tp in t:
            out.append(sum(r & p for r, p in zip(reg, tp)) & 1)
    return np.array(out, np.uint8)


_TRELLIS = None


def _trellis():
    """État = 8 derniers bits (le plus récent en poids fort). → (état suivant, sorties attendues ±1) par
    (état, bit)."""
    global _TRELLIS
    if _TRELLIS is None:
        ns = np.zeros((256, 2), np.int64)
        out = np.zeros((256, 2, 2), np.float32)
        t = [_taps(g) for g in G_CONV]
        for s in range(256):
            for b in (0, 1):
                reg = [b] + [(s >> (7 - i)) & 1 for i in range(8)]
                ns[s, b] = (b << 7) | (s >> 1)
                for k, tp in enumerate(t):
                    out[s, b, k] = 1 - 2 * (sum(r & p for r, p in zip(reg, tp)) & 1)
        _TRELLIS = (ns, out)
    return _TRELLIS


def viterbi(soft, n_info):
    """Valeurs souples (positif = bit 0), 2 (n_info + 8) → n_info bits (queue à zéro imposée)."""
    ns, out = _trellis()
    n = n_info + K_CONV - 1
    soft = np.asarray(soft, np.float32)[:2 * n].reshape(n, 2)
    metric = np.full(256, -1e9, np.float32)
    metric[0] = 0
    prev_state = np.zeros((n, 256), np.int16)
    prev_bit = np.zeros((n, 256), np.uint8)
    src = np.repeat(np.arange(256), 2)
    bit = np.tile([0, 1], 256)
    dst = ns[src, bit]
    for i in range(n):
        m = metric[src] + out[src, bit] @ soft[i]
        if i >= n_info:                       # queue : seuls les bits 0
            m = np.where(bit == 0, m, -1e9)
        new = np.full(256, -1e9, np.float32)
        order = np.argsort(m)                 # le meilleur arrive en dernier et l'emporte
        new[dst[order]] = m[order]
        prev_state[i, dst[order]] = src[order]
        prev_bit[i, dst[order]] = bit[order]
        metric = new
    s = 0
    bits = np.zeros(n, np.uint8)
    for i in range(n - 1, -1, -1):
        bits[i] = prev_bit[i, s]
        s = prev_state[i, s]
    return bits[:n_info]


def crc16(bits):
    reg = 0
    for b in bits:
        top = ((reg >> 15) & 1) ^ int(b)
        reg = (reg << 1) & 0xFFFF
        if top:
            reg ^= 0x1021
    return [(reg >> (15 - i)) & 1 for i in range(16)]


def crc_ok(bits262):
    """CRC 16 du BCH : bits de parité ajoutés dans l'ordre inverse (TS 25.212 § 4.2.1.2)."""
    tb, par = list(bits262[:TB_BITS]), list(bits262[TB_BITS:])
    return crc16(tb)[::-1] == par


def bch_encode(tb):
    """Bloc de transport (246 bits) → les deux trames de 270 bits du TTI (pour les tests)."""
    tb = list(tb)
    coded = conv_encode(tb + crc16(tb)[::-1])           # 540 bits
    frames = [coded[0::2], coded[1::2]]                  # 1er entrelaceur, 2 colonnes
    return [_interleave2(f) for f in frames]


def _interleave2(bits):
    m = np.asarray(bits).reshape(9, 30)
    return m[:, P2].T.reshape(-1)


def _deinterleave2(vals):
    m = np.asarray(vals).reshape(30, 9).T               # lignes × colonnes permutées
    out = np.empty((9, 30), m.dtype)
    out[:, P2] = m
    return out.reshape(-1)


def bch_decode(soft_f0, soft_f1):
    """Deux trames de 270 valeurs souples (début de TTI, puis la suivante) → bloc de 246 bits ou None."""
    a, b = _deinterleave2(soft_f0), _deinterleave2(soft_f1)
    coded = np.empty(540, np.float32)
    coded[0::2], coded[1::2] = a, b
    bits = viterbi(coded, TB_BITS + 16)
    return bits[:TB_BITS] if crc_ok(bits) else None


# ------------------------------------------------------------------ lecture d'une cellule

def _chips_at(w, start, ph, sps=2):
    return w[start + ph::sps]


def read_cell(w, slot0, code, slot_in_frame, sps=2, max_frames=None):
    """Pilote et canal de diffusion d'une cellule (code primaire, créneau du début de capture) → dict : niveau du
    pilote, écart de fréquence résiduel, et blocs BCH au CRC bon (SFN′ et octets).

    L'horloge d'échantillonnage de la radio s'écarte de quelques ppm : le rythme des chips glisse (2,4 ppm :
    un chip toutes les 110 ms). L'instant de chaque trame est donc recherché à ±1 échantillon de la précédente,
    sur l'énergie du pilote."""
    S = scrambling_code(code)
    Sc = np.conj(S)
    start = slot0 + ((15 - slot_in_frame) % 15) * SLOT * sps      # première limite de trame
    n_fr = (len(w) - start) // (FRAME * sps) - 1
    if max_frames:
        n_fr = min(n_fr, max_frames)
    if n_fr < 2:
        return dict(code=code, frames=0, blocks=[])

    def frame_at(pos):
        ch = w[pos:pos + FRAME * sps:sps]
        return ch * Sc if len(ch) == FRAME else None

    def energy(d):
        return float(np.sum(np.abs(d.reshape(150, 256).sum(1)) ** 2))

    pos = start
    best = max(range(start - sps + 1, start + sps), key=lambda q: energy(frame_at(q)) if q >= 0 and frame_at(q) is not None else -1)
    pos = best
    d_all, p_tot = [], []
    for i in range(n_fr):
        cand = [pos + dq for dq in (-1, 0, 1)]
        ds = [(energy(d), q, d) for q in cand if q >= 0 for d in [frame_at(q)] if d is not None]
        if not ds:
            break
        _, pos, d = max(ds, key=lambda t: t[0])
        d_all.append(d)
        p_tot.append(float(np.mean(np.abs(w[pos:pos + FRAME * sps:sps]) ** 2)))
        pos += FRAME * sps
    n_fr = len(d_all)
    d_all = np.array(d_all)
    cp = d_all.reshape(n_fr, 150, 256).sum(2) / (256 * (1 + 1j))
    flat = cp.reshape(-1)
    dphi = float(np.angle(np.sum(flat[1:] * np.conj(flat[:-1]))))     # rad par symbole de 256 chips
    f_res = dphi / (2 * np.pi * 256 / CHIP)
    rot = np.exp(-1j * dphi / 256 * np.arange(n_fr * FRAME)).astype(np.complex64).reshape(n_fr, FRAME)
    d_all = d_all * rot
    cp = d_all.reshape(n_fr, 150, 256).sum(2) / (256 * (1 + 1j))
    p_cpich = float(np.mean(np.abs(cp) ** 2)) * 2          # |1+j|² = 2 par chip
    p_tot = float(np.mean(p_tot)) + 1e-12
    c1 = ovsf(256, 1)
    frames = []
    for i in range(n_fr):
        h = np.convolve(cp[i], np.ones(5) / 5, "same")
        pc = (d_all[i].reshape(150, 256) * c1[None, :]).sum(1) / 256
        sym = pc * np.conj(h) / np.maximum(np.abs(h) ** 2, 1e-9)
        sym = sym.reshape(15, 10)[:, 1:].reshape(-1)        # 1er symbole de chaque créneau : SCH, pas de P-CCPCH
        soft = np.empty(270, np.float32)
        soft[0::2], soft[1::2] = sym.real, sym.imag
        frames.append(soft)
    blocks, used = [], set()
    for i in range(n_fr - 1):
        if i in used:
            continue
        tb = bch_decode(frames[i], frames[i + 1])
        if tb is not None:
            used.update((i, i + 1))
            blocks.append(dict(frame=i, sfn_prime=int("".join(map(str, tb[:11])), 2),
                               hex=np.packbits(tb).tobytes().hex()))
    first = min((b["frame"] for b in blocks), default=0) % 2      # TTI alignés sur les trames paires du SFN
    return dict(code=code, frames=n_fr, ec_io_db=round(10 * np.log10(p_cpich / p_tot), 1),
                rscp_dbfs=round(10 * np.log10(p_cpich / 128 ** 2), 1), f_residual_hz=round(f_res, 1),
                blocks=blocks, tti_ok=len(blocks), tti_total=(n_fr - first) // 2)


# ------------------------------------------------------------------ messages du BCH (TS 25.331, pycrate)

def _asn():
    try:
        import pycrate_asn1dir.RRC3G as R
        return R
    except Exception:
        return None


def _bits_of(bs):
    """Valeur BIT STRING de pycrate (entier, longueur) → liste de bits."""
    v, n = bs
    return [(v >> (n - 1 - i)) & 1 for i in range(n)]


def _pieces(name, val, out):
    """Morceaux de SIB d'un bloc BCH : (genre, type, indice, nombre, bits)."""
    if isinstance(val, list):
        for x in val:
            _pieces(name, x, out)
        return
    if isinstance(val, tuple) and len(val) == 2 and isinstance(val[0], str) and not isinstance(val[1], int):
        _pieces(val[0], val[1], out)
        return
    if not isinstance(val, dict):
        return
    if "sib-Type" in val:
        data = val.get("sib-Data-fixed") or val.get("sib-Data-variable")
        bits = _bits_of(data) if data else []
        t = val["sib-Type"]
        if "seg-Count" in val:
            out.append(("first", t, 0, val["seg-Count"], bits))
        elif "segmentIndex" in val:
            out.append(("last" if name.startswith("last") else "sub", t, val["segmentIndex"], None, bits))
        else:
            out.append(("complete", t, 0, 1, bits))
        return
    for k, v in val.items():
        _pieces(k, v, out)


def parse_bch(hex_blocks):
    """Blocs BCH (octets) → SIB complets réassemblés : {type : bits}, et SFN′ vus."""
    R = _asn()
    if R is None:
        return {}, []
    M = R.Class_definitions.BCCH_BCH_Message
    segs, done, sfns = {}, {}, []
    for h in hex_blocks:
        try:
            M.from_uper(bytes.fromhex(h))
            v = M.get_val()["message"]
        except Exception:
            continue
        sfns.append(v["sfn-Prime"])
        out = []
        _pieces("payload", v["payload"], out)
        for kind, t, idx, count, bits in out:
            if kind == "complete":
                done.setdefault(t, bits)
                continue
            s = segs.setdefault(t, {})
            if kind == "first":
                s.clear()
                s["count"] = count
            s[idx] = bits
            if kind == "last":
                s["last"] = idx
            n = s.get("count")
            if n and all(i in s for i in range(n)):
                done.setdefault(t, [b for i in range(n) for b in s[i]])
    return done, sfns


_IE = {"masterInformationBlock": "MasterInformationBlock", "systemInformationBlockType3": "SysInfoType3",
       "systemInformationBlockType19": "SysInfoType19", "systemInformationBlockType5": "SysInfoType5",
       "systemInformationBlockType11": "SysInfoType11"}


def _decode_ie(R, t, bits):
    name = _IE.get(t)
    if name is None:
        return None
    ie = getattr(R.InformationElements, name, None) or getattr(R.PDU_definitions, name, None)
    if ie is None:
        return None
    pad = bits + [0] * (-len(bits) % 8)
    data = bytes(int("".join(map(str, pad[i:i + 8])), 2) for i in range(0, len(pad), 8))
    try:
        ie.from_uper(data)
        return ie.get_val()
    except Exception:
        return None


def _sib_name(t):
    t = str(t)
    if t == "masterInformationBlock":
        return "MIB"
    if t.startswith("schedulingBlock"):
        return "SB" + t[len("schedulingBlock"):]
    if t.startswith("systemInformationBlockType"):
        return "SIB" + t[len("systemInformationBlockType"):]
    if t.startswith("sysInfoTypeSB"):
        return "SB" + t[len("sysInfoTypeSB"):]
    if t.startswith("sysInfoType"):
        return "SIB" + t[len("sysInfoType"):]
    return t


def summarize_sibs(done):
    """SIB réassemblés → résumé : opérateur (MIB), SIB annoncés, identité de cellule et cellule interdite (SIB3),
    priorités vers la 4G et la 2G (SIB19). L'identité (28 bits) = n° de contrôleur RNC (12 bits) × 65536 + n° de
    cellule (C-ID, 16 bits) : le RNC pilote de nombreux sites, la norme ne donne pas la station. Affichée dans
    l'interface comme l'ECI en 4G (jamais transmise à l'assistant) ; la zone (LAC du SIB1) n'est pas lue."""
    R = _asn()
    out = dict(read=sorted(_sib_name(t) for t in done))
    if R is None:
        return out
    mib = _decode_ie(R, "masterInformationBlock", done["masterInformationBlock"]) if "masterInformationBlock" in done else None
    if mib:
        pt = mib.get("plmn-Type") or ("", {})
        if pt[0] == "gsm-MAP":
            p = pt[1]["plmn-Identity"]
            out["mcc"] = "".join(map(str, p["mcc"]))
            out["mnc"] = "".join(map(str, p["mnc"]))
        names = [_sib_name(x["sibSb-Type"][0]) for x in mib.get("sibSb-ReferenceList") or []]
        ext = str(mib.get("v690NonCriticalExtensions") or "")
        import re
        names += sorted({"SIB" + m for m in re.findall(r"systemInfoType(\d+\w*)", ext)})
        out["announced"] = names
        ext = sorted({"SIB" + m for m in re.findall(r"systemInfoType(\d+\w*)", ext)})
        # SIB d'extension : diffusés sous le type « extensionType » ; un seul annoncé par le MIB → c'est lui
        if "extensionType" in done and ext == ["SIB19"]:
            done = dict(done, systemInformationBlockType19=done["extensionType"])
            out["read"] = sorted(set(out["read"]) - {"extensionType"} | {"SIB19"})
    s3 = _decode_ie(R, "systemInformationBlockType3", done["systemInformationBlockType3"]) if "systemInformationBlockType3" in done else None
    if s3:
        ci = s3.get("cellIdentity")
        if isinstance(ci, tuple) and ci[1] == 28:
            out["cell_identity"], out["rnc"], out["c_id"] = ci[0], ci[0] >> 16, ci[0] & 0xFFFF
        car = s3.get("cellAccessRestriction") or {}
        out["cell_barred"] = (car.get("cellBarred") or ("notBarred",))[0] == "barred"
        out["reserved_operator"] = str(car.get("cellReservedForOperatorUse")) == "reserved"
        fdd = (s3.get("cellSelectReselectInfo") or {}).get("modeSpecificInfo") or ("", {})
        if fdd[0] == "fdd" and fdd[1].get("q-RxlevMin") is not None:
            out["q_rxlevmin_dbm"] = 2 * fdd[1]["q-RxlevMin"] + 1
    s19 = _decode_ie(R, "systemInformationBlockType19", done["systemInformationBlockType19"]) if "systemInformationBlockType19" in done else None
    if s19:
        from .lte_rrc import earfcn_dl
        sv = ((s19.get("utra-PriorityInfoList") or {}).get("utra-ServingCell") or {})
        out["priority"] = sv.get("priority")
        out["eutra"] = []
        for e in s19.get("eutra-FrequencyAndPriorityInfoList") or []:
            f = earfcn_dl(e["earfcn"]) or {}
            out["eutra"].append(dict(earfcn=e["earfcn"], f_mhz=f.get("f_mhz"), band=f.get("band"), priority=e.get("priority")))
        out["gsm_priority"] = max((g.get("priority") for g in s19.get("gsm-PriorityInfoList") or []), default=None)
    return out


# ------------------------------------------------------------------ porteuse entière

def scan_carrier(x, fs, f_rel=0.0, cfo_hz=0.0, span_hz=3000.0, max_cells=3, min_ratio=8.0):
    """Une porteuse 3G dans une capture (centrée à f_rel du centre ; cfo_hz : écart attendu, horloge de la radio)
    → dict : synchronisation, cellules (code primaire, Ec/Io, BCH lu, résumé des SIB)."""
    best = None
    head = x[:int(fs * 0.04)]
    for df in np.arange(cfo_hz - span_hz, cfo_hz + span_hz + 1, 750.0):
        p, r = psc_peaks(to_chips(head, fs, f_rel=f_rel + df))
        if p is not None and (best is None or r > best[0]):
            best = (r, df, p)
    if best is None or best[0] < min_ratio:
        return dict(found=False, psc_ratio=round(best[0], 1) if best else None)
    r, df, _ = best
    w = to_chips(x, fs, f_rel=f_rel + df)
    p, r = psc_peaks(w[:int(2 * CHIP * 0.05)])
    res = cpich_search(w, p, n_slots=4)
    med = np.median([m for *_, m in res]) if res else 0
    out = dict(found=True, psc_ratio=round(r, 1), cells=[])
    seen = set()
    for e, k, s, _ in res:
        if k in seen or e < 5 * med or len(out["cells"]) >= max_cells:
            continue
        seen.add(k)
        c = read_cell(w, p, k, s)
        c["cfo_hz"] = round(df + c["f_residual_hz"], 1)
        done, sfns = parse_bch([b["hex"] for b in c["blocks"]])
        c["sib"] = summarize_sibs(done)
        c.pop("blocks", None)
        if sfns:
            c["sfn_prime"] = sfns[-1]
        out["cells"].append(c)
    return out
