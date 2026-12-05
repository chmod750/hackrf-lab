"""Émetteur LTE synthétique (tests uniquement) : PSS/SSS, CRS, PBCH, PCFICH,
PDCCH (DCI 1A ou 1C, SI-RNTI) et SIB1 sur le PDSCH. Rien n'est émis par radio :
ces échantillons ne servent qu'à vérifier le décodeur."""
from __future__ import annotations

import numpy as np

from . import lte as L


def mib_bits(n_rb, sfn, ng_idx=0, ext=False):
    bw = L.NRB_LIST.index(n_rb)
    v = (bw << 21) | (int(ext) << 20) | (ng_idx << 18) | ((sfn >> 2) << 10)
    return L.int_bits(v, 24)


def sib1_bytes(mcc="001", mnc="01", tac=0x1234, cid=0xABCDE01, band=20, sched=((16, []),), window_ms=5):
    """SIB1 minimal codé en UPER (pour les tests)."""
    b = []

    def put(v, n):
        b.extend((v >> (n - 1 - i)) & 1 for i in range(n))

    put(0, 1)        # c1
    put(1, 1)        # SIB1
    put(0, 3)        # p-Max, tdd-Config, nonCriticalExtension absents
    put(0, 1)        # csg-Identity absent
    put(0, 3)        # 1 PLMN
    put(1, 1)        # mcc présent
    for d in mcc:
        put(int(d), 4)
    put(1 if len(mnc) == 3 else 0, 1)
    for d in mnc:
        put(int(d), 4)
    put(1, 1)        # notReserved
    put(tac, 16)
    put(cid, 28)
    put(1, 1)        # notBarred
    put(1, 1)        # notAllowed
    put(0, 1)        # csg-Indication false
    put(0, 1)        # pas de q-RxLevMinOffset
    put(6, 6)        # q-RxLevMin = (6-70)*2 = -128 dBm
    put(band - 1, 6)
    put(len(sched) - 1, 5)
    for per, sibs in sched:
        put(L.lte_rrc.SI_PERIODS.index(per), 3)
        put(len(sibs), 5)
        for s in sibs:
            put(0, 1)
            put(s - 3, 4)
    put(L.lte_rrc.SI_WINDOWS.index(window_ms), 3)   # si-WindowLength
    put(7, 5)        # valueTag
    while len(b) % 8:
        b.append(0)
    return np.packbits(np.array(b, np.uint8)).tobytes()


def si_bytes(sibs, seed=0):
    """Message SystemInformation de test : SIB de la racine (2–11, contenu aléatoire non délimité, donc en
    dernier) ou d'extension (12+, type ouvert de 3 octets)."""
    rng = np.random.default_rng(seed)
    b = []

    def put(v, n):
        b.extend((v >> (n - 1 - i)) & 1 for i in range(n))

    put(0, 1)
    put(0, 1)        # systemInformation
    put(0, 1)        # systemInformation-r8
    put(0, 1)        # pas de nonCriticalExtension
    put(len(sibs) - 1, 5)
    for s in sibs:
        if s <= 11:
            put(0, 1)
            put(s - 2, 4)
            b.extend(rng.integers(0, 2, 40).tolist())
        else:
            put(1, 1)
            put(0, 1)
            put(L.lte_rrc.SIB_EXT.index(str(s)), 6)
            put(0, 1)
            put(3, 7)
            b.extend(rng.integers(0, 2, 24).tolist())
    while len(b) % 8:
        b.append(0)
    return np.packbits(np.array(b, np.uint8)).tobytes()


