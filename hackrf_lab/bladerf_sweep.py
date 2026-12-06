"""Balayage logiciel avec le bladeRF (équivalent de hackrf_sweep, qui n'existe pas pour lui).

Pas de 20 MHz alignés sur les multiples de 20 MHz (comme hackrf_sweep : le repérage des artefacts de
l'inventaire reste valable). À chaque pas : accord en mode FPGA (≈ 6 ms), échantillons encore en route
jetés (ceux des transferts USB lancés avant l'accord), puis quelques milliers d'échantillons à 28 Méch/s,
spectre moyen (fenêtre de Blackman-Harris) dont on garde les 20 MHz centraux, raie DC remplacée par
ses voisines. Environ 2,5 GHz balayés par seconde. Filtre de réception DEC2 : bruit plat sur les 20 MHz.

Les lignes produites ont la forme de celles de hackrf_sweep : (début Hz, largeur de point Hz, valeurs dB).
"""
from __future__ import annotations

import math

import numpy as np

from . import bladerf_dev
from .dsp import psd_db

SR = 28e6               # 20 MHz utiles au centre, bords du filtre anti-repliement (±14 MHz) écartés
STEP = 20e6
BLOCK = 4096            # échantillons par tampon USB
TRANSFERS = 4           # transferts en vol : autant de tampons encore à l'ancienne fréquence après un accord
BUFFERS = 8
DISCARD = (TRANSFERS + 1) * BLOCK


def centers(f0_hz, f1_hz):
    """Centres des pas de 20 MHz couvrant [f0, f1], bords des pas sur les multiples de 20 MHz."""
    lo = max(f0_hz, bladerf_dev.FREQ_MIN)
    k0 = int(math.floor(lo / STEP))
    k1 = int(math.ceil(min(f1_hz, bladerf_dev.FREQ_MAX) / STEP))
    out = [(k + 0.5) * STEP for k in range(k0, max(k1, k0 + 1))]
    return [c for c in out if bladerf_dev.FREQ_MIN <= c <= bladerf_dev.FREQ_MAX]


class Sweeper:
    """Balayages successifs avec un bladeRF ouvert. `bin_hz` : largeur de point voulue."""

    def __init__(self, dev, bin_hz, gain):
        self.dev = dev
        self.nfft = max(16, int(round(SR / bin_hz)))
        self.bw = SR / self.nfft
        self.keep = int(round(STEP / self.bw))
        self.navg = max(8, 16384 // self.nfft)
        # accord ≈ 6 ms au lieu de 18 ; à régler avant le filtre (changer de mode le remet à DEC1)
        dev.set_tuning_fpga()
        dev.set_rx_fir(bladerf_dev.RXFIR_DEC2)    # bruit plat sur toute la largeur (voir bladerf_dev)
        dev.set_sample_rate(SR)
        dev.set_bb_filter(SR)
        dev.set_gain(gain)
        self.buf = np.empty(2 * max(DISCARD, self.nfft * self.navg + BLOCK), np.int16)
        self._started = False

    def _start(self):
        l = bladerf_dev.lib()
        bladerf_dev._check(l.bladerf_sync_config(self.dev.dev, bladerf_dev.LAYOUT_RX_X1, bladerf_dev.FORMAT_SC16_Q11,
                                                 BUFFERS, BLOCK, TRANSFERS, 3500), "Configuration du flux")
        bladerf_dev._check(l.bladerf_enable_module(self.dev.dev, bladerf_dev.RX0, True), "Démarrage réception")
        if self.dev.gain is not None:
            l.bladerf_set_gain(self.dev.dev, bladerf_dev.RX0, self.dev.gain)
        self._started = True

    def stop(self):
        if self._started:
            self.dev._sync_stop()
            self._started = False

    def _read(self, n):
        """n échantillons complexes (n multiple de BLOCK) dans self.buf."""
        for k in range(0, n, BLOCK):
            self.dev._read(self.buf[2 * k:2 * (k + BLOCK)], BLOCK)
        return self.buf[:2 * n]

    def step(self, fc):
        """Un pas : (début Hz, largeur de point Hz, valeurs dB) pour les 20 MHz centrés sur fc."""
        self.dev.set_freq(fc)
        self._read(DISCARD)
        need = self.nfft * self.navg
        raw = self._read(int(math.ceil(need / BLOCK)) * BLOCK)
        x = raw[:2 * need].astype(np.float32).view(np.complex64) * (1 / 32768)
        p = psd_db(x, self.nfft)
        c = self.nfft // 2
        if self.nfft >= 16:       # raie DC du récepteur : remplacée par la moyenne de ses voisines
            p[c - 1:c + 2] = 0.5 * (p[c - 2] + p[c + 2])
        a = c - self.keep // 2
        v = p[a:a + self.keep]
        return fc - self.keep / 2 * self.bw, self.bw, v

    def sweep(self, f0_hz, f1_hz):
        """Un balayage complet → liste de lignes (début, largeur de point, valeurs)."""
        if not self._started:
            self._start()
        return [self.step(fc) for fc in centers(f0_hz, f1_hz)]


def rows_to_spectrum(rows):
    """Lignes d'un balayage → (fréquences, valeurs) triées et concaténées."""
    rows = sorted(rows, key=lambda r: r[0])
    f = np.concatenate([lo + (np.arange(len(v)) + 0.5) * bw for lo, bw, v in rows])
    return f, np.concatenate([v for _, _, v in rows])


def run(f0_hz, f1_hz, bin_hz, gain, sweeps, stop=None, on_sweep=None):
    """`sweeps` balayages (ou sans fin si None, jusqu'à stop.is_set()) → (fréquences, matrice dB, largeur de point)."""
    out, f = [], None
    with bladerf_dev.BladeRF() as dev:
        sw = Sweeper(dev, bin_hz, gain)
        try:
            k = 0
            while sweeps is None or k < sweeps:
                if stop is not None and stop.is_set():
                    break
                rows = sw.sweep(f0_hz, f1_hz)
                if on_sweep:
                    on_sweep(rows)
                else:
                    f, v = rows_to_spectrum(rows)
                    out.append(v)
                k += 1
        finally:
            sw.stop()
    if on_sweep:
        return None
    if not out:
        raise RuntimeError("aucune donnée de balayage")
    return f, np.array(out), sw.bw
