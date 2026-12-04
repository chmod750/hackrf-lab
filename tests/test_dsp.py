import numpy as np

from conftest import noise
from hackrf_lab.dsp import Demodulator, psd_db


def test_psd_trouve_la_frequence_d_un_ton():
    sr, nfft, f = 2e6, 1024, 250e3
    n = np.arange(nfft * 16)
    x = (0.5 * np.exp(2j * np.pi * f * n / sr) + noise(len(n), 0.001)).astype(np.complex64)
    db = psd_db(x, nfft)
    peak = (np.argmax(db) - nfft / 2) * sr / nfft
    assert abs(peak - f) <= sr / nfft
    assert db.max() > -10  # proche de la pleine échelle (dBFS)


def _audio_peak(audio, rate):
    spec = np.abs(np.fft.rfft(audio * np.hanning(len(audio))))
    spec[:20] = 0  # ignore la composante continue
    return np.argmax(spec) * rate / len(audio)


def test_demodulation_nfm_restitue_un_ton_de_1khz():
    sr, off, dev, tone = 2.4e6, 100e3, 3e3, 1000
    n = np.arange(int(sr * 0.5))
    phase = 2 * np.pi * off * n / sr + (dev / tone) * np.sin(2 * np.pi * tone * n / sr)
    x = (0.5 * np.exp(1j * phase)).astype(np.complex64)
    dm = Demodulator("nfm", sr, off)
    audio = np.concatenate([dm.process(x[i:i + 240000])[0] for i in range(0, len(x), 240000)])
    assert abs(_audio_peak(audio[len(audio) // 4:], dm.audio_rate) - tone) < 30


def test_demodulation_am_restitue_un_ton_de_1khz():
    sr, off, tone = 2.4e6, -200e3, 1000
    n = np.arange(int(sr * 0.5))
    x = (0.3 * (1 + 0.6 * np.sin(2 * np.pi * tone * n / sr)) * np.exp(2j * np.pi * off * n / sr)).astype(np.complex64)
    dm = Demodulator("am", sr, off)
    audio = np.concatenate([dm.process(x[i:i + 240000])[0] for i in range(0, len(x), 240000)])
    assert abs(_audio_peak(audio[len(audio) // 4:], dm.audio_rate) - tone) < 30
