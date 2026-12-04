import numpy as np
import pytest
from scipy.signal import resample_poly

from hackrf_lab import lora


def _burst(bw, sf, sync, inv, cfo, delay, sr=2e6, f=150e3, seed=1, preamble=8):
    rng = np.random.default_rng(seed)
    x = lora.modulate(rng.integers(0, 1 << sf, 30), sf, preamble=preamble, sync=sync, cfo_bins=cfo,
                      delay=delay, invert=inv, snr_db=0, rng=rng)
    y = resample_poly(x, int(sr / bw), 1).astype(np.complex64)
    y *= np.exp(2j * np.pi * f / sr * np.arange(len(y))).astype(np.complex64)
    y += (0.3 * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))).astype(np.complex64)
    return y, sr, f


@pytest.mark.parametrize("bw,sf,sync,inv,cfo,delay,pre", [
    (125e3, 12, 0x34, True, 37.3, 1000, 8),      # LoRaWAN descendant
    (250e3, 11, 0x2B, False, -120.6, 333, 16),   # Meshtastic LongFast
    (62.5e3, 8, 0x12, False, 10.2, 77, 8),       # MeshCore EU étroit
    (125e3, 7, 0x12, False, 3.4, 5, 8),
])
def test_identify(bw, sf, sync, inv, cfo, delay, pre):
    y, sr, f = _burst(bw, sf, sync, inv, cfo, delay, preamble=pre)
    r = lora.identify(y, sr, f + 2000)
    assert (r["bw"], r["sf"], r["iq_inverted"], r["sync"]) == (bw, sf, inv, sync)
    assert r["sync_ok"] and r["n_preamble"] == pre and r["n_symbols"] == 30
    # écart de fréquence retrouvé (l'erreur volontaire de 2 kHz + le décalage synthétique)
    exp = f + cfo * bw / (1 << sf) * (-1 if inv else 1)
    assert abs(r["f_hz"] - exp) < bw / (1 << sf) * 2


def test_same_slope_prefers_wide():
    # 125 kHz SF12 et 62,5 kHz SF10 ont la même pente : il faut garder 125 kHz
    y, sr, f = _burst(125e3, 12, 0x34, False, 0.0, 10)
    r = lora.identify(y, sr, f)
    assert (r["bw"], r["sf"]) == (125e3, 12)


def test_narrow_not_taken_for_wide():
    y, sr, f = _burst(62.5e3, 10, 0x12, False, 0.0, 10)
    r = lora.identify(y, sr, f)
    assert (r["bw"], r["sf"]) == (62.5e3, 10)


def test_noise_gives_nothing():
    rng = np.random.default_rng(3)
    y = (rng.standard_normal(400000) + 1j * rng.standard_normal(400000)).astype(np.complex64)
    assert lora.identify(y, 1e6, 0.0) is None


def test_symbols_recovered():
    sf = 9
    rng = np.random.default_rng(5)
    syms = rng.integers(0, 1 << sf, 20)
    x = lora.modulate(syms, sf, cfo_bins=4.0, delay=123)
    pre = lora.scan_preamble(x, sf)
    fr = lora.decode_frame_start(x, sf, pre)
    assert fr["symbols"] == [int(s) for s in syms]


# ---- décodage complet ---------------------------------------------------------------------------

from hackrf_lab import lorawan  # noqa: E402

# Symboles (bins fractionnaires relatifs au préambule) d'une vraie trame LoRaWAN descendante captée le
# 2026-11-27 (869,52 MHz, SF12, 125 kHz, IQ inversée) : en-tête valide, 16 octets, CR 4/5, sans CRC.
REAL_SF12 = [3385.0, 76.7, 733.0, 220.7, 2449.2, 917.0, 2641.2, 1473.2, 1257.2, 3884.6, 1425.2, 3252.6,
             2921.1, 560.4, 88.3, 892.3, 1024.3, 756.2, 3396.1, 292.1, 2975.9, 2803.6, 2715.6]


def test_real_frame():
    r = lora.decode_symbols(REAL_SF12, 12, 125e3)
    assert r["ldro"] and r["header_ok"] and (r["length"], r["cr"], r["has_crc"]) == (16, 1, False)
    assert r["corrected"] == 0
    lw = lorawan.parse(bytes.fromhex(r["payload"]))
    assert lw["type"] == "Unconfirmed Data Down" and lw["fport"] == 0 and lw["nwk_id"] == 0x0F


def test_whitening_start():
    assert lora._whitening(10) == [0xFF, 0xFE, 0xFC, 0xF8, 0xF0, 0xE1, 0xC2, 0x85, 0x0B, 0x17]


