"""Briques de traitement du signal (avec état, pour traiter un flux par blocs)."""
import numpy as np
from scipy import fft as sfft
from scipy import signal

TWO_PI = 2 * np.pi


def lowpass_sos(cutoff, fs, order=8):
    wn = min(max(cutoff / (fs / 2), 1e-6), 0.98)
    return signal.butter(order, wn, output="sos")


def iq_from_bytes(raw: bytes) -> np.ndarray:
    """Octets HackRF (int8 I,Q entrelacés) -> complexe normalisé [-1, 1]."""
    a = np.frombuffer(raw, dtype=np.int8).astype(np.float32) * (1 / 128)
    return a.view(np.complex64)


def psd_db(x: np.ndarray, nfft: int) -> np.ndarray:
    """Densité spectrale moyenne en dBFS (0 dB = sinus pleine échelle)."""
    n = len(x) // nfft
    if n == 0:
        x = np.pad(x, (0, nfft - len(x)))
        n = 1
    w = signal.windows.blackmanharris(nfft).astype(np.float32)
    frames = x[: n * nfft].reshape(n, nfft) * w
    f = sfft.fft(frames, axis=1, workers=-1 if frames.size >= 1 << 18 else 1)
    p = np.mean(f.real ** 2 + f.imag ** 2, axis=0) / (w.sum() ** 2)
    return (10 * np.log10(np.fft.fftshift(p) + 1e-20)).astype(np.float32)


class Mixer:
    """Translation en fréquence : multiplie par exp(-j2π·offset·t)."""

    def __init__(self, offset, fs):
        self.phase = 0.0
        self.set(offset, fs)

    def set(self, offset, fs):
        self.w = -TWO_PI * offset / fs
        self._lo = None

    def __call__(self, x):
        if self.w == 0:
            return x
        # oscillateur précalculé pour la longueur du bloc (les blocs d'un flux ont presque toujours la même),
        # calculé en double précision puis tourné de la phase courante : un produit complexe par échantillon
        # au lieu d'un cosinus et d'un sinus (≈ 8× plus rapide)
        n = len(x)
        if self._lo is None or len(self._lo) != n:
            self._lo = np.exp(1j * self.w * np.arange(n)).astype(np.complex64)
        rot = np.complex64(np.exp(1j * self.phase))
        self.phase = float((self.phase + self.w * n) % TWO_PI)
        out = self._lo * rot
        out *= x
        return out


class Sos:
    def __init__(self, sos, cplx=True):
        self.sos = sos
        self.zi = np.zeros((sos.shape[0], 2), complex if cplx else float)

    def __call__(self, x):
        y, self.zi = signal.sosfilt(self.sos, x, zi=self.zi)
        return y


class Decim:
    def __init__(self, d):
        self.d = max(1, int(d))
        self.ph = 0

    def __call__(self, x):
        if self.d == 1:
            return x
        y = x[self.ph :: self.d]
        self.ph = (self.ph - len(x)) % self.d
        return y


class Lfilt:
    def __init__(self, b, a):
        self.b, self.a = b, a
        self.zi = np.zeros(max(len(a), len(b)) - 1)

    def __call__(self, x):
        y, self.zi = signal.lfilter(self.b, self.a, x, zi=self.zi)
        return y


TAPS_PER_PHASE = 4   # avec la marge de 16 : bande de transition large, ≈ 60 dB d'atténuation
MARGIN = 16      # débit gardé ≥ 16 × la demi-largeur du canal : perte ≤ 0,3 dB sur le son (mesurée)


