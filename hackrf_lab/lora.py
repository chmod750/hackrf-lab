"""LoRa (modulation CSS) : détection des salves et identification des paramètres.

Pour une salve : largeur de bande (62,5 / 125 / 250 / 500 kHz), facteur d'étalement (SF 7 à 12),
IQ normale ou inversée, écart de fréquence, mot de synchro (0x12 MeshCore et LoRa privé,
0x2B Meshtastic, 0x34 LoRaWAN public), longueur approximative en symboles.

Conventions (échantillonnage critique fs = BW, N = 2^SF échantillons par symbole) :
- chirp montant du symbole s : exp(j2π(n²/2N + (s/N − 1/2)n)) ; le dé-chirp (× conj du chirp de base)
  donne une raie au bin s. À fs = BW, le repliement absorbe le « retour » du chirp : toute fenêtre de
  N échantillons d'une suite de chirps identiques donne une seule raie.
- signal retardé de τ et décalé de c bins : préambule → bin c − τ ; chirp descendant (SFD) dé-chirpé
  par le chirp montant → bin c + τ. D'où c et τ (à N/2 près : on garde le |c| le plus petit).
- mot de synchro : deux symboles valant 8 × quartet haut et 8 × quartet bas (relativement au préambule).
"""
import numpy as np
from scipy.signal import resample_poly

BWS = (62.5e3, 125e3, 250e3, 500e3)
SFS = (7, 8, 9, 10, 11, 12)
SYNC_NAMES = {0x12: "MeshCore / LoRa privé", 0x2B: "Meshtastic", 0x34: "LoRaWAN public"}


def base_chirp(N, up=True):
    n = np.arange(N)
    ph = 2 * np.pi * (n * n / (2 * N) - n / 2)
    return np.exp(1j * ph if up else -1j * ph).astype(np.complex64)


def modulate(symbols, sf, preamble=8, sync=0x12, cfo_bins=0.0, delay=0, invert=False, snr_db=None, rng=None):
    """Salve LoRa synthétique à fs = BW (pour les tests) : préambule, synchro, SFD 2,25, symboles."""
    N = 1 << sf
    up = base_chirp(N)
    n = np.arange(N)

    def sym(s):
        return (up * np.exp(2j * np.pi * s * n / N)).astype(np.complex64)
    parts = [sym(0)] * preamble + [sym(8 * (sync >> 4)), sym(8 * (sync & 0xF))]
    down = np.conj(up)
    parts += [down, down, down[: N // 4]]
    parts += [sym(int(s) % N) for s in symbols]
    x = np.concatenate([np.zeros(delay, np.complex64)] + parts + [np.zeros(N, np.complex64)])
    x *= np.exp(2j * np.pi * cfo_bins * np.arange(len(x)) / N).astype(np.complex64)
    if invert:
        x = np.conj(x)
    if snr_db is not None:
        rng = rng or np.random.default_rng(0)
        sigma = 10 ** (-snr_db / 20) / np.sqrt(2)
        x = x + (sigma * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))).astype(np.complex64)
    return x


def to_baseband(iq, sr, f_off, bw):
    """Ramène f_off à 0 et rééchantillonne à fs = bw (filtre anti-repliement de resample_poly)."""
    n = np.arange(len(iq))
    x = iq * np.exp(-2j * np.pi * f_off / sr * n).astype(np.complex64)
    from fractions import Fraction
    fr = Fraction(bw / sr).limit_denominator(1000)
    return resample_poly(x, fr.numerator, fr.denominator).astype(np.complex64)


def _windows(x, N, start=0):
    k = (len(x) - start) // N
    if k <= 0:
        return np.zeros((0, N), np.complex64)
    return x[start: start + k * N].reshape(k, N)


def _peaks(w, ref):
    """Dé-chirp de chaque fenêtre : (bin du pic, concentration = énergie de 3 bins autour du pic / totale)."""
    if len(w) == 0:
        return np.zeros(0, int), np.zeros(0)
    P = np.abs(np.fft.fft(w * ref, axis=1)) ** 2
    k = P.argmax(axis=1)
    N = w.shape[1]
    r = np.arange(len(k))
    pk = P[r, k] + P[r, (k - 1) % N] + P[r, (k + 1) % N]
    return k, pk / np.maximum(P.sum(axis=1), 1e-30)


