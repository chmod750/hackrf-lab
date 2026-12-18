"""2G : SI2quater (porteuses 4G et 3G annoncées) et indicateurs du SI3, sur les vecteurs de test publiés par
osmo-bsc (tests/gsm0408/gsm0408_test.ok, AGPL), puis signes de la vigie et chaîne de réception complète."""
import pytest

from hackrf_lab import gsm_rx as R, vigie
from tests.test_gsm import _carrier, _pack_msb, si3

pytest.importorskip("pycrate_csn1dir")

# osmo-bsc test_si2q_e : EARFCN 1917 (largeur 1), 1932, 1937 (largeur 2), 1945, 1965, 1967, 1982 ; seuil haut 5
SI2Q_E0 = bytes.fromhex("590607402004870000b3077d983c620f235079905 00b2b".replace(" ", ""))
SI2Q_E1 = bytes.fromhex("590607422004870000b307ad41ebf20f7d61402b2b2b2b")
# osmo-bsc test_si2q_u : une porteuse 3G (UARFCN 1982)
SI2Q_U = bytes.fromhex("5906074000250f7c1c7bd0f7032b2b2b2b2b2b2b2b2b2b")
PAD = [0, 0, 1, 0, 1, 0, 1, 1]


def _si3_rest(gprs=True, si2q=True):
    """SI3 dont le reste annonce (ou non) le GPRS (SI13) et le SI2quater (bits L/H par rapport au bourrage 0x2B)."""
    seq = ["L", "L", "L", "L", "L"] + (["H", 0, 1, 0, 1] if gprs else ["L"]) + ["L"] + (["H", 0] if si2q else ["L"])
    bits = []
    for x in seq:
        p = PAD[len(bits) % 8]
        bits.append(p if x == "L" else 1 - p if x == "H" else x)
    while len(bits) < 32:
        bits.append(PAD[len(bits) % 8])
    return si3()[:19] + _pack_msb(bits)


def test_si2quater_osmo_vectors():
    a, b = R.parse_l3(SI2Q_E0), R.parse_l3(SI2Q_E1)
    assert (a["type"], a["index"], a["count"], b["index"]) == ("SI2quater", 0, 1, 1)
    assert [e["earfcn"] for e in a["eutran"] + b["eutran"]] == [1917, 1932, 1937, 1945, 1965, 1967, 1982]
    assert a["eutran"][0]["f_mhz"] == 1876.7 and a["eutran"][0]["thresh_high_db"] == 10
    u = R.parse_l3(SI2Q_U)
    assert [x["uarfcn"] for x in u["utran"]] == [1982] and u["eutran"] == []


def test_si3_indicators():
    m = R.parse_l3(_si3_rest(gprs=True, si2q=True))
    assert m["gprs_ind"] and m["si2quater_ind"] and m["mcc"] == "001"
    m = R.parse_l3(_si3_rest(gprs=False, si2q=False))
    assert m["gprs_ind"] is False and m["si2quater_ind"] is False


def test_summary_merges_two_si2quater():
    dec = {"bcch": [{"hex": h.hex()} for h in (_si3_rest(), SI2Q_E0, SI2Q_E1, SI2Q_E0)], "sch": []}
    c = R.summarize(dec)
    q = c["si2quater"]
    assert sorted(q["parts"]) == [0, 1] and q["count"] == 1 and len(q["eutran"]) == 7 and c["si2quater_ind"]


def _lte(f, op_mnc="20"):
    return {"f_dl_hz": f, "confirmed": True, "sib1": {"plmn": [{"mcc": "208", "mnc": op_mnc}]}}


def _beacon(cell):
    cell = dict(dict(mcc="208", mnc="20", operator="Bouygues Telecom", lac=1, cell_id=2), **cell)
    return {"arfcn": 600, "f_mhz": 1822.8, "band": "DCS 1800", "cell": cell}


def test_vigie_no_return_to_4g():
    lte = [_lte(1815e6)]
    fs = vigie.lte_return_findings([_beacon(dict(si2quater_ind=False))], lte)
    assert [(f["level"], f["code"]) for f in fs] == [("moyen", "gsm_sans_4g")]
    # SI2quater non annoncé, mais aucune 4G de l'opérateur reçue : rien à comparer
    assert vigie.lte_return_findings([_beacon(dict(si2quater_ind=False))], [_lte(796e6, "01")]) == []
    # annonce de la 4G : info seulement
    q = dict(eutran=[dict(earfcn=1300, f_mhz=1815.0, priority=6)], utran=[], parts=[0], count=0, geran_priority=2)
    fs = vigie.lte_return_findings([_beacon(dict(si2quater=q))], lte)
    assert [(f["level"], f["code"]) for f in fs] == [("info", "gsm_sans_4g")]
    # 2G préférée à la 4G
    q = dict(q, geran_priority=7)
    fs = vigie.lte_return_findings([_beacon(dict(si2quater=q))], lte)
    assert ("moyen", "gsm_retrogradation") in [(f["level"], f["code"]) for f in fs]
    # porteuses annoncées toutes étrangères à celles de l'opérateur reçues ici
    q = dict(eutran=[dict(earfcn=1917, f_mhz=1876.7, priority=6)], utran=[], parts=[0], count=0, geran_priority=2)
    fs = vigie.lte_return_findings([_beacon(dict(si2quater=q))], lte)
    assert ("faible", "gsm_4g_autres") in [(f["level"], f["code"]) for f in fs]


def test_gprs_indicator_absent():
    me = _beacon(dict(si=["SI3"], gprs_ind=False))
    o1 = _beacon(dict(si=["SI3"], gprs_ind=True, cell_id=3))
    o2 = _beacon(dict(si=["SI1", "SI2", "SI3", "SI13"], cell_id=4))
    fs = vigie.gprs_findings(me, [o1, o2], "Balise", "Bouygues Telecom")
    assert [(f["level"], f["code"]) for f in fs] == [("moyen", "gsm_sans_gprs")]


def test_end_to_end_si2quater_on_air():
    """SI3 en TC 2, SI2quater en TC 4 et 5 sur une porteuse synthétique bruitée : lus et fusionnés."""
    y = _carrier(51 * 8, 250e3, 2e6, 0.4, si={2: _si3_rest(), 4: SI2Q_E0, 5: SI2Q_E1, 6: _si3_rest()})
    c = R.summarize(R.decode_carrier(y, 2e6, 250e3))
    assert "SI2quater" in c["si"] and len(c["si2quater"]["eutran"]) == 7 and c["gprs_ind"]
