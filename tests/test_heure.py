"""Heure diffusée par le réseau : SIB16 (4G) et SIB9 (5G), codés avec pycrate, et signes de la vigie."""
import time

import pytest

from hackrf_lab import lte_rrc, nr_sib1, vigie

pytest.importorskip("pycrate_asn1dir")


def _sib16(unix, leap=18, off=4):
    from pycrate_asn1dir import RRCLTE
    m = RRCLTE.EUTRA_RRC_Definitions.BCCH_DL_SCH_Message
    m.set_val({"message": ("c1", ("systemInformation", {"criticalExtensions": ("systemInformation-r8", {
        "sib-TypeAndInfo": [("sib16-v1130", {"timeInfo-r11": {
            "timeInfoUTC-r11": int((unix + lte_rrc.NTP_EPOCH) * 100), "dayLightSavingTime-r11": (0, 2),
            "leapSeconds-r11": leap, "localTimeOffset-r11": off}})]})}))})
    return m.to_uper()


def _sib9(unix):
    from pycrate_asn1dir import RRCNR
    m = RRCNR.NR_RRC_Definitions.BCCH_DL_SCH_Message
    m.set_val({"message": ("c1", ("systemInformation", {"criticalExtensions": ("systemInformation", {
        "sib-TypeAndInfo": [("sib9", {"timeInfo": {"timeInfoUTC": int((unix + lte_rrc.NTP_EPOCH) * 100),
                                                   "leapSeconds": 18}})]})}))})
    return m.to_uper()


def test_sib16_decoded():
    t = 1797600000.25
    r = lte_rrc.parse_si_full(_sib16(t))
    assert r["sibs"] == [16]
    c = r["content"]["16"]
    assert c["time"] and abs(c["utc_unix"] - t) < 0.02
    assert c["leap_s"] == 18 and c["local_offset_min"] == 60 and c["dst"] == "aucune"


def test_sib9_decoded():
    t = 1797600000.5
    r = nr_sib1.parse_si(_sib9(t))
    assert r["present"] == ["sib9"] and abs(r["sib9"]["utc_unix"] - t) < 0.02 and r["sib9"]["leap_s"] == 18


def _cell(f, pci, t_rel, created, offset, op="208-01", leap=18):
    msg = lte_rrc.parse_si_full(_sib16(created + t_rel + offset, leap=leap))
    return {"f_dl_hz": f, "pci": pci, "confirmed": True, "sib1": {"plmn": [{"mcc": op[:3], "mnc": op[4:]}]},
            "si": [{"status": "lu", "t": t_rel, "message": msg}]}


def _codes(fs):
    return [(f["level"], f["code"]) for f in fs]


def test_time_right_wrong_and_pc_clock():
    now = time.time()
    good = _cell(796e6, 10, 3.0, now, 0.3)
    bad = _cell(1815e6, 20, 8.0, now, -3 * 3600)
    fs = vigie.time_findings({"created": now, "cells": [good, bad]})
    assert ("info", "heure_reseau") in _codes(fs) and ("moyen", "heure_reseau") in _codes(fs)
    assert any("−3,0 h" in f["text"] for f in fs)
    # une seule cellule, fausse : pas de confirmation possible, faible
    fs = vigie.time_findings({"created": now, "cells": [bad]})
    assert _codes(fs) == [("faible", "heure_reseau")]
    # toutes décalées ensemble : c'est l'horloge du PC
    fs = vigie.time_findings({"created": now, "cells": [_cell(796e6, 10, 3.0, now, 40), _cell(816e6, 11, 5.0, now, 41)]})
    assert _codes(fs) == [("info", "heure_reseau")] and "PC" in fs[0]["text"]
    # pas d'heure diffusée : aucun signe
    assert vigie.time_findings({"created": now, "cells": [{"f_dl_hz": 796e6, "confirmed": True}]}) == []


def test_leap_seconds_default():
    now = time.time()
    fs = vigie.time_findings({"created": now, "cells": [_cell(796e6, 10, 3.0, now, 0.1, leap=0)]})
    assert ("faible", "heure_reseau") in _codes(fs)


def test_nr_sib9_in_vigie():
    now = time.time()
    si = nr_sib1.parse_si(_sib9(now + 2.0 + 0.2))
    si["sib9"]["t"] = 2.0
    r = {"created": now, "cells": [], "nr_ssb": [{"ss_ref_mhz": 3600.0, "cells": [{"pci": 5, "nr_si": {"sib9": si["sib9"]}}]}]}
    fs = vigie.time_findings(r)
    assert _codes(fs) == [("info", "heure_reseau")] and "5G" in fs[0]["text"]
