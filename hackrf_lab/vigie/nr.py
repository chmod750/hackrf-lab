"""Vigie : signes 5G (SIB1 et fréquences, horloge, référence, synchronisation des SSB)."""
from __future__ import annotations

from .. import cells as C
from .commun import STRONG_DB, TEST_MCC, TEST_PLMNS, _finding, _mhz, fr
from .lte import SYNC_BAD_US, SYNC_OK_US, _circ

def nr_findings(ssb):
    """5G : SSB hors des blocs attribués (cells.nr_operators, en France seulement) ; contenu du SIB1 5G : PLMN de
    test, inconnu ou étranger, opérateur différent de celui du bloc de fréquences, porteuse débordant du bloc."""
    from ..cells import NR_FR_BLOCKS
    out = []
    for e in ssb:
        where = f"Cellule 5G à {_mhz(e['ss_ref_mhz'])} MHz"
        if "operator_freq" in e and e["operator_freq"] is None and e.get("cells"):
            mib = any(c.get("mib") for c in e["cells"])
            pcis = ", ".join(str(c["pci"]) for c in e["cells"])
            out.append(_finding("moyen" if mib else "faible", "nr_hors_bloc",
                                f"{where} (PCI {pcis}), hors des blocs attribués aux quatre opérateurs (3490–3800 MHz, "
                                "plan de l'Arcep) ou à cheval sur deux blocs : aucun opérateur n'y émet ; une station 5G "
                                "logicielle se règle souvent sur une fréquence libre."))
        for c in e.get("cells") or []:
            sib = c.get("sib1") or {}
            plmn = sib.get("plmn") or []
            if not plmn:
                continue
            w = f"{where} (PCI {c['pci']}, SIB1)"
            ops = {p.get("operator") for p in plmn}
            for p in plmn:
                mcc, mnc = p.get("mcc"), p.get("mnc")
                if mcc in TEST_MCC or (mcc, mnc) in TEST_PLMNS:
                    out.append(_finding("fort", "nr_plmn_test", f"{w} : PLMN de test {mcc}-{mnc} (réglage par défaut "
                                        "des stations 5G logicielles, srsRAN / OpenAirInterface), jamais diffusé par un opérateur."))
                elif mcc == "208" and not p.get("operator"):
                    out.append(_finding("moyen", "nr_plmn_inconnu", f"{w} : PLMN {mcc}-{mnc}, réseau français inconnu."))
                elif mcc and mcc != "208" and e.get("operator_freq"):
                    out.append(_finding("moyen", "nr_plmn_etranger", f"{w} : PLMN {mcc}-{mnc}, réseau étranger."))
            of = e.get("operator_freq")
            if of and all(o and o != of for o in ops):
                out.append(_finding("fort", "nr_autre_bloc", f"{w} : annonce {', '.join(sorted(o for o in ops if o))} "
                                    f"dans le bloc de fréquences attribué à {of} : un opérateur n'émet que dans le sien."))
            span = (c.get("sib1_read") or {}).get("carrier_mhz")
            if span and of:
                lo, hi = next((b[0], b[1]) for b in NR_FR_BLOCKS if b[2] == of)
                if span[0] < lo - 0.5 or span[1] > hi + 0.5:
                    out.append(_finding("moyen", "nr_porteuse_hors_bloc",
                                        f"{w} : porteuse annoncée de {_mhz(span[0])} à {_mhz(span[1])} MHz, qui déborde "
                                        f"du bloc de {of} ({lo:.0f}–{hi:.0f} MHz)."))
            if sib.get("plmn") and any(p.get("reserved") for p in plmn):
                out.append(_finding("info", "nr_reservee", f"{w} : cellule réservée à l'opérateur."))
    return out


