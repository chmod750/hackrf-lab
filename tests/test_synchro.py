"""Synchronisation entre stations au fil des recherches (4G : instants de trame, 5G TDD : demi-trames des SSB)."""
from hackrf_lab import vigie


def _cell(op, us, fc=800e6, t=1.0):
    return {"confirmed": True, "operator": op, "sib1": {"plmn": [{"mcc": "001", "mnc": "01", "operator": op}]},
            "frame": [{"fc": fc, "t": t, "us": us}]}


def test_sync_point_and_timeline():
    r1 = {"id": "a", "created": 1, "cells": [_cell("A", 10), _cell("A", 30), _cell("A", 5000)]}
    p = vigie.sync_point(r1)["lte"]
    assert len(p) == 1
    s = next(iter(p.values()))
    assert s["pairs"] == 3 and s["aligned_pct"] == 33 and s["max_us"] == 4990
    r2 = {"id": "b", "created": 2, "cells": [_cell("A", 0), _cell("A", 9990)],          # 10 µs modulo 10 ms
          "nr_ssb": [{"capture_fc": 3.5e9, "cells": [{"ssb": [{"index": 0, "t_ms": 1.0}]}, {"ssb": [{"index": 0, "t_ms": 6.02}]}]}]}
    tl = vigie.sync_timeline(r2, [r1, {"id": "c", "cells": []}])
    assert [x["id"] for x in tl] == ["a", "b"]
    assert next(iter(tl[1]["lte"].values()))["aligned_pct"] == 100 and tl[1]["nr"]["median_us"] == 20.0
