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


def _tone_snr(audio, rate, tone):
    a = audio[int(0.2 * rate):]
    t = np.arange(len(a)) / rate
    m = np.stack([np.sin(2 * np.pi * tone * t), np.cos(2 * np.pi * tone * t), np.ones_like(t)], 1)
    c, *_ = np.linalg.lstsq(m, a, rcond=None)
    r = a - m @ c
    return 10 * np.log10(np.sum((m[:, :2] @ c[:2]) ** 2) / np.sum(r ** 2))


def test_live_20_msps_decimation_rapide_sans_perte_ni_repliement():
    """Écoute WFM à 20 Méch/s : la 1re décimation polyphasée ne replie pas de brouilleurs forts dans le canal
    (ancienne chaîne, filtre IIR au plein débit : ≈ 50 dB) et le son ne dépend pas du découpage en blocs."""
    sr, off, tone = 20e6, 100e3, 1000
    n = np.arange(int(sr * 0.6))
    x = 0.1 * np.exp(1j * (2 * np.pi * off * n / sr + 75e3 / tone * np.sin(2 * np.pi * tone * n / sr)))
    for f in (off + 600e3, off - 1.05e6, off + 2.5e6):        # tomberaient dans le canal s'ils se repliaient
        x = x + 0.3 * np.exp(2j * np.pi * f * n / sr)
    x = (x + noise(len(n), 0.01)).astype(np.complex64)
    dm = Demodulator("wfm", sr, off)
    assert dm.chan.pre is not None                            # décimation polyphasée en service
    a = np.concatenate([dm.process(x[i:i + 131072])[0] for i in range(0, len(x), 131072)])
    assert _tone_snr(a, dm.audio_rate, tone) > 48
    rng = np.random.default_rng(5)
    dm2, out, i = Demodulator("wfm", sr, off), [], 0
    while i < len(x):
        k = int(rng.integers(1, 300000))
        out.append(dm2.process(x[i:i + k])[0])
        i += k
    b = np.concatenate(out)
    assert len(b) == len(a) and np.max(np.abs(a - b)) < 1e-6


def test_melangeur_precalcule_egal_au_calcul_direct():
    from hackrf_lab.dsp import Mixer
    sr, off = 20e6, 1.234567e6
    x = np.ones(3 * 131072 + 77, np.complex64)
    m, out = Mixer(off, sr), []
    for s in (slice(0, 131072), slice(131072, 262144), slice(262144, None)):
        out.append(m(x[s]))
    ref = np.exp(-2j * np.pi * off * np.arange(len(x)) / sr)
    assert np.max(np.abs(np.concatenate(out) - ref)) < 1e-5
