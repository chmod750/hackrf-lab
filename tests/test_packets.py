"""Comparaison de paquets sur des trames synthétiques au format X3D (FSK 40 kbauds, synchro 02 D3 2C FD)."""
import numpy as np

from conftest import noise
from hackrf_lab import packets as P

SR, FC, F0, BAUD, DEV = 4e6, 868.6e6, 868.95e6, 40000, 80e3


def frame(typ, ident, counter, rep):
    d = bytearray(bytes.fromhex("02D32CFD") + typ + bytes([(counter << 1) ^ 0xF0]) + ident + bytes(7) + bytes([0x60 + 2 * rep]) + bytes(11))
    c = P.crc16(bytes(d[:34]), 0x0DD4)
    return bytes(d[:34]) + bytes([c >> 8, c & 0xFF, 0x18])


def modulate(frames_at, dur):
    x = noise(int(dur * SR), 0.003, seed=4).astype(np.complex64)
    spb = int(SR / BAUD)
    for t, fr in frames_at:
        bits = np.unpackbits(np.frombuffer(b"\xaa" * 5 + fr, np.uint8)).astype(float) * 2 - 1
        f = np.repeat(bits, spb) * DEV + (F0 - FC)
        sig = 0.4 * np.exp(1j * np.cumsum(2 * np.pi * f / SR))
        i = int(t * SR)
        x[i:i + len(sig)] += sig
    return x


def test_deux_emetteurs_crc_et_compteurs(store, make_capture):
    remote, tydom = bytes.fromhex("B172AA6E78ACB7A7"), bytes.fromhex("B177A0AF19AEB7A7")
    at = []
    for press, t0 in enumerate((0.05, 0.35, 0.65)):  # 3 appuis de télécommande, 5 répétitions chacun
        at += [(t0 + k * 0.018, frame(b"\xbe\xf1", remote, 20 + press, k)) for k in range(5)]
    at += [(1.0 + k * 0.018, frame(b"\xbe\xf0", tydom, 70, k)) for k in range(5)]
    m = make_capture(modulate(at, 1.3), FC, SR)
    r = P.compare(store, m, profile="x3d")
    groups = {g["key"]: g for g in r["groups"]}
    g1, g2 = groups["be f1 | b1 72"], groups["be f0 | b1 77"]
    assert g1["count"] == 15 and g2["count"] == 5
    assert g1["crc_ok"] == 15 and g2["crc_ok"] == 5
    assert sorted({f["counter"] for f in g1["frames"]}) == [20, 21, 22]
    assert {6, 22, 34, 35} <= set(g1["variable_bytes"])   # compteur, répétition, CRC
    assert g1["crc_located"]["position"] == 34


def test_profil_personnalise_et_frequence_hors_bande(store, make_capture):
    m = make_capture(modulate([(0.05, frame(b"\xbe\xf1", bytes(8), 1, 0))], 0.2), FC, SR)
    r = P.compare(store, m, freq_hz=F0, bw_hz=250e3, baud=BAUD, sync_hex="02D32CFD", length=37)
    assert r["n_frames"] == 1 and r["groups"][0]["frames"][0]["hex"].startswith("02 d3 2c fd be f1")
    import pytest
    with pytest.raises(ValueError):
        P.compare(store, m, freq_hz=433.92e6, bw_hz=100e3, baud=BAUD, sync_hex="02D32CFD")


def test_vote_corrige_les_erreurs_sans_toucher_aux_octets_variables():
    """Une seule répétition en désaccord → corrigée ; un bit qui alterne (2 contre 3) est respecté."""
    base = bytearray(range(40))
    frames = []
    for k in range(5):
        d = bytearray(base)
        d[20] = 0x50 + k                 # compteur de répétition : varie légitimement
        d[30] = 0x6E if k < 2 else 0x6F  # bit qui alterne (2 contre 3) : à respecter
        if k == 3:
            d[10] ^= 0x04                # erreur de réception sur une seule trame
        frames.append(dict(t=0.018 * k, data=bytes(d)))
    fixed = P.vote_repeats(frames, type_slice=(4, 6))
    assert fixed == 1
    assert all(f["data"][10] == 10 for f in frames)
    assert [f["data"][20] for f in frames] == [0x50, 0x51, 0x52, 0x53, 0x54]
    assert [f["data"][30] for f in frames] == [0x6E, 0x6E, 0x6F, 0x6F, 0x6F]


def test_vote_corrige_aussi_une_salve_de_4():
    frames = [dict(t=0.018 * k, data=bytes([0, 1, 2, 3, 4, 5, 6, 7 ^ (1 if k == 2 else 0)])) for k in range(4)]
    assert P.vote_repeats(frames, type_slice=(4, 6)) == 1


def test_vote_ne_melange_pas_deux_types_de_trame():
    """Régression (revue de code) : une trame d'un autre type reçue au même moment ne doit pas être « corrigée »."""
    df = bytes.fromhex("02d32cfddf78") + bytes(20)
    d7 = bytes.fromhex("02d32cfdd778") + bytes(20)   # un seul bit d'écart avec DF 78
    frames = [dict(t=0.018 * k, data=df) for k in range(4)] + [dict(t=0.02, data=d7)]
    P.vote_repeats(frames, type_slice=(4, 6))
    assert sum(1 for f in frames if f["data"][4:6] == bytes.fromhex("d778")) == 1
