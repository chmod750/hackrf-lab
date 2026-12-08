"""Vigie : signes d'une fausse antenne relais dans une recherche de cellules, et son profil probable.

Deux usages connus d'une fausse antenne :
  - **IMSI catcher** : relever l'identité des téléphones proches (IMSI), les suivre, parfois écouter. En 4G,
    5G ou 2G ; peut rester longtemps au même endroit ; préfère ne pas se faire remarquer.
  - **SMS blaster** : station 2G (sans authentification du réseau) qui attire tous les téléphones d'un
    quartier, leur envoie un SMS (hameçonnage) puis les relâche. Souvent dans un véhicule (quelques minutes
    au même endroit), et brouille souvent la 4G pour pousser les téléphones vers la 2G.
La plupart des signes valent pour les deux ; quelques-uns orientent vers l'un (`profile`).

Réception seule : on ne voit que ce que les antennes diffusent à tous (MIB, SIB, porteuses GSM). Ce qu'une
fausse antenne fait à un téléphone (demande d'identité, renvoi vers la 2G) passe par des messages adressés
à ce seul téléphone, invisibles ici. On compare donc chaque cellule :
  - à des règles intrinsèques (PLMN de test, 2G annoncée, porteuse GSM présente…) ;
  - à une **référence** : les recherches enregistrées plus anciennes, plus les autres cellules de la même
    recherche (même opérateur : fréquences, zones TAC, nombre d'antennes, priorités, configuration des SIB).

Chaque signe a un niveau (fort, moyen, faible, info) et une explication. Aucun signe n'est une preuve :
une nouvelle vraie antenne ou des travaux en produisent aussi. Les textes ne recopient ni TAC, ni ECI.
"""
from __future__ import annotations

from . import cells as C

LEVELS = ("info", "faible", "moyen", "fort")
# PLMN des réseaux de test (001 : srsRAN par défaut ; 999 : réservé aux réseaux internes), jamais diffusés par
# un opérateur. (L'exemple d'OpenAirInterface utilise un vrai PLMN étranger : relevé par la règle « étranger ».)
TEST_PLMNS = set()
TEST_MCC = {"001", "999"}

# Configurations par défaut des stations de base logicielles, relevées dans leurs fichiers d'exemple publics
# (srsRAN 4G : srsenb/sib.conf.example ; OpenAirInterface : ci-scripts/conf_files/enb.band7.25prb.usrpb200.conf),
# en valeurs ASN.1 telles que diffusées dans le SIB2 / SIB3 (lte_rrc.FP_SIB2). Un opérateur règle ses
# stations autrement ; une fausse antenne montée à la hâte garde souvent ces valeurs.
SIGNATURES = {
    "srsRAN 4G": {
        "numberOfRA-Preambles": "n52", "powerRampingStep": "dB6", "preambleInitialReceivedTargetPower": "dBm-104",
        "preambleTransMax": "n10", "mac-ContentionResolutionTimer": "sf64", "modificationPeriodCoeff": "n16",
        "defaultPagingCycle": "rf32", "rootSequenceIndex": 128, "prach-ConfigIndex": 3, "zeroCorrelationZoneConfig": 5,
        "prach-FreqOffset": 4, "referenceSignalPower": 0, "nRB-CQI": 1, "n1PUCCH-AN": 12, "p0-NominalPUSCH": -85,
        "alpha": "al07", "p0-NominalPUCCH": -107, "t300": "ms2000", "t301": "ms100", "t310": "ms200", "n310": "n1",
        "q-Hyst": "dB2",
    },
    "OpenAirInterface": {
        "numberOfRA-Preambles": "n64", "powerRampingStep": "dB4", "preambleInitialReceivedTargetPower": "dBm-108",
        "preambleTransMax": "n10", "mac-ContentionResolutionTimer": "sf48", "modificationPeriodCoeff": "n2",
        "defaultPagingCycle": "rf128", "rootSequenceIndex": 0, "prach-ConfigIndex": 0, "zeroCorrelationZoneConfig": 1,
        "prach-FreqOffset": 2, "referenceSignalPower": -29, "nRB-CQI": 0, "n1PUCCH-AN": 0, "p0-NominalPUSCH": -96,
        "alpha": "al1", "p0-NominalPUCCH": -96, "t300": "ms1000", "t301": "ms1000", "t310": "ms1000", "n310": "n20",
    },
}
HISTORY_WINDOW = 60   # référence : les 60 recherches précédentes au plus (la veille en produit beaucoup)
STRONG_DB = 10   # RSB d'une cellule « forte » : une fausse antenne est proche, donc reçue fort


def _key(c):
    return (round(c["f_dl_hz"] / 1e5), c.get("pci"))


def _mhz(f):
    return f"{f:.1f}".replace(".", ",")


def _f(c):
    return round(c["f_dl_hz"] / 1e5) / 10


def _plmns(c):
    return [(p.get("mcc") or "", p.get("mnc") or "") for p in (c.get("sib1") or {}).get("plmn") or []]


def _ops(c):
    """Tous les opérateurs d'une cellule (une antenne partagée en annonce plusieurs)."""
    out = set()
    for p in (c.get("sib1") or {}).get("plmn") or []:
        out.add(p.get("operator") or f"{p.get('mcc')}-{p.get('mnc')}")
    return out


def _sched(c):
    out = set()
    for s in (c.get("sib1") or {}).get("scheduling") or []:
        out.update(x for x in s.get("sibs", []) if isinstance(x, int))
    return out


def _entries(results):
    """Cellules confirmées de plusieurs recherches → [(id, created, cell)]."""
    out = []
    for r in results:
        C.enrich(r)
        for c in r.get("cells", []):
            if c.get("confirmed") and not c.get("ghost"):
                out.append((r["id"], r.get("created", 0), c))
    return out


def _band(c):
    return c.get("band_tag") or "?"


class Reference:
    """Agrégats d'un ensemble de cellules, par opérateur et par fréquence."""

    def __init__(self, entries, searches=()):
        self.entries = entries
        self.bands_searched = {}     # bande → nombre de recherches qui l'ont explorée
        for r in searches:
            for b in (r.get("params") or {}).get("bands", []):
                self.bands_searched[b] = self.bands_searched.get(b, 0) + 1
        self.freqs = {_f(c) for _, _, c in entries}
        self.ops = {}
        self.freq_ops = {}
        self.geran = False
        for _, _, c in entries:
            ops = _ops(c)
            sc = C.sib_content(c)
            if "7" in sc:
                self.geran = True
            f = _f(c)
            if ops:
                self.freq_ops.setdefault(f, set()).update(ops)
            for op in ops:
                o = self.ops.setdefault(op, dict(n=0, carriers=set(), announced={}, tacs=set(), ports=set(),
                                                 bw={}, snr={}, nsa={}, volte=[], sched_min=None, qrx_min=None))
                o["n"] += 1
                o["carriers"].add(f)
                s1 = c.get("sib1") or {}
                if s1.get("tac") is not None:
                    o["tacs"].add(s1["tac"])
                if (c.get("mib") or {}).get("ports"):
                    o["ports"].add(c["mib"]["ports"])
                if (c.get("mib") or {}).get("bw_mhz"):
                    o["bw"].setdefault(_band(c), set()).add(c["mib"]["bw_mhz"])
                if c.get("snr_db") is not None:
                    o["snr"][_band(c)] = max(o["snr"].get(_band(c), -99), c["snr_db"])
                for x in (sc.get("5") or {}).get("carriers", []):
                    if x.get("f_mhz") is not None:
                        o["announced"].setdefault(x["f_mhz"], set()).add(x.get("priority"))
                if "2" in sc:
                    # par bande : un opérateur ne déclare pas forcément toutes ses bandes comme ancres 5G NSA
                    o["nsa"].setdefault(_band(c), []).append(bool(sc["2"].get("nr_nsa")))
                    o["volte"].append(bool(sc["2"].get("volte_skip")))
                sch = _sched(c)
                if sch:
                    o["sched_min"] = len(sch) if o["sched_min"] is None else min(o["sched_min"], len(sch))
                if s1.get("q_rxlevmin_dbm") is not None:
                    q = s1["q_rxlevmin_dbm"]
                    o["qrx_min"] = q if o["qrx_min"] is None else min(o["qrx_min"], q)


