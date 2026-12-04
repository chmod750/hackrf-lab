"""Décodeur ADS-B / Mode S (1090 MHz).

Les avions (transpondeurs Mode S) émettent des impulsions modulées en position (PPM) :
- préambule de 8 µs : impulsions de 0,5 µs à 0 ; 1,0 ; 3,5 et 4,5 µs ;
- puis 56 ou 112 bits à 1 Mbit/s : un « 1 » = impulsion dans la 1re moitié de la microseconde,
  un « 0 » = dans la 2de moitié ;
- les 24 derniers bits sont une parité (CRC-24, polynôme 0x1FFF409). En ADS-B (DF17/18) le CRC doit
  donner 0 ; dans les réponses radar (DF4/5/20/21) il vaut l'adresse de l'avion (« adresse/parité »).

Les messages ADS-B (DF17) contiennent : identification (indicatif), position (codage CPR), altitude,
vitesse, état d'urgence…
"""
import math

import numpy as np
from scipy.ndimage import maximum_filter1d

from .dsp import Channel

FREQ = 1090e6
POLY = 0x1FFF409

DF_NAMES = {
    0: "Air-air court (ACAS)", 4: "Réponse altitude", 5: "Réponse identité", 11: "Appel général",
    16: "Air-air long (ACAS)", 17: "ADS-B", 18: "ADS-B (non transpondeur / TIS-B)",
    20: "Comm-B altitude", 21: "Comm-B identité",
}
CHARSET = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"
CATEGORIES = {  # (TC, CA) -> catégorie d'émetteur
    (4, 1): "léger", (4, 2): "petit", (4, 3): "gros porteur", (4, 4): "fort sillage (B757)", (4, 5): "lourd",
    (4, 6): "haute performance", (4, 7): "hélicoptère", (3, 1): "planeur", (3, 2): "plus léger que l'air",
    (3, 3): "parachutiste", (3, 4): "ULM", (3, 6): "drone", (3, 7): "véhicule spatial",
    (2, 1): "véhicule d'urgence au sol", (2, 3): "véhicule de service au sol", (2, 4): "obstacle",
}
EMERGENCY = {1: "urgence générale", 2: "urgence médicale", 3: "panne de carburant", 4: "panne radio",
             5: "intervention illicite", 6: "avion en carburant minimal", 7: "réservé"}


# ---------------------------------------------------------------- CRC-24
def _make_table():
    t = []
    for b in range(256):
        c = b << 16
        for _ in range(8):
            c <<= 1
            if c & 0x1000000:
                c ^= POLY
        t.append(c & 0xFFFFFF)
    return t


_TABLE = _make_table()


def crc24(data: bytes) -> int:
    c = 0
    for b in data:
        c = ((c << 8) & 0xFFFFFF) ^ _TABLE[((c >> 16) ^ b) & 0xFF]
    return c


def residual(msg: bytes) -> int:
    """CRC des données XOR parité reçue : 0 pour un message ADS-B intact, l'adresse pour DF4/5/20/21."""
    return crc24(msg[:-3]) ^ int.from_bytes(msg[-3:], "big")


def with_crc(body: bytes, overlay=0) -> bytes:
    """Ajoute la parité (pour les tests) ; overlay = adresse pour l'adresse/parité."""
    return body + (crc24(body) ^ overlay).to_bytes(3, "big")


