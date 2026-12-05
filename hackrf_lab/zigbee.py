"""Décodeur Zigbee / IEEE 802.15.4 (couche physique O-QPSK 2,4 GHz).

Rappels de la norme (IEEE 802.15.4, PHY O-QPSK 2450 MHz) :
- 250 kbit/s ; chaque groupe de 4 bits (« symbole ») devient une suite de 32 chips ;
- 2 Mchip/s ; chips pairs sur I, chips impairs sur Q (décalé d'un demi-symbole de chip),
  impulsions en demi-sinus → le signal est équivalent à du MSK : la fréquence instantanée
  vaut ±500 kHz pendant chaque chip ;
- trame : préambule (4 octets 0x00 = 8 symboles « 0 »), SFD 0xA7, PHR (longueur, 7 bits),
  PSDU (en-tête MAC + données + FCS CRC-16) ; octets émis poids faible en premier.

Méthode : on isole le canal par FFT, directement à 4 échantillons par chip (8 Méch/s), on calcule
la fréquence instantanée, on se cale sur le préambule par corrélation, puis on compare chaque
bloc de 32 chips aux 16 suites possibles (« désétalement »).
"""
import numpy as np
from scipy import fft as sfft
from scipy import signal

CHIP_RATE = 2e6
SPC = 4                    # échantillons par chip
FS = CHIP_RATE * SPC       # 8 Méch/s
SPS = 32 * SPC             # échantillons par symbole

# Table 73 de la norme : suites de chips c0…c31 des symboles 0 à 15
CHIPS = [
    "11011001110000110101001000101110", "11101101100111000011010100100010",
    "00101110110110011100001101010010", "00100010111011011001110000110101",
    "01010010001011101101100111000011", "00110101001000101110110110011100",
    "11000011010100100010111011011001", "10011100001101010010001011101101",
    "10001100100101100000011101111011", "10111000110010010110000001110111",
    "01111011100011001001011000000111", "01110111101110001100100101100000",
    "00000111011110111000110010010110", "01100000011101111011100011001001",
    "10010110000001110111101110001100", "11001001011000000111011110111000",
]
CHIP_ARR = np.array([[int(c) for c in s] for s in CHIPS], np.int8)


def channel_freq(n):
    """Fréquence centrale du canal Zigbee n (11 à 26), en Hz."""
    return 2405e6 + 5e6 * (n - 11)


def channel_of(f):
    n = int(round((f - 2405e6) / 5e6)) + 11
    return n if 11 <= n <= 26 and abs(f - channel_freq(n)) < 1.5e6 else None


# ------------------------------------------------------------------ modulation (référence et tests)
def modulate_symbols(symbols, spc=SPC):
    """O-QPSK demi-sinus conforme à la norme, à spc échantillons par chip."""
    chips = CHIP_ARR[np.asarray(symbols, int)].reshape(-1).astype(float) * 2 - 1
    n = len(chips)
    half = np.sin(np.pi * (np.arange(2 * spc) + 0.5) / (2 * spc))
    i = np.zeros(n * spc + 2 * spc)
    q = np.zeros_like(i)
    for k in range(n):
        start = k * spc
        (i if k % 2 == 0 else q)[start : start + 2 * spc] += chips[k] * half
    return (i + 1j * q).astype(np.complex64)


def bytes_to_symbols(data):
    out = []
    for b in data:
        out += [b & 0x0F, b >> 4]
    return out


def ppdu(psdu):
    return bytes(4) + bytes([0xA7, len(psdu)]) + bytes(psdu)


def crc16_kermit(data):
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc


def with_fcs(mpdu_wo_fcs):
    c = crc16_kermit(mpdu_wo_fcs)
    return bytes(mpdu_wo_fcs) + bytes([c & 0xFF, c >> 8])


def _discriminator(y):
    return np.angle(y[1:] * np.conj(y[:-1])) * FS / (2 * np.pi)


def _msk_references():
    """Signe attendu de la fréquence instantanée pour chaque chip de chaque symbole.

    Obtenu en modulant chaque symbole (entouré de symboles 0) puis en le démodulant avec
    le même discriminateur que pour le signal reçu : aucune convention à deviner.
    """
    refs = np.zeros((16, 32))
    for s in range(16):
        d = _discriminator(modulate_symbols([0, s, 0]))
        base = SPS  # début du symbole du milieu
        idx = base + SPC * np.arange(32) + SPC // 2 - 1
        refs[s] = np.sign(d[idx])
    return refs