# Fiche des règles (à la manière de Rayhunter) : version (à augmenter quand la règle change de sens),
# origine, fausses alertes connues. Affichée au survol de chaque signe.
RULES = {
    "retrogradation": dict(v=2, src="Rayhunter « LTE SIB6/7 Downgrade » v2 (indice T7 de « Why We Cannot Win »)",
                           fp="Aucune vue dans les recherches réelles : la 2G et la 3G y sont annoncées en priorité 2 à 3, "
                              "la 4G en 6."),
    "sib7": dict(v=2, src="Rayhunter", fp="La v1 signalait toute annonce 2G nouvelle comme forte : fausses alertes tant "
                                          "que la 2G est en service."),
    "sib_incomplet": dict(v=1, src="Rayhunter « Incomplete SIB »",
                          fp="Station mal configurée (rare) ; fort seulement avec d'autres signes."),
    "station_inconnue": dict(v=1, src="HackRF Lab (stations de base, idée NetMonster)",
                             fp="Nouvelle station de l'opérateur ; station connue dont le SIB1 n'avait jamais été lu "
                                "(écartée : la cellule doit aussi être nouvelle)."),
    "sib_minimal": dict(v=1, src="HackRF Lab", fp="Cellule en cours de mise en service."),
    "gsm_voisine_ignoree": dict(v=1, src="SnoopSnitch R1", fp="Listes de voisines lues partiellement (SI2bis/ter manqués)."),
    "gsm_cro": dict(v=2, src="SnoopSnitch K2", fp="40 dB est courant sur les vrais réseaux : seuil relevé au-delà de 40 dB "
                                                  "(v1 : 20 dB)."),
    "gsm_t3212": dict(v=1, src="SnoopSnitch T1", fp="Aucune connue : les réseaux mesurés par SnoopSnitch ne descendent pas "
                                                    "sous 1 h."),
    "gsm_groupes": dict(v=1, src="SnoopSnitch R2 (CatcherCatcher)",
                        fp="Indice faible selon SnoopSnitch : des opérateurs ont 72 à 80 groupes."),
    "gsm_clone": dict(v=1, src="SnoopSnitch A4", fp="Changement de fréquence de l'opérateur ; image d'une balise forte "
                                                    "dans le récepteur (alors notée info)."),
    "gsm_lac_isole": dict(v=1, src="SnoopSnitch A1/A2", fp="Balise en limite de deux zones."),
    "gsm_sans_voisines": dict(v=1, src="SnoopSnitch K1", fp="Liste poursuivie dans SI2bis/ter non lus."),
    "pci_jumeau": dict(v=2, src="HackRF Lab", fp="Vu une seule fois sur plusieurs captures : réflexion ou erreur de "
                                                 "synchronisation (alors faible)."),
    "gsm_assignations": dict(v=1, src="HackRF Lab (déroulé publié des SMS blasters : inscription puis SMS)",
                             fp="Seuils non calibrés sur un vrai SMS blaster ; balise très chargée (heure de pointe) ; "
                                "peu de blocs lus sur une balise faible."),
    "brouillage_4g": dict(v=1, src="HackRF Lab (méthode publiée des SMS blasters : brouiller la 4G pour pousser vers la 2G)",
                          fp="Antenne déplacée ou changée, panne ou maintenance d'une station, réception différente "
                             "(météo, porte ouverte) ; seule, jamais plus que moyen."),
    "gsm_sans_gprs": dict(v=1, src="HackRF Lab", fp="Balise dont le SI13 n'a pas été lu (capture courte, balise faible) ; "
                                                     "opérateur qui coupe la 2G data sur certaines stations."),
    "gsm_acces": dict(v=1, src="HackRF Lab (voie montante : salves d'accès comptées, rien de décodé)",
                      fp="Heure de pointe sur une vraie station ; téléphones très proches de l'antenne de réception ; "
                         "seuils non calibrés sur une vraie fausse station."),
    "gsm_lac_change": dict(v=1, src="HackRF Lab (SnoopSnitch A1/A2, dans le temps)",
                           fp="Réorganisation des zones par l'opérateur."),
    "gsm_lac_cycle": dict(v=1, src="HackRF Lab (déroulé publié des SMS blasters)",
                          fp="Aucune connue sur un vrai réseau (zones stables) ; deux stations de même BSIC captées "
                             "tour à tour sur le même canal (réutilisation de fréquence)."),
    "gsm_canal_autre": dict(v=1, src="HackRF Lab (comme « freq_autre » en 4G)",
                            fp="Canal réattribué entre opérateurs (rare, annoncé par l'Arcep)."),
    "gsm_canal_hors_plage": dict(v=1, src="HackRF Lab", fp="Opérateur dont les canaux ne sont pas d'un seul tenant ; "
                                                            "peu de balises connues."),
    "gsm_passage": dict(v=1, src="HackRF Lab (garde 2G)",
                        fp="Balise lointaine qui va et vient avec la propagation ; personne qui passe près de l'antenne "
                           "de réception."),
    "lte_desynchro": dict(v=1, src="HackRF Lab",
                          fp="Cellule très lointaine (> 15 km) ; opérateur qui ne synchronise qu'une partie de ses sites."),
    "nr_desynchro": dict(v=1, src="HackRF Lab (synchronisation TDD exigée en 3,5 GHz)",
                         fp="Cellule très lointaine ; détection d'un SSB fantôme."),
    "nr_horloge": dict(v=2, src="HackRF Lab", fp="Raies du HackRF dans le bloc SSB, et HackRF qui chauffe : corrigé "
                                                 "(raies retirées, horloge 4G remesurée après la 5G)."),
}


def _sec(s):
    """Durée en secondes, à la française (« 2,0 »)."""
    return "?" if s is None else f"{s:.1f}".replace(".", ",")


def _finding(level, code, text):
    out = dict(level=level, code=code, text=text)
    if code in RULES:
        out["rule"] = RULES[code]
    return out


def nr_findings(ssb):
    """5G : SSB hors des blocs attribués (cells.nr_operators, en France seulement) ; contenu du SIB1 5G : PLMN de
    test, inconnu ou étranger, opérateur différent de celui du bloc de fréquences, porteuse débordant du bloc."""
    from .cells import NR_FR_BLOCKS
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
            tail = f"{dev:+.3f} ppm ({c.get('clock_dev_hz') or 0:+.0f} Hz)".replace(".", ",")
            w = f"Cellule 5G à {_mhz(e['ss_ref_mhz'])} MHz (PCI {c['pci']})"
            chk = c.get("clock_check")
            if chk == "confirmée":
                seuil = f"{thr:.2f}".replace(".", ",")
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


def _prio_max(items):
    p = [x.get("priority") for x in items or [] if x.get("priority") is not None]
    return max(p) if p else None


def downgrade_findings(sc, geran_seen):
    """2G (SIB7) ou 3G (SIB6) annoncées : priorité de resélection comparée à la meilleure priorité 4G de la
    cellule (la sienne au SIB3, celles des porteuses du SIB5). geran_seen : la référence annonce déjà la 2G."""
    legacy = []
    if "7" in sc:
        legacy.append(("2G", "SIB7", _prio_max((sc["7"] or {}).get("geran"))))
    if (sc.get("6") or {}).get("utra_fdd"):
        legacy.append(("3G", "SIB6", _prio_max(sc["6"]["utra_fdd"])))
    if not legacy:
        return []
    lte = [p for p in [(sc.get("3") or {}).get("priority"), _prio_max((sc.get("5") or {}).get("carriers"))]
           if p is not None]
    lte_max = max(lte) if lte else None
    out = []
    for rat, sib, p in legacy:
        if p is not None and lte_max is not None and p > lte_max:
            out.append(_finding("fort", "retrogradation", f"Voisines {rat} ({sib}) en priorité {p}, au-dessus de la 4G "
                                f"(priorité {lte_max} au plus) : la cellule pousse les téléphones vers la {rat}, mal "
                                "protégée ; c'est la méthode classique des fausses antennes."))
        elif p is not None and lte_max is None:
            out.append(_finding("moyen", "retrogradation", f"Voisines {rat} ({sib}) en priorité {p}, sans priorité 4G "
                                "lisible pour comparer (SIB3/SIB5 non lus)."))
        elif rat == "2G":
            seen = " (déjà vu dans la référence)" if geran_seen else ""
            prio = f", en priorité {p} sous la 4G ({lte_max})" if p is not None and lte_max is not None else ""
            out.append(_finding("info", "sib7", f"Annonce des voisines 2G (SIB7){prio}{seen} : normal tant que la 2G "
                                "reste en service et passe après la 4G."))
    return out