def nr_clock_findings(ssb):
    """Horloge des cellules 5G (cells.nr_clock) : une station de base tient ±0,05 ppm (GPS)."""
    out = []
    for e in ssb:
        for c in e.get("cells") or []:
            dev = c.get("clock_dev_ppm")
            if dev is None:
                continue
            thr = c.get("clock_thr_ppm") or C.NR_CLOCK_SUSPECT_PPM
            if abs(dev) <= thr or c.get("clock_weak"):     # moins de 3 SSB : mesure indicative, pas un indice
                continue
            ref = "la dérive de la radio mesurée sur les cellules 4G" if c.get("clock_ref") == "4G" else "les autres cellules 5G"
            tail = f"{fr(dev, '+.3f')} ppm ({c.get('clock_dev_hz') or 0:+.0f} Hz)"
            w = f"Cellule 5G à {_mhz(e['ss_ref_mhz'])} MHz (PCI {c['pci']})"
            chk = c.get("clock_check")
            if chk == "confirmée":
                seuil = fr(thr, ".2f")
                out.append(_finding("fort", "nr_horloge", f"{w} : horloge décalée de {tail} par rapport à {ref}, "
                                    f"retrouvé sur une 2e capture (seuil {seuil} ppm) : une station de base tient "
                                    "±0,05 ppm (GPS) ; une station 5G logicielle sans GPS dérive ainsi."))
            elif chk == "non confirmée":
                out.append(_finding("faible", "nr_horloge", f"{w} : horloge décalée de {tail} à la 1re mesure, pas "
                                    "retrouvé sur la 2e capture (mesure perturbée ?)."))
            else:
                out.append(_finding("moyen", "nr_horloge", f"{w} : horloge décalée de {tail} par rapport à {ref} "
                                    "(au-delà des ±0,05 ppm d'une station de base ; pas de 2e mesure)."))
    return out


def _nr_cells(result):
    """(fréquence SSB, PCI, opérateur, cellule) de chaque cellule 5G identifiée d'une recherche."""
    return [(e["ss_ref_mhz"], c["pci"], e.get("operator"), c) for e in result.get("nr_ssb") or []
            for c in e.get("cells") or []]


def _nr_ident(c):
    p = ((c.get("sib1") or {}).get("plmn") or [{}])[0]
    return p.get("tac"), p.get("nci")


