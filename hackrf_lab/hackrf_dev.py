"""Liaison ctypes minimale vers libhackrf (réception uniquement).

On pilote la radio directement via la bibliothèque C plutôt qu'avec
hackrf_transfer : cela permet de changer fréquence et gains *pendant*
le streaming, sans redémarrer quoi que ce soit.
"""
import ctypes
import ctypes.util
import threading

_CANDIDATES = [
    ctypes.util.find_library("hackrf"),
    "/usr/local/lib/libhackrf.so.0",
    "/usr/local/lib/libhackrf.so",
    "libhackrf.so.0",
]


class Transfer(ctypes.Structure):
    _fields_ = [
        ("device", ctypes.c_void_p),
        ("buffer", ctypes.POINTER(ctypes.c_uint8)),
        ("buffer_length", ctypes.c_int),
        ("valid_length", ctypes.c_int),
        ("rx_ctx", ctypes.c_void_p),
        ("tx_ctx", ctypes.c_void_p),
    ]


class DeviceList(ctypes.Structure):
    _fields_ = [
        ("serial_numbers", ctypes.POINTER(ctypes.c_char_p)),
        ("usb_board_ids", ctypes.c_void_p),
        ("usb_device_index", ctypes.c_void_p),
        ("devicecount", ctypes.c_int),
        ("usb_devices", ctypes.c_void_p),
        ("usb_devicecount", ctypes.c_int),
    ]


CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(Transfer))

_lib = None
_lib_lock = threading.Lock()


class HackRFError(RuntimeError):
    pass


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
            raise HackRFError(f"libhackrf introuvable ({last})")

        vp, i, u8, u32, u64 = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_uint64
        sig = {
            "hackrf_init": ([], i),
            "hackrf_exit": ([], i),
            "hackrf_open": ([ctypes.POINTER(vp)], i),
            "hackrf_close": ([vp], i),
            "hackrf_start_rx": ([vp, CALLBACK, vp], i),
            "hackrf_stop_rx": ([vp], i),
            "hackrf_is_streaming": ([vp], i),
            "hackrf_set_freq": ([vp, u64], i),
            "hackrf_set_sample_rate": ([vp, ctypes.c_double], i),
            "hackrf_set_baseband_filter_bandwidth": ([vp, u32], i),
            "hackrf_compute_baseband_filter_bw": ([u32], u32),
            "hackrf_set_lna_gain": ([vp, u32], i),
            "hackrf_set_vga_gain": ([vp, u32], i),
            "hackrf_set_amp_enable": ([vp, u8], i),
            "hackrf_set_antenna_enable": ([vp, u8], i),
            "hackrf_error_name": ([i], ctypes.c_char_p),
            "hackrf_device_list": ([], ctypes.POINTER(DeviceList)),
            "hackrf_device_list_free": ([ctypes.POINTER(DeviceList)], None),
        }
        for name, (args, res) in sig.items():
            f = getattr(l, name)
            f.argtypes = args
            f.restype = res
        r = l.hackrf_init()
        if r != 0:
            raise HackRFError(f"hackrf_init: {l.hackrf_error_name(r).decode()}")
        _lib = l
        return l


def _check(r, what):
    if r != 0:
        name = lib().hackrf_error_name(r).decode(errors="replace")
        raise HackRFError(f"{what}: {name} ({r})")


def devices():
    """Numéros de série des HackRF branchés ([] si aucun ou bibliothèque absente). N'ouvre pas l'appareil."""
    try:
        l = lib()
    except HackRFError:
        return []
    lst = l.hackrf_device_list()
    if not lst:
        return []
    try:
        d = lst.contents
        return [(d.serial_numbers[k] or b"").decode(errors="replace").lstrip("0") or "?" for k in range(d.devicecount)]
    finally:
        l.hackrf_device_list_free(lst)


class HackRF:
    kind = "hackrf"
    fmt = "cs8"

    def __init__(self):
        self.dev = ctypes.c_void_p()
        self._cb = None
        self.on_data = None  # fonction(bytes)
        self.streaming = False

    def open(self):
        _check(lib().hackrf_open(ctypes.byref(self.dev)), "Ouverture du HackRF")

    def close(self):
        if self.dev:
            if self.streaming:
                self.stop_rx()
            lib().hackrf_close(self.dev)
            self.dev = ctypes.c_void_p()

    def set_freq(self, hz):
        _check(lib().hackrf_set_freq(self.dev, int(hz)), "Réglage fréquence")

    def set_sample_rate(self, sr):
        _check(lib().hackrf_set_sample_rate(self.dev, float(sr)), "Réglage échantillonnage")

    def set_bb_filter(self, bw):
        real = lib().hackrf_compute_baseband_filter_bw(int(bw))
        _check(lib().hackrf_set_baseband_filter_bandwidth(self.dev, real), "Filtre bande de base")
        return real

    def set_lna(self, db):
        _check(lib().hackrf_set_lna_gain(self.dev, int(db) // 8 * 8), "Gain LNA")

    def set_vga(self, db):
        _check(lib().hackrf_set_vga_gain(self.dev, int(db) // 2 * 2), "Gain VGA")

    def set_amp(self, on):
        _check(lib().hackrf_set_amp_enable(self.dev, 1 if on else 0), "Ampli RF")

    def set_gains(self, p):
        """Gains du HackRF d'après un dictionnaire de réglages (lna, vga, amp)."""
        self.set_lna(p["lna"])
        self.set_vga(p["vga"])
        self.set_amp(p["amp"])

    def set_bias_tee(self, on):
        _check(lib().hackrf_set_antenna_enable(self.dev, 1 if on else 0), "Alimentation antenne")

    def start_rx(self):
        def _callback(tptr):
            t = tptr.contents
            if self.on_data and t.valid_length > 0:
                try:
                    self.on_data(ctypes.string_at(t.buffer, t.valid_length))
                except Exception:  # ne jamais lever dans le thread libusb
                    pass
            return 0

        self._cb = CALLBACK(_callback)  # garder une référence !
        _check(lib().hackrf_start_rx(self.dev, self._cb, None), "Démarrage réception")
        self.streaming = True

    def stop_rx(self):
        if self.streaming:
            lib().hackrf_stop_rx(self.dev)
            self.streaming = False