def _longest_run(bins, conc, N, thr):
    """Plus longue suite de fenêtres consécutives au même bin (± 1) et concentrées. → (début, longueur)."""
    best = (0, 0)
    i = 0
    while i < len(bins):
        if conc[i] < thr:
            i += 1
            continue
        j = i + 1
        while j < len(bins) and conc[j] >= thr and min((bins[j] - bins[i]) % N, (bins[i] - bins[j]) % N) <= 1:
            j += 1
        if j - i > best[1]:
            best = (i, j - i)
        i = j
    return best


def _thr(N):
    return max(0.08, 25.0 / N)


def scan_preamble(x, sf, min_run=5):
    """Cherche un préambule (≥ min_run chirps montants identiques) dans x à fs = BW.
    Essaie 4 décalages de N/4 pour ne pas couper les chirps de façon défavorable.
    → dict(score, start, run, bin) ou None."""
    N = 1 << sf
    ref = np.conj(base_chirp(N))
    best = None
    for q in range(4):
        st = q * N // 4
        bins, conc = _peaks(_windows(x, N, st), ref)
        i, L = _longest_run(bins, conc, N, _thr(N))
        if L >= min_run:
            score = float(np.median(conc[i: i + L]))
            if best is None or (L, score) > (best["run"], best["score"]):
                best = dict(score=score, start=st + i * N, run=L, bin=int(np.median(bins[i: i + L])))
    return best


def _frac_bin(w, ref):
    """Bin du pic avec interpolation parabolique (fenêtre unique)."""
    P = np.abs(np.fft.fft(w * ref)) ** 2
    N = len(P)
    k = int(P.argmax())
    a, b, c = np.log(P[(k - 1) % N] + 1e-30), np.log(P[k] + 1e-30), np.log(P[(k + 1) % N] + 1e-30)
    d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
    return k + float(np.clip(d, -0.5, 0.5)), P[k] / max(P.sum(), 1e-30)


def decode_frame_start(x, sf, pre):
    """À partir d'un préambule trouvé : écart de fréquence, calage, mot de synchro, longueur.
    → dict ou None si pas de SFD (chirps descendants) trouvé."""
    N = 1 << sf
    up, down = base_chirp(N), base_chirp(N, up=False)
    thr = _thr(N)
    p = pre["bin"]
    # Cherche le SFD sur la même grille que le préambule (le bin dépend de la position de la fenêtre) :
    # les 2 chirps descendants contiennent forcément une fenêtre entière de cette grille.
    end_pre = pre["start"] + pre["run"] * N
    best_q = None
    for st in range(end_pre - N, min(len(x) - N, end_pre + 20 * N), N):
        q, cq = _frac_bin(x[st: st + N], up)
        _, cu = _frac_bin(x[st: st + N], np.conj(up))
        if cq >= thr and cq > 2 * cu:
            if best_q is None or cq > best_q[1]:
                best_q = (q, cq, st)
        elif best_q is not None:
            break
    if best_q is None:
        return None
    q = best_q[0]
    # c − τ = p, c + τ = q (mod N)
    out = None
    for amb in (0, N / 2):
        c = ((p + q) / 2 + amb) % N
        c = c - N if c >= N / 2 else c
        tau = ((q - p) / 2 + amb) % N
        if out is None or abs(c) < abs(out[0]):
            out = (c, tau)
    c, tau = out
    # Fenêtres alignées : symbole k commence à t0 + kN, avec t0 ≡ tau (mod N) le plus proche du début du préambule.
    t0 = (pre["start"] + int(round(tau))) % N
    k0 = (pre["start"] - t0) // N
    rows = []
    t = t0 + k0 * N
    while t + N <= len(x):
        if t >= 0:
            w = x[t: t + N]
            bu, cu = _frac_bin(w, np.conj(up))
            _, cd = _frac_bin(w, up)
            rows.append((t, bu, cu, cd))
        t += N
    # Premier SFD aligné : forte concentration en chirp descendant.
    ks = [i for i, r in enumerate(rows) if r[3] >= thr and r[3] > 2 * r[2] and r[0] >= pre["start"]]
    if not ks or ks[0] < 2:
        return None
    ksfd = ks[0]
    # nombre de préambules alignés avant les 2 symboles de synchro
    npre = 0
    for i in range(ksfd - 3, -1, -1):
        v = (rows[i][1] - c) % N
        if rows[i][2] >= thr and min(v, N - v) <= 3:
            npre += 1
        else:
            break
    s1 = (rows[ksfd - 2][1] - c) % N
    s2 = (rows[ksfd - 1][1] - c) % N
    sync = ((int(round(s1 / 8)) & 0xF) << 4) | (int(round(s2 / 8)) & 0xF)
    sync_ok = abs(s1 / 8 - round(s1 / 8)) < 0.4 and abs(s2 / 8 - round(s2 / 8)) < 0.4
    # Référence : bin moyen des chirps de préambule alignés (les symboles sont relatifs au préambule,
    # ce qui annule un petit défaut de calage commun).
    pre_bins = [rows[i][1] for i in range(ksfd - 2 - npre, ksfd - 2)] or [rows[ksfd - 3][1]]
    ref = float(c + np.angle(np.mean(np.exp(2j * np.pi * (np.array(pre_bins) - c) / N))) * N / (2 * np.pi))
    # Symboles de données : après 2,25 symboles de SFD, tant que la concentration tient.
    data_start = rows[ksfd][0] + 2 * N + N // 4
    syms = read_symbols(x, sf, data_start, ref)
    return dict(cfo_bins=float(c), t_preamble=int(rows[ksfd - 2 - npre][0]) if npre else int(pre["start"]),
                n_preamble=npre, sync=sync, sync_ok=bool(sync_ok), sync_raw=(float(s1), float(s2)),
                t_data=int(data_start), ref_bin=ref, n_symbols=len(syms), symbols=syms)


