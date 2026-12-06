"""Liaison ctypes minimale vers libbladeRF (bladeRF 2.0 micro, réception uniquement).

Même usage que hackrf_dev.HackRF : réglages pendant la réception, données livrées par `on_data(bytes)`.
Les échantillons sont des entiers 16 bits I,Q entrelacés (format SC16 Q11 du bladeRF : 12 bits utiles,
pleine échelle ±2048), décalés de 4 bits à gauche pour occuper toute l'échelle 16 bits (±32768) :
le fichier .cs16 écrit tel quel se relit comme n'importe quel cs16.
"""
import ctypes
import ctypes.util
import threading
import time

import numpy as np

_CANDIDATES = [
    ctypes.util.find_library("bladeRF"),
    "/usr/local/lib/libbladeRF.so.2",
    "/usr/local/lib/libbladeRF.so",
    "libbladeRF.so.2",
]

RX0 = 0                  # BLADERF_CHANNEL_RX(0)
LAYOUT_RX_X1 = 0         # BLADERF_RX_X1
FORMAT_SC16_Q11 = 0      # BLADERF_FORMAT_SC16_Q11
GAIN_MGC = 1             # BLADERF_GAIN_MGC (gain manuel)
# filtre FIR de réception de la puce. DEC1 (défaut) : bruit le plus bas au centre, mais qui remonte d'environ
# 12 dB vers ±0,43 × l'échantillonnage (mise en forme du bruit du convertisseur) ; DEC2 : bruit plat jusqu'aux
# bords, 2 à 3 dB plus haut au centre. Le Live et les captures gardent DEC1, le balayage prend DEC2.
RXFIR_DEC1, RXFIR_DEC2 = 2, 3
ERR_IO, ERR_TIMEOUT, ERR_NODEV = -5, -6, -7

FREQ_MIN, FREQ_MAX = 70e6, 6e9      # plage acceptée par libbladeRF pour le bladeRF 2.0 (accord refusé sous 70 MHz)
SR_MIN, SR_MAX = 520834, 61.44e6    # au-delà de 40 Méch/s en 16 bits, l'USB 3 sature : on s'en tient à 40
SR_PRACTICAL_MAX = 40e6
BW_MIN, BW_MAX = 200e3, 56e6

_lib = None
_lib_lock = threading.Lock()


class BladeRFError(RuntimeError):
    pass


class DevInfo(ctypes.Structure):
    _fields_ = [
        ("backend", ctypes.c_int),
        ("serial", ctypes.c_char * 33),
        ("usb_bus", ctypes.c_uint8),
        ("usb_addr", ctypes.c_uint8),
        ("instance", ctypes.c_uint),
        ("manufacturer", ctypes.c_char * 33),
        ("product", ctypes.c_char * 33),
    ]


class Range(ctypes.Structure):
    _fields_ = [("min", ctypes.c_int64), ("max", ctypes.c_int64), ("step", ctypes.c_int64), ("scale", ctypes.c_float)]


def lib():
    global _lib
    with _lib_lock:
        if _lib is not None:
            return _lib
        last = None
        for path in _CANDIDATES:
            if not path:
                continue
            try:
                l = ctypes.CDLL(path)
                break
            except OSError as e:
                last = e
        else:
            raise BladeRFError(f"libbladeRF introuvable ({last})")
        vp, i, u, u64 = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint64
        sig = {
            "bladerf_open": ([ctypes.POINTER(vp), ctypes.c_char_p], i),
            "bladerf_close": ([vp], None),
            "bladerf_get_device_list": ([ctypes.POINTER(ctypes.POINTER(DevInfo))], i),
            "bladerf_free_device_list": ([ctypes.POINTER(DevInfo)], None),
            "bladerf_set_frequency": ([vp, i, u64], i),
            "bladerf_set_sample_rate": ([vp, i, u, ctypes.POINTER(u)], i),
            "bladerf_set_bandwidth": ([vp, i, u, ctypes.POINTER(u)], i),
            "bladerf_set_gain_mode": ([vp, i, i], i),
            "bladerf_set_gain": ([vp, i, i], i),
            "bladerf_get_gain": ([vp, i, ctypes.POINTER(i)], i),
            "bladerf_get_gain_range": ([vp, i, ctypes.POINTER(ctypes.POINTER(Range))], i),
            "bladerf_set_bias_tee": ([vp, i, ctypes.c_bool], i),
            "bladerf_enable_module": ([vp, i, ctypes.c_bool], i),
            "bladerf_sync_config": ([vp, i, i, u, u, u, u], i),
            "bladerf_sync_rx": ([vp, vp, u, vp, u], i),
            "bladerf_strerror": ([i], ctypes.c_char_p),
            "bladerf_log_set_verbosity": ([i], None),
            "bladerf_set_rfic_rx_fir": ([vp, i], i),
            "bladerf_set_tuning_mode": ([vp, i], i),
        }
        for name, (args, res) in sig.items():
            f = getattr(l, name)
            f.argtypes = args
            f.restype = res
        l.bladerf_log_set_verbosity(4)  # erreurs seulement (pas d'avertissements sur la console du serveur)
        _lib = l
        return l


