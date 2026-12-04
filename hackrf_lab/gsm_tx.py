"""Émetteur GSM synthétique (porteuse de balise), pour les tests seulement : rien n'est émis.

Modulation GMSK de la norme (TS 45.004) : précodage différentiel d̂ = d ⊕ d₋₁, α = 1 − 2d̂, impulsion de
fréquence gaussienne BT = 0,3, indice 1/2 (±π/2 par bit). Intervalle 0 de la multitrame de 51 : FCCH, SCH
(BSIC, numéro de trame), BCCH (messages système selon TC), CCCH (blocs fournis ou bourrage) ; intervalles
1 à 7 : salves factices (dummy).
"""
from __future__ import annotations

import numpy as np
from scipy.special import erf

from . import gsm_rx as R

DUMMY = np.array([int(b) for b in
                  "000" "1111101101110110000010100100111000001001000100000001111100011100010111000101110001011100"
                  "01010111010010100011001100111001111010011111000100101111101010000" "000"])[:148]


def gaussian_pulse(sps=R.SPS, bt=0.3, span=4):
    """Impulsion de fréquence g(t) (aire 1/2 par bit, convention de phase π·∫g) échantillonnée."""
    t = (np.arange(-span * sps / 2, span * sps / 2) + 0.5) / sps
    d = np.sqrt(np.log(2)) / (2 * np.pi * bt)
    g = (erf((t + 0.5) / (np.sqrt(2) * d)) - erf((t - 0.5) / (np.sqrt(2) * d))) / 2
    return g / g.sum() / 2 * sps          # somme = sps/2 → π·Σg/sps = π/2 par bit


def gmsk(bits, sps=R.SPS):
    """Bits (déjà assemblés en salves et intervalles) → enveloppe complexe GMSK à sps éch./bit."""
    d = np.asarray(bits, np.uint8)
    prev = np.r_[1, d[:-1]]
    alpha = 1.0 - 2.0 * (d ^ prev)
    up = np.zeros(len(d) * sps)
    up[::sps] = alpha
    f = np.convolve(up, gaussian_pulse(sps), mode="same")
    phase = np.pi * np.cumsum(f) / sps
    return np.exp(1j * phase)


def normal_burst(data114, tsc):
    b = np.zeros(148, np.uint8)
    b[3:60] = data114[:57]
    b[60] = 1
    b[61:87] = R.TSC[tsc]
    b[87] = 1
    b[88:145] = data114[57:]
    return b


def sch_burst(bsic, fn):
    c = R.conv_encode(np.concatenate([R.sch_info_bits(bsic, fn),
                                      R.crc_bits(R.sch_info_bits(bsic, fn), R.CRC10_POLY, 10, R.CRC10_REM)]))
    b = np.zeros(148, np.uint8)
    b[3:42] = c[:39]
    b[42:106] = R.SYNC_BITS
    b[106:145] = c[39:]
    return b


def xcch_bursts(data23, tsc):
    u = R.unpack_lsb(data23)
    cB = R.conv_encode(np.concatenate([u, R.crc_bits(u, R.FIRE_POLY, 40, R.FIRE_REM)]))
    B, j = R.xcch_interleave_index()
    iB = np.zeros((4, 114), np.uint8)
    iB[B, j] = cB
    return [normal_burst(iB[k], tsc) for k in range(4)]


def l2_fill():
    return bytes([0x03, 0x03, 0x01]) + bytes([0x2B] * 20)      # trame UI vide (bourrage L2)


def bcch_carrier(n_frames, bsic=0o27, fn0=1000, si_by_tc=None, ccch=None, sps=R.SPS):
    """Bits (et modulation) d'une porteuse de balise sur n_frames trames à partir de fn0.

    si_by_tc : {TC: 23 octets} ; ccch : 23 octets répétés dans tous les blocs CCCH (sinon bourrage)."""
    tsc = bsic & 7
    si_by_tc = si_by_tc or {}
    bits = []
    for fn in range(fn0, fn0 + n_frames):
        t3 = fn % 51
        if t3 in (0, 10, 20, 30, 40):
            ts0 = np.zeros(148, np.uint8)
        elif t3 in (1, 11, 21, 31, 41):
            ts0 = sch_burst(bsic, fn)
        elif 2 <= t3 <= 5:
            tc = (fn // 51) % 8
            msg = si_by_tc.get(tc, si_by_tc.get(2, l2_fill()))
            ts0 = xcch_bursts(msg, tsc)[t3 - 2]
        elif t3 == 50:
            ts0 = DUMMY
        else:
            base = next((b for b in R.CCCH_BLOCKS if b <= t3 < b + 4), None)
            ts0 = xcch_bursts(ccch or l2_fill(), tsc)[t3 - base] if base is not None else DUMMY
        for ts in range(8):
            burst = ts0 if ts == 0 else DUMMY
            guard = 9 if ts in (0, 4) else 8          # 8,25 bits en moyenne : 1250 bits par trame
            bits.append(np.r_[burst, np.zeros(guard, np.uint8)])
    allbits = np.concatenate(bits)
    return gmsk(allbits, sps)
