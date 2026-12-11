"""Comparaison de paquets : démodulation NRZ à débit fixe, recherche de mot de synchro,
alignement des trames, octets variables, CRC, regroupement par émetteur.

Méthode (celle utilisée pour décortiquer le X3D de Delta Dore) :
1. on repère les salves (détection d'activité) dans la plage choisie ;
2. pour chaque salve : canal isolé, fréquence instantanée (FSK) ou amplitude (OOK),
   lissée sur un demi-bit, puis échantillonnée au rythme des bits (meilleure des 8 phases) ;
3. on cherche le mot de synchro (avec tolérance d'erreurs, dans les deux polarités) ;
4. on découpe une trame de longueur fixe derrière chaque synchro trouvée.
"""
import numpy as np

from . import analysis, dissect
from .dsp import Channel

# Profils de protocoles connus (paramètres mesurés sur des captures réelles)
PROFILES = {
    "x3d": dict(
        label="Delta Dore X3D (868,95 MHz)", freq_hz=868.95e6, bw_hz=250e3, baud=40000, mode="fsk",
        sync_hex="02D32CFD", sync_bits=32, max_err=3, length=48,
        group=[(4, 6), (7, 9)],  # type (octets 4-5) + identifiant court (octets 7-8, communs à toutes les trames d'un émetteur)
        crc=dict(check="x3d"),  # longueurs et CRC par type : dissect.X3D_LEN / x3d_crc_ok
        counter=dict(byte=6, xor=0xF0, shift=1),
    ),
}


def crc16(data, init, poly=0x1021):
    r = init
    for b in data:
        r ^= b << 8
        for _ in range(8):
            r = ((r << 1) ^ poly) & 0xFFFF if r & 0x8000 else (r << 1) & 0xFFFF
    return r


def demod_bits(store, meta, t0, t1, fcen, bw, baud, mode="fsk"):
    """Bits NRZ d'une portion de capture (meilleure phase d'échantillonnage)."""
    sr = meta["sr"]
    x = store.read(meta, int(max(0, t0) * sr), int((t1 - max(0, t0)) * sr))
    if len(x) < 64:
        return np.zeros(0, np.int8)
    ch = Channel(sr, fcen - meta["fc"], bw / 2, max(bw * 2.5, baud * 8))
    y = ch(x)
    r = ch.rate
    if mode == "ook":
        d = np.abs(y).astype(np.float64)
    else:
        d = np.angle(y[1:] * np.conj(y[:-1])) * r / (2 * np.pi)
    k = max(1, int(r / baud / 2))
    d = np.convolve(d, np.ones(k) / k, "same")
    d = d - (np.median(d) if mode == "fsk" else (np.percentile(d, 10) + np.percentile(d, 99)) / 2)
    spb = r / baud
    best = None
    for ph in np.linspace(0, spb, 8, endpoint=False):
        idx = (ph + np.arange(int((len(d) - ph) / spb)) * spb).astype(int)
        v = d[idx]
        q = np.mean(np.abs(v))
        if best is None or q > best[0]:
            best = (q, (v > 0).astype(np.int8))
    return best[1]


