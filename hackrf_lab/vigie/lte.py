"""Vigie : signes 4G (contenu des SIB, horloge, raie centrale, signature logicielle, paging, PCI en double, synchronisation, brouillage)."""
from __future__ import annotations

import time

from .. import cells as C
from .commun import Reference, STRONG_DB, TEST_MCC, TEST_PLMNS, _band, _f, _finding, _key, _mhz, _ops, _plmns, _sched, fr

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


def check_cell(c, ref: Reference, history: Reference, n_hist_searches: int, ref_paging=None, past_clock=None,
               past_paging=None):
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
    out += clock_findings(c, past_clock)
    out += dc_findings(c)
    out += signature_findings(c)
    out += paging_findings(c, ref_paging, past_paging)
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


# Précision de la mesure d'horloge 4G : sur une capture ciblée de 2 s, une cellule à 1–2 dB de RSB donne des
# mesures qui s'écartent de 0,1 à 0,2 ppm entre elles (une cellule à 12 dB : moins de 0,01 ppm)
CLOCK_MIN_SNR_DB = 3.0
CLOCK_AGREE_PPM = 0.03     # deux mesures d'une vraie horloge concordent à ce point près (ou 10 % de l'écart)
CLOCK_UNSTABLE_PPM = 0.3   # écarts d'une recherche à l'autre au-delà : mesure instable, pas une horloge décalée
_DOWN = {"fort": "moyen", "moyen": "faible", "faible": "faible"}


def clock_findings(c, past=None):
    """Écart de l'horloge de la cellule à la dérive du HackRF (mesuré pendant la recherche, cells.clock_analysis).
    past : [(instant, écart ppm, RSB)] de la même cellule (même fréquence, même groupe de PCI) dans les recherches
    plus anciennes : une cellule faible dont l'écart change d'une recherche à l'autre est mal mesurée."""
    out = _clock_now(c)
    if not out or out[0]["level"] == "faible" and "limite de la tolérance" in out[0]["text"]:
        return out
    past = [p for p in past or [] if p[1] is not None]
    if len(past) >= 2:
        vals = [p[1] for p in past] + [c["clock_dev_ppm"]]
        since = time.strftime("%d/%m", time.localtime(min(p[0] for p in past)))
        rng = f"{fr(min(vals), '+.2f')} à {fr(max(vals), '+.2f')} ppm"
        f = out[0]
        if max(vals) - min(vals) > CLOCK_UNSTABLE_PPM:
            f["level"] = _DOWN[f["level"]]
            f["text"] += (f" Déjà vue dans {len(past)} recherche(s) depuis le {since}, avec des écarts de {rng} : mesure "
                          "instable d'une recherche à l'autre, plutôt qu'une horloge décalée.")
        elif all(abs(v) > C.CLOCK_SUSPECT_PPM and v * vals[-1] > 0 for v in vals):
            f["text"] += f" Même écart dans {len(past)} recherche(s) précédente(s) depuis le {since} ({rng})."
    return out


def _clock_now(c):
    dev = c.get("clock_dev_ppm")
    if dev is None:
        return []
    hz = c.get("clock_dev_hz")
    chk = c.get("clock_check")
    tail = f"{fr(dev, '+.3f')} ppm ({hz:+.0f} Hz)"
    snr = c.get("snr_db")
    if abs(dev) > C.CLOCK_SUSPECT_PPM and snr is not None and snr < CLOCK_MIN_SNR_DB:
        return [_finding("faible", "horloge", f"Horloge décalée de {tail}, mais signal trop faible ({fr(snr, '.1f')} dB) "
                         "pour une mesure sûre : à 1–2 dB, des mesures répétées d'une même cellule s'écartent de 0,1 à "
                         "0,2 ppm.")]
    d2 = c.get("clock_recheck_ppm")
    if chk == "confirmée" and d2 is not None and abs(d2 - dev) > max(CLOCK_AGREE_PPM, 0.1 * abs(dev)):
        return [_finding("moyen", "horloge", f"Horloge décalée de {tail} ; la 2e capture donne {fr(d2, '+.3f')} ppm, "
                         "écart retrouvé mais pas au même point près (une vraie horloge se remesure à 0,03 ppm près).")]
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


PAGING_EXPECT_MOYEN = 4.6   # appels attendus pendant la lecture : n'en voir aucun par hasard < 1 % (loi de Poisson)
PAGING_EXPECT_FAIBLE = 3.0  # < 5 %
PAGING_PAST_OK = 2          # recherches précédentes où la même cellule diffusait des appels : réseau bien présent


def paging_findings(c, others, past=None):
    """Appels de recherche : une vraie cellule en diffuse sans cesse (le réseau cherche les téléphones de la
    zone) ; une fausse antenne n'a pas de réseau derrière elle. Un appel par IMSI (au lieu de l'identité
    temporaire) est rare sur un vrai réseau. Comparaison avec les autres cellules du même opérateur dans la
    même recherche (chaque opérateur règle ses occasions d'appel), sinon avec toutes ; « aucun appel » n'est un
    signe que s'il est improbable par hasard (nombre attendu ≥ 3) ; un niveau de moins si la même cellule
    diffusait des appels dans les recherches précédentes (past : nombres d'appels lus, par recherche)."""
    pg = c.get("paging")
    if not pg:
        return []
    out = []
    if pg["imsi"]:
        out.append(_finding("moyen" if pg["imsi"] >= 3 else "faible", "paging_imsi",
                            f"{pg['imsi']} appel(s) de recherche par IMSI (identité permanente) : les réseaux appellent "
                            "presque toujours par identité temporaire (S-TMSI)."))
    others = [o for o in (others or []) if o.get("seconds")]
    op = C.operator_of(c)
    same = [o for o in others if op != C.UNKNOWN_OP and o.get("operator") == op]
    pool, who = (same, "les autres cellules de l'opérateur") if len(same) >= 2 else (others, "les autres cellules")
    rates = sorted(o["records"] / o["seconds"] for o in pool)
    snr = c.get("snr_db") if c.get("snr_db") is not None else -99
    if pg["records"] == 0 and pg["seconds"] >= 0.5 and snr >= 5 and len(rates) >= 2:
        med = rates[len(rates) // 2]
        expect = med * pg["seconds"]
        if expect < PAGING_EXPECT_FAIBLE:
            return out
        lvl = "moyen" if expect >= PAGING_EXPECT_MOYEN else "faible"
        seen = sum(1 for n in (past or []) if n)
        base = (f"Aucun appel de recherche en {fr(pg['seconds'], '.1f')} s, alors que {who} en diffusent "
                f"{fr(med, '.0f')} par seconde (médiane, soit {fr(expect, '.0f')} attendus)")
        if seen >= PAGING_PAST_OK:
            lvl = "faible" if lvl == "moyen" else "info"
            text = (f"{base}, mais la même cellule diffusait des appels dans {seen} recherche(s) précédente(s) : sans "
                    "doute un moment creux plutôt qu'une antenne sans réseau.")
        else:
            text = f"{base} : une fausse antenne n'a pas de réseau derrière elle pour appeler les téléphones."
        out.append(_finding(lvl, "paging_absent", text))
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