def read_symbols(x, sf, t_data, ref, n=None, frac=False):
    """Valeurs des symboles (0..N−1, relatives au préambule) à partir de t_data.
    n = None : tant que la concentration tient (arrêt après 2 fenêtres vides) ; sinon exactement n.
    frac = True : bins fractionnaires (pour le suivi de dérive de decode_symbols)."""
    N = 1 << sf
    ref_c = np.conj(base_chirp(N))
    thr = _thr(N)
    out = []
    t = t_data
    misses = 0
    while t + N <= len(x) and (n is None or len(out) < n):
        b, cc = _frac_bin(x[t: t + N], ref_c)
        if n is None and cc < thr:
            misses += 1
            if misses >= 2:
                break
        else:
            misses = 0
        out.append(float((b - ref) % N) if frac else int(round(b - ref)) % N)
        t += N
    if n is None:
        out = out[: len(out) - misses]
    return out


def identify(iq, sr, f_off, bws=BWS, sfs=SFS):
    """Identifie une salve LoRa dans iq (échantillonné à sr) centrée vers f_off (Hz, relatif au centre).
    Essaie toutes les combinaisons BW × SF × (IQ normale/inversée). → dict ou None."""
    cands = []
    for bw in bws:
        if bw > sr:
            continue
        xb = to_baseband(iq, sr, f_off, bw)
        for inv in (False, True):
            x = np.conj(xb) if inv else xb
            for sf in sfs:
                N = 1 << sf
                if len(x) < 7 * N:
                    continue
                pre = scan_preamble(x, sf)
                if pre:
                    cands.append((pre["score"], pre["run"], bw, sf, inv, pre, x))
    if not cands:
        return None
    # Meilleure concentration ; les faux candidats de même pente (BW²/2^SF) se concentrent moins.
    cands.sort(key=lambda c: (round(c[0], 2), c[1]), reverse=True)
    # Même pente BW²/2^SF (ex. 125 kHz SF12 et 62,5 kHz SF10, 125 kHz SF10 et 62,5 kHz SF8) : à fs = BW
    # étroite, le repliement fait passer un chirp large pour un chirp étroit presque parfait, et les scores
    # se ressemblent. On décode donc le début de trame de chaque membre de la famille : seule la bonne
    # interprétation donne préambule (≥ 4 chirps) → synchro (multiples de 8) → SFD.
    top = cands[0]
    fam = [c for c in cands if c[4] == top[4] and abs(c[2] ** 2 / 2 ** c[3] / (top[2] ** 2 / 2 ** top[3]) - 1) < 0.01
           and c[0] >= 0.5 * top[0]]
    decoded = []
    for c in fam:
        fr = decode_frame_start(c[6], c[3], c[5])
        valid = bool(fr and fr["n_preamble"] >= 4 and fr["sync_ok"])
        decoded.append((valid, bool(fr), c[0], c[2], c, fr))
    decoded.sort(key=lambda d: d[:4], reverse=True)
    chosen, fr = decoded[0][4], decoded[0][5]
    cands.remove(chosen)
    cands.insert(0, chosen)
    score, run, bw, sf, inv, pre, x = chosen
    N = 1 << sf
    res = dict(bw=bw, sf=sf, iq_inverted=inv, score=round(score, 3), preamble_run=run,
               symbol_ms=N / bw * 1e3, frame_valid=decoded[0][0])
    if fr:
        res.update(fr)
        res["f_hz"] = f_off + fr["cfo_bins"] * bw / N * (-1 if inv else 1)
        res["t_start_s"] = fr["t_preamble"] / bw
        res["airtime_s"] = (fr["t_data"] - fr["t_preamble"] + fr["n_symbols"] * N) / bw
        res["sync_name"] = SYNC_NAMES.get(fr["sync"], "inconnu")
        # trame non confirmée (préambule trop court ou synchro hors grille) : rien à décoder de fiable
        pk = decode_burst(x, sf, bw, fr) if res["frame_valid"] else None
        if pk:
            res["packet"] = pk
            if pk.get("n_symbols"):
                res["airtime_s"] = (fr["t_data"] - fr["t_preamble"] + pk["n_symbols"] * N) / bw
        del res["t_preamble"], res["t_data"]
    else:
        res["f_hz"] = f_off  # écart non résolu sans SFD
        res["t_start_s"] = pre["start"] / bw
    res["others"] = [dict(bw=c[2], sf=c[3], inv=c[4], score=round(c[0], 3), run=c[1]) for c in cands[1:4]]
    if not res["frame_valid"]:
        # Morceau de salve (signal faible, amas trop court) : la pente des chirps est sûre, mais pas la
        # combinaison BW × SF (toutes celles de même pente se ressemblent) ni la synchro, qui ne se lit pas.
        res["sync_name"] = "non confirmée"
        res["same_slope"] = [f"SF{s} / {b / 1e3:g} kHz" for b, s in same_slope(bw, sf)]
    return res