def check_cell(c, ref: Reference, history: Reference, n_hist_searches: int, ref_paging=None):
    """Signes pour une cellule. ref : référence complète (historique + reste de la recherche, sans
    cette cellule) ; history : recherches plus anciennes seulement (pour « nouvelle cellule »)."""
    out = []
    strong = (c.get("snr_db") or -99) >= STRONG_DB
    plmns = _plmns(c)
    ops = _ops(c)
    f = _f(c)
    band = _band(c)
    s1 = c.get("sib1") or {}
    sc = C.sib_content(c)
    mib = c.get("mib") or {}

    # --- horloge de l'émetteur et sous-porteuse centrale (sans référence ni PLMN)
    out += clock_findings(c)
    out += dc_findings(c)
    out += signature_findings(c)
    out += paging_findings(c, ref_paging)
    out += twin_findings(c)

    # --- identité du réseau
    for mcc, mnc in plmns:
        if mcc in TEST_MCC or (mcc, mnc) in TEST_PLMNS:
            out.append(_finding("fort", "plmn_test", f"PLMN de test {mcc}-{mnc} : réglage par défaut des stations de base "
                                "logicielles (srsRAN, OpenAirInterface), jamais diffusé par un opérateur."))
        elif mcc == "208" and not C.lte_rrc.operator_name(mcc, mnc):
            out.append(_finding("moyen", "plmn_inconnu", f"PLMN {mcc}-{mnc} : réseau français inconnu (réseau privé, "
                                "opérateur de test, ou faux réseau)."))
        elif mcc and mcc != "208":
            out.append(_finding("moyen", "plmn_etranger", f"PLMN {mcc}-{mnc} : réseau étranger "
                                f"({C.lte_rrc.MCC_COUNTRY.get(mcc, 'pays inconnu')}) ; normal seulement près d'une frontière."))
    if s1.get("barred"):
        out.append(_finding("info", "barred", "Cellule interdite aux abonnés (cellBarred) : une fausse antenne ne ferait pas ça."))

    # --- 2G/3G annoncées (rétrogradation). Ce qui compte est la priorité (règle « SIB6/7 downgrade » v2 de
    # Rayhunter, d'après l'indice T7 de « Why We Cannot Win ») : les opérateurs annoncent encore la 2G et la 3G,
    # mais en dessous de la 4G ; une fausse antenne les met au-dessus pour y envoyer les téléphones.
    out += downgrade_findings(sc, history.geran)
    # --- SIB1 sans suite (règle « Incomplete SIB » de Rayhunter) : une vraie cellule programme au moins deux
    # messages SI (SIB2 seul ne suffit pas à la resélection) ; une station montée à la hâte s'en tient là
    sched = s1.get("scheduling")
    if sched is not None and len(sched) < 2:
        out.append(_finding("faible", "sib_incomplet", f"Le SIB1 ne programme que {len(sched)} message(s) SI : "
                            "il manque les paramètres de resélection (SIB3, SIB5) que diffuse toute cellule d'opérateur."))

    known_ops = [op for op in ops if op in ref.ops]
    for op in known_ops:
        o = ref.ops[op]
        # --- fréquence
        owners = ref.freq_ops.get(f, set())
        if owners and op not in owners:
            out.append(_finding("fort", "freq_autre", f"{op} sur {_mhz(f)} MHz, porteuse jusqu'ici utilisée par "
                                f"{', '.join(sorted(owners))} uniquement."))
        elif (f not in ref.freqs and f not in o["announced"] and history.bands_searched.get(band, 0) >= 2
              and o["n"] >= 3):
            out.append(_finding("moyen" if strong else "faible", "freq_inconnue", f"{_mhz(f)} MHz : porteuse jamais vue pour {op}, et absente "
                                "des listes de porteuses (SIB5) que ses autres cellules diffusent."))
        # --- zone (TAC)
        if s1.get("tac") is not None and o["tacs"] and s1["tac"] not in o["tacs"] and o["n"] >= 3:
            out.append(_finding("moyen" if strong else "faible", "tac", f"Zone (TAC) différente de toutes celles des autres cellules {op} "
                                "reçues : une fausse antenne choisit une zone nouvelle pour forcer les téléphones "
                                "à se réenregistrer (et à donner leur identité)."))
        # --- matériel et configuration
        if mib.get("ports") == 1 and o["ports"] and min(o["ports"]) >= 2 and o["n"] >= 3:
            out.append(_finding("moyen", "ports", f"Une seule antenne d'émission, alors que toutes les autres cellules "
                                f"{op} en ont {'/'.join(map(str, sorted(o['ports'])))} (typique d'une station sur SDR)."))
        bws = o["bw"].get(band)
        if mib.get("bw_mhz") and bws and mib["bw_mhz"] < min(bws):
            out.append(_finding("faible", "bw", f"Largeur {mib['bw_mhz']} MHz, plus étroite que toutes les cellules {op} "
                                f"de cette bande ({', '.join(map(str, sorted(bws)))} MHz)."))
        prio = (sc.get("3") or {}).get("priority")
        ann = o["announced"].get(f)
        if prio is not None and ann and prio not in ann:
            out.append(_finding("moyen", "priorite", f"Se déclare en priorité {prio}, alors que les autres cellules {op} "
                                f"annoncent cette porteuse en priorité {'/'.join(str(x) for x in sorted(a for a in ann if a is not None))} "
                                "(une fausse antenne se met en tête pour attirer les téléphones)."))
        sch = _sched(c)
        if sch and o["sched_min"] is not None and len(sch) < o["sched_min"] and o["n"] >= 3:
            out.append(_finding("faible", "sib_minimal", f"Ne diffuse que {len(sch) + 1} types de SIB, moins que toutes "
                                f"les autres cellules {op} (configuration minimale)."))
        nsa = o["nsa"].get(band, [])
        if "2" in sc and len(nsa) >= 2 and all(nsa) and not sc["2"].get("nr_nsa"):
            out.append(_finding("faible", "signature_nsa", f"Pas d'indicateur 5G NSA, présent sur toutes les autres cellules "
                                f"{op} de cette bande."))
        if "2" in sc and sum(map(len, o["nsa"].values())) >= 3:
            if all(o["volte"]) and not sc["2"].get("volte_skip"):
                out.append(_finding("faible", "signature_volte", f"Pas d'exemptions VoLTE/SMS dans le SIB2, présentes sur "
                                    f"toutes les autres cellules {op}."))
        q = s1.get("q_rxlevmin_dbm")
        if q is not None and o["qrx_min"] is not None and q <= o["qrx_min"] - 6:
            out.append(_finding("faible", "qrxlevmin", f"Seuil d'accès {q} dBm, bien plus bas que les autres cellules {op} "
                                f"(au plus bas {o['qrx_min']} dBm) : accepte des téléphones très loin ou captés de force."))
        best = o["snr"].get(band)
        if c.get("snr_db") is not None and best is not None and c["snr_db"] >= best + 10:
            out.append(_finding("faible", "fort_signal", f"Signal {c['snr_db']:.0f} dB au-dessus du bruit, {c['snr_db'] - best:.0f} dB "
                                f"de plus que la meilleure cellule {op} de cette bande jusqu'ici : émetteur proche ?"))
    # --- identité de cellule
    eci = s1.get("cell_identity")
    k = _key(c)
    same_key = [h for _, _, h in history.entries if _key(h) == k and (h.get("sib1") or {}).get("cell_identity") is not None]
    if eci is not None and same_key and eci not in {(h["sib1"]["cell_identity"]) for h in same_key}:
        out.append(_finding("moyen", "eci_change", "Même fréquence et même PCI qu'une cellule connue, mais autre identité "
                            "de cellule (ECI) : remplacement d'antenne, ou copie imparfaite d'une cellule existante."))
    if eci is not None:
        elsewhere = {_f(h) for _, _, h in ref.entries
                     if (h.get("sib1") or {}).get("cell_identity") == eci and _key(h) != k and _f(h) == f}
        if elsewhere:
            out.append(_finding("moyen", "eci_clone", "Identité de cellule (ECI) déjà vue avec un autre PCI sur la même "
                                "porteuse : identité copiée ?"))
    if (n_hist_searches >= 2 and history.bands_searched.get(band, 0) >= 2
            and not any(_key(h) == k for _, _, h in history.entries)):
        out.append(_finding("faible" if strong else "info", "nouvelle",
                            f"Cellule jamais vue dans les {n_hist_searches} recherches précédentes"
                            + (" et reçue fort." if strong else " (faible : sans doute lointaine).")))
        # station de base inconnue : une nouvelle bande sur une station connue est banale (l'opérateur l'équipe) ;
        # une cellule nouvelle sur une station jamais vue, reçue fort, l'est beaucoup moins (une fausse antenne
        # s'invente une identité). Seulement si l'opérateur a déjà plusieurs stations connues ici.
        enb = s1.get("enb_id")
        for op in ops:
            known = {(h.get("sib1") or {}).get("enb_id") for _, _, h in history.entries if op in _ops(h)} - {None}
            if enb is not None and len(known) >= 3 and enb not in known:
                out.append(_finding("moyen" if strong else "faible", "station_inconnue",
                                    f"Station de base jamais vue pour {op}, dont {len(known)} stations sont connues ici : "
                                    "nouvelle station, ou identité inventée par une fausse antenne."))
                break
    return out


