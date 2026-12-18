"""4G : activité de la voie montante (téléphones vers la station), mesurée sur l'énergie seulement.

La porteuse montante d'une cellule (SIB2 : fréquence et largeur, sinon écart duplex de la bande) est captée
quelques centaines de millisecondes. On découpe en blocs de ressources (12 sous-porteuses de 15 kHz = 180 kHz)
et en sous-trames de 1 ms, et on compte les cases au-dessus du bruit. Rien n'est décodé : ni les téléphones, ni
ce qu'ils envoient. On distingue :
  - les bords de la porteuse (PUCCH : accusés de réception, demandes, qualité du canal, émis par les téléphones
    connectés même sans données) ;
  - le centre (PUSCH : données montantes) ;
  - les salves courtes et larges de 6 RB (PRACH : téléphones qui se présentent à la cellule).
Le bruit est mesuré pour chaque RB sur ses millisecondes les plus calmes. Un téléphone proche de l'antenne de
réception domine : la mesure dit « activité vue d'ici »."""
from __future__ import annotations

import numpy as np

RB_HZ = 180e3
SF_S = 1e-3
THR_DB = 6.0          # case occupée : au moins 6 dB au-dessus du bruit


def measure(x, fs, f_rel, bw_mhz, n_rb=None):
    """Capture (fs, porteuse montante à f_rel du centre, largeur bw_mhz) → dict d'activité, ou None."""
    x = np.asarray(x, np.complex64)
    n_rb = n_rb or {1.4: 6, 3: 15, 5: 25, 10: 50, 15: 75, 20: 100}.get(bw_mhz, int(bw_mhz * 5))
    nfft = int(round(fs / 15e3))                  # 15 kHz par case de FFT
    nsf = int(fs * SF_S)
    n = len(x) // nsf
    if n < 20:
        return None
    seg = x[:n * nsf].reshape(n, nsf)
    # 14 symboles par ms environ : périodogramme moyen de chaque milliseconde, par tranches de nfft
    k = nsf // nfft
    spec = np.abs(np.fft.fftshift(np.fft.fft(seg[:, :k * nfft].reshape(n, k, nfft), axis=2), axes=2)) ** 2
    spec = spec.mean(axis=1)                      # n × nfft, cases de 15 kHz
    f = (np.arange(nfft) - nfft // 2) * fs / nfft
    lo = f_rel - n_rb * RB_HZ / 2
    rb = np.floor((f - lo) / RB_HZ).astype(int)
    grid = np.zeros((n, n_rb))
    for r in range(n_rb):
        grid[:, r] = spec[:, rb == r].mean(axis=1)
    # bruit : propre à chaque RB (le filtre de la radio n'est pas plat), pris sur ses millisecondes les plus calmes
    # (20e centile) ; un RB occupé plus de 80 % du temps sous-estime donc sa charge
    floor_rb = np.percentile(grid, 20, axis=0)
    floor = float(np.median(floor_rb))
    on = 10 * np.log10(grid / (floor_rb[None, :] + 1e-20) + 1e-20) > THR_DB
    edge = max(1, round(n_rb * 0.04))             # PUCCH : 2 à 4 RB à chaque bord
    pucch = np.r_[0:edge, n_rb - edge:n_rb]
    pusch = np.arange(edge, n_rb - edge)
    occ = on[:, pusch].mean(axis=1)
    # PRACH : 6 RB contigus allumés seuls dans une ms (salve d'accès), le reste du centre calme
    prach = 0
    for t in range(n):
        row = on[t, pusch]
        if 3 <= row.sum() <= 8:
            idx = np.flatnonzero(row)
            if idx[-1] - idx[0] <= 7:
                prach += 1
    top = np.sort(10 * np.log10((grid / floor_rb[None, :])[:, pusch].ravel() + 1e-20))[::-1]
    return dict(seconds=round(n * SF_S, 3), n_rb=n_rb, load_pct=round(100 * float(occ.mean()), 1),
                peak_pct=round(100 * float(occ.max()), 1), active_ms_pct=round(100 * float((occ > 0).mean()), 1),
                pucch_pct=round(100 * float(on[:, pucch].mean()), 1), access_bursts=prach,
                level_db=round(float(np.mean(top[:max(1, len(top) // 100)])), 1),
                floor_dbfs=round(10 * np.log10(floor / nfft ** 2 + 1e-20), 1))