def _check(r, what):
    if r != 0:
        name = lib().bladerf_strerror(r).decode(errors="replace")
        raise BladeRFError(f"{what} : {name} ({r})")


def devices():
    """Numéros de série des bladeRF branchés ([] si aucun ou bibliothèque absente)."""
    try:
        l = lib()
    except BladeRFError:
        return []
    lst = ctypes.POINTER(DevInfo)()
    n = l.bladerf_get_device_list(ctypes.byref(lst))
    if n <= 0:
        return []
    try:
        return [lst[k].serial.decode(errors="replace") for k in range(n)]
    finally:
        l.bladerf_free_device_list(lst)


class BladeRF:
    kind = "bladerf"
    fmt = "cs16"

    BLOCK = 65536          # échantillons complexes par lecture (≈ 3 ms à 20 Méch/s)

    def __init__(self):
        self.dev = ctypes.c_void_p()
        self.on_data = None  # fonction(bytes) : int16 I,Q entrelacés, pleine échelle ±32768
        self.on_error = None  # fonction(message) : radio perdue pendant la réception (le flux s'est arrêté)
        self.on_lost = None   # fonction(nombre de blocs) : échantillons jetés par libbladeRF, faute d'être lus à temps
        self.lost = 0
        self.streaming = False
        self.sr = 2e6
        self.gain = None
        self._thread = None
        self._stop = threading.Event()
        self._cfg_lock = threading.Lock()  # réglages et lecture ne se croisent pas (libbladeRF n'est pas réentrante)

    # ------------------------------------------------------------ ouverture
    def open(self):
        _check(lib().bladerf_open(ctypes.byref(self.dev), None), "Ouverture du bladeRF")
        _check(lib().bladerf_set_gain_mode(self.dev, RX0, GAIN_MGC), "Gain manuel")
        # réglage de la puce conservé d'une ouverture à l'autre : on repart toujours du filtre par défaut
        _check(lib().bladerf_set_rfic_rx_fir(self.dev, RXFIR_DEC1), "Filtre de réception")

    def close(self):
        if self.dev:
            if self.streaming:
                self.stop_rx()
            lib().bladerf_close(self.dev)
            self.dev = ctypes.c_void_p()

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        try:
            self.set_bias_tee(False)
        except Exception:
            pass
        self.close()

    # ------------------------------------------------------------ réglages
    def _set(self, fn, *args, what):
        with self._cfg_lock:
            _check(fn(self.dev, *args), what)

    def set_freq(self, hz):
        self._set(lib().bladerf_set_frequency, RX0, int(hz), what="Réglage fréquence")

    def set_sample_rate(self, sr):
        actual = ctypes.c_uint()
        self._set(lib().bladerf_set_sample_rate, RX0, int(round(sr)), ctypes.byref(actual),
                  what="Réglage échantillonnage")
        self.sr = float(actual.value)
        return self.sr

    def set_bb_filter(self, bw):
        actual = ctypes.c_uint()
        bw = int(min(max(bw, BW_MIN), BW_MAX))
        self._set(lib().bladerf_set_bandwidth, RX0, bw, ctypes.byref(actual), what="Filtre bande de base")
        return actual.value

    def gain_range(self):
        r = ctypes.POINTER(Range)()
        self._set(lib().bladerf_get_gain_range, RX0, ctypes.byref(r), what="Plage de gain")
        return int(r.contents.min * r.contents.scale), int(r.contents.max * r.contents.scale)

    def set_gain(self, db):
        lo, hi = self.gain_range()
        self.gain = int(min(max(round(db), lo), hi))
        self._set(lib().bladerf_set_gain, RX0, self.gain, what="Gain")

    def set_gains(self, p):
        """Gain du bladeRF d'après un dictionnaire de réglages (gain, en dB)."""
        self.set_gain(p["gain"])

    def get_gain(self):
        g = ctypes.c_int()
        self._set(lib().bladerf_get_gain, RX0, ctypes.byref(g), what="Lecture du gain")
        return g.value

    def set_tuning_fpga(self):
        """Accord exécuté par le FPGA (≈ 6 ms au lieu de 18). Remet le filtre de réception à DEC1 :
        à appeler avant set_rx_fir."""
        self._set(lib().bladerf_set_tuning_mode, 1, what="Mode d'accord")

    def set_rx_fir(self, mode):
        self._set(lib().bladerf_set_rfic_rx_fir, mode, what="Filtre de réception")

    def set_bias_tee(self, on):
        self._set(lib().bladerf_set_bias_tee, RX0, bool(on), what="Alimentation antenne")

    # ------------------------------------------------------------ flux
    def _sync_start(self, block):
        l = lib()
        # 16 tampons de `block` échantillons (multiple de 1024), 8 transferts USB en vol, délai 3,5 s
        _check(l.bladerf_sync_config(self.dev, LAYOUT_RX_X1, FORMAT_SC16_Q11, 16, block, 8, 3500), "Configuration du flux")
        _check(l.bladerf_enable_module(self.dev, RX0, True), "Démarrage réception")
        # le gain réglé avant la première activation de la réception n'est pas appliqué par la puce (AD9361) :
        # on le redonne une fois la réception active
        if self.gain is not None:
            _check(l.bladerf_set_gain(self.dev, RX0, self.gain), "Gain")

    def _sync_stop(self):
        lib().bladerf_enable_module(self.dev, RX0, False)

    def _read(self, buf, n):
        with self._cfg_lock:
            r = lib().bladerf_sync_rx(self.dev, buf.ctypes.data, n, None, 3500)
        if r != 0:
            e = BladeRFError(f"Lecture : {lib().bladerf_strerror(r).decode(errors='replace')} ({r})")
            e.code = r
            raise e
        np.left_shift(buf, 4, out=buf)  # 12 bits → pleine échelle 16 bits

    # Pertes : libbladeRF jette sans rien dire les tampons que l'application n'a pas lus à temps, et l'horodatage
    # matériel (format SC16_Q11_META) reste à 0 avec ce FPGA. On compare donc les échantillons reçus au temps
    # écoulé : la radio en produit exactement sr par seconde ; un retard qui dépasse ce que les tampons USB peuvent
    # contenir (plus une marge pour la gigue de l'ordinateur) est une perte.
    LOSS_MARGIN_S = 0.05
    FATAL_TIMEOUTS = 2          # délais d'attente de suite (3,5 s chacun) avant de déclarer la radio perdue

    def start_rx(self):
        self._sync_start(self.BLOCK)
        self._stop.clear()
        self.streaming = True
        self.lost = 0           # échantillons perdus (estimation)

        def loop():
            buf = np.empty(2 * self.BLOCK, np.int16)
            t0, got, timeouts = None, 0, 0
            slack = 16 * self.BLOCK            # tampons de _sync_start
            while not self._stop.is_set():
                try:
                    self._read(buf, self.BLOCK)
                    timeouts = 0
                except BladeRFError as e:
                    if self._stop.is_set():
                        break
                    if e.code == ERR_TIMEOUT:
                        timeouts += 1
                    if e.code != ERR_TIMEOUT or timeouts >= self.FATAL_TIMEOUTS:
                        self.streaming = False
                        msg = "bladeRF débranché ou bloqué" + (f" ({e})" if e.code != ERR_TIMEOUT else
                                                               " (plus aucune donnée)")
                        if self.on_error:
                            try:
                                self.on_error(msg)
                            except Exception:
                                pass
                        break
                    continue
                now = time.monotonic()
                if t0 is None:          # référence après le premier bloc (démarrage du flux)
                    t0, got = now, 0
                else:
                    got += self.BLOCK
                    late = self.sr * (now - t0) - got - slack - self.sr * self.LOSS_MARGIN_S
                    if late > self.BLOCK:       # perte : on recale la référence pour ne la compter qu'une fois
                        n = int(late // self.BLOCK) * self.BLOCK
                        self.lost += n
                        got += n
                        if self.on_lost:
                            try:
                                self.on_lost(n // self.BLOCK)
                            except Exception:
                                pass
                if self.on_data:
                    try:
                        self.on_data(buf.tobytes())
                    except Exception:  # ne jamais arrêter la lecture pour une erreur de traitement
                        pass

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop_rx(self):
        if self.streaming:
            self._stop.set()
            if self._thread:
                self._thread.join(timeout=5)
                self._thread = None
            self._sync_stop()
            self.streaming = False

    def chunks(self, n):
        """Flux continu : blocs successifs de n échantillons complexes (int16 entrelacés, tableau neuf à chaque
        bloc). Le flux s'arrête quand le générateur est fermé."""
        self._sync_start(16384)
        try:
            while True:
                buf = np.empty(2 * n, np.int16)
                self._read(buf, n)
                yield buf
        finally:
            self._sync_stop()

    def read_samples(self, n, skip=0):
        """Lecture bloquante de n échantillons complexes (flux démarré puis arrêté ici) → int16 entrelacés.
        `skip` échantillons sont lus puis jetés au début (régime transitoire après un accord)."""
        block = 32768
        n_all = n + skip
        out = np.empty(2 * ((n_all + block - 1) // block) * block, np.int16)
        self._sync_start(block)
        try:
            for k in range(0, len(out) // 2, block):
                self._read(out[2 * k:2 * (k + block)], block)
        finally:
            self._sync_stop()
        return out[2 * skip:2 * n_all]