def same_slope(bw, sf):
    """Combinaisons (BW, SF) de même pente BW²/2^SF que (bw, sf), de la plus étroite à la plus large."""
    k = bw * bw / (1 << sf)
    return [(b, s) for b in BWS for s in SFS if abs(b * b / (1 << s) / k - 1) < 0.01]


def dedup(found):
    """Une salve faible se coupe en plusieurs amas : chacun la retrouve, décalée de quelques symboles,
    ou en donne un morceau non confirmé. On garde la mieux décodée et on écarte celles qui la chevauchent
    dans le temps, à la même fréquence. Chaque résultat porte t_s (début, s) et f_hz."""
    def quality(r):
        pk = r.get("packet") or {}
        return (bool(pk.get("payload")), bool(pk.get("header_ok")), bool(r.get("frame_valid")), r.get("score", 0))

    def span(r):
        return r["t_s"], r["t_s"] + max(r.get("airtime_s") or 0, 0.05)

    kept = []
    for r in sorted(found, key=quality, reverse=True):
        a0, a1 = span(r)
        if any(abs(r["f_hz"] - o["f_hz"]) < 100e3 and a0 < span(o)[1] and span(o)[0] < a1 for o in kept):
            continue
        kept.append(r)
    return kept


# ---- décodage des symboles -------------------------------------------------------------------
# Chaîne d'émission LoRa (sens inverse ici) : octets → blanchiment → quartets → Hamming (4+CR bits)
# → entrelacement diagonal (blocs de sf_app symboles × (4+CR) bits) → Gray inverse → +1 → symbole.
# En-tête (8 premiers symboles) et mode « faible débit » (LDRO) : sf_app = SF − 2, symbole = 4 × valeur.

def _whitening(n):
    """Suite de blanchiment LoRa (LFSR x^8 + x^6 + x^5 + x^4 + 1, graine 0xFF)."""
    out, r = [], 0xFF
    for _ in range(n):
        out.append(r)
        b = ((r >> 7) ^ (r >> 5) ^ (r >> 4) ^ (r >> 3)) & 1
        r = ((r << 1) | b) & 0xFF
    return out


def _bits(v, n):
    """n bits de v, poids fort en premier."""
    return [(v >> (n - 1 - i)) & 1 for i in range(n)]


def symbol_value(s, sf, reduced):
    """Symbole reçu (relatif au préambule) → mot de sf_app bits (après Gray)."""
    N = 1 << sf
    v = (s - 1) % N
    if reduced:
        v = int(round(v / 4)) % (N >> 2)
    return v ^ (v >> 1)