def nr_history_findings(result, hist):
    """5G comparée aux recherches précédentes qui ont exploré la bande n78 : cellule nouvelle, zone (TAC) jamais vue
    pour l'opérateur, identité (NCI) changée pour une fréquence et un PCI connus, réglages des SIB2 changés ;
    configuration minimale par rapport aux autres cellules 5G de l'opérateur."""
    out = []
    checked = [r for r in hist if r.get("nr_ssb") is not None]
    for r in checked:
        C.nr_operators(r)
    cur = _nr_cells(result)
    old = [t for r in checked for t in _nr_cells(r)]
    seen = {(f, pci) for f, pci, _, _ in old}
    tacs = {}
    for f, pci, op, c in old:
        tac, _ = _nr_ident(c)
        if op and tac is not None:
            tacs.setdefault(op, set()).add(tac)
    last = {}
    for f, pci, op, c in old:                      # plus récentes en dernier : la dernière valeur connue gagne
        last[(f, pci)] = c
    peers = old + cur
    for f, pci, op, c in cur:
        w = f"Cellule 5G à {_mhz(f)} MHz (PCI {pci})"
        strong = (c.get("snr_db") or -99) >= STRONG_DB
        if len(checked) >= 2 and (f, pci) not in seen:
            out.append(_finding("moyen" if strong else "faible", "nr_nouvelle",
                                f"{w} jamais vue dans les {len(checked)} recherches 5G précédentes"
                                + (", et reçue fort." if strong else " (faible : sans doute lointaine ou nouvelle).")))
        tac, nci = _nr_ident(c)
        if op and tac is not None and len(tacs.get(op, ())) >= 1 and tac not in tacs[op]:
            out.append(_finding("moyen" if strong else "faible", "nr_tac",
                                f"{w} : zone (TAC) jamais vue pour {op} en 5G ; une fausse antenne annonce une nouvelle "
                                "zone pour forcer les téléphones à se réenregistrer (et révéler leur identité)."))
        prev = last.get((f, pci))
        if prev is not None:
            ptac, pnci = _nr_ident(prev)
            if nci is not None and pnci is not None and nci != pnci:
                out.append(_finding("moyen", "nr_nci", f"{w} : identité de cellule (NCI) différente de celle vue "
                                    "jusqu'ici pour cette fréquence et ce PCI (copie de cellule, ou reconfiguration)."))
            a, b = (c.get("nr_si") or {}).get("sib2") or {}, (prev.get("nr_si") or {}).get("sib2") or {}
            lab = {"priority": "priorité", "q_rxlevmin_dbm": "seuil d'accès"}
            ch = [k for k in lab if a.get(k) is not None and b.get(k) is not None and a[k] != b[k]]
            if ch:
                out.append(_finding("faible", "nr_sib2_change", f"{w} : SIB2 changé depuis la dernière recherche ("
                                    + ", ".join(f"{lab[k]} {b[k]} → {a[k]}" for k in ch) + ")."))
        # configuration minimale : rien d'autre que le SIB1, ou aucune porteuse 4G, quand les autres cellules
        # 5G de l'opérateur en annoncent (une station logicielle se contente souvent du minimum)
        sib1 = c.get("sib1") or {}
        if op and sib1.get("plmn"):
            others = [o for f2, p2, op2, o in peers if op2 == op and o is not c and (o.get("sib1") or {}).get("plmn")]
            if "sibs" in sib1 and not sib1["sibs"] and any((o.get("sib1") or {}).get("sibs") for o in others):
                out.append(_finding("faible", "nr_minimale", f"{w} : le SIB1 n'annonce aucun autre SIB, alors que les "
                                    f"autres cellules 5G de {op} en annoncent (configuration minimale)."))
            si = c.get("nr_si") or {}
            if "sib5" in si and not si["sib5"] and any((o.get("nr_si") or {}).get("sib5") for o in others):
                out.append(_finding("faible", "nr_sans_4g", f"{w} : aucune porteuse 4G annoncée (SIB5), alors que les "
                                    f"autres cellules 5G de {op} en annoncent."))
    return out


SSB_SYM_MS = 1 / 28          # symbole OFDM à 30 kHz (n78, SSB du cas C)