@pytest.mark.parametrize("sf,bw,cr,crc", [
    (7, 125e3, 1, True), (8, 62.5e3, 4, True), (11, 250e3, 1, True), (12, 125e3, 1, False),
    (12, 125e3, 4, True), (9, 125e3, 2, True), (10, 500e3, 3, False),
])
def test_roundtrip(sf, bw, cr, crc):
    rng = np.random.default_rng(sf * 10 + cr)
    pay = rng.integers(0, 256, 37).astype(np.uint8).tobytes()
    syms = lora.encode_symbols(pay, sf, bw, cr, crc)
    r = lora.decode_symbols(syms, sf, bw)
    assert r["header_ok"] and r["payload"] == pay.hex() and r["crc_ok"] == (True if crc else None)
    # par la radio (bruit, écart de fréquence, retard)
    x = lora.modulate(syms, sf, sync=0x12, cfo_bins=3.3, delay=50, snr_db=0, rng=rng)
    r2 = lora.identify(x, bw, 0.0, bws=(bw,), sfs=(sf,))
    assert r2["packet"]["payload"] == pay.hex() and r2["packet"]["corrected"] == 0


def test_crc_detects_error():
    pay = b"Bonjour MeshCore"
    syms = lora.encode_symbols(pay, 8, 125e3, 1, True)
    bad = list(syms)
    bad[9] = (bad[9] + 37) % 256        # bloc 8–12 : les symboles 8–11 portent les données, le 12 la parité
    r = lora.decode_symbols(bad, 8, 125e3)
    assert r["crc_ok"] is False and r["corrected"] > 0


def test_drift_tracking():
    # dérive d'horloge : 0,1 bin par symbole (comme le montant réel), sur 60 symboles
    pay = bytes(range(40))
    syms = lora.encode_symbols(pay, 12, 125e3, 4, True)
    drifted = [s - 0.1 * k for k, s in enumerate(syms)]
    r = lora.decode_symbols(drifted, 12, 125e3)
    assert r["payload"] == pay.hex() and r["crc_ok"]


def test_lorawan_parse():
    p = bytes.fromhex("40" "78563412" "80" "0500" "0a" "deadbeef" "11223344")
    d = lorawan.parse(p)
    assert d["type"] == "Unconfirmed Data Up" and d["dev_addr"] == "12345678" and d["fcnt"] == 5
    assert d["adr"] and d["fport"] == 10 and d["frm_len"] == 4
    assert lorawan.parse(bytes.fromhex("020001e04f43"))["lorawan"] is False


def test_scan_wideband():
    # deux salves dans une capture large de 2 MHz : 125 kHz SF7 à −400 kHz, 62,5 kHz SF8 à +300 kHz
    rng = np.random.default_rng(9)
    sr = 2e6
    out = np.zeros(int(0.6 * sr), np.complex64)
    for bw, sf, f, t0, pay in [(125e3, 7, -400e3, 0.05, b"LoRaWAN?"), (62.5e3, 8, 300e3, 0.25, b"MeshCore")]:
        x = lora.modulate(lora.encode_symbols(pay, sf, bw, 1, True), sf, sync=0x12)
        y = resample_poly(x, int(sr / bw), 1).astype(np.complex64)
        y *= np.exp(2j * np.pi * f / sr * np.arange(len(y))).astype(np.complex64)
        a = int(t0 * sr)
        out[a: a + len(y)] += y[: len(out) - a]
    out += (0.05 * (rng.standard_normal(len(out)) + 1j * rng.standard_normal(len(out)))).astype(np.complex64)
    found = []
    for c in lora.find_candidates(out, sr):
        if lora.plausible(c):
            r = lora.identify_candidate(out, sr, c)
            if r:
                found.append((r["sf"], r["bw"], bytes.fromhex(r["packet"]["payload"]), round(r["f_hz"] / 1e3)))
    found.sort()
    assert [(f[0], f[1], f[2]) for f in found] == [(7, 125e3, b"LoRaWAN?"), (8, 62.5e3, b"MeshCore")]
    assert abs(found[0][3] + 400) < 3 and abs(found[1][3] - 300) < 3