REFS = _msk_references()
REFS_BODY = REFS[:, 1:]  # le 1er chip dépend du symbole précédent : on l'ignore


# ------------------------------------------------------------------ décodage
def _bursts(y, min_us=300):
    """Zones où le canal est occupé (méthode d'Otsu sur la puissance lissée)."""
    p = np.convolve(np.abs(y) ** 2, np.ones(SPS) / SPS, mode="same")  # lissage sur 1 symbole (16 µs)
    l = 10 * np.log10(p + 1e-12)
    hist, edges = np.histogram(l, bins=200)
    c = (edges[:-1] + edges[1:]) / 2
    w = np.cumsum(hist).astype(float)
    m = np.cumsum(hist * c)
    with np.errstate(divide="ignore", invalid="ignore"):
        bc = (m[-1] * w / w[-1] - m) ** 2 / (w * (w[-1] - w))
    bc[~np.isfinite(bc)] = 0
    t = c[int(np.argmax(bc))]
    lo, hi = l[l <= t].mean(), l[l > t].mean() if (l > t).any() else t
    if hi - lo < 3:  # pas de contraste : rien d'exploitable
        return [], float(hi - lo)
    act = l > t
    # on comble les trous < 50 µs (fragmentation d'une même trame quand le signal est faible)
    gap = int(50e-6 * FS)
    on = np.flatnonzero(act)
    if len(on):
        jumps = np.flatnonzero(np.diff(on) > 1)
        for j in jumps:
            if on[j + 1] - on[j] <= gap:
                act[on[j] : on[j + 1]] = True
    idx = np.flatnonzero(np.diff(act.astype(np.int8))) + 1
    edges_ = np.concatenate(([0], idx, [len(act)]))
    out = []
    for a, b in zip(edges_[:-1], edges_[1:]):
        if act[a] and (b - a) >= min_us * 1e-6 * FS:
            out.append((max(0, a - int(20e-6 * FS)), min(len(y), b + int(20e-6 * FS))))
    return out, float(hi - lo)


def _decode_symbol(d, base):
    """Compare 32 chips (à partir de l'échantillon base) aux 16 suites ; renvoie (symbole, score)."""
    idx = base + SPC * np.arange(1, 32)
    if idx[-1] >= len(d):
        return None, 0.0
    v = d[idx]
    norm = np.sum(np.abs(v)) + 1e-9
    scores = REFS_BODY @ v / norm
    s = int(np.argmax(scores))
    return s, float(scores[s])