def _syndromes(nbits):
    out = {}
    for i in range(5, nbits):  # on ne corrige jamais le champ DF (bits 0-4)
        m = bytearray(nbits // 8)
        m[i // 8] = 0x80 >> (i % 8)
        out[residual(bytes(m))] = i
    return out


SYN112 = _syndromes(112)
SYN56 = _syndromes(56)


# ---------------------------------------------------------------- démodulation
def _bits_to_bytes(bits):
    return np.packbits(bits.astype(np.uint8)).tobytes()


class _Integ:
    """Moyenne de l'amplitude entre deux instants quelconques (somme cumulée interpolée)."""

    def __init__(self, m):
        self.C = np.concatenate(([0.0], np.cumsum(m, dtype=np.float64)))
        self.n = len(m)

    def at(self, x):
        x = np.clip(x, 0, self.n - 1e-9)
        i = x.astype(np.int64)
        f = x - i
        return self.C[i] + f * (self.C[i + 1] - self.C[i])

    def mean(self, p, a, b, sps):
        if isinstance(p, np.ndarray) and p.dtype.kind == "i" and np.isscalar(a):
            ia, ib = a * sps, b * sps
            if ia == int(ia) and ib == int(ib):  # grille entière (2, 4, 8, 10 MHz) : lecture directe, sans interpolation
                hi = np.minimum(p + int(ib), self.n)
                return (self.C[hi] - self.C[np.minimum(p + int(ia), self.n)]) / (ib - ia)
        return (self.at(p + b * sps) - self.at(p + a * sps)) / ((b - a) * sps)


PULSES = [(0.0, 0.5), (1.0, 1.5), (3.5, 4.0), (4.5, 5.0)]
QUIET = [(0.5, 1.0), (1.5, 3.5), (5.0, 8.0)]
DELTAS_US = [0.0, -0.1, 0.1, -0.2, 0.2]


def demod_block(y, rate, t0_s=0.0, valid=None, lo=0):
    """Cherche les préambules et démodule les messages d'un bloc complexe (déjà centré sur 1090 MHz).

    Un message ne peut COMMENCER qu'entre les échantillons lo et valid (avant : régime transitoire du filtre ;
    après : recouvrement avec le bloc suivant).
    Renvoie (messages bruts, nombre de préambules candidats).
    """
    sps = rate / 1e6
    m = np.abs(y).astype(np.float32)
    n_end = len(m) - int(np.ceil(121 * sps)) - 2
    if valid is not None:
        n_end = min(n_end, valid)
    if n_end <= lo:
        return [], 0
    I = _Integ(m)
    p = np.arange(lo, n_end, dtype=np.int64)
    pul = np.array([I.mean(p, a, b, sps) for a, b in PULSES])
    pmin = pul.min(axis=0)
    qsum = sum(I.mean(p, a, b, sps) * (b - a) for a, b in QUIET)
    qmean = qsum / sum(b - a for a, b in QUIET)
    noise = float(np.median(m)) + 1e-9
    score = pmin / (qmean + noise * 0.1)
    ok = (score > 2.0) & (pmin > 2.5 * noise)
    score = np.where(ok, score, 0)
    # un seul candidat par préambule : maximum local sur ± 1 µs
    w = max(3, int(2 * sps) | 1)
    peaks = np.flatnonzero(ok & (score >= maximum_filter1d(score, w)))
    ip = peaks + lo  # indices dans y
    out, last_end, n_cand = [], -1, 0
    kk = np.arange(112, dtype=np.float64)
    for j, i in zip(peaks, ip):
        if i < last_end:
            continue
        n_cand += 1
        best = None
        for d in DELTAS_US:
            p0 = i + d * sps
            a = I.mean(p0, 8 + kk, 8.5 + kk, sps)
            b = I.mean(p0, 8.5 + kk, 9 + kk, sps)
            bits = (a > b).astype(np.uint8)
            df = int(bits[0]) << 4 | int(bits[1]) << 3 | int(bits[2]) << 2 | int(bits[3]) << 1 | int(bits[4])
            nb = 112 if df >= 16 else 56
            msg = _bits_to_bytes(bits[:nb])
            res = residual(msg)
            conf = np.abs(a[:nb] - b[:nb]) / (a[:nb] + b[:nb] + 1e-9)
            cand = dict(msg=msg, df=df, res=res, nb=nb, conf=float(conf.mean()),
                        weak=int((conf < 0.15).sum()), p=p0, amp=float(pmin[j]))
            if best is None or _rank(cand) > _rank(best):
                best = cand
            if res == 0 or (df == 11 and res & ~0x7F == 0):
                break
        best["t_s"] = t0_s + best["p"] / rate
        best["rssi_db"] = round(20 * np.log10(best["amp"] + 1e-9), 1)
        best["noise_db"] = round(20 * np.log10(noise), 1)
        out.append(best)
        if best["res"] == 0 or best["df"] in (17, 18) and best["res"] in SYN112:
            last_end = i + int((8 + best["nb"]) * sps)
    return out, n_cand


def _rank(c):
    good = c["res"] == 0 or (c["df"] == 11 and c["res"] & ~0x7F == 0)
    return (good, c["conf"])


# ---------------------------------------------------------------- décodage des champs
def _get(msg, start, n):
    """Bits [start, start+n) du message (0 = 1er bit)."""
    v = int.from_bytes(msg, "big")
    total = len(msg) * 8
    return (v >> (total - start - n)) & ((1 << n) - 1)


def alt12(a):
    """Altitude d'un message ADS-B de position (12 bits)."""
    if a == 0:
        return None
    if a & 0x10:  # bit Q : pas de 25 ft
        n = ((a & 0xFE0) >> 1) | (a & 0xF)
        return n * 25 - 1000
    return None  # code Gillham (rare en ADS-B) : non décodé


def alt13(a):
    """Altitude d'une réponse radar (champ AC, 13 bits)."""
    if a == 0 or a & 0x40:  # 0 = inconnue ; bit M = mètres (rare)
        return None
    if a & 0x10:
        n = ((a & 0x1F80) >> 2) | ((a & 0x20) >> 1) | (a & 0xF)
        return n * 25 - 1000
    return None


def squawk(id13):
    """Code transpondeur (4 chiffres octaux) à partir du champ identité (13 bits, ordre C1 A1 C2 A2 C4 A4 X B1 D1 B2 D2 B4 D4)."""
    b = lambda k: (id13 >> k) & 1  # noqa: E731
    a = b(7) * 4 + b(9) * 2 + b(11)
    bb = b(1) * 4 + b(3) * 2 + b(5)
    c = b(8) * 4 + b(10) * 2 + b(12)
    d = b(0) * 4 + b(2) * 2 + b(4)
    return f"{a}{bb}{c}{d}"


def callsign(v48):
    s = "".join(CHARSET[(v48 >> (42 - 6 * k)) & 0x3F] for k in range(8))
    return s.strip()


def nl(lat):
    """Nombre de zones de longitude (CPR) à une latitude donnée."""
    if abs(lat) >= 87:
        return 2 if abs(lat) < 87.0000001 else 1
    if lat == 0:
        return 59
    a = 1 - math.cos(math.pi / 30)
    b = math.cos(math.pi / 180 * abs(lat)) ** 2
    return int(math.floor(2 * math.pi / math.acos(1 - a / b)))


def cpr_global(even, odd, newest_odd):
    """Position à partir d'une paire de messages pair/impair (lat_cpr, lon_cpr normalisés dans [0, 1[)."""
    latE, lonE = even
    latO, lonO = odd
    j = math.floor(59 * latE - 60 * latO + 0.5)
    la_e = 360 / 60 * ((j % 60) + latE)
    la_o = 360 / 59 * ((j % 59) + latO)
    if la_e >= 270:
        la_e -= 360
    if la_o >= 270:
        la_o -= 360
    if nl(la_e) != nl(la_o):
        return None  # les deux messages sont de part et d'autre d'une limite de zone
    lat = la_o if newest_odd else la_e
    n = nl(lat)
    m = math.floor(lonE * (n - 1) - lonO * n + 0.5)
    if newest_odd:
        ni = max(n - 1, 1)
        lon = 360 / ni * ((m % ni) + lonO)
    else:
        ni = max(n, 1)
        lon = 360 / ni * ((m % ni) + lonE)
    if lon >= 180:
        lon -= 360
    return lat, lon


def cpr_local(cpr, odd, ref):
    """Position d'un seul message, à partir d'une position de référence proche (< 300 km)."""
    lat_c, lon_c = cpr
    lat_r, lon_r = ref
    dlat = 360 / (59 if odd else 60)
    j = math.floor(lat_r / dlat) + math.floor(0.5 + (lat_r % dlat) / dlat - lat_c)
    lat = dlat * (j + lat_c)
    dlon = 360 / max(nl(lat) - (1 if odd else 0), 1)
    m = math.floor(lon_r / dlon) + math.floor(0.5 + (lon_r % dlon) / dlon - lon_c)
    lon = dlon * (m + lon_c)
    return lat, lon


def parse(msg):
    """Champs d'un message Mode S intact. Renvoie un dict (df, icao, type, texte, et champs décodés)."""
    df = _get(msg, 0, 5)
    out = dict(df=df, df_name=DF_NAMES.get(df, f"DF{df}"))
    if df in (17, 18):
        out["icao"] = f"{_get(msg, 8, 24):06X}"
        tc = _get(msg, 32, 5)
        out["tc"] = tc
        me = _get(msg, 32, 56)
        if 1 <= tc <= 4:
            ca = (me >> 48) & 7
            out["callsign"] = callsign(me & ((1 << 48) - 1))
            out["category"] = CATEGORIES.get((tc, ca))
            out["type"] = "Identification"
            out["text"] = f"Indicatif {out['callsign']}" + (f" ({out['category']})" if out["category"] else "")
        elif 9 <= tc <= 18 or 20 <= tc <= 22:
            a = (me >> 36) & 0xFFF
            if tc <= 18:
                out["alt_ft"] = alt12(a)
            else:  # hauteur GNSS, en mètres
                out["alt_ft"] = round(a * 3.28084) if a else None
            out["cpr_odd"] = bool((me >> 34) & 1)
            out["cpr"] = (((me >> 17) & 0x1FFFF) / 131072, (me & 0x1FFFF) / 131072)
            out["type"] = "Position en vol"
            alt = f"{out['alt_ft']:,} ft".replace(",", " ") if out["alt_ft"] is not None else "altitude inconnue"
            out["text"] = f"{alt}{' (GNSS)' if tc >= 20 else ''}, trame CPR {'impaire' if out['cpr_odd'] else 'paire'}"
        elif 5 <= tc <= 8:
            out["type"] = "Position au sol"
            out["on_ground"] = True
            out["text"] = "Avion au sol (position non décodée)"
        elif tc == 19:
            st = (me >> 48) & 7
            vr_raw = (me >> 10) & 0x1FF
            if vr_raw:
                out["vrate_fpm"] = (vr_raw - 1) * 64 * (-1 if (me >> 19) & 1 else 1)
            if st in (1, 2):
                k = 4 if st == 2 else 1
                vew, vns = (me >> 32) & 0x3FF, (me >> 21) & 0x3FF
                if vew and vns:
                    vx = (vew - 1) * k * (-1 if (me >> 42) & 1 else 1)
                    vy = (vns - 1) * k * (-1 if (me >> 31) & 1 else 1)
                    out["speed_kt"] = round(math.hypot(vx, vy), 1)
                    out["track_deg"] = round(math.degrees(math.atan2(vx, vy)) % 360, 1)
                out["type"] = "Vitesse sol"
            elif st in (3, 4):
                k = 4 if st == 4 else 1
                if (me >> 42) & 1:
                    out["heading_deg"] = round(((me >> 32) & 0x3FF) * 360 / 1024, 1)
                v = (me >> 21) & 0x3FF
                if v:
                    out["airspeed_kt"] = (v - 1) * k
                    out["airspeed_type"] = "TAS" if (me >> 31) & 1 else "IAS"
                out["type"] = "Vitesse air"
            else:
                out["type"] = "Vitesse"
            parts = []
            if "speed_kt" in out:
                parts.append(f"{out['speed_kt']:.0f} kt, route {out['track_deg']:.0f}°")
            if "airspeed_kt" in out:
                parts.append(f"{out['airspeed_type']} {out['airspeed_kt']} kt")
            if "heading_deg" in out:
                parts.append(f"cap {out['heading_deg']:.0f}°")
            if "vrate_fpm" in out:
                parts.append(f"{out['vrate_fpm']:+d} ft/min")
            out["text"] = ", ".join(parts) or "vitesse inconnue"
        elif tc == 28:
            st = (me >> 48) & 7
            out["type"] = "État de l'avion"
            if st == 1:
                e = (me >> 45) & 7
                out["squawk"] = squawk((me >> 32) & 0x1FFF)
                out["emergency"] = EMERGENCY.get(e)
                out["text"] = f"Squawk {out['squawk']}" + (f", ⚠ {out['emergency']}" if out["emergency"] else ", pas d'urgence")
            else:
                out["text"] = "Avis de résolution ACAS" if st == 2 else f"sous-type {st}"
        elif tc == 29:
            out["type"] = "État cible (pilote automatique)"
            out["text"] = "Altitude et cap sélectionnés"
        elif tc == 31:
            out["type"] = "État opérationnel"
            out["adsb_version"] = (me >> 13) & 7
            out["text"] = f"Version ADS-B {out['adsb_version']}"
        else:
            out["type"] = f"Type {tc}"
            out["text"] = ""
    elif df == 11:
        out["icao"] = f"{_get(msg, 8, 24):06X}"
        out["type"] = "Appel général"
        out["iid"] = residual(msg) & 0x7F
        out["text"] = "Réponse à l'appel général d'un radar" + (f" (code interrogateur {out['iid']})" if out["iid"] else "")
    elif df in (0, 4, 16, 20):
        out["alt_ft"] = alt13(_get(msg, 19, 13))
        out["type"] = DF_NAMES[df]
        out["text"] = f"Altitude {out['alt_ft']:,} ft".replace(",", " ") if out["alt_ft"] is not None else "Altitude inconnue"
    elif df in (5, 21):
        out["squawk"] = squawk(_get(msg, 19, 13))
        out["type"] = DF_NAMES[df]
        out["text"] = f"Squawk {out['squawk']}"
    if df in (20, 21) and _get(msg, 32, 8) == 0x20:  # Comm-B, registre BDS 2,0 : indicatif
        out["callsign"] = callsign(_get(msg, 40, 48))
        out["text"] += f", indicatif {out['callsign']}"
    if df in (0, 4, 5, 16, 20, 21):
        out["icao"] = f"{residual(msg):06X}"  # adresse/parité
    return out


# ---------------------------------------------------------------- validation et regroupement
def _flip(msg, i):
    m = bytearray(msg)
    m[i // 8] ^= 0x80 >> (i % 8)
    return bytes(m)


def validate(raw):
    """Garde les messages dont la parité est cohérente (avec correction d'un bit). Renvoie la liste triée.

    - DF17/18 (ADS-B) : CRC nul, ou nul après correction d'un bit.
    - DF11 (appel général) : les 7 bits bas de la parité portent le code de l'interrogateur (II/SI, non nul en
      Europe : chaque radar a le sien) ; seuls 17 bits sont vérifiables, on exige donc que l'adresse revienne
      au moins deux fois, ou qu'elle soit déjà connue par l'ADS-B.
    - DF0/4/5/16/20/21 : la parité vaut l'adresse ; acceptés seulement pour une adresse déjà connue.
    """
    known, good, rest = set(), [], []
    raw = sorted(raw, key=lambda r: r["t_s"])
    df11 = {}
    for r in raw:
        df, res = r["df"], r["res"]
        if df in (17, 18) and res == 0:
            good.append(dict(r, corrected=False))
        elif df in (17, 18) and res in SYN112:
            good.append(dict(r, msg=_flip(r["msg"], SYN112[res]), res=0, corrected=True))
        elif df == 11 and res & ~0x7F == 0:
            df11.setdefault(_get(r["msg"], 8, 24), []).append(r)
            continue
        else:
            rest.append(r)
            continue
        known.add(_get(good[-1]["msg"], 8, 24))
    for icao, lst in df11.items():
        if len(lst) >= 2 or icao in known or any(r["res"] == 0 for r in lst):
            known.add(icao)
            good += [dict(r, corrected=False) for r in lst]
        else:
            rest += lst
    for r in rest:  # adresse/parité, et appels généraux à un bit près, pour une adresse connue
        df, res, nb = r["df"], r["res"], r["nb"]
        if df in (0, 4, 5, 16, 20, 21) and res in known:
            good.append(dict(r, corrected=False))
            continue
        if df not in (0, 4, 5, 11, 16, 20, 21):
            continue
        syn = SYN112 if nb == 112 else SYN56
        for s_, i in syn.items():
            m = _flip(r["msg"], i)
            if df == 11:
                if (res ^ s_) & ~0x7F == 0 and _get(m, 8, 24) in known:
                    good.append(dict(r, msg=m, res=res ^ s_, corrected=True))
                    break
            elif res ^ s_ in known:
                good.append(dict(r, msg=m, res=res ^ s_, corrected=True))
                break
    good.sort(key=lambda r: r["t_s"])
    return good


def track(messages):
    """Regroupe les messages par avion et calcule les positions (CPR pair/impair, puis local)."""
    planes = {}
    for m in messages:
        f = m["fields"]
        a = planes.setdefault(f["icao"], dict(icao=f["icao"], n=0, first_s=m["t_s"], positions=[], dfs={},
                                              rssi=[], _even=None, _odd=None))
        a["n"] += 1
        a["last_s"] = m["t_s"]
        a["rssi"].append(m["rssi_db"])
        a["dfs"][f["df"]] = a["dfs"].get(f["df"], 0) + 1
        for k in ("callsign", "category", "alt_ft", "speed_kt", "track_deg", "vrate_fpm", "squawk",
                  "heading_deg", "airspeed_kt", "emergency", "on_ground"):
            if f.get(k) is not None:
                a[k] = f[k]
        if "cpr" in f:
            key = "_odd" if f["cpr_odd"] else "_even"
            a[key] = (m["t_s"], f["cpr"])
            pos = None
            if a["positions"] and m["t_s"] - a["positions"][-1]["t_s"] < 600:
                last = a["positions"][-1]
                pos = cpr_local(f["cpr"], f["cpr_odd"], (last["lat"], last["lon"]))
            elif a["_even"] and a["_odd"] and abs(a["_even"][0] - a["_odd"][0]) < 10:
                pos = cpr_global(a["_even"][1], a["_odd"][1], f["cpr_odd"])
            if pos:
                p = dict(t_s=round(m["t_s"], 3), lat=round(pos[0], 5), lon=round(pos[1], 5), alt_ft=f.get("alt_ft"))
                a["positions"].append(p)
                m["fields"]["lat"], m["fields"]["lon"] = p["lat"], p["lon"]
                a["lat"], a["lon"] = p["lat"], p["lon"]
    out = []
    for a in planes.values():
        a.pop("_even"), a.pop("_odd")
        r = a.pop("rssi")
        a["rssi_db"] = round(float(np.max(r)), 1)
        a["first_s"], a["last_s"] = round(a["first_s"], 3), round(a["last_s"], 3)
        out.append(a)
    out.sort(key=lambda a: -a["n"])
    return out


# ---------------------------------------------------------------- point d'entrée
CHUNK_S = 0.25


def scan(read, sr, s0, s1, f_off, max_messages=500):
    """Démodule [s0, s1[ par blocs. read(start, n) -> IQ complexe. f_off : 1090 MHz - fréquence centrale."""
    # réglages mesurés sur signaux synthétiques faibles (8 à 10 dB) : on travaille vers 8 MHz avec un filtre
    # à 1,4 MHz ; à 4 MHz, un filtre à 1,6 MHz (plus étroit, il déforme les impulsions de 0,5 µs) ; à 2 MHz, rien
    target, cut = (8e6, 1.4e6) if sr >= 8e6 else (sr, 1.6e6)
    step = int(CHUNK_S * sr)
    overlap = int(130e-6 * sr)
    raw, cand = [], 0
    ch = None
    for start in range(s0, s1, step):
        pre = min(int(20e-6 * sr), start - s0)  # 20 µs en amont : le temps que le filtre se stabilise
        n = min(step + overlap, s1 - start)
        x = read(start - pre, n + pre)
        if len(x) < 200 * sr / 1e6:
            continue
        x = x - x.mean()  # pic DC du HackRF (le signal ADS-B, de phase aléatoire, a une moyenne nulle)
        ch = Channel(sr, f_off, cut, target)
        y = ch(x)
        r, c = demod_block(y, ch.rate, (start - pre) / sr, lo=pre // ch.d, valid=(pre + min(step, n)) // ch.d)
        raw += r
        cand += c
    good = validate(raw)
    for g in good:
        g["fields"] = parse(g["msg"])
    planes = track(good)
    by_df = {}
    for g in good:
        by_df[g["df"]] = by_df.get(g["df"], 0) + 1
    msgs = [dict(t_ms=round(g["t_s"] * 1e3, 3), df=g["df"], hex=g["msg"].hex().upper(), corrected=g["corrected"],
                 rssi_db=g["rssi_db"], conf=round(g["conf"], 2), **{k: v for k, v in g["fields"].items() if k not in ("cpr", "df")})
            for g in good]
    return dict(rate=ch.rate if ch else sr, candidates=cand, n_messages=len(msgs), messages=msgs[:max_messages],
                adsb_ok=sum(1 for g in good if g["df"] in (17, 18)), corrected=sum(g["corrected"] for g in good),
                by_df={str(k): v for k, v in sorted(by_df.items())}, aircraft=planes,
                noise_db=float(np.median([r["noise_db"] for r in raw])) if raw else None)


# ---------------------------------------------------------------- synthèse (tests)
def modulate(msg, sr, amp=1.0):
    """Enveloppe d'un message Mode S (préambule + PPM) échantillonnée à sr, en impulsions rectangulaires lissées."""
    hi = 20  # sur-échantillonnage interne : 20 points par µs
    bits = np.unpackbits(np.frombuffer(msg, np.uint8))
    env = np.zeros(int((8 + len(bits)) * hi) + hi)
    for a, b in PULSES:
        env[int(a * hi):int(b * hi)] = 1
    for k, bit in enumerate(bits):
        s = int((8 + k + (0 if bit else 0.5)) * hi)
        env[s:s + hi // 2] = 1
    t = np.arange(int(len(env) / hi * sr / 1e6)) * 1e6 / sr
    return amp * np.interp(t, np.arange(len(env)) / hi, env)
