"""2G : CBCH annoncé dans le SI4 (description de canal), blocs lus sur la porteuse de balise, pages de diffusion
cellulaire décodées (alphabet GSM 7 bits, UCS2, identifiants d'alerte publique)."""
from fractions import Fraction

import numpy as np
from scipy.signal import resample_poly

from hackrf_lab import gsm_rx as R, gsm_tx as T
from test_gsm import si3


def si4(desc3):
    lai = bytes([0x00, 0xF1, 0x10, 0x12, 0x34])                  # 001-01, LAC 0x1234
    body = bytes([0x06, 0x1C]) + lai + bytes([0x00, 0x05, 0x1E, 0x00, 0x00]) + bytes([0x64]) + desc3
    return bytes([(len(body) << 2) | 1]) + body + b"\x2b" * (22 - len(body))


def test_channel_description():
    d = R.channel_description(bytes([0x51, 0xE0, 0x0A]))
    assert d == dict(tn=1, tsc=7, hopping=False, kind="SDCCH/8", sub=2, arfcn=10)
    assert R.cbch_frames(d) == 8
    d = R.channel_description(bytes([0x30, 0xF2, 0x85]))
    assert (d["kind"], d["sub"], d["tn"], d["hopping"], d["maio"], d["hsn"]) == ("SDCCH/4", 2, 0, True, 10, 5)
    assert R.parse_l3(si4(bytes([0x51, 0xE0, 0x0A])))["cbch"]["kind"] == "SDCCH/8"


def test_cb_message_texts():
    m = R.parse_cb_message(T.cb_page("Centre ville", message_id=50))
    assert m["text"] == "Centre ville" and m["id_name"].startswith("information de zone") and m["pages"] == 1
    ucs = (4370).to_bytes(2, "big")
    page = b"\x40\x51" + ucs + bytes([0x48, 0x11]) + "Alerte : test".encode("utf-16-be").ljust(82, b"\x00")
    m = R.parse_cb_message(page)
    assert m["text"] == "Alerte : test" and m["alphabet"] == "UCS2" and "présidentiel" in m["id_name"]
    pages, null = R.assemble_cbch(T.cbch_blocks(T.cb_page("abc")) + [bytes([0x0F]) + bytes(22)])
    assert len(pages) == 1 and null == 1


def _carrier(desc3, cbch, frames=51 * 9, fs=2e6, noise=0.3):
    x = T.bcch_carrier(frames, bsic=0o27, fn0=51 * 16, si_by_tc={2: si3(), 3: si4(desc3), 7: si4(desc3)}, cbch=cbch)
    r = Fraction(fs / R.FS).limit_denominator(1000)
    y = resample_poly(x, r.numerator, r.denominator)
    y = y * np.exp(2j * np.pi * 300e3 * np.arange(len(y)) / fs)
    rng = np.random.default_rng(3)
    return (y + noise * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))).astype(np.complex64)


def test_cbch_read_on_air_sdcch8_and_combined():
    for desc, cb in ((bytes([0x51, 0xE0, 0x0A]), (1, 8)), (bytes([0x30, 0xE0, 0x0A]), (0, 32))):
        page = T.cb_page("Zone test", message_id=50)
        y = _carrier(desc, (cb[0], cb[1], page))
        cell = R.summarize(R.decode_carrier(y, 2e6, 300e3))
        cbch = cell["cbch"]
        assert cbch["kind"] == ("SDCCH/8" if cb[0] else "SDCCH/4") and cbch["decoded"] >= 4
        assert [m["text"] for m in cbch["messages"]] == ["Zone test"]