def _decode_burst(d):
    """Décode une salve (fréquence instantanée, déjà recentrée). Renvoie un dict ou None."""
    # 1) calage sur le préambule : corrélation avec 4 symboles « 0 » consécutifs (128 chips).
    #    (un seul symbole ne suffit pas : en fréquence, le symbole 8 est l'opposé exact du 0,
    #    et la recherche de polarité confondrait le préambule avec des données « 88 »)
    ref = np.repeat(np.tile(REFS[0], 4), SPC)
    search = d[: min(len(d), 16 * SPS)]
    if len(search) < len(ref) + SPS:
        return None
    sgn = np.sign(search)
    corr = np.correlate(sgn, ref, mode="valid") / len(ref)
    best = []
    for pol in (1, -1):
        c = pol * corr
        top = c.max()
        k = int(np.flatnonzero(c >= max(0.5, top - 0.05))[0]) if top >= 0.5 else int(np.argmax(c))
        best.append((float(c[k]), pol, k))
    score, pol, k0 = max(best)
    if score < 0.5:
        return None
    d = d * pol  # k0 = indice (dans d) du début du chip 0 d'un symbole du préambule
    # 2) symboles successifs avec petit suivi du rythme (±1 échantillon par symbole)
    syms, scores, pos = [], [], k0
    sfd_at = None
    n_max = 8 + 2 + 2 + 2 * 127 + 4
    for j in range(n_max):
        cand = []
        for delta in (-1, 0, 1):
            s, sc = _decode_symbol(d, pos + delta + SPC // 2 - 1)
            if s is not None:
                cand.append((sc, s, delta))
        if not cand:
            break
        sc, s, delta = max(cand)
        pos += delta
        syms.append(s)
        scores.append(sc)
        pos += SPS
        if sfd_at is None:
            if len(syms) >= 3 and syms[-2:] == [7, 10] and syms[-3] == 0:
                sfd_at = len(syms)
            elif len(syms) > 20:
                return dict(error="SFD introuvable", preamble_score=round(score, 2))
        elif len(syms) == sfd_at + 2:
            length = (syms[sfd_at] | (syms[sfd_at + 1] << 4)) & 0x7F
            n_total = sfd_at + 2 + 2 * length
        if sfd_at is not None and len(syms) >= sfd_at + 2 and len(syms) >= n_total:
            break
    if sfd_at is None or len(syms) < sfd_at + 2:
        return dict(error="trame trop courte", preamble_score=round(score, 2))
    length = (syms[sfd_at] | (syms[sfd_at + 1] << 4)) & 0x7F
    body = syms[sfd_at + 2 :]
    nbytes = min(length, len(body) // 2)
    psdu = bytes(body[2 * i] | (body[2 * i + 1] << 4) for i in range(nbytes))
    return dict(length=length, psdu=psdu, complete=nbytes == length,
                preamble_score=round(score, 2),
                quality=round(float(np.mean(scores[sfd_at:])), 2) if scores[sfd_at:] else 0.0,
                min_quality=round(float(np.min(scores[sfd_at:])), 2) if scores[sfd_at:] else 0.0)


# ------------------------------------------------------------------ interprétation
FRAME_TYPES = {0: "Balise (beacon)", 1: "Données", 2: "Accusé de réception (ACK)", 3: "Commande MAC"}
MAC_CMDS = {1: "Demande d'association", 2: "Réponse d'association", 3: "Notification de dissociation",
            4: "Demande de données (poll)", 5: "Conflit d'identifiant PAN", 6: "Notification orphelin",
            7: "Demande de balise", 8: "Réalignement coordinateur"}


def _addr(b, mode):
    if mode == 2:
        return f"0x{int.from_bytes(b, 'little'):04X}"
    return ":".join(f"{x:02X}" for x in reversed(b))


def parse_mac(psdu):
    out = {}
    if len(psdu) < 3:
        return dict(error="trop court")
    fc = psdu[0] | psdu[1] << 8
    ftype = fc & 7
    sec, pend, ackreq, panc = bool(fc & 8), bool(fc & 16), bool(fc & 32), bool(fc & 64)
    dmode, ver, smode = (fc >> 10) & 3, (fc >> 12) & 3, (fc >> 14) & 3
    out.update(type=FRAME_TYPES.get(ftype, f"réservé ({ftype})"), type_code=ftype, seq=psdu[2],
               security=sec, frame_pending=pend, ack_request=ackreq, version=ver)
    i = 3
    try:
        if dmode:
            out["dst_pan"] = f"0x{int.from_bytes(psdu[i:i+2], 'little'):04X}"
            i += 2
            n = 2 if dmode == 2 else 8
            out["dst"] = _addr(psdu[i : i + n], dmode)
            i += n
        if smode:
            if not panc or not dmode:
                out["src_pan"] = f"0x{int.from_bytes(psdu[i:i+2], 'little'):04X}"
                i += 2
            n = 2 if smode == 2 else 8
            out["src"] = _addr(psdu[i : i + n], smode)
            i += n
    except Exception:
        out["error"] = "en-tête tronqué"
    payload = psdu[i:-2]
    out["payload_len"] = len(payload)
    if ftype == 3 and payload:
        out["mac_command"] = MAC_CMDS.get(payload[0], f"0x{payload[0]:02X}")
    if ftype == 1 and payload and not sec and 0x60 <= payload[0] <= 0x7F:
        # en-tête 6LoWPAN IPHC (IPv6 compressé) : Thread / Matter, pas Zigbee
        out["sixlowpan"] = True
        out["protocol"] = "Thread / 6LoWPAN (IPv6)" + (" — MLE" if b"\x4d\x4c" in payload[:12] else "")
    elif ftype == 1 and len(payload) >= 8 and not sec and ((payload[0] | payload[1] << 8) >> 2) & 0xF in (1, 2, 3):
        nfc = payload[0] | payload[1] << 8
        out["nwk"] = dict(
            type={0: "données", 1: "commande NWK", 3: "inter-PAN"}.get(nfc & 3, str(nfc & 3)),
            version=(nfc >> 2) & 0xF,
            securise=bool(nfc & 0x0200),
            dst=f"0x{int.from_bytes(payload[2:4], 'little'):04X}",
            src=f"0x{int.from_bytes(payload[4:6], 'little'):04X}",
            radius=payload[6], seq=payload[7],
        )
    out["payload_hex"] = payload.hex(" ")
    return out


class Channelizer:
    """Isole les canaux d'un bloc par FFT : une seule FFT du bloc, puis pour chaque canal les raies à ±FS/2
    autour de sa fréquence, un passe-bas à bords doux (plat jusqu'à 1,1 MHz, moitié à 1,4 MHz, nul au-delà
    de 1,7 MHz) et une FFT inverse de taille réduite, qui donne directement le canal à FS (8 Méch/s).
    Remplace translation + passe-bas d'ordre 8 + rééchantillonnage, qui coûtaient ~5 fois plus par canal."""

    F_PASS, F_STOP = 1.1e6, 1.7e6

    def __init__(self, x, sr):
        self.sr, self.n = float(sr), len(x)
        self.L = sfft.next_fast_len(max(1, len(x)))
        self.X = sfft.fft(np.asarray(x, np.complex64), n=self.L, workers=-1)
        self.nb = int(round(self.L * FS / self.sr))
        j = sfft.fftfreq(self.nb, 1 / self.nb).astype(np.int64)       # indices signés des raies de sortie
        f = np.abs(j) * (self.sr / self.L)                             # Hz
        mask = np.clip((self.F_STOP - f) / (self.F_STOP - self.F_PASS), 0, 1)
        self.mask = (0.5 - 0.5 * np.cos(np.pi * mask)).astype(np.float32)
        if self.nb > self.L:                                           # sr < FS : pas de raies au-delà de ±sr/2
            self.mask[np.abs(j) >= self.L // 2] = 0
        self.j = j

    def channel(self, offset_hz):
        sh = int(round(offset_hz * self.L / self.sr))                  # reste < sr/(2L) Hz : négligeable
        Y = self.X[(sh + self.j) % self.L] * self.mask
        y = sfft.ifft(Y, workers=-1, overwrite_x=True)
        y *= np.float32(self.nb / self.L)
        return y[:int(self.n * FS / self.sr)].astype(np.complex64, copy=False)


def decode(x, sr, offset_hz, t0_s=0.0, chan=None):
    """Décode toutes les trames d'un canal Zigbee.

    x : IQ complexe à sr éch/s ; offset_hz : position du canal par rapport au centre de x.
    chan : Channelizer déjà calculé sur x (plusieurs canaux d'un même bloc : une seule FFT).
    """
    y = (chan or Channelizer(x, sr)).channel(offset_hz)
    bursts, contrast = _bursts(y)
    frames, n_fail = [], 0
    for a, b in bursts:
        seg = y[a:b]
        d = _discriminator(seg)
        p = np.abs(seg[1:]) ** 2
        act = p > np.percentile(p, 30)
        cfo = float(np.median(d[act])) if act.any() else 0.0
        # écrêtage des « clics » du discriminateur (signal faible) puis moyenne sur la durée d'un chip
        dc = np.clip(d - cfo, -1.2e6, 1.2e6)
        dc = np.convolve(dc, np.ones(SPC - 1) / (SPC - 1), mode="same")
        r = _decode_burst(dc)
        if r is None or "error" in r:
            n_fail += 1
            continue
        psdu = r["psdu"]
        fcs_ok = r["complete"] and len(psdu) >= 2 and crc16_kermit(psdu[:-2]) == (psdu[-2] | psdu[-1] << 8)
        frames.append(dict(
            t_ms=round((t0_s + a / FS) * 1e3, 3), dur_us=round((b - a) / FS * 1e6),
            cfo_khz=round(cfo / 1e3, 1), length=r["length"], fcs_ok=bool(fcs_ok),
            quality=r["quality"], min_quality=r["min_quality"], preamble_score=r["preamble_score"],
            psdu_hex=psdu.hex(" "), mac=parse_mac(psdu) if len(psdu) >= 3 else None,
        ))
    return dict(bursts=len(bursts), frames=frames, failed=n_fail, contrast_db=round(contrast, 1))