def deinterleave(vals, sf_app, cw_len):
    """cw_len mots de sf_app bits → sf_app mots de code de cw_len bits."""
    inter = [_bits(v, sf_app) for v in vals]
    de = [[0] * cw_len for _ in range(sf_app)]
    for i in range(cw_len):
        for j in range(sf_app):
            de[(i - j - 1) % sf_app][i] = inter[i][j]
    return [int("".join(map(str, r)), 2) for r in de]


def _hamming_table(cr):
    """Mots de code (4+cr bits) des 16 quartets, pour le décodage au plus proche."""
    tab = []
    for d in range(16):
        b = _bits(d, 4)                       # b[0] = poids fort
        p0 = b[3] ^ b[2] ^ b[1]
        p1 = b[2] ^ b[1] ^ b[0]
        p2 = b[3] ^ b[2] ^ b[0]
        p3 = b[3] ^ b[1] ^ b[0]
        full = [b[3], b[2], b[1], b[0], p0, p1, p2, p3]
        if cr == 1:                           # CR 4/5 : parité de tout le quartet
            full = full[:4] + [b[0] ^ b[1] ^ b[2] ^ b[3]]
        tab.append(int("".join(map(str, full[: 4 + cr])), 2))
    return tab


_HAM = {cr: _hamming_table(cr) for cr in (1, 2, 3, 4)}


def hamming_decode(cw, cr):
    """Mot de code → (quartet, nombre de bits faux). CR 4/7 et 4/8 : correction au plus proche ;
    CR 4/5 et 4/6 (détection seulement) : bits de données tels quels, on compte les parités fausses."""
    tab = _HAM[cr]
    if cr <= 2:
        hi = cw >> cr
        d = int("".join(map(str, _bits(hi, 4)[::-1])), 2)
        return d, int(tab[d] != cw)
    dist = [bin(cw ^ t).count("1") for t in tab]
    d = int(np.argmin(dist))
    return d, dist[d]


def header_checksum(n0, n1, n2):
    b0, b1, b2 = _bits(n0, 4), _bits(n1, 4), _bits(n2, 4)   # b[0] = bit 3
    c4 = b0[0] ^ b0[1] ^ b0[2] ^ b0[3]
    c3 = b0[0] ^ b1[0] ^ b1[1] ^ b1[2] ^ b2[3]
    c2 = b0[1] ^ b1[0] ^ b1[3] ^ b2[0] ^ b2[2]
    c1 = b0[2] ^ b1[1] ^ b1[3] ^ b2[1] ^ b2[2] ^ b2[3]
    c0 = b0[3] ^ b1[2] ^ b2[0] ^ b2[1] ^ b2[2] ^ b2[3]
    return (c4 << 4) | (c3 << 3) | (c2 << 2) | (c1 << 1) | c0


def crc16(data):
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def payload_crc(payload):
    """CRC LoRa : CRC-16 CCITT (init 0) des n−2 premiers octets, XOR des 2 derniers."""
    if len(payload) < 2:
        return crc16(payload)
    c = crc16(payload[:-2])
    return c ^ payload[-1] ^ (payload[-2] << 8)


def track(bins, sf, reduced, state):
    """Bins fractionnaires → symboles entiers, en suivant la dérive (horloges émetteur/récepteur) :
    l'écart à la grille (pas 4 en débit réduit, 1 sinon) est moyenné et retranché. state = [décalage]."""
    N = 1 << sf
    step = 4 if reduced else 1
    out = []
    for b in bins:
        if isinstance(b, (int, np.integer)):
            out.append(int(b) % N)
            continue
        u = b - state[0]
        q = step * round((u - 1) / step) + 1
        state[0] += 0.25 * (u - q)
        out.append(int(round(u)) % N)
    return out


def _block(syms, sf, sf_app, cr, reduced, state=None):
    syms = track(syms, sf, reduced, state if state is not None else [0.0])
    vals = [symbol_value(s, sf, reduced) for s in syms]
    cws = deinterleave(vals, sf_app, 4 + cr)
    out = [hamming_decode(cw, cr) for cw in cws]
    return [d for d, _ in out], sum(e for _, e in out)