def find_frames(bits, sync_bits_arr, max_err, length_bytes):
    """Trames de length_bytes octets commençant par la synchro (les deux polarités)."""
    n = len(sync_bits_arr)
    out = []
    if len(bits) < n:
        return out
    for pol in (0, 1):
        bb = bits ^ pol
        w = np.lib.stride_tricks.sliding_window_view(bb, n)
        err = (w != sync_bits_arr).sum(1)
        last = -10 ** 9
        for h in np.flatnonzero(err <= max_err):
            if h - last < n * 2:  # même synchro, décalée d'un bit : on garde la meilleure
                if err[h] < out[-1]["sync_err"] and out and out[-1]["pol"] == pol:
                    out[-1].update(bit=int(h), sync_err=int(err[h]))
                continue
            last = h
            out.append(dict(bit=int(h), pol=pol, sync_err=int(err[h])))
    frames = []
    for f in out:
        bb = bits ^ f["pol"]
        seg = bb[f["bit"] : f["bit"] + 8 * length_bytes]
        nbytes = len(seg) // 8
        if nbytes < max(4, n // 8 + 2):
            continue
        by = np.packbits(seg[: nbytes * 8]).tobytes()
        frames.append(dict(f, data=by))
    return sorted(frames, key=lambda f: f["bit"])


def locate_crc(frames_same_type, poly=0x1021, min_share=0.6):
    """Position probable du CRC-16 dans un groupe de trames de même type.

    Pour la bonne position L, (CRC reçu) XOR crc(octets 0..L-1, init 0) est identique pour toutes
    les trames intactes du groupe, même si les données sont blanchies et l'init inconnue.
    Vote majoritaire : une trame abîmée ne doit pas tout faire échouer.
    """
    fr = [f for f in frames_same_type if len(f) >= 8]
    if len(fr) < 3 or len(set(fr)) < 2:
        return None
    m = min(len(f) for f in fr)
    for L in range(6, m - 2):
        consts = {}
        for f in fr:
            consts.setdefault((f[L] << 8 | f[L + 1]) ^ crc16(f[:L], 0, poly), []).append(f)
        c, members = max(consts.items(), key=lambda kv: len(kv[1]))
        if len(members) >= max(3, min_share * len(fr)) and len({f[:L] for f in members}) > 1:
            return dict(position=L, length=L + 2, const=f"0x{c:04X}", share=round(len(members) / len(fr), 2))
    return None


def vote_repeats(frames, gap_s=0.15, max_head_bits=8, type_slice=None):
    """Corrige les erreurs de réception grâce aux répétitions d'une même trame.

    Les trames proches dans le temps (≤ gap_s), de même type (octets `type_slice` identiques) et de début
    voisin forment une « salve ». Pour chaque position d'octet, si UNE SEULE répétition est en désaccord
    avec toutes les autres (salve d'au moins 4 trames), c'est une erreur : on la corrige. Les positions qui
    varient vraiment (compteur de répétition, CRC, bit qui alterne) ont plusieurs valeurs : on n'y touche pas.
    Exiger le même type évite de « corriger » la trame d'un autre appareil reçue au même moment.
    Modifie les trames sur place ; renvoie le nombre de bits corrigés.
    """
    def dist(a, b, n=12):
        return sum(bin(x ^ y).count("1") for x, y in zip(a[:n], b[:n]))

    def same_type(a, b):
        return type_slice is None or a[type_slice[0]:type_slice[1]] == b[type_slice[0]:type_slice[1]]

    bursts, fixed = [], 0
    for f in sorted(frames, key=lambda f: f["t"]):
        for b in reversed(bursts[-4:]):
            if (f["t"] - b[-1]["t"] <= gap_s and same_type(f["data"], b[0]["data"])
                    and dist(f["data"], b[0]["data"]) <= max_head_bits):
                b.append(f)
                break
        else:
            bursts.append([f])
    for b in bursts:
        if len(b) < 4:
            continue
        n = min(len(f["data"]) for f in b)
        datas = [bytearray(f["data"]) for f in b]
        for i in range(n):
            vals = [d[i] for d in datas]
            v, c = max(((x, vals.count(x)) for x in set(vals)), key=lambda t: t[1])
            if c == len(vals) - 1:  # une seule répétition en désaccord : erreur de réception
                for d in datas:
                    if d[i] != v:
                        fixed += bin(d[i] ^ v).count("1")
                        d[i] = v
        for f, d in zip(b, datas):
            if bytes(d) != f["data"]:
                f["corrected"] = True
                f["data"] = bytes(d)
            f["burst_size"] = len(b)
    return fixed


def _merge_close_groups(groups, max_bits=3):
    """Fusionne les groupes dont la clé ne diffère que de quelques bits (erreurs de réception)."""
    def fields(key):
        return [bytes.fromhex(x.replace(" ", "")) for x in key.split("|")] if key != "tous" else [b""]
    order = sorted(groups, key=lambda k: -len(groups[k]))
    merged = {}
    for k in order:
        kf = fields(k)
        target = None
        for mk in merged:
            mf = fields(mk)
            # le premier champ (type de trame) doit être identique ; tolérance sur les suivants (identifiant)
            if len(mf) != len(kf) or (len(kf) > 1 and mf[0] != kf[0]):
                continue
            mb, kb = b"".join(mf[1:] or mf), b"".join(kf[1:] or kf)
            if len(mb) == len(kb) and sum(bin(a ^ b).count("1") for a, b in zip(mb, kb)) <= max_bits:
                target = mk
                break
        if target:
            merged[target] += groups[k]
        else:
            merged[k] = list(groups[k])
    for k in merged:
        merged[k].sort(key=lambda f: f["t"])
    return merged


def compare(store, meta, t0=None, t1=None, profile=None, freq_hz=None, bw_hz=None, baud=None, mode=None,
            sync_hex=None, sync_bits=None, max_err=None, length=None, group=None, markers=None, max_regions=300,
            vote=True):
    p = dict(PROFILES.get(profile, {}))
    for k, v in dict(freq_hz=freq_hz, bw_hz=bw_hz, baud=baud, mode=mode, sync_hex=sync_hex, sync_bits=sync_bits,
                     max_err=max_err, length=length, group=group).items():
        if v is not None:
            p[k] = v
    for k in ("freq_hz", "bw_hz", "baud", "sync_hex"):
        if not p.get(k):
            raise ValueError(f"paramètre manquant : {k}")
    p.setdefault("mode", "fsk")
    p.setdefault("max_err", 2)
    p.setdefault("length", 32)
    p.setdefault("group", [])
    nsync = int(p.get("sync_bits") or len(p["sync_hex"]) * 4)
    word = int(p["sync_hex"], 16)
    sync_arr = np.array([(word >> (nsync - 1 - i)) & 1 for i in range(nsync)], np.int8)
    if abs(p["freq_hz"] - meta["fc"]) > meta["sr"] / 2:
        raise ValueError("la fréquence du protocole est en dehors de la bande de cette capture")

    sr = meta["sr"]
    dur = meta["samples"] / sr
    t0 = 0.0 if t0 is None else max(0.0, t0)
    t1 = dur if t1 is None else min(dur, t1)
    act = analysis.activity(store, meta, t0, t1, margin_db=10, max_regions=max_regions)
    # on ne garde que les régions qui touchent le canal du protocole
    regs = [r for r in act["regions"] if r["f_low_hz"] - p["bw_hz"] / 2 <= p["freq_hz"] <= r["f_high_hz"] + p["bw_hz"] / 2]
    frames = []
    for r in sorted(regs, key=lambda r: r["t0"]):
        a, b = max(t0, r["t0"] - 0.005), min(t1, r["t1"] + 0.005)
        bits = demod_bits(store, meta, a, b, p["freq_hz"], p["bw_hz"], p["baud"], p["mode"])
        for f in find_frames(bits, sync_arr, int(p["max_err"]), int(p["length"])):
            f["t"] = round(a + f["bit"] / p["baud"], 5)
            f["level_db"] = r["peak_db"]
            frames.append(f)

    corrected_bits = vote_repeats(frames, type_slice=tuple(p["group"][0]) if p["group"] else None) if vote else 0

    # regroupement par émetteur (octets choisis), puis par paquet répété
    def gkey(d):
        return " | ".join(d[s:e].hex(" ") for s, e in p["group"]) if p["group"] else "tous"

    groups = {}
    for f in frames:
        groups.setdefault(gkey(f["data"]), []).append(f)
    groups = _merge_close_groups(groups)
    crc = p.get("crc")
    cnt = p.get("counter")
    out_groups = []
    for key, lst in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        datas = [f["data"] for f in lst]
        n = min(len(d) for d in datas)
        variable = [i for i in range(n) if len({d[i] for d in datas}) > 1]
        loc = locate_crc(datas)
        rows = []
        for f in lst:
            d = f["data"]
            row = dict(t=f["t"], hex=d.hex(" "), sync_err=f["sync_err"], level_db=f["level_db"],
                       corrected=f.get("corrected", False))
            if crc and crc.get("check") == "x3d":
                ok = dissect.x3d_crc_ok(d)
                if ok is not None:
                    row["crc_ok"] = ok
                    row["length"] = dissect.X3D_LEN[d[4:6].hex()]
            elif crc:
                L = crc.get("length_by_type", {}).get(d[4:6].hex())
                if L and len(d) >= L + 2:
                    row["crc_ok"] = crc16(d[crc.get("start", 0) : L], crc["init"], crc["poly"]) == (d[L] << 8 | d[L + 1])
                    row["length"] = L + 3
            if loc and len(d) >= loc["length"]:
                row["crc_consistent"] = ((d[loc["position"]] << 8 | d[loc["position"] + 1]) ^ crc16(d[: loc["position"]], 0)) == int(loc["const"], 16)
            if cnt and len(d) > cnt["byte"]:
                row["counter"] = (d[cnt["byte"]] ^ cnt.get("xor", 0)) >> cnt.get("shift", 0)
            if p["sync_hex"].lower() == "02d32cfd":   # Delta Dore X3D : champs connus
                row["dissect"] = dissect.x3d(d)
            rows.append(row)
        out_groups.append(dict(key=key, count=len(lst), variable_bytes=variable, crc_located=loc,
                               first_t=lst[0]["t"], last_t=lst[-1]["t"], frames=rows,
                               crc_ok=sum(1 for r in rows if r.get("crc_ok"))))
    return dict(params={k: v for k, v in p.items() if k not in ("crc", "counter")}, n_regions=len(regs),
                n_frames=len(frames), corrected_bits=corrected_bits,
                n_corrected_frames=sum(1 for f in frames if f.get("corrected")), groups=out_groups, markers=markers or meta.get("markers", []),
                t0=t0, t1=t1)