def _ssb_phase(ssb):
    """Instant d'un SSB ramené au début de sa demi-trame (cas C : symboles {2, 8} + 14·n), modulo 5 ms."""
    i = ssb.get("index") or 0
    sym = 2 + 6 * (i % 2) + 14 * (i // 2)
    return (ssb["t_ms"] - sym * SSB_SYM_MS) % 5.0


def nr_sync_findings(nr_ssb):
    """5G (bande 3,5 GHz, TDD) : les stations d'une zone doivent émettre au même rythme (sinon elles se
    brouillent ; synchronisation exigée entre opérateurs en France). Dans une même capture, une cellule dont
    les SSB tombent à plus de 100 µs du début de demi-trame des autres n'est pas synchronisée."""
    groups = {}
    for e in nr_ssb or []:
        for c in e.get("cells") or []:
            ph = [_ssb_phase(s) for s in c.get("ssb") or [] if s.get("t_ms") is not None]
            if ph:
                ph.sort()
                groups.setdefault(e.get("capture_fc"), []).append((e, c, ph[len(ph) // 2]))
    out = []
    for fc, xs in groups.items():
        if len(xs) < 2:
            continue
        for e, c, ph in xs:
            d = [_circ(ph, p2, 5.0) * 1000 for e2, c2, p2 in xs if c2 is not c]
            rest = [(c2, p2) for e2, c2, p2 in xs if c2 is not c]
            aligned_rest = all(_circ(a[1], b[1], 5.0) * 1000 <= SYNC_OK_US for a in rest for b in rest if a is not b)
            if min(d) <= SYNC_BAD_US:
                continue
            w = f"Cellule 5G à {_mhz(e['ss_ref_mhz'])} MHz (PCI {c['pci']})"
            gap = fr(min(d) / 1000, ".2f")
            if len(rest) >= 2 and aligned_rest:
                out.append(_finding("fort" if c.get("mib") else "moyen", "nr_desynchro",
                                    f"{w} : SSB décalés de {gap} ms ou plus par rapport aux {len(rest)} autres cellules "
                                    "de la capture, alignées entre elles : en 3,5 GHz (TDD) toutes les stations émettent "
                                    "au même rythme ; une station logicielle sans GPS ne le peut pas."))
            else:
                out.append(_finding("faible", "nr_desynchro",
                                    f"{w} : SSB décalés de {gap} ms ou plus par rapport à une autre cellule de la "
                                    "capture (impossible de dire laquelle n'est pas synchronisée)."))
    return out


NR_LOW_CLOCK_PPM = 0.3


def _de(op):
    """« de Free », « d'Orange »."""
    op = op or "?"
    return ("d'" if op[:1].lower() in "aeiouyéèh" else "de ") + op


def nr_low_findings(result):
    """5G sous 3 GHz : partagée avec une porteuse 4G (DSS) ou porteuse 5G à part entière, horloge décalée,
    cellule interdite."""
    out = []
    ref = result.get("ppm")
    for e in result.get("nr_low") or []:
        where = f"5G {_mhz(e['ss_ref_mhz'])} MHz ({e.get('band')})"
        for c in e.get("cells") or []:
            here = f"{where}, PCI {c['pci']}"
            if e.get("lte_f_mhz") is None and e.get("listed_by_nr"):
                out.append(_finding("info", "nr_seule", f"{here} : porteuse 5G {_de(e.get('operator'))}, listée par ses "
                                    "cellules 5G à 3,5 GHz (SIB4)" + (f" ; sa porteuse 4G {_mhz(e['announced_f_mhz'])} MHz, "
                                    "annoncée (SIB5) mais absente, est sans doute passée en 5G."
                                    if e.get("announced_f_mhz") is not None else ".")))
            elif e.get("lte_f_mhz") is None and e.get("announced_f_mhz") is not None:
                out.append(_finding("info", "nr_seule", f"{here} : dans la porteuse 4G {_mhz(e['announced_f_mhz'])} MHz "
                                    f"que {e.get('operator')} annonce (SIB5) mais qui n'est pas reçue : porteuse sans doute passée "
                                    "en 5G, l'annonce 4G est restée."))
            elif e.get("lte_f_mhz") is None:
                out.append(_finding("info", "nr_seule", f"{here} : porteuse 5G à part entière (aucune porteuse 4G "
                                    "reçue autour : pas de partage DSS) ; opérateur non lu (SIB1 5G à 15 kHz non décodé)."))
            if ref is not None and c.get("ppm") is not None and abs(c["ppm"] - ref) > NR_LOW_CLOCK_PPM:
                out.append(_finding("faible", "nr_horloge", f"{here} : horloge à {fr(c['ppm'] - ref, '+.2f')} ppm de la "
                                    "dérive de la radio (cellules d'opérateur synchronisées par GPS)."))
            if (c.get("mib") or {}).get("cell_barred"):
                out.append(_finding("info", "nr_barred", f"{here} : cellule interdite aux téléphones (MIB)."))
        if e.get("operator") and e.get("cells") and e.get("lte_f_mhz") is not None:
            out.append(_finding("info", "nr_dss", f"{where} dans la porteuse 4G {_mhz(e['lte_f_mhz'])} MHz de "
                                f"{e['operator']} (5G partagée, DSS) : {len(e['cells'])} cellule(s)."))
    return out
