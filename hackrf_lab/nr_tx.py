"""Synthèse de blocs SSB 5G NR (tests) : chemin inverse de nr.py, cas C (30 kHz, n78, jusqu'à 8 faisceaux)."""
from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
from scipy.signal import resample_poly

from . import nr
from .lte import gold

SYM = nr.NFFT + nr.CP
# premiers symboles des SSB du cas C au-delà de 3 GHz : {2, 8} + 14·n, n = 0…3 (TS 38.213 § 4.1)
SSB_SYMBOLS = (2, 8, 16, 22, 30, 36, 44, 50)


def _sym_start(l):
    """Début (CP compris) du symbole l d'une demi-trame à 7,68 Méch/s : CP long (+4) au début de chaque 0,5 ms."""
    slot, k = divmod(l, 14)
    return slot * 3840 + k * SYM + (4 if k > 0 else 0)


def ssb_grid(pci, issb, mib24, sfn, hrf=0, k_ssb=0):
    """4 × 240 sous-porteuses d'un SSB."""
    nid1, nid2 = divmod(pci, 3)
    g = np.zeros((4, 240), complex)
    g[0, 56:183] = nr.pss(nid2)
    g[2, 56:183] = nr.sss(nid1, nid2)
    for (l, k), s in zip(nr.dmrs_positions(pci), nr.dmrs(pci, issb)):
        g[l, k] = s
    b = nr.pbch_encode(mib24, sfn, hrf, k_ssb, issb, pci)
    b = b ^ gold(pci, nr.E_PBCH * ((issb & 7) + 1))[nr.E_PBCH * (issb & 7):]
    q = ((1 - 2 * b[0::2].astype(float)) + 1j * (1 - 2 * b[1::2].astype(float))) / np.sqrt(2)
    for (l, k), s in zip(nr.pbch_positions(pci), q):
        g[l, k] = s
    return g


def burst(pci, beams=(0,), sfn=0, ms=20.0, period_ms=20.0, gains=None, f_rf=None, rate=nr.FS, **mib):
    """Signal à 7,68 Méch/s (SS_REF à 0 Hz) : salves de SSB toutes les period_ms pendant ms. f_rf : fréquence radio
    de SS_REF ; la phase de chaque symbole est alors remise à zéro au début utile du symbole, comme le fait un vrai
    émetteur (TS 38.211 § 5.4 : rotation de −2π·f_rf·t_u vue en bande de base). rate = 3,84 Méch/s : SSB à 15 kHz
    (cas A, bandes sous 3 GHz, faisceaux 0 à 3 : mêmes symboles 2, 8, 16, 22, créneaux de 1 ms)."""
    n = int(round(ms * 1e-3 * rate))
    y = np.zeros(n, complex)
    per = int(round(period_ms * 1e-3 * rate))
    for t_burst in range(0, n, per):
        f = sfn + (t_burst // int(0.01 * rate))
        mib24 = nr.mib_bits(f, **mib)
        for i in beams:
            g = ssb_grid(pci, i, mib24, f & 0x3FF)
            amp = 1.0 if gains is None else gains[i]
            for l in range(4):
                s0 = t_burst + _sym_start(SSB_SYMBOLS[i] + l)
                sp = np.zeros(nr.NFFT, complex)
                sp[(np.arange(240) - 120) % nr.NFFT] = g[l]
                td = np.fft.ifft(sp) * np.sqrt(nr.NFFT) * amp
                td = np.concatenate([td[-nr.CP:], td])
                if f_rf:
                    t_u = (s0 + nr.CP) / rate
                    td = td * np.exp(-2j * np.pi * ((f_rf * t_u) % 1.0))
                if s0 + len(td) <= n:
                    y[s0:s0 + len(td)] += td
    return y


def to_capture(y, fs, f_rel, snr_db=20.0, seed=0, rate=nr.FS):
    """Signal à 7,68 Méch/s (ou rate) → capture à fs, décalé de f_rel, bruit pour un RSB donné (dans le SSB)."""
    r = Fraction(fs / rate).limit_denominator(1000)
    x = resample_poly(y, r.numerator, r.denominator)
    x = x * np.exp(2j * np.pi * f_rel * np.arange(len(x)) / fs)
    rng = np.random.default_rng(seed)
    p = np.mean(np.abs(y[np.abs(y) > 0]) ** 2) * 240 / nr.NFFT if np.any(y) else 1.0
    s = np.sqrt(p / 10 ** (snr_db / 10) * fs / (240 * rate / nr.NFFT) / 2)
    x = x + s * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))
    return x.astype(np.complex64)