class PolyDecim:
    """Décimation par d avec un filtre FIR polyphasé : seuls les échantillons gardés sont calculés, par un
    produit matriciel (taps_per_phase multiplications par échantillon d'entrée). Le passe-bas laisse passer
    ±pass_hz et coupe avant fs/d − pass_hz : rien ne se replie dans ±pass_hz (le reste est filtré ensuite)."""

    def __init__(self, d, fs, pass_hz, taps_per_phase=TAPS_PER_PHASE):
        self.d = int(d)
        n = self.d * taps_per_phase
        stop = fs / self.d - pass_hz
        h = signal.firwin(n, (pass_hz + stop) / 2, width=stop - pass_hz, fs=fs)
        self.h = h[::-1].astype(np.complex64)          # produit scalaire direct = convolution
        self.n = n
        self.hist = np.zeros(n - 1, np.complex64)

    def __call__(self, x):
        z = np.concatenate((self.hist, np.asarray(x, np.complex64)))
        m = (len(z) - self.n) // self.d + 1
        if m <= 0:
            self.hist = z
            return np.zeros(0, np.complex64)
        # y[j] = Σ_k Z[j+k] · H[k] : blocs de d échantillons contigus, K produits sans copie. einsum plutôt
        # que @ : le produit matriciel passe par BLAS, qui occupe tous les cœurs pour un gain de temps minime
        K = self.n // self.d
        Z = z[: (m + K - 1) * self.d].reshape(-1, self.d)
        H = self.h.reshape(K, self.d)
        y = np.einsum("ij,j->i", Z[:m], H[0])
        for k in range(1, K):
            y += np.einsum("ij,j->i", Z[k:k + m], H[k])
        self.hist = z[m * self.d:]
        return y




def _stage1(fs, d, cutoff):
    """Plus grand diviseur d1 de d tel que le débit fs/d1 garde au moins 4 fois la demi-largeur du canal."""
    for d1 in range(d, 1, -1):
        if d % d1 == 0 and fs / d1 >= MARGIN * cutoff:
            return d1
    return 1