class Enb:
    def __init__(self, cell=123, n_rb=25, ports=2, ng_idx=1, cfi=2, sib1=None, dci_fmt="1A",
                 rb_start=4, mcs=None, load=True, seed=1, si=None, si_window=10):
        self.cell, self.n_rb, self.ports, self.cfi = cell, n_rb, ports, cfi
        self.ng_idx = ng_idx
        self.ng = (1 / 6, 1 / 2, 1, 2)[ng_idx]
        self.sib1 = sib1 if sib1 is not None else sib1_bytes()
        self.dci_fmt = dci_fmt
        self.rb_start = rb_start
        self.mcs = mcs
        self.load = load
        self.rng = np.random.default_rng(seed)
        self.K = 12 * n_rb
        self.si = si or []            # [(période en trames, octets du message SI)], dans l'ordre du SIB1
        self.si_window = si_window

    def _payload(self, sfn, sf):
        """Message diffusé dans cette sous-trame : (octets, rv) ou None."""
        if sf == 5 and sfn % 2 == 0:
            return self.sib1, L.sib1_rv(sfn)
        for n, (T, data) in enumerate(self.si):
            x = n * self.si_window
            if (sfn - x // 10) % T == 0 and sf == x % 10:
                return data, 0
        return None

    def _crs(self, g, sf):
        for p in range(self.ports):
            for l in L.crs_symbols(p):
                ns = 2 * sf + l // 7
                g[p, l, L.crs_k(p, l % 7, ns, self.cell, self.n_rb)] = L.crs_values(self.cell, ns, l % 7, self.n_rb)

    def _sched(self, payload, rv):
        """DCI et blocs d'un message diffusé (SIB1 ou SI) → (bits DCI, prb, tbs, rv)."""
        n_rb = self.n_rb
        nbits = len(payload) * 8
        if self.dci_fmt == "1A":
            for nprb in (2, 3):
                for mcs in range(27):
                    if L.TBS_1A[nprb][mcs] >= nbits and (self.mcs is None or mcs >= self.mcs):
                        break
                else:
                    continue
                break
            tbs = L.TBS_1A[nprb][mcs]
            Lr = 4 if tbs > 300 else 3
            start = min(self.rb_start, n_rb - Lr)
            riv = L.to_riv(Lr, start, n_rb)
            s1a, _ = L.dci_sizes(n_rb)
            v = []
            for val, n in ((1, 1), (0, 1), (riv, L.riv_bits(n_rb)), (mcs, 5), (0, 3), (0, 1), (rv, 2),
                           (1 if nprb == 3 else 0, 2)):
                v.extend(L.int_bits(val, n))
            v += [0] * (s1a - len(v))
            prb = (list(range(start, start + Lr)),) * 2
            return np.array(v, np.uint8), prb, tbs, rv
        step = 2 if n_rb < 50 else 4
        itbs = next(i for i, t in enumerate(L.TBS_1C) if t >= nbits)
        tbs = L.TBS_1C[itbs]
        nv = L.n_vrb_dl(n_rb) // step
        Lp, sp = 2, self.rb_start // step
        v = []
        if n_rb >= 50:
            v.extend([0])
        v.extend(L.int_bits(L.to_riv(Lp, sp, nv), L.riv_bits(nv)))
        v.extend(L.int_bits(itbs, 5))
        prb = L.distributed_prbs(n_rb, Lp * step, sp * step, True)
        return np.array(v, np.uint8), prb, tbs, rv

    def subframe(self, sfn, sf):
        n_rb, cell, ports = self.n_rb, self.cell, self.ports
        g = np.zeros((ports, 14, self.K), complex)
        self._crs(g, sf)
        used = np.zeros((14, self.K), bool)
        used |= L.crs_mask(n_rb, cell, ports)
        c0 = 6 * n_rb - 36
        if sf in (0, 5):
            g[0, 6, c0 + 5:c0 + 67] = L.pss_seq(cell % 3)
            g[0, 5, c0 + 5:c0 + 67] = L.sss_seq(cell // 3, cell % 3, sf)
            used[5:7, c0:c0 + 72] = True
        if sf == 0:
            bits = mib_bits(n_rb, sfn, self.ng_idx)
            crc = L.crc16(bits) ^ L.int_bits(L.PBCH_MASK[ports], 16)
            d = L.conv_encode(np.r_[bits, crc])
            e = L.conv_rate_match(d, 1920)
            e = e ^ L.gold(cell, 1920)
            i = sfn % 4
            sym = L.qpsk_mod(e[480 * i:480 * i + 480])
            y = L.txd_encode(sym, ports)
            ls, ks = L._pbch_res(cell, n_rb)
            g[:, ls, ks] = y
            used[7:11, c0:c0 + 72] = True
        # PCFICH
        regs, pcf, phich, quad, n_cce = L.control_layout(n_rb, cell, ports, self.ng, False, self.cfi)
        cw = L.CFI_CW[self.cfi - 1] ^ L.gold((sf + 1) * (2 * cell + 1) * (1 << 9) + cell, 32)
        self._put_regs(g, regs, pcf, L.txd_encode(L.qpsk_mod(cw), ports))
        # PDCCH (+ PDSCH SIB1 dans la sous-trame 5 des trames paires)
        nbits = 72 * n_cce
        pd = np.full(nbits, -1, int)
        pl = self._payload(sfn, sf)
        if pl is not None:
            payload, rv = pl
            dci, prb, tbs, rv = self._sched(payload, rv)
            crc = L.crc16(dci) ^ L.int_bits(L.SI_RNTI, 16)
            Lagg = 4
            e = L.conv_rate_match(L.conv_encode(np.r_[dci, crc]), 72 * Lagg)
            pd[0:72 * Lagg] = e
            # PDSCH
            data = np.unpackbits(np.frombuffer(payload, np.uint8))
            data = np.r_[data, np.zeros(tbs - len(data), np.uint8)]
            blk = np.r_[data, L.crc24a(data)]
            K = L.cb_size(len(blk))
            F = K - len(blk)
            dd = L.turbo_encode(np.r_[np.zeros(F, np.uint8), blk])
            l0 = self.cfi + 1 if n_rb <= 10 else self.cfi
            ls, ks = L.pdsch_res(n_rb, cell, ports, prb, l0, sf)
            if ports == 4 and len(ls) % 4:
                ls, ks = ls[:len(ls) - len(ls) % 4], ks[:len(ks) - len(ks) % 4]
            E = 2 * len(ls)
            ee = L.turbo_rate_match(dd, F, rv, E)
            ee = ee ^ L.gold((L.SI_RNTI << 14) + (sf << 9) + cell, E)
            y = L.txd_encode(L.qpsk_mod(ee), ports)
            g[:, ls, ks] = y
            used[ls, ks] = True
        valid = pd >= 0
        if valid.any():
            sc = L.gold(sf * (1 << 9) + cell, nbits)
            b = np.where(valid, pd ^ sc, 0)
            sym = L.qpsk_mod(b)
            sym[~valid.reshape(-1, 2)[:, 0]] = 0
            self._put_regs(g, regs, quad, L.txd_encode(sym, ports))
        # remplissage aléatoire (charge) hors zone de contrôle : load=True remplit tout, load=0,3 environ 30 %
        # des RB (tirés au hasard à chaque sous-trame)
        if self.load:
            l0 = self.cfi + 1 if n_rb <= 10 else self.cfi
            free = ~used
            free[:l0] = False
            if self.load is not True:
                off = np.repeat(self.rng.random(n_rb) >= float(self.load), 12)
                free[:, off] = False
            n = int(free.sum())
            rnd = L.qpsk_mod(self.rng.integers(0, 2, 2 * n))
            g[0][free] = rnd * 0.8
        return g

    def _put_regs(self, g, regs, idx, y):
        ls = np.repeat([regs[i][0] for i in idx], 4)
        ks = np.concatenate([regs[i][1] for i in idx])
        g[:, ls, ks] = y

    def frames(self, sfn0, nframes, gains=None):
        """Échantillons à 15 kHz × NFFT. gains : gain complexe par port (canal plat)."""
        gains = gains if gains is not None else [1, 0.7j, -0.5, 0.4 - 0.3j][:self.ports]
        out = []
        for f in range(nframes):
            sfn = (sfn0 + f) % 1024
            for sf in range(10):
                g = self.subframe(sfn, sf)
                s = sum(gains[p] * L.ofdm_mod(g[p], self.n_rb) for p in range(self.ports))
                out.append(s)
        return np.concatenate(out)