def frame_symbols(length, cr, has_crc, sf, ldro):
    """Nombre de symboles de données d'une trame à en-tête explicite (en-tête compris)."""
    sf_app = sf - 2 if ldro else sf
    rest = max(0, 2 * length + (4 if has_crc else 0) - (sf - 7))   # quartets après le bloc d'en-tête
    return 8 + -(-rest // sf_app) * (4 + cr)


def decode_symbols(syms, sf, bw, ldro=None, implicit=None):
    """Décode une trame LoRa à en-tête explicite à partir des symboles de données.
    ldro : None = automatique (durée de symbole > 16 ms).
    implicit : dict(length, cr, crc) pour une trame à en-tête implicite (non utilisé par défaut).
    → dict(length, cr, has_crc, header_ok, payload (bytes), crc_ok, corrected, n_symbols)."""
    if ldro is None:
        ldro = (1 << sf) / bw > 16e-3
    if len(syms) < 8:
        return None
    res = dict(ldro=bool(ldro))
    st = [0.0]
    nib, err = _block(syms[:8], sf, sf - 2, 4, True, st)
    if implicit:
        length, cr, has_crc = implicit["length"], implicit["cr"], implicit["crc"]
        res["header_ok"] = None
        nibbles = nib
    else:
        length = (nib[0] << 4) | nib[1]
        cr, has_crc = nib[2] >> 1, nib[2] & 1
        chk = ((nib[3] & 1) << 4) | nib[4]
        res["header_ok"] = chk == header_checksum(nib[0], nib[1], nib[2])
        nibbles = nib[5:]
    res.update(length=length, cr=cr, has_crc=bool(has_crc))
    if not res["header_ok"] and not implicit:
        res.update(payload="", crc_ok=None, corrected=err)
        return res
    if not 1 <= cr <= 4:
        res.update(payload="", crc_ok=None, corrected=err)
        return res
    sf_app = sf - 2 if ldro else sf
    need = 2 * length + (4 if has_crc else 0)
    k = 8
    while len(nibbles) < need and k + 4 + cr <= len(syms):
        d, e = _block(syms[k: k + 4 + cr], sf, sf_app, cr, ldro, st)
        nibbles += d
        err += e
        k += 4 + cr
    res["n_symbols"] = k
    res["drift_bins"] = round(st[0], 2)
    if len(nibbles) < need:
        res.update(payload="", crc_ok=None, corrected=err, truncated=True)
        return res
    wh = _whitening(length)
    payload = bytes((nibbles[2 * i] | (nibbles[2 * i + 1] << 4)) ^ wh[i] for i in range(length))
    res["payload"] = payload.hex()
    if has_crc:
        rx = nibbles[2 * length] | (nibbles[2 * length + 1] << 4) | (nibbles[2 * length + 2] << 8) | \
            (nibbles[2 * length + 3] << 12)
        res["crc_ok"] = rx == payload_crc(payload)
    else:
        res["crc_ok"] = None
    res["corrected"] = err
    return res


# ---- émission (pour les tests) ---------------------------------------------------------------

def _gray_inv(g):
    v = g
    s = g >> 1
    while s:
        v ^= s
        s >>= 1
    return v


def interleave(cws, sf_app, cw_len):
    """Inverse de deinterleave : sf_app mots de code → cw_len mots de sf_app bits."""
    de = [_bits(c, cw_len) for c in cws]
    out = []
    for i in range(cw_len):
        bits = [de[(i - j - 1) % sf_app][i] for j in range(sf_app)]
        out.append(int("".join(map(str, bits)), 2))
    return out


def encode_symbols(payload, sf, bw=125e3, cr=1, crc=True, ldro=None):
    """Trame LoRa à en-tête explicite → valeurs de symboles (relatives au préambule)."""
    payload = bytes(payload)
    if ldro is None:
        ldro = (1 << sf) / bw > 16e-3
    N = 1 << sf
    L = len(payload)
    wh = _whitening(L)
    nib = []
    for i, b in enumerate(payload):
        w = b ^ wh[i]
        nib += [w & 0xF, w >> 4]
    if crc:
        c = payload_crc(payload)
        nib += [c & 0xF, (c >> 4) & 0xF, (c >> 8) & 0xF, (c >> 12) & 0xF]
    n0, n1, n2 = L >> 4, L & 0xF, (cr << 1) | int(crc)
    chk = header_checksum(n0, n1, n2)
    head = [n0, n1, n2, chk >> 4, chk & 0xF]
    syms = []

    def block(nibs, sf_app, c, reduced):
        cws = [_HAM[c][d] for d in nibs]
        for v in interleave(cws, sf_app, 4 + c):
            g = _gray_inv(v)
            syms.append(((4 * g + 1) if reduced else (g + 1)) % N)
    first = head + nib[: sf - 7]
    rest = nib[sf - 7:]
    block(first + [0] * (sf - 2 - len(first)), sf - 2, 4, True)
    sf_app = sf - 2 if ldro else sf
    while rest:
        chunk, rest = rest[:sf_app], rest[sf_app:]
        block(chunk + [0] * (sf_app - len(chunk)), sf_app, cr, ldro)
    return syms


# ---- salve complète ---------------------------------------------------------------------------

def decode_burst(x, sf, bw, fr):
    """Symboles + décodage d'une salve déjà calée (x à fs = bw, IQ déjà remise à l'endroit)."""
    syms = read_symbols(x, sf, fr["t_data"], fr["ref_bin"], n=4096, frac=True)
    return decode_symbols(syms, sf, bw)


def scan(iq, sr, f_off, bws=BWS, sfs=SFS, max_bursts=50):
    """Toutes les salves LoRa d'un signal (sr, centré vers f_off) : segmentation par l'énergie dans
    ± 300 kHz, puis identify + décodage sur chaque segment. → liste de dicts (temps en s depuis le début)."""
    from fractions import Fraction
    fr_ = Fraction(1e6 / sr).limit_denominator(1000)
    n = np.arange(len(iq))
    y = iq * np.exp(-2j * np.pi * f_off / sr * n).astype(np.complex64)
    if sr != 1e6:
        y = resample_poly(y, fr_.numerator, fr_.denominator).astype(np.complex64)
    fs = 1e6
    # énergie dans ± 300 kHz par trames de 2 ms
    from scipy.signal import butter, sosfilt
    sos = butter(6, 300e3, fs=fs, output="sos")
    p = np.abs(sosfilt(sos, y)) ** 2
    fl = int(fs * 2e-3)
    k = len(p) // fl
    if k < 5:
        return []
    e = p[: k * fl].reshape(k, fl).mean(axis=1)
    noise = np.percentile(e, 5)
    act = e > noise * 2
    segs = []
    i = 0
    while i < k:
        if act[i]:
            j = i
            gap = 0
            while j < k and gap < 50:          # 100 ms de silence ferment le segment
                gap = 0 if act[j] else gap + 1
                j += 1
            segs.append((i, j - gap))
            i = j
        else:
            i += 1
    if not segs or sum(b - a for a, b in segs) > 0.8 * k:
        segs = [(0, k)]       # salve qui remplit presque toute la capture : un seul bloc
    out = []
    for a, b in segs:
        if (b - a) * fl / fs < 0.01:
            continue
        s0 = max(0, (a - 100) * fl)
        s1 = min(len(y), (b + 100) * fl)
        t_seg = s0 / fs
        while s1 - s0 > 0.01 * fs and len(out) < max_bursts:
            r = identify(y[s0:s1], fs, 0.0, bws=bws, sfs=sfs)
            if not r or "sync" not in r:
                break
            r["t_start_s"] += t_seg
            r["f_hz"] += f_off
            out.append(r)
            # suite du segment : après cette trame
            nxt = int((r["t_start_s"] + max(r.get("airtime_s", 0.05), 0.02)) * fs)
            if nxt <= s0:
                break
            s0 = nxt
            t_seg = s0 / fs
    return out


# ---- recherche dans une capture large bande ----------------------------------------------------

def find_candidates(x, sr, nfft=1024, avg=16, thr_db=2.0, smooth_hz=62.5e3, smooth_t=3):
    """Amas d'activité dans x : spectrogramme (≈ 4 ms par ligne à 4 MHz), bruit par bin (20e centile),
    lissage ≈ 62,5 kHz × 3 lignes, seuil +2 dB, puis composantes connexes en temps × fréquence
    (deux signaux à des moments différents ne fusionnent pas). → dict(f, width, t0, t1, peak_db)."""
    from scipy import ndimage
    nf = len(x) // (nfft * avg)
    if nf < 4:
        return []
    win = np.hanning(nfft).astype(np.float32)
    P = np.empty((nf, nfft), np.float32)
    for i in range(0, nf, 64):           # par morceaux pour limiter la mémoire
        j = min(nf, i + 64)
        seg = x[i * nfft * avg: j * nfft * avg].reshape((j - i) * avg, nfft)
        Q = np.abs(np.fft.fft(seg * win, axis=1)) ** 2
        P[i:j] = np.fft.fftshift(Q.reshape(j - i, avg, nfft).mean(axis=1), axes=1)
    sm = max(1, int(smooth_hz / (sr / nfft)))
    Ps = ndimage.uniform_filter(P, (smooth_t, sm), mode="nearest")
    noise = np.percentile(Ps, 20, axis=0)
    act = Ps > noise * 10 ** (thr_db / 10)
    act[:, :sm] = act[:, -sm:] = False
    act[:, nfft // 2 - 2: nfft // 2 + 3] = False      # raie DC
    # comble les petits trous (chirps lents : une ligne ne couvre qu'une partie de la bande)
    act = ndimage.binary_closing(act, structure=np.ones((5, 3), bool))
    lab, n = ndimage.label(act, structure=np.ones((3, 3), bool))
    frame_s = nfft * avg / sr
    df = sr / nfft
    out = []
    for k, sl in enumerate(ndimage.find_objects(lab), start=1):
        if sl is None:
            continue
        ts, fs_ = sl
        lo = (fs_.start - nfft // 2) * df + sm / 2 * df
        hi = (fs_.stop - 1 - nfft // 2) * df - sm / 2 * df
        if hi < lo:
            lo = hi = (lo + hi) / 2
        m = lab[sl] == k
        pk = float((P[sl] / noise[fs_])[m].max())
        out.append(dict(f=float((lo + hi) / 2), width=float(hi - lo), t0=ts.start * frame_s,
                        t1=ts.stop * frame_s, peak_db=round(10 * np.log10(pk), 1)))
    return out


def plausible(c):
    """Un amas peut-il être du LoRa ? (≥ 15 ms, ≤ 700 kHz, pas une porteuse étroite et forte)"""
    return (c["width"] <= 700e3 and c["t1"] - c["t0"] >= 0.015
            and not (c["width"] < 30e3 and c["peak_db"] >= 10))


def identify_candidate(x, sr, c, margin_s=None):
    """identify() sur la portion (temps, fréquence) d'un amas. Temps du résultat : depuis le début de x.
    Amas faible (< 10 dB) : seule une partie de la salve dépasse le seuil, d'où une marge plus grande
    et toutes les largeurs jusqu'à 250 kHz."""
    weak = c["peak_db"] < 10
    if margin_s is None:
        margin_s = 0.5 if weak else 0.15
    s0 = max(0, int((c["t0"] - margin_s) * sr))
    s1 = min(len(x), int((c["t1"] + margin_s) * sr))
    n = np.arange(s0, s1)
    y = x[s0:s1] * np.exp(-2j * np.pi * c["f"] / sr * n).astype(np.complex64)
    if sr > 1e6:
        from fractions import Fraction
        fr = Fraction(1e6 / sr).limit_denominator(1000)
        y = resample_poly(y, fr.numerator, fr.denominator).astype(np.complex64)
        fs = 1e6
    else:
        fs = sr
    wmax = max(c["width"] + 100e3, 250e3 if weak else 0)
    bws = [b for b in BWS if b <= wmax and b <= fs] or [62.5e3]
    r = identify(y, fs, 0.0, bws=bws)
    if not r or "sync" not in r:
        return None
    # Signal faible : l'amas ne couvre que le début de la salve, la fenêtre coupe la trame.
    # L'en-tête (valide) donne sa longueur, donc sa durée : on relit la fenêtre allongée d'autant.
    pk = r.get("packet") or {}
    if pk.get("truncated") and pk.get("header_ok") and s1 < len(x):
        N = 1 << r["sf"]
        n_sym = frame_symbols(pk["length"], pk["cr"], pk["has_crc"], r["sf"], pk["ldro"])
        dur = (r.get("n_preamble", 8) + 4.25 + n_sym) * N / r["bw"]
        s1b = min(len(x), s0 + int((r["t_start_s"] + dur + 0.1) * sr))
        if s1b > s1:
            n = np.arange(s0, s1b)
            y = x[s0:s1b] * np.exp(-2j * np.pi * c["f"] / sr * n).astype(np.complex64)
            if sr > 1e6:
                y = resample_poly(y, fr.numerator, fr.denominator).astype(np.complex64)
            r2 = identify(y, fs, 0.0, bws=[r["bw"]], sfs=(r["sf"],))
            if r2 and "sync" in r2 and not (r2.get("packet") or {}).get("truncated"):
                r = r2
    r["t_start_s"] += s0 / sr
    r["f_hz"] += c["f"]
    return r