class Channel:
    """Isole un canal : translation + passe-bas + décimation.

    fast : une première décimation polyphasée ramène le débit près de celui du canal avant le passe-bas IIR
    (écoute en Live : à 20 Méch/s, le filtre IIR au plein débit coûtait la moitié d'un cœur)."""

    def __init__(self, fs, offset, cutoff, target_rate, fast=False):
        self.d = max(1, int(fs // target_rate))
        self.rate = fs / self.d
        self.mix = Mixer(offset, fs)
        d1 = _stage1(fs, self.d, cutoff) if fast and cutoff < 0.45 * fs else 1
        self.pre = PolyDecim(d1, fs, cutoff) if d1 > 1 else None
        fs1 = fs / d1
        self.filt = Sos(lowpass_sos(cutoff, fs1)) if cutoff < 0.45 * fs1 else None
        self.dec = Decim(self.d // d1)

    def __call__(self, x):
        y = self.mix(x)
        if self.pre is not None:
            y = self.pre(y)
        if self.filt is not None:
            y = self.filt(y)
        return self.dec(y).astype(np.complex64)


class FmDiscriminator:
    def __init__(self):
        self.last = np.complex64(0)

    def __call__(self, y):
        if len(y) == 0:
            return np.zeros(0)
        z = np.concatenate(([self.last], y))
        self.last = y[-1]
        return np.angle(z[1:] * np.conj(z[:-1]))


MODES = {
    # if_target : débit après la 1re décimation ; chan : demi-largeur du canal
    "wfm": dict(if_target=250e3, chan=100e3, dev=75e3, audio_lp=15e3, label="FM large (radio FM)"),
    "nfm": dict(if_target=48e3, chan=7e3, dev=5e3, audio_lp=3.5e3, label="FM étroite (talkie, PMR)"),
    "am": dict(if_target=48e3, chan=5e3, audio_lp=4.5e3, label="AM (aviation, ondes courtes)"),
}


class Demodulator:
    """Démodulateur audio par blocs. process(iq) -> (audio float32, puissance dBFS)."""

    def __init__(self, mode, fs, offset, squelch_db=None):
        p = MODES[mode]
        self.mode = mode
        self.squelch_db = squelch_db
        self.chan = Channel(fs, offset, p["chan"], p["if_target"], fast=True)
        r = self.chan.rate
        self.d2 = max(1, int(round(r / 48e3)))
        self.audio_rate = r / self.d2
        self.audio_lp = Sos(lowpass_sos(p["audio_lp"], r, 6), cplx=False)
        self.dec2 = Decim(self.d2)
        self.dc = Lfilt([1, -1], [1, -0.995])
        if mode in ("wfm", "nfm"):
            self.disc = FmDiscriminator()
            self.fm_gain = r / (TWO_PI * p["dev"])
        if mode == "wfm":
            a = 1 - np.exp(-1 / (r * 50e-6))  # désaccentuation 50 µs (Europe)
            self.deemph = Lfilt([a], [1, a - 1])
        self.agc = 1e-3

    def set_offset(self, offset, fs):
        self.chan.mix.set(offset, fs)

    def process(self, x):
        y = self.chan(x)
        if len(y) == 0:
            return np.zeros(0, np.float32), -120.0
        power = float(10 * np.log10(np.mean(np.abs(y) ** 2) + 1e-20))
        if self.mode == "am":
            env = np.abs(y)
            self.agc = 0.8 * self.agc + 0.2 * float(np.mean(env))
            a = self.dc(env) / (self.agc * 3 + 1e-9)
        else:
            a = self.disc(y) * self.fm_gain
            if self.mode == "wfm":
                a = self.deemph(a)
            a = self.dc(a) * 0.7
        a = self.dec2(self.audio_lp(a)).astype(np.float32)
        if self.squelch_db is not None and power < self.squelch_db:
            a[:] = 0
        return np.clip(a, -1, 1), power


# --- Raies parasites du récepteur ----------------------------------------------------------------------------------
# Le HackRF ajoute des porteuses pures et stables (fuite de l'oscillateur au centre, raies de ses synthétiseurs sur
# une grille de 625 kHz au-dessus de 2,74 GHz), jusqu'à 35 dB au-dessus du bruit dans une case de 300 Hz. Sur un
# signal OFDM faible, une telle raie domine une ou deux sous-porteuses et fausse la mesure de fréquence par la phase
# (5G : jusqu'à 0,17 ppm, selon le centre de capture). Une porteuse pure se retire sans toucher au reste du signal.

def spur_lines(x, fs, band=None, nfft=1 << 16, thr_db=15.0, max_lines=12):
    """Raies étroites et permanentes d'une capture : fréquences (Hz, relatives au centre), plus fortes d'abord.
    band = (f_min, f_max) relatives : ne garder que celles-là."""
    from scipy.ndimage import median_filter
    n = min(len(x) // nfft, 24)
    if n < 2:
        return []
    step = len(x) // n
    w = np.hanning(nfft).astype(np.float32)
    p = np.zeros(nfft)
    for i in range(n):
        p += np.abs(np.fft.fft(x[i * step:i * step + nfft] * w)) ** 2
    pd = 10 * np.log10(np.fft.fftshift(p) + 1e-20)
    f = (np.arange(nfft) - nfft // 2) * fs / nfft
    ex = pd - median_filter(pd, 201, mode="nearest")
    ok = (ex > thr_db) & (ex >= np.roll(ex, 1)) & (ex > np.roll(ex, -1))
    if band is not None:
        ok &= (f >= band[0]) & (f <= band[1])
    out = []
    for i in sorted(np.flatnonzero(ok), key=lambda i: -ex[i])[:max_lines]:
        if 0 < i < nfft - 1:      # sommet affiné (parabole sur le spectre en dB)
            a, b, c = pd[i - 1], pd[i], pd[i + 1]
            d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
            out.append(float(f[i] + max(-0.5, min(0.5, d)) * fs / nfft))
    return out


def remove_tones(x, fs, freqs, block_s=0.005):
    """Retire des porteuses pures (fréquences relatives, Hz) : amplitude complexe estimée par blocs de block_s
    (encoche d'environ 1/block_s Hz de large), puis soustraite. Rend une copie."""
    y = np.array(x, np.complex64)
    if not freqs:
        return y
    blk = max(1, int(fs * block_s))
    nb = len(y) // blk
    t = np.arange(len(y), dtype=np.float64)
    for f0 in freqs:
        e = np.exp(2j * np.pi * (f0 / fs) * t).astype(np.complex64)
        z = y * np.conj(e)
        a = np.empty(len(y), np.complex64)
        if nb:
            a[:nb * blk] = np.repeat(z[:nb * blk].reshape(nb, blk).mean(axis=1), blk)
        if nb * blk < len(y):
            a[nb * blk:] = z[nb * blk:].mean() if nb == 0 or len(y) - nb * blk > blk // 4 else a[nb * blk - 1]
        y -= a * e
    return y


def remove_spurs(x, fs, band=None, **kw):
    """Raies parasites trouvées (spur_lines) puis retirées (remove_tones). → (copie nettoyée, fréquences)."""
    lines = spur_lines(x, fs, band=band, **kw)
    return remove_tones(x, fs, lines), lines