def clock_findings(c):
    """Écart de l'horloge de la cellule à la dérive du HackRF (mesuré pendant la recherche, cells.clock_analysis)."""
    dev = c.get("clock_dev_ppm")
    if dev is None:
        return []
    hz = c.get("clock_dev_hz")
    chk = c.get("clock_check")
    tail = f"{dev:+.3f} ppm ({hz:+.0f} Hz)".replace(".", ",")
    if abs(dev) > C.CLOCK_SUSPECT_PPM:
        if chk == "confirmée":
            return [_finding("fort", "horloge", f"Horloge décalée de {tail} par rapport à toutes les autres cellules, et "
                             "confirmé par une 2e capture : une station de base tient ±0,05 ppm (GPS) ; une station "
                             "logicielle sans GPS (radio SDR) dérive ainsi.")]
        if chk == "non confirmée":
            return [_finding("faible", "horloge", f"Horloge décalée de {tail} à la 1re mesure, pas retrouvé à la "
                             "contre-vérification (mesure perturbée ?).")]
        return [_finding("moyen", "horloge", f"Horloge décalée de {tail} par rapport aux autres cellules (au-delà des "
                         "±0,05 ppm d'une station de base ; pas de contre-vérification).")]
    if abs(dev) > 0.05:
        return [_finding("faible", "horloge", f"Horloge à la limite de la tolérance des stations de base : {tail}.")]
    return []


def dc_findings(c):
    """Raie sur la sous-porteuse centrale (que la norme laisse vide) : fuite d'oscillateur d'une radio logicielle."""
    ms = c.get("dc") or []
    hot = [m for m in ms if m["excess_db"] >= C.DC_SUSPECT_DB]
    if not hot:
        return []
    best = max(m["excess_db"] for m in hot)
    two = len({round(m["fc"] / 1e5) for m in hot}) >= 2
    txt = (f"Raie au centre de la porteuse, {best:.0f} dB au-dessus du bruit, sur la sous-porteuse que la norme laisse "
           "vide : fuite d'oscillateur typique d'une station logicielle (SDR) ; une station de base n'y émet rien.")
    if two:
        return [_finding("fort", "dc", txt + " Vue avec deux centres de capture différents.")]
    if len(ms) >= 2:
        return [_finding("faible", "dc", txt + " Pas retrouvée dans l'autre capture.")]
    return [_finding("moyen", "dc", txt + " Une seule capture.")]


def signature_match(c):
    """Pour chaque logiciel connu : (paramètres identiques, paramètres comparés)."""
    sc = C.sib_content(c)
    fp = dict((sc.get("2") or {}).get("fp") or {})
    fp.update({k: v for k, v in ((sc.get("3") or {}).get("fp") or {}).items() if v is not None})
    out = {}
    for name, sig in SIGNATURES.items():
        common = [k for k in sig if k in fp]
        out[name] = (sum(1 for k in common if fp[k] == sig[k]), len(common))
    return out


def signature_findings(c):
    """Configuration identique aux exemples de srsRAN ou d'OpenAirInterface (SIB2, SIB3)."""
    out = []
    for name, (same, n) in signature_match(c).items():
        if n < 10:
            continue
        frac = same / n
        if frac >= 0.7:
            out.append(_finding("fort", "signature", f"Configuration SIB2/SIB3 identique à l'exemple fourni avec {name} "
                                f"({same} réglages sur {n}) : station de base logicielle laissée par défaut."))
        elif frac >= 0.5:
            out.append(_finding("moyen", "signature", f"Configuration proche de l'exemple de {name} ({same} réglages sur {n})."))
    sc = C.sib_content(c)
    rs = (sc.get("2") or {}).get("rs_power_dbm")
    if rs is not None and rs <= 5 and not out:
        out.append(_finding("moyen", "rs_faible", f"Puissance des signaux de référence annoncée à {rs} dBm : les stations "
                            "de base annoncent environ 10 à 25 dBm ; 0 dBm et moins sont les valeurs des exemples de srsRAN "
                            "(0) et d'OpenAirInterface (−29)."))
    return out