def test_mode_auto_trouve_lora(store, make_capture):
    from hackrf_lab import analysis
    rng = np.random.default_rng(9)
    sr, bw, sf, f = 2e6, 125e3, 7, -400e3
    out = np.zeros(int(0.4 * sr), np.complex64)
    x = lora.modulate(lora.encode_symbols(b"auto", sf, bw, 1, True), sf, sync=0x12)
    y = resample_poly(x, int(sr / bw), 1).astype(np.complex64)
    y *= np.exp(2j * np.pi * f / sr * np.arange(len(y))).astype(np.complex64)
    out[int(0.05 * sr): int(0.05 * sr) + len(y)] += 0.5 * y
    out += (0.02 * (rng.standard_normal(len(out)) + 1j * rng.standard_normal(len(out)))).astype(np.complex64)
    m = make_capture(out, 868.6e6, sr)
    r = analysis.analyze(store, m, None, None, 0, None, "auto")
    assert r["mode"] == "lora" and r["auto"]["steps"] == [dict(mode="lora", found=1, what="salves")]
    assert bytes.fromhex(r["decode"]["lora"]["bursts"][0]["packet"]["payload"]) == b"auto"


@pytest.mark.parametrize("sf,bw,cr,crc,n", [(7, 125e3, 1, True, 10), (8, 62.5e3, 4, True, 42), (12, 125e3, 1, False, 37),
                                          (10, 62.5e3, 2, True, 5), (11, 125e3, 3, False, 1)])
def test_frame_symbols(sf, bw, cr, crc, n):
    ldro = (1 << sf) / bw > 16e-3
    syms = lora.encode_symbols(bytes(range(n)), sf, bw=bw, cr=cr, crc=crc)
    assert lora.frame_symbols(n, cr, crc, sf, ldro) == len(syms)


def test_amas_court_salve_entiere():
    """Signal faible : l'amas ne couvre que le début de la salve ; la trame doit être décodée en entier."""
    sr, f, bw, sf = 2e6, 200e3, 125e3, 12
    payload = bytes(range(37))
    x = lora.modulate(lora.encode_symbols(payload, sf, bw=bw, crc=False), sf, preamble=8, sync=0x34, invert=True)
    y = resample_poly(x, int(sr / bw), 1).astype(np.complex64)
    y *= np.exp(2j * np.pi * f / sr * np.arange(len(y))).astype(np.complex64)
    pad = np.zeros(int(0.5 * sr), np.complex64)
    iq = np.concatenate([pad, y, pad])
    rng = np.random.default_rng(3)
    iq += (0.3 * (rng.standard_normal(len(iq)) + 1j * rng.standard_normal(len(iq)))).astype(np.complex64)
    c = dict(f=f, t0=0.5, t1=1.0, width=110e3, peak_db=6.0)     # 0,5 s visibles sur ≈ 2,3 s
    r = lora.identify_candidate(iq, sr, c)
    pk = r["packet"]
    assert pk["header_ok"] and not pk.get("truncated")
    assert pk["payload"] == payload.hex()


def test_doublons_lora_ecartes():
    bonne = dict(t_s=1.40, f_hz=0.0, airtime_s=1.0, score=0.3, frame_valid=True,
                 packet=dict(header_ok=True, payload="00"))
    decalee = dict(t_s=1.33, f_hz=2e3, airtime_s=0.9, score=0.4, frame_valid=True, packet=dict(header_ok=None))
    echo = dict(t_s=1.46, f_hz=-5e3, airtime_s=0.2, score=0.2, frame_valid=False, packet=dict(header_ok=False))
    ailleurs = dict(t_s=1.45, f_hz=400e3, airtime_s=0.5, score=0.2, frame_valid=True, packet={})
    plus_tard = dict(t_s=3.0, f_hz=0.0, airtime_s=0.5, score=0.2, frame_valid=True, packet={})
    kept = lora.dedup([decalee, echo, bonne, ailleurs, plus_tard])
    assert bonne in kept and ailleurs in kept and plus_tard in kept
    assert decalee not in kept and echo not in kept


def test_meme_pente():
    assert lora.same_slope(62.5e3, 10) == [(62.5e3, 10), (125e3, 12)]
    assert lora.same_slope(62.5e3, 8) == [(62.5e3, 8), (125e3, 10), (250e3, 12)]   # MeshCore EU


def test_morceau_de_salve_non_confirme():
    """Préambule seul, sans synchro ni SFD (morceau de salve) : pas de synchro inventée, pas de décodage."""
    sr, f, bw, sf = 2e6, 150e3, 125e3, 12
    N = 1 << sf
    x = np.tile(lora.base_chirp(N), 8).astype(np.complex64)
    y = resample_poly(x, int(sr / bw), 1).astype(np.complex64)
    y *= np.exp(2j * np.pi * f / sr * np.arange(len(y))).astype(np.complex64)
    rng = np.random.default_rng(5)
    y += (0.2 * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))).astype(np.complex64)
    r = lora.identify(y, sr, f)
    assert r is not None and not r["frame_valid"]
    assert r["sync_name"] == "non confirmée" and "packet" not in r
    assert "SF12 / 125 kHz" in r["same_slope"]
