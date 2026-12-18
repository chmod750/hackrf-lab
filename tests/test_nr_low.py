"""5G sous 3 GHz (DSS) : SSB à 15 kHz (cas A) sur la grille GSCN basse, opérateur de la porteuse 4G hôte, vigie."""
from hackrf_lab import cells, nr, nr_tx as T, vigie


def test_gscn_low_raster():
    g = nr.gscn_ref_low(806.3e6, 806.6e6)
    assert g == [(806.45e6, 2015), (806.55e6, 2016)]
    assert (790.85e6, 1976) in nr.gscn_ref_low(758e6, 803e6)          # N = 659, M = 1


def test_ssb_15khz_found_and_decoded():
    ss, fc = 806.45e6, 809e6
    y = T.burst(321, beams=(0, 1, 2, 3), sfn=100, ms=40, f_rf=ss, rate=3.84e6)
    x = T.to_capture(y, 20e6, ss - fc + 800, snr_db=3, rate=3.84e6)
    r = nr.scan(x, 20e6, fc, scs=15e3)
    assert [e["ss_ref_mhz"] for e in r] == [806.45]
    c = r[0]["cells"][0]
    assert c["pci"] == 321 and c["ssb_indices"] == [0, 1, 2, 3] and c["mib"]["sfn"] == 100
    assert abs(c["cfo_hz"] - 800) < 50 and r[0]["period_ms"] == 20.0


def test_host_lte_operator_and_vigie():
    lte = {"f_dl_hz": 806e6, "confirmed": True, "mib": {"bw_mhz": 10}, "snr_db": 12,
           "sib1": {"plmn": [{"mcc": "208", "mnc": "10", "operator": "SFR"}]}}
    e = {"ss_ref_mhz": 806.45, "gscn": 2015, "band": "n20", "ppm_guess": -2.4,
         "cells": [{"pci": 321, "snr_db": 15, "cfo_hz": 0.0, "mib": {"sfn": 1, "cell_barred": False}}]}
    r = {"ppm": -2.4, "cells": [lte], "nr_low": [e]}
    cells.nr_low_operators(r)
    assert e["operator"] == "SFR" and e["lte_f_mhz"] == 806.0 and abs(e["cells"][0]["ppm"] + 2.4) < 1e-6
    assert [(f["level"], f["code"]) for f in vigie.nr_low_findings(r)] == [("info", "nr_dss")]
    # porteuse 5G à part entière (aucune 4G autour), horloge décalée
    r = {"ppm": -2.4, "cells": [], "nr_low": [dict(e, cells=[dict(e["cells"][0], cfo_hz=900.0)])]}
    cells.nr_low_operators(r)
    codes = [(f["level"], f["code"]) for f in vigie.nr_low_findings(r)]
    assert ("info", "nr_seule") in codes and ("faible", "nr_horloge") in codes