def paging_findings(c, others):
    """Appels de recherche : une vraie cellule en diffuse sans cesse (le réseau cherche les téléphones de la
    zone) ; une fausse antenne n'a pas de réseau derrière elle. Un appel par IMSI (au lieu de l'identité
    temporaire) est rare sur un vrai réseau. Comparaison avec les autres cellules de la même recherche."""
    pg = c.get("paging")
    if not pg:
        return []
    out = []
    if pg["imsi"]:
        out.append(_finding("moyen" if pg["imsi"] >= 3 else "faible", "paging_imsi",
                            f"{pg['imsi']} appel(s) de recherche par IMSI (identité permanente) : les réseaux appellent "
                            "presque toujours par identité temporaire (S-TMSI)."))
    rates = sorted(o["records"] / o["seconds"] for o in (others or []) if o["seconds"])
    snr = c.get("snr_db") if c.get("snr_db") is not None else -99
    if pg["records"] == 0 and pg["seconds"] >= 0.5 and snr >= 5 and len(rates) >= 2 and rates[len(rates) // 2] >= 2:
        med = rates[len(rates) // 2]
        out.append(_finding("moyen", "paging_absent",
                            f"Aucun appel de recherche en {pg['seconds']:.1f} s, alors que les autres cellules en diffusent "
                            f"{med:.0f} par seconde (médiane) : une fausse antenne n'a pas de réseau derrière elle "
                            "pour appeler les téléphones.".replace(".", ",", 1)))
    return out


TWIN_DT_TOL_US = 10.0     # même jumeau d'une capture à l'autre : même décalage de trame, à 10 µs près


def twin_findings(c):
    """Second émetteur de même PCI sur la même porteuse, à un autre instant de trame (lte.pci_twins) :
    un réseau planifié n'en a jamais deux à portée d'un même point ; c'est la trace d'une copie de cellule."""
    out = []
    obs = c.get("twin_obs")      # une liste par capture (recherches antérieures : absent)
    for t in c.get("pci_twins") or []:
        seen = sum(1 for o in obs if any(abs(u["dt_us"] - t["dt_us"]) <= TWIN_DT_TOL_US for u in o)) if obs else 1
        if obs and len(obs) >= 2 and seen < 2:
            # réel : un « jumeau » à −14 dB vu dans une seule capture sur deux, puis jamais en 8 captures
            out.append(_finding("faible", "pci_jumeau", f"Second émetteur de même identité (PCI) vu une seule fois "
                                f"({seen} capture sur {len(obs)}), trames décalées de {t['dt_us']:.0f} µs, à "
                                f"{t['rel_db']:.0f} dB : une copie de cellule émettrait en continu ; sans doute "
                                "une détection fortuite."))
            continue
        lvl = "fort" if t["rel_db"] >= -6 else "moyen"
        out.append(_finding(lvl, "pci_jumeau", f"Deux émetteurs de même identité (PCI) sur cette porteuse, trames décalées de "
                            f"{t['dt_us']:.0f} µs, le second à {t['rel_db']:.0f} dB : un réseau planifié n'en a jamais deux à "
                            "portée d'un même point ; c'est la trace d'une copie de cellule (ou, très faible, d'un PCI "
                            "réutilisé au loin)."))
    return out


def tac_alone(c, cur):
    """Zone (TAC) partagée par aucune autre cellule du même opérateur dans la même recherche (au moins 3)."""
    tac = (c.get("sib1") or {}).get("tac")
    if tac is None:
        return []
    op = C.operator_of(c)
    others = [o for o in cur if o is not c and C.operator_of(o) == op and (o.get("sib1") or {}).get("tac") is not None]
    if len(others) < 3 or any(o["sib1"]["tac"] == tac for o in others):
        return []
    strong = (c.get("snr_db") if c.get("snr_db") is not None else -99) >= STRONG_DB
    return [_finding("moyen" if strong else "faible", "tac_isole",
                     f"Zone (TAC) qu'aucune des {len(others)} autres cellules {op} de cette recherche ne partage : "
                     "une fausse antenne annonce une zone à part pour forcer les téléphones à se réenregistrer.")]


def _cgi(c):
    """Identité complète d'une cellule GSM (PLMN, zone, numéro), ou None si incomplète. Jamais affichée."""
    k = (c.get("mcc"), c.get("mnc"), c.get("lac"), c.get("cell_id"))
    return k if None not in k else None


def paging_groups(c):
    """Nombre de groupes d'appel d'une balise (SI3) : blocs CCCH d'une multitrame moins ceux réservés à
    l'attribution (AGCH), fois le nombre de multitrames du cycle (BS_PA_MFRMS). Formule de CatcherCatcher,
    reprise par SnoopSnitch (R2) ; un seul intervalle CCCH compté, comme eux."""
    if c.get("ccch_conf") is None or c.get("bs_ag_blks_res") is None or c.get("bs_pa_mfrms") is None:
        return None
    blocks = 3 if c["ccch_conf"] == 1 else 9
    return max(blocks - c["bs_ag_blks_res"], 0) * c["bs_pa_mfrms"]


def gsm_cell_findings(carriers, only=None):
    """Contenu décodé des balises GSM (gsm_rx.summarize) : mêmes indices que pour la 4G, sans référence.
    only : balises à juger (par défaut toutes) ; les autres servent de comparaison."""
    out = []
    cells_ = [g for g in carriers if g.get("cell") and g["cell"].get("mcc")]
    for g in carriers:
        if only is not None and not any(g is o for o in only):
            continue
        c = g.get("cell") or {}
        where = f"Balise GSM {_mhz(g['f_mhz'])} MHz"
        mcc, mnc = c.get("mcc"), c.get("mnc")
        op = c.get("operator") or (f"{mcc}-{mnc}" if mcc else None)
        if mcc in TEST_MCC or (mcc, mnc) in TEST_PLMNS:
            out.append(_finding("fort", "gsm_plmn_test", f"{where} : PLMN de test {mcc}-{mnc} (réglage par défaut des "
                                "stations 2G logicielles, OpenBTS / Osmocom), jamais diffusé par un opérateur."))
        elif mcc == "208" and not c.get("operator"):
            out.append(_finding("moyen", "gsm_plmn_inconnu", f"{where} : PLMN {mcc}-{mnc}, réseau français inconnu."))
        elif mcc and mcc != "208":
            out.append(_finding("moyen", "gsm_plmn_etranger", f"{where} : PLMN {mcc}-{mnc}, réseau étranger."))
        if c.get("cell_barred"):
            out.append(_finding("info", "gsm_barred", f"{where} : cellule interdite aux abonnés."))
        if not op:
            continue
        strong = (g.get("snr_db") or 0) >= 18
        others = [o for o in cells_ if o is not g and (o["cell"].get("operator") or f"{o['cell']['mcc']}-{o['cell']['mnc']}") == op]
        lac = c.get("lac")
        if lac is not None and len([o for o in others if o["cell"].get("lac") is not None]) >= 2 \
                and all(o["cell"].get("lac") != lac for o in others if o["cell"].get("lac") is not None):
            out.append(_finding("moyen" if strong else "faible", "gsm_lac_isole",
                                f"{where} ({op}) : zone (LAC) qu'aucune autre balise de l'opérateur ne partage : une fausse "
                                "station annonce une zone à part pour forcer les téléphones à se réenregistrer."))
        if c.get("neighbours") == [] and c.get("ba_ext") is False:
            out.append(_finding("moyen", "gsm_sans_voisines", f"{where} ({op}) : liste de voisines vide (et déclarée complète) : "
                                "une vraie station en annonce toujours ; une fausse veut garder les téléphones."))
        # voisines réciproques (R1 de SnoopSnitch) : les balises que celle-ci annonce comme voisines, et qu'on a
        # lues, doivent l'annoncer en retour ; une fausse station se déclare voisine sans que le réseau la connaisse
        listed = [o for o in others if o["cell"].get("neighbours") and o["arfcn"] in (c.get("neighbours") or [])]
        if len(listed) >= 2 and not any(g["arfcn"] in o["cell"]["neighbours"] for o in listed):
            out.append(_finding("moyen" if strong else "faible", "gsm_voisine_ignoree",
                                f"{where} ({op}) : aucune des {len(listed)} balises qu'elle annonce comme voisines ne "
                                "l'annonce en retour : le réseau de l'opérateur ne la connaît pas."))
        # décalage de resélection (K2 de SnoopSnitch) : 40 dB est courant sur les vrais réseaux (plus de 20 % des
        # mesures de SnoopSnitch), au-delà seulement 2,5 % ; entre 20 et 40 dB, suspect seulement par comparaison
        cro = c.get("cell_reselect_offset_db")
        if cro is not None and cro >= 20:
            low = [o for o in others if (o["cell"].get("cell_reselect_offset_db") or 0) <= 10]
            if cro > 40 or low:
                out.append(_finding("moyen" if cro > 40 or len(low) >= 2 else "faible", "gsm_cro",
                                    f"{where} ({op}) : décalage de resélection de {cro} dB" + (
                                        ", alors que les autres balises de l'opérateur restent à 10 dB ou moins" if low else "")
                                    + " : la station se rend artificiellement préférable."))
        # mise à jour périodique (T1 de SnoopSnitch) : les réseaux observés ne descendent pas sous 1 h ; une
        # fausse station l'abrège pour que les téléphones se réenregistrent (et redonnent leur identité) souvent
        t3212 = c.get("t3212_min")
        if t3212:
            if t3212 < 30:
                out.append(_finding("moyen", "gsm_t3212", f"{where} ({op}) : réenregistrement périodique toutes les "
                                    f"{t3212} min (T3212) ; les opérateurs règlent 1 h ou plus : la station veut revoir "
                                    "souvent les téléphones."))
            elif t3212 < 60:
                out.append(_finding("faible", "gsm_t3212", f"{where} ({op}) : réenregistrement périodique toutes les "
                                    f"{t3212} min (T3212), plus court que l'heure habituelle des opérateurs."))
        # groupes d'appel (R2 de SnoopSnitch, indice faible : des opérateurs en ont jusqu'à 80) : seulement s'il
        # s'écarte des autres balises de l'opérateur
        n_pg = paging_groups(c)
        n_others = [paging_groups(o["cell"]) for o in others]
        n_others = [n for n in n_others if n is not None]
        if n_pg is not None and n_pg > 80 and len(n_others) >= 2 and max(n_others) <= 80:
            out.append(_finding("faible", "gsm_groupes", f"{where} ({op}) : {n_pg} groupes d'appel, contre "
                                f"{max(n_others)} au plus sur les autres balises de l'opérateur (configuration inhabituelle)."))
        # même identité de cellule sur deux canaux (A4 de SnoopSnitch) : une cellule n'a qu'une balise
        cgi = _cgi(c)
        twins = [o for o in others if cgi and _cgi(o["cell"]) == cgi and o["arfcn"] != g["arfcn"]]
        rank = lambda x: (x.get("snr_db") or 0, -x["arfcn"])        # la plus forte est l'originale présumée
        if twins and max(map(rank, twins)) > rank(g):
            best = max(o.get("snr_db") or 0 for o in twins)
            gap = best - (g.get("snr_db") or 0)
            if gap >= 15:
                out.append(_finding("info", "gsm_clone", f"{where} ({op}) : même identité de cellule (zone et numéro) "
                                    f"qu'une balise {gap:.0f} dB plus forte sur un autre canal : sans doute une image "
                                    "du récepteur."))
            else:
                out.append(_finding("moyen", "gsm_clone", f"{where} ({op}) : même identité de cellule (zone et numéro) "
                                    "qu'une balise plus forte sur un autre canal : identité copiée ?"))
        cc = c.get("ccch") or {}
        if cc.get("imsi"):
            out.append(_finding("moyen" if cc["imsi"] >= 3 else "faible", "gsm_paging_imsi",
                                f"{where} ({op}) : {cc['imsi']} appel(s) de recherche par IMSI (identité permanente), rares sur un vrai réseau."))
        rates = [o["cell"]["ccch"]["paging_ids"] / max(o["cell"]["ccch"].get("seconds") or 1, 0.1)
                 for o in cells_ if o is not g and (o["cell"].get("ccch") or {}).get("decoded", 0) >= 20]
        if cc.get("decoded", 0) >= 20 and cc.get("paging_ids", 0) == 0 and rates and max(rates) >= 1:
            out.append(_finding("moyen", "gsm_paging_absent",
                                f"{where} ({op}) : aucun appel de recherche en {_sec(cc.get('seconds'))} s, alors qu'une autre balise "
                                f"en diffuse {max(rates):.0f} par seconde : pas de réseau derrière la station ?"))
        out += assignment_findings(g, cells_, where, op)
        out += gprs_findings(g, others, where, op)
        out += uplink_findings(g, carriers, where, op)
    return out


def gprs_findings(g, others, where, op):
    """Balise sans SI13 (pas de données mobiles GPRS/EDGE) alors que les autres balises de l'opérateur en
    diffusent : une station 2G logicielle montée pour attirer des téléphones s'en passe souvent."""
    si = set((g.get("cell") or {}).get("si") or [])
    if len(si) < 3 or "SI13" in si:
        return []
    ref = [o for o in others if len(set(o["cell"].get("si") or [])) >= 3]
    with13 = [o for o in ref if "SI13" in (o["cell"].get("si") or [])]
    if not with13 or len(with13) < len(ref):
        return []
    return [_finding("moyen" if len(with13) >= 2 else "faible", "gsm_sans_gprs",
                     f"{where} ({op}) : aucune annonce de données mobiles (SI13, GPRS/EDGE), alors que les "
                     f"{len(with13)} autres balises de l'opérateur lues en diffusent : station 2G réduite au minimum ?")]


UL_MIN_ACCESS = 1.0      # salves d'accès par seconde sur la voie montante, au-delà : téléphones qui s'y présentent


def uplink_findings(g, carriers, where, op):
    """Salves d'accès (téléphones qui s'inscrivent ou demandent un canal) sur la voie montante de la balise,
    comparées à celle d'une autre balise mesurée de la même façon (g["ul"], gsm_rx.uplink_bursts)."""
    ul = g.get("ul")
    if not ul or ul.get("seconds", 0) < 1 or ul["access_per_s"] < UL_MIN_ACCESS:
        return []
    refs = [o["ul"]["access_per_s"] for o in carriers if o is not g and (o.get("ul") or {}).get("seconds", 0) >= 1]
    rate = f"{ul['access_per_s']:.1f}".replace(".", ",")
    if refs:
        top = max(refs)
        if ul["access_per_s"] < 3 * max(top, 0.3):
            return []
        cmp_ = f"{top:.1f}".replace(".", ",")
        return [_finding("fort" if ul["access_per_s"] >= 5 * max(top, 0.3) and ul["access"] >= 10 else "moyen",
                         "gsm_acces", f"{where} ({op}) : {rate} salves d'accès par seconde sur sa voie montante, contre "
                         f"{cmp_} sur celle d'une autre balise : des téléphones proches s'y présentent en nombre "
                         "(inscriptions), ce que fait toute fausse station qui attire les téléphones.")]
    return [_finding("faible", "gsm_acces", f"{where} ({op}) : {rate} salves d'accès par seconde sur sa voie montante "
                     "(pas d'autre balise mesurée pour comparer).")]


def _gsm_obs(searches):
    """Balises lues dans des recherches → [(créée, arfcn, f_mhz, opérateur, lac, bsic)]."""
    out = []
    for r in searches:
        for g in (r.get("gsm") or {}).get("carriers", []):
            c = g.get("cell") or {}
            if c.get("mcc"):
                op = c.get("operator") or f"{c['mcc']}-{c.get('mnc')}"
                out.append((r.get("created", 0), g["arfcn"], g["f_mhz"], op, c.get("lac"), c.get("bsic")))
    return out


def gsm_history_findings(carriers, hist_obs):
    """Balises comparées aux recherches précédentes (hist_obs : _gsm_obs, plus anciennes d'abord) :
      - zone (LAC) changée pour un même canal et une même station (BSIC) ; changée plusieurs fois : une
        station qui change de zone pour forcer les téléphones à se réinscrire, comme un SMS blaster qui
        « reprend » les téléphones déjà servis ;
      - canal jusqu'ici à un autre opérateur, ou au milieu de la plage de canaux d'un autre opérateur."""
    out = []
    now = _gsm_obs([dict(created=1e18, gsm=dict(carriers=carriers))])
    for _, arfcn, f, op, lac, bsic in now:
        where = f"Balise GSM {_mhz(f)} MHz"
        same = [o for o in hist_obs if o[1] == arfcn and o[3] == op and o[5] == bsic and o[4] is not None]
        lacs = [o[4] for o in same]
        if lac is not None and lacs and lac not in lacs[-3:]:
            changes = sum(1 for a, b in zip(lacs, lacs[1:]) if a != b)
            if changes >= 1:
                out.append(_finding("fort", "gsm_lac_cycle", f"{where} ({op}) : zone (LAC) changée encore, "
                                    f"{changes + 1} changements sur {len(lacs) + 1} lectures de la même station : "
                                    "une station qui change de zone sans cesse force les téléphones à se réinscrire "
                                    "(un SMS blaster « reprend » ainsi les téléphones déjà servis)."))
            else:
                out.append(_finding("moyen", "gsm_lac_change", f"{where} ({op}) : zone (LAC) différente de celle "
                                    f"des {len(lacs)} lectures précédentes de la même station (même canal, même BSIC) : "
                                    "réorganisation du réseau, ou station qui change de zone pour forcer les "
                                    "téléphones à se réinscrire."))
        # propriétaire du canal
        owners = {o[3] for o in hist_obs if o[1] == arfcn}
        if owners and op not in owners and sum(1 for o in hist_obs if o[1] == arfcn) >= 2:
            out.append(_finding("fort", "gsm_canal_autre", f"{where} : annonce {op} sur un canal jusqu'ici utilisé "
                                f"par {', '.join(sorted(owners))} uniquement : un opérateur n'émet que sur ses "
                                "fréquences."))
            continue
        band = lambda x: x > 1500       # noqa: E731
        obs = [o for o in hist_obs if band(o[2]) == band(f)] + [o for o in now if o[1] != arfcn and band(o[2]) == band(f)]
        plages = {}
        for o in obs:
            plages.setdefault(o[3], set()).add(o[2])
        mine = plages.get(op, set())
        for other, fs_ in sorted(plages.items()):
            if other == op or len(fs_) < 3:
                continue
            if min(fs_) < f < max(fs_) and len(mine) >= 2 and not (min(mine) <= f <= max(mine)):
                out.append(_finding("moyen" if len(fs_) >= 4 else "faible", "gsm_canal_hors_plage",
                                    f"{where} : annonce {op} au milieu des canaux de {other} ({_mhz(min(fs_))}–"
                                    f"{_mhz(max(fs_))} MHz), loin des siens ({_mhz(min(mine))}–{_mhz(max(mine))} MHz)."))
                break
    return out


# ------------------------------------------------------------------ synchronisation des cellules

SYNC_OK_US = 40.0       # même instant de trame à 40 µs près (12 km de trajet) : cellules synchronisées
SYNC_BAD_US = 100.0     # au-delà de 100 µs : désynchronisées (2 % de chances au hasard sur 10 ms)


def _circ(a, b, period):
    d = (a - b) % period
    return min(d, period - d)


def _frame_pairs(cells_):
    """Paires de cellules d'un même opérateur vues dans une même capture → [(c1, c2, écart µs)]."""
    by = {}
    for c in cells_:
        op = C.operator_of(c)
        for m in c.get("frame") or []:
            by.setdefault((m["fc"], m["t"], op), []).append((c, m["us"]))
    out = []
    for (fc, t, op), xs in by.items():
        for i in range(len(xs)):
            for j in range(i + 1, len(xs)):
                if xs[i][0] is not xs[j][0]:
                    out.append((xs[i][0], xs[j][0], _circ(xs[i][1], xs[j][1], 10000.0)))
    return out


def lte_sync_findings(cur, hist_cells):
    """4G : instant de trame de chaque cellule comparé à celui des autres cellules du même opérateur dans la
    même capture. Si l'opérateur synchronise ses cellules (≥ 90 % des paires alignées à 40 µs près, sur la
    référence et cette recherche), une cellule décalée de plus de 100 µs de toutes les autres n'a pas son
    horloge de temps (GPS) : station logicielle. → {id(cellule): [signes]}."""
    pairs = _frame_pairs(cur)
    ref = _frame_pairs(hist_cells)
    out = {}
    for c in cur:
        mine = [d for a, b, d in pairs if a is c or b is c]
        if not mine or min(mine) <= SYNC_BAD_US:
            continue
        others = [d for a, b, d in pairs if a is not c and b is not c] + [d for _, _, d in ref]
        ok = sum(1 for d in others if d <= SYNC_OK_US)
        bad = sum(1 for d in others if d > SYNC_BAD_US)
        if ok < 3 or ok < 0.9 * (ok + bad):
            continue
        caps = {(m["fc"], m["t"]) for m in c.get("frame") or []}
        out[id(c)] = [_finding("fort" if len(caps) >= 2 else "moyen", "lte_desynchro",
                               f"Instant de trame décalé de {min(mine) / 1000:.2f} ms ou plus par rapport aux autres "
                               f"cellules {C.operator_of(c)} de la même capture, alors que l'opérateur synchronise les "
                               f"siennes ({ok} paires alignées à 40 µs près) : une station sans horloge de temps "
                               "commune (GPS), typique d'une station logicielle.".replace(".", ",", 1))]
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
            gap = f"{min(d) / 1000:.2f}".replace(".", ",")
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


ASSIGN_MIN_BLOCKS = 20     # blocs CCCH lus au moins pour juger la part des attributions
ASSIGN_SHARE = 0.25        # part des blocs CCCH portant une attribution de canal, au-delà : balise très occupée


def _assign_share(c):
    cc = c.get("ccch") or {}
    if cc.get("decoded", 0) < ASSIGN_MIN_BLOCKS or cc.get("assignments") is None:
        return None
    return cc["assignments"] / cc["decoded"]


def assignment_findings(g, cells_, where, op):
    """Attributions de canal (Immediate Assignment, en clair sur le CCCH) : chaque téléphone qui s'inscrit,
    envoie ou reçoit un SMS en reçoit une. Un SMS blaster inscrit à la chaîne tous les téléphones qui passent
    pour leur envoyer son SMS : beaucoup d'attributions, et aucun appel de recherche (pas de réseau derrière).
    On ne lit que le type des messages : ni identités, ni contenu des SMS (canal dédié, jamais décodé)."""
    share = _assign_share(g.get("cell") or {})
    if share is None or share < ASSIGN_SHARE:
        return []
    cc = g["cell"]["ccch"]
    others = [x for x in (_assign_share(o["cell"]) for o in cells_ if o is not g) if x is not None]
    busier = not others or share >= 3 * max(max(others), 0.05)
    no_paging = cc.get("paging_ids", 0) == 0
    if not busier and not no_paging:
        return []
    pct = f"{100 * share:.0f} %"
    cmp_ = f"autres balises : {100 * max(others):.0f} % au plus" if others else "seule balise lue en détail"
    head = f"{where} ({op}) : {pct} des blocs de contrôle attribuent un canal à un téléphone ({cmp_})"
    if busier and no_paging:
        return [_finding("fort" if others else "moyen", "gsm_assignations",
                         f"{head}, et aucun appel de recherche : des téléphones s'y inscrivent à la chaîne alors "
                         "qu'aucun réseau ne les appelle, le déroulé d'un SMS blaster (inscription, SMS, renvoi).")]
    if busier:
        return [_finding("moyen", "gsm_assignations", f"{head} : balise inhabituellement occupée.")]
    return [_finding("faible", "gsm_assignations",
                     f"{head}, et aucun appel de recherche : pas de réseau derrière la station ?")]


def _gain_db(cap, amp):
    if "gain" in cap:
        return cap["gain"]
    return (cap.get("lna") or 0) + (cap.get("vga") or 0) + (14 if amp else 0)


def _band_level(r, band):
    """Niveau reçu dans une bande (dB, échelle relative) : médiane des captures de la 1re passe, gain retiré."""
    import math
    amp = (r.get("params") or {}).get("amp")
    v = sorted(20 * math.log10(c["rms"]) - _gain_db(c, amp) for c in r.get("captures") or []
               if c.get("band") == band and c.get("rms"))
    return v[len(v) // 2] if v else None


JAM_LOST = 0.5         # part des cellules habituelles de la bande absentes
JAM_RISE_DB = 10       # hausse du niveau reçu dans la bande


def jamming_findings(result, hist, gsm_suspect=False):
    """Brouillage de la 4G : dans une bande déjà explorée au moins 2 fois avant (même radio, même antenne),
    la plupart des cellules habituelles manquent, ou le niveau reçu monte nettement. Un SMS blaster brouille
    souvent la 4G pour que les téléphones se rabattent sur sa station 2G. gsm_suspect : une balise 2G de la
    même recherche porte déjà un signe."""
    import math
    p = result.get("params") or {}
    if result.get("stopped"):
        return []
    same = lambda r: all((r.get("params") or {}).get(k, p.get(k)) == p.get(k) for k in ("radio", "antenna"))
    cur = {}
    for c in result.get("cells", []):
        if c.get("confirmed") and not c.get("ghost"):
            cur.setdefault(_band(c), set()).add(_key(c))
    out = []
    for band in p.get("bands") or []:
        if not band.startswith("B"):
            continue
        prev = [r for r in hist if band in ((r.get("params") or {}).get("bands") or []) and same(r)]
        if len(prev) < 2:
            continue
        seen = {}
        for r in prev:
            C.enrich(r)
            for k in {_key(c) for c in r.get("cells", []) if c.get("confirmed") and not c.get("ghost")
                      and _band(c) == band and (c.get("snr_db") if c.get("snr_db") is not None else -99) >= 6}:
                seen[k] = seen.get(k, 0) + 1
        regular = {k for k, n in seen.items() if n >= max(2, math.ceil(2 * len(prev) / 3))}
        lost = len(regular - cur.get(band, set())) / len(regular) if len(regular) >= 2 else 0
        levels = [x for x in (_band_level(r, band) for r in prev) if x is not None]
        now = _band_level(result, band)
        rise = now - sorted(levels)[len(levels) // 2] if levels and now is not None else 0
        if lost < JAM_LOST and rise < JAM_RISE_DB:
            continue
        n_lost = len(regular - cur.get(band, set()))
        both = lost >= JAM_LOST and rise >= JAM_RISE_DB
        if both:
            what = f"{n_lost} des {len(regular)} cellules habituelles absentes, niveau reçu {rise:.0f} dB plus haut"
        elif lost >= JAM_LOST:
            what = f"{n_lost} des {len(regular)} cellules habituelles absentes"
        else:
            what = f"niveau reçu {rise:.0f} dB plus haut"
        lvl = "fort" if both and gsm_suspect else "moyen" if both or (lost >= JAM_LOST and gsm_suspect) else "faible"
        head = f"Bande {band}, comparée aux {len(prev)} recherches précédentes (même radio, même antenne) : {what}"
        if gsm_suspect:
            out.append(_finding(lvl, "brouillage_4g", f"{head}. Brouillage de la 4G ? Un SMS blaster brouille la 4G pour "
                                "pousser les téléphones vers sa station 2G, et une balise 2G de cette recherche porte un signe."))
        else:
            out.append(_finding(lvl, "brouillage_4g", f"{head}. Brouillage de la 4G, panne, travaux ou antenne déplacée ?"))
    return out


# Profil probable de la fausse antenne. Signes propres à un usage ; les autres valent pour les deux.
SMS_SIGNS = {"gsm_assignations", "brouillage_4g", "gsm_lac_cycle", "gsm_passage"}
IMSI_SIGNS = {"gsm_paging_imsi", "gsm_t3212", "paging_imsi"}
WEIGHT = {"fort": 3, "moyen": 2, "faible": 1}
PROFILE_TEXT = {
    "imsi_catcher": "IMSI catcher probable : fausse antenne qui relève l'identité des téléphones proches (et peut les suivre).",
    "sms_blaster": "SMS blaster probable : fausse station 2G qui envoie un SMS (souvent d'hameçonnage) à tous les "
                   "téléphones proches.",
    "les_deux": "Fausse antenne avec des signes des deux usages (IMSI catcher et SMS blaster).",
    "indetermine": "Fausse antenne possible ; aucun signe ne dit si elle relève des identités (IMSI catcher) ou envoie "
                   "des SMS (SMS blaster).",
}


def profile(cells_out, glob, overall):
    """Profil probable d'après les signes d'une recherche → dict(kind, text, imsi, sms, why) ou None (rien de
    suspect). IMSI catcher : signes d'une fausse cellule 4G/5G (les SMS blasters connus n'émettent qu'en 2G),
    appels par IMSI, réenregistrement très fréquent (suivre les téléphones). SMS blaster : inscriptions à la
    chaîne sur une balise 2G, brouillage de la 4G avec une balise 2G suspecte."""
    if overall not in ("moyen", "fort"):
        return None
    lte = [f for c in cells_out for f in c["findings"]]
    gsm_suspect = any(f["code"].startswith("gsm_") and f["level"] != "info" for f in glob)
    imsi = sms = 0
    why = []
    for f in lte + glob:
        w = WEIGHT.get(f["level"], 0)
        if not w:
            continue
        if f["code"] in SMS_SIGNS:
            if f["code"] == "brouillage_4g" and not gsm_suspect:
                continue
            sms += w
            why.append(dict(code=f["code"], level=f["level"], kind="sms_blaster"))
        elif f["code"] in IMSI_SIGNS or (f in lte or f["code"].startswith("nr_")) and f["level"] != "faible":
            imsi += w
            why.append(dict(code=f["code"], level=f["level"], kind="imsi_catcher"))
    kind = ("les_deux" if sms >= 2 and imsi >= 2 else "sms_blaster" if sms >= 2 else "imsi_catcher" if imsi >= 2
            else "indetermine")
    return dict(kind=kind, text=PROFILE_TEXT[kind], imsi=imsi, sms=sms, why=why)


def verdict(findings):
    """Niveau d'ensemble : le plus haut ; deux signes moyens ou plus valent un fort."""
    lv = [f["level"] for f in findings]
    if "fort" in lv or lv.count("moyen") >= 2:
        return "fort"
    for x in ("moyen", "faible", "info"):
        if x in lv:
            return x
    return None


def analyse(result, history_results):
    """Analyse d'une recherche contre les recherches plus anciennes. → dict pour l'interface."""
    C.enrich(result)
    hist = sorted((r for r in history_results if r.get("created", 0) < result.get("created", 0) and r["id"] != result["id"]),
                  key=lambda r: r.get("created", 0))[-HISTORY_WINDOW:]
    h_entries = _entries(hist)
    history = Reference(h_entries, hist)
    cur = [c for c in result.get("cells", []) if c.get("confirmed") and not c.get("ghost")]
    cells_out = []
    sync = lte_sync_findings(cur, [h for _, _, h in h_entries])
    for c in result.get("cells", []):
        if c.get("confirmed") and c.get("ghost"):
            cells_out.append(dict(f_mhz=_f(c), pci=c.get("pci"), operator=C.operator_of(c), band=_band(c), verdict="info",
                                  findings=[_finding("info", "fantome", "Fantôme du récepteur : vue avec un seul centre de "
                                                     "capture, absente d'une capture décalée de 3 MHz (image ou raie de "
                                                     "la radio, pas un émetteur). Écartée des autres contrôles.")]))
    for c in cur:
        others = [(result["id"], result.get("created", 0), o) for o in cur if o is not c]
        ref = Reference(h_entries + others, hist)
        others_pg = [o["paging"] for o in cur if o is not c and o.get("paging") and o["paging"]["seconds"] >= 0.3]
        fs = check_cell(c, ref, history, len(hist), others_pg)
        if not any(f["code"] == "tac" for f in fs):     # sans historique de la zone, ou zone déjà vue avant
            fs += tac_alone(c, cur)
        fs += sync.get(id(c), [])
        if fs:
            cells_out.append(dict(f_mhz=_f(c), pci=c.get("pci"), operator=C.operator_of(c), band=_band(c),
                                  verdict=verdict(fs), findings=fs))
    glob = []
    gsm = result.get("gsm")
    if gsm is None:
        glob.append(_finding("info", "gsm_non_verifie", "Balises GSM (2G) non vérifiées : recherche antérieure à la vigie, "
                             "ou bandes 900 et 1800 MHz non cochées."))
    else:
        # référence GSM : balises vues dans les recherches plus anciennes qui ont exploré les mêmes bandes
        checked = [r for r in hist if r.get("gsm") is not None]
        known = {g["arfcn"] for r in checked for g in r["gsm"].get("carriers", [])}
        for g in gsm.get("carriers", []):
            where = f"{_mhz(g['f_mhz'])} MHz (canal {g['arfcn']}, {g['band']})"
            if g.get("clock_dev_ppm") is not None and abs(g["clock_dev_ppm"]) <= max(0.5, 4 * (g.get("ppm_std") or 0.1)):
                where += (f", horloge {g['clock_dev_ppm']:+.2f} ± {g.get('ppm_std') or 0:.2f} ppm, "
                          "cohérente avec les cellules 4G").replace(".", ",")
            if g["arfcn"] in known:
                glob.append(_finding("info", "gsm_connue", f"Balise GSM {where}, déjà vue : réseau 2G en service."))
            elif len(checked) >= 2:
                # une balise faible n'est pas vue à chaque recherche ; une fausse antenne proche arrive forte
                glob.append(_finding("moyen" if g.get("snr_db", 0) >= 18 else "faible", "gsm_nouvelle",
                                     f"Balise GSM nouvelle {where}, absente des {len(checked)} recherches précédentes : "
                                     "une fausse antenne 2G apparaît ainsi (ou l'opérateur a ajouté une porteuse)."))
            else:
                glob.append(_finding("info", "gsm_premiere", f"Balise GSM {where} : référence 2G en cours de constitution "
                                     f"({len(checked)} recherche(s) vérifiée(s) avant celle-ci, il en faut 2)."))
        for g in gsm.get("carriers", []):
            dev = g.get("clock_dev_ppm")
            # précision limitée par la durée des salves FCCH (±0,02 à 0,07 ppm sur de vraies balises) : on ne
            # signale qu'un écart net, bien au-delà de l'incertitude ; une station 2G sur SDR sans GPS
            # s'écarte d'un ppm ou plus
            if dev is None or abs(dev) <= max(0.5, 4 * (g.get("ppm_std") or 0.1)):
                continue
            where = f"{_mhz(g['f_mhz'])} MHz (canal {g['arfcn']})"
            tail = f"{dev:+.3f} ppm ({g['clock_dev_hz']:+.0f} Hz)".replace(".", ",")
            d2 = g.get("clock_recheck_ppm")
            thr = max(0.5, 4 * (g.get("ppm_std") or 0.1))
            # fort seulement si la 2e capture (autre centre, 2 s) retrouve le même écart : une raie du HackRF
            # près du ton FCCH fausserait une mesure isolée
            if d2 is None:
                lvl, chk = "moyen", " (une seule mesure)"
            elif abs(d2) > thr and abs(d2 - dev) < max(0.2, 0.3 * abs(dev)):
                lvl = "fort" if abs(dev) > 1.0 else "moyen"
                chk = f", retrouvé sur une 2e capture ({d2:+.2f} ppm)".replace(".", ",")
            else:
                lvl, chk = "faible", f", pas retrouvé sur la 2e capture ({d2:+.2f} ppm : mesure perturbée ?)".replace(".", ",")
            glob.append(_finding(lvl, "gsm_horloge", f"Balise GSM {where} : horloge décalée de {tail} par rapport aux "
                                 f"cellules 4G{chk} (une station GSM tient ±0,05 ppm ; une station logicielle 2G sur SDR, "
                                 "type OpenBTS/Osmocom, dérive bien plus)."))
        glob += gsm_cell_findings(gsm.get("carriers", []))
        glob += gsm_history_findings(gsm.get("carriers", []), _gsm_obs(checked))
        # identité déjà vue sur un autre canal dans les recherches précédentes (A4 de SnoopSnitch, dans le temps)
        seen = {}
        for r in checked:
            for h in r["gsm"].get("carriers", []):
                k = _cgi(h.get("cell") or {})
                if k:
                    seen.setdefault(k, set()).add(h["arfcn"])
        for g in gsm.get("carriers", []):
            k = _cgi(g.get("cell") or {})
            if k and k in seen and g["arfcn"] not in seen[k]:
                glob.append(_finding("moyen", "gsm_clone", f"Balise GSM {_mhz(g['f_mhz'])} MHz : identité de cellule (zone "
                                     f"et numéro) vue jusqu'ici sur un autre canal : "
                                     "changement de fréquence de l'opérateur, ou identité copiée."))
        if not gsm.get("carriers"):
            glob.append(_finding("info", "gsm_aucune", "Aucune balise GSM dans les bandes vérifiées ("
                                 + ", ".join(gsm.get("bands", [])) + ")."))
    glob += nr_findings(result.get("nr_ssb") or [])
    glob += nr_clock_findings(result.get("nr_ssb") or [])
    glob += nr_sync_findings(result.get("nr_ssb") or [])
    glob += nr_history_findings(result, hist)
    glob += jamming_findings(result, hist, any(g["code"].startswith("gsm_") and g["level"] != "info" for g in glob))
    n_flag = {lv: sum(1 for x in cells_out if x["verdict"] == lv) for lv in LEVELS}
    worst = verdict([dict(level=x["verdict"]) for x in cells_out] + glob)
    span = [r.get("created", 0) for r in hist]
    return dict(verdict=worst, cells=sorted(cells_out, key=lambda x: (-LEVELS.index(x["verdict"]), x["f_mhz"])),
                global_findings=glob, counts=n_flag, n_cells=len(cur), profile=profile(cells_out, glob, worst),
                reference=dict(n_searches=len(hist), n_cells=len(h_entries),
                               first=min(span) if span else None, last=max(span) if span else None))