# ------------------------------------------------------------------ SIB1 : PDCCH + PDSCH (chemin inverse de nr_sib1)

def _ofdm_slot(grid, t0, f_center, sc_shift=0):
    """14 × n_sc → échantillons d'un créneau à 30,72 Méch/s ; phase remise à zéro au début utile de chaque symbole.
    sc_shift : grille décalée d'autant de sous-porteuses (CORESET autre que le #0)."""
    from . import nr_sib1 as S
    n_sc = grid.shape[1]
    out = np.zeros(S.SLOT2, complex)
    bins = (np.arange(n_sc) - n_sc // 2 + sc_shift) % S.N2
    for l in range(14):
        if not np.any(grid[l]):
            continue
        sp = np.zeros(S.N2, complex)
        sp[bins] = grid[l]
        td = np.fft.ifft(sp) * np.sqrt(S.N2)
        cp = 88 if l == 0 else 72
        u = S.sym_offset(l)
        td = np.concatenate([td[-cp:], td]) * np.exp(-2j * np.pi * ((f_center * (t0 + u / S.FS2)) % 1.0))
        out[u - cp:u + S.N2] += td
    return out


def sib1_grid(pci, geo, slot_nr, first, sib1, mcs=1, rb=(4, 24), rv=0, al=8, cce=0, dmrs_pos=2, tdra_row=0,
              si_flag=0, alloc=None, crb0=0, paging=None, cs=None, rb_start=0, n_grid_rb=None):
    """Grille d'un créneau portant le DCI SI-RNTI et le SIB1 (octets, complétés par des zéros jusqu'au TBS).
    Autres SI : si_flag = 1, alloc = (S, L, type) de la liste du SIB1, DMRS repérés depuis le point A (crb0).
    paging = dict(indicator, short, scale_code) : DCI au P-RNTI et message PCCH (octets dans sib1).
    cs (nr_sib1.coreset_view) : DCI dans un autre CORESET ; grille de n_grid_rb RB, PDSCH à partir de rb_start,
    crb0 = RB commun du RB 0 de la grille."""
    from . import nr_ldpc, nr_sib1 as S
    n_rb, n_sym = geo["n_rb"], geo["n_sym"]
    g = np.zeros((14, 12 * (n_grid_rb or n_rb)), complex)
    # DCI 1_0
    nf = math.ceil(math.log2(n_rb * (n_rb + 1) / 2))
    if paging:
        rnti, scale = S.P_RNTI, S.TB_SCALE[paging.get("scale_code", 0)]
        fields = [(paging.get("indicator", 1), 2), (paging.get("short", 0), 8), (S.riv_encode(rb[0], rb[1], n_rb), nf),
                  (tdra_row, 4), (0, 1), (mcs, 5), (paging.get("scale_code", 0), 2), (0, 6)]
    else:
        rnti, scale = S.SI_RNTI, 1.0
        fields = [(S.riv_encode(rb[0], rb[1], n_rb), nf), (tdra_row, 4), (0, 1), (mcs, 5), (rv, 2), (si_flag, 1), (0, 15)]
    a = np.array([int(b) for v, n in fields for b in format(v, f"0{n}b")], np.uint8)
    E = al * 108
    nid = pci if cs is None else cs["nid"]
    e = nr.dci_encode(a, rnti, E) ^ gold(nid, E)
    q = ((1 - 2 * e[0::2].astype(float)) + 1j * (1 - 2 * e[1::2].astype(float))) / np.sqrt(2)
    if cs is None:
        regs = [(r, li, r) for r, li in S.cce_to_rbs(range(cce, cce + al), n_rb, n_sym, pci)]
    else:
        regs = [(cs["rbs"][r], li, cs["crbs"][r]) for r, li in
                S.cce_regs(range(cce, cce + al), len(cs["rbs"]), cs["n_sym"], cs["L"], cs["R"], cs["shift"], cs["interleaved"])]
    res = sorted((first + li, 12 * r + k) for r, li, _ in regs for k in S.PDCCH_DATA_SC)
    for (l, k), v in zip(res, q):
        g[l, k] = v
    for r, li, d in regs:
        l = first + li
        ref = S.gold_qpsk(S.dmrs_cinit(slot_nr, l, nid), 3 * (d + 1))
        g[l, 12 * r + S.PDCCH_DMRS_SC] = ref[3 * d:3 * d + 3]
    # PDSCH
    Sx, L, typ = alloc if alloc else S.tdra(tdra_row, dmrs_pos)
    dm = S.dmrs_symbols(Sx, L, typ, dmrs_pos)
    A = S.tbs(rb[1], L, len(dm), mcs, scale)
    data = np.unpackbits(np.frombuffer(bytes(sib1) + bytes(max(0, A // 8 - len(sib1))), np.uint8))[:A]
    qm, r1024 = S.MCS1[mcs]
    G = (L - len(dm)) * rb[1] * 12 * qm
    cw = nr_ldpc.encode_tb(data, G, r1024 / 1024, qm, rv) ^ gold(S.pdsch_cinit(pci, rnti), G)
    sy = S.qam(cw, qm)
    i = 0
    for l in range(Sx, Sx + L):
        if l in dm:
            continue
        for v in range(rb[0] + rb_start, rb[0] + rb_start + rb[1]):
            g[l, 12 * v:12 * v + 12] = sy[i:i + 12]
            i += 12
    for l in dm:
        ks = (12 * np.arange(rb[0] + rb_start, rb[0] + rb_start + rb[1])[:, None] + np.arange(0, 12, 2)).reshape(-1)
        ref = S.gold_qpsk(S.dmrs_cinit(slot_nr, l, pci), int(ks.max()) // 2 + 6 * crb0 + 1)
        g[l, ks] = np.sqrt(2) * ref[ks // 2 + 6 * crb0]
    return g, A


def sib1_signal(pci, ss_ref, sib1, coreset0=12, ss0=5, k_ssb=12, beams=(0, 1), sfn0=100, ms=100.0, dmrs_pos=2,
                mcs=1, rb=(4, 24), every_ms=20, si=None, paging=None, fill=0.0, seed=5):
    """Signal à 30,72 Méch/s centré sur le CORESET#0 : salves de SSB (MIB cohérent) et SIB1 de chaque faisceau
    toutes les every_ms (versions de redondance 0, 2, 3, 1). si : autre message système, dict(payload, period_rf,
    window, sp = dict(period, offset, duration, symbols), tdra, row, crb0, mcs, rb) : émis une fois par faisceau
    dans les premiers créneaux surveillés de chaque fenêtre (message n° 1). paging : dict(payload, frames
    (trames relatives), crb0, tdra, row, mcs, rb, indicator, short) : DCI P-RNTI et PCCH, sur chaque faisceau, au
    second créneau de son occasion (le premier porte le SIB1). fill : charge simulée, part des RB du CORESET#0
    remplis (QPSK aléatoire, symboles 2 à 13) dans chaque créneau. → (signal, géométrie)."""
    from . import nr_sib1 as S
    mib = dict(coreset0=coreset0, search_space0=ss0, k_ssb=k_ssb)
    geo = S.geometry(ss_ref, mib)
    n = int(round(ms * 1e-3 * S.FS2))
    y7 = burst(pci, beams=beams, sfn=sfn0, ms=ms, period_ms=20.0, f_rf=ss_ref, k_ssb=k_ssb,
               pdcch_sib1=(coreset0 << 4) | ss0, dmrs_pos3=dmrs_pos == 3)
    y = 0.5 * resample_poly(y7, 4, 1)[:n]          # même niveau par sous-porteuse que la grille (FFT de 1024)
    y = y * np.exp(2j * np.pi * (ss_ref - geo["f_center"]) * np.arange(len(y)) / S.FS2)
    y = np.concatenate([y, np.zeros(max(0, n - len(y)))])
    rvs = (0, 2, 3, 1)
    k = 0
    for i in beams:
        n0, parity, first = S.occasions(ss0, i, geo["n_sym"])
        for fr in range(0, int(ms // 10) + 1):
            if (sfn0 + fr) % 2 != parity or (fr * 10) % every_ms:
                continue
            slot = n0
            s0 = int(round((fr * 10e-3 + slot * 0.5e-3) * S.FS2))
            if s0 + S.SLOT2 > n:
                continue
            g, _ = sib1_grid(pci, geo, slot % 20, first, sib1, mcs=mcs, rb=rb, rv=rvs[k % 4], dmrs_pos=dmrs_pos)
            k += 1
            y[s0:s0 + S.SLOT2] += _ofdm_slot(g, s0 / S.FS2, geo["f_center"])
    if fill:
        rng = np.random.default_rng(seed)
        nrb = geo["n_rb"]
        for f2 in range(int(ms // 10) + 1):
            for slot in range(20):
                s0 = int(round((f2 * 10e-3 + slot * 0.5e-3) * S.FS2))
                if s0 + S.SLOT2 > n:
                    break
                g = np.zeros((14, 12 * nrb), complex)
                on = np.repeat(rng.random(nrb) < fill, 12)
                q = (rng.integers(0, 2, (12, 12 * nrb)) * 2 - 1 + 1j * (rng.integers(0, 2, (12, 12 * nrb)) * 2 - 1)) / np.sqrt(2)
                g[2:14, on] = q[:, on]
                y[s0:s0 + S.SLOT2] += _ofdm_slot(g, s0 / S.FS2, geo["f_center"])
    if paging:
        for i in beams:
            n0, _, first = S.occasions(ss0, i, geo["n_sym"])
            for fr in paging["frames"]:
                slot = n0 + 1
                s0 = int(round((fr * 10e-3 + slot * 0.5e-3) * S.FS2))
                if s0 + S.SLOT2 > n:
                    continue
                g, _ = sib1_grid(pci, geo, slot % 20, first, paging["payload"], mcs=paging.get("mcs", 1),
                                 rb=paging.get("rb", (4, 12)), al=4, dmrs_pos=dmrs_pos, tdra_row=paging.get("row", 0),
                                 alloc=paging["tdra"][paging.get("row", 0)], crb0=paging["crb0"],
                                 paging=dict(indicator=paging.get("indicator", 1), short=paging.get("short", 0)))
                y[s0:s0 + S.SLOT2] += _ofdm_slot(g, s0 / S.FS2, geo["f_center"])
    if si:
        sp = si["sp"]
        for fr in range(0, int(ms // 10) + 1):
            if (sfn0 + fr) % si["period_rf"]:
                continue
            sent = 0
            for j in range(si["window"]):
                if sent >= len(beams):
                    break
                f2, slot = divmod(fr * 20 + j, 20)
                if ((sfn0 + f2) * 20 + slot - sp["offset"]) % sp["period"] >= sp["duration"]:
                    continue
                s0 = int(round((f2 * 10e-3 + slot * 0.5e-3) * S.FS2))
                if s0 + S.SLOT2 > n:
                    break
                alloc = si["tdra"][si["row"]]
                if si.get("view"):      # autre CORESET (nr_sib1.coreset_view) : grille élargie
                    cs, lo, hi, rb_start = si["view"]
                    g, _ = sib1_grid(pci, geo, slot, sp["symbols"][0], si["payload"], mcs=si["mcs"], rb=si["rb"], rv=0,
                                     al=si.get("al", 4), cce=si.get("cce", 0), tdra_row=si["row"], si_flag=1, alloc=alloc,
                                     crb0=si["crb0"] + lo, cs=cs, rb_start=rb_start, n_grid_rb=hi - lo)
                    n0 = 12 * geo["n_rb"]
                    y[s0:s0 + S.SLOT2] += _ofdm_slot(g, s0 / S.FS2, geo["f_center"], 12 * lo - n0 // 2 + 12 * (hi - lo) // 2)
                else:
                    g, _ = sib1_grid(pci, geo, slot, sp["symbols"][0], si["payload"], mcs=si["mcs"], rb=si["rb"], rv=0,
                                     al=4, tdra_row=si["row"], si_flag=1, alloc=alloc, crb0=si["crb0"])
                    y[s0:s0 + S.SLOT2] += _ofdm_slot(g, s0 / S.FS2, geo["f_center"])
                sent += 1
    return y, geo


def to_capture_fs(y, fs_in, fs, f_rel, snr_db=20.0, seed=0, ref_power=None):
    """Signal à fs_in → capture à fs décalée de f_rel, bruit blanc : RSB par sous-porteuse de 30 kHz occupée."""
    r = Fraction(fs / fs_in).limit_denominator(1000)
    x = resample_poly(y, r.numerator, r.denominator)
    x = x * np.exp(2j * np.pi * f_rel * np.arange(len(x)) / fs)
    rng = np.random.default_rng(seed)
    p = ref_power if ref_power is not None else 1.0
    s = np.sqrt(p / 10 ** (snr_db / 10) * fs / 30e3 / 1024 / 2)
    x = x + s * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))
    return x.astype(np.complex64)
