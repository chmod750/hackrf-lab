"""Vigie : signes 2G (contenu des balises GSM, attributions de canal, SI13, voie montante, historique des balises)."""
from __future__ import annotations

from .commun import TEST_MCC, TEST_PLMNS, _finding, _mhz, _sec, fr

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
        out += cbch_findings(c, where, op)
        out += assignment_findings(g, cells_, where, op)
        out += gprs_findings(g, others, where, op)
        out += uplink_findings(g, carriers, where, op)
    return out


def cbch_findings(c, where, op):
    """Messages de diffusion cellulaire : une alerte publique (FR-Alert / EU-Alert, identifiants 4370 à 4395)
    reçue est signalée telle quelle ; les autres messages (nom de zone…) restent au tableau."""
    out = []
    for m in (c.get("cbch") or {}).get("messages") or []:
        if 4370 <= m["message_id"] <= 4395 or 4352 <= m["message_id"] <= 4359:
            txt = (m.get("text") or "")[:120]
            out.append(_finding("info", "gsm_alerte", f"{where} ({op}) : message d'alerte n° {m['message_id']} "
                                f"({m.get('id_name')}) diffusé : « {txt} »."))
    return out


def gprs_findings(g, others, where, op):
    """Balise sans SI13 (pas de données mobiles GPRS/EDGE) alors que les autres balises de l'opérateur en
    diffusent : une station 2G logicielle montée pour attirer des téléphones s'en passe souvent."""
    c = g.get("cell") or {}
    si = set(c.get("si") or [])
    # l'indicateur GPRS du SI3 dit si un SI13 est diffusé, même quand on ne l'a pas lu
    if "SI13" in si or c.get("gprs_ind") or (len(si) < 3 and c.get("gprs_ind") is None):
        return []
    has13 = lambda o: "SI13" in (o["cell"].get("si") or []) or o["cell"].get("gprs_ind")
    ref = [o for o in others if len(set(o["cell"].get("si") or [])) >= 3 or o["cell"].get("gprs_ind") is not None]
    with13 = [o for o in ref if has13(o)]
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
    rate = fr(ul["access_per_s"])
    if refs:
        top = max(refs)
        if ul["access_per_s"] < 3 * max(top, 0.3):
            return []
        cmp_ = fr(top)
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


def lte_return_findings(carriers, lte_cells):
    """Ce qu'une balise 2G annonce pour repartir vers la 4G (SI2quater), comparé aux cellules 4G de la même
    recherche. Une vraie cellule 2G d'opérateur annonce ses porteuses 4G en priorité au-dessus de la 2G ; une
    fausse station 2G (SMS blaster) veut garder les téléphones et n'en annonce aucune."""
    from ..lte_rrc import operator_name
    lte_by_op = {}
    for c in lte_cells:
        p = ((c.get("sib1") or {}).get("plmn") or [{}])[0]
        op = p.get("operator") or (operator_name(p["mcc"], p["mnc"]) if p.get("mcc") else None)
        if c.get("f_dl_hz"):
            lte_by_op.setdefault(op, set()).add(round(c["f_dl_hz"] / 1e5) / 10)
    out = []
    for g in carriers:
        c = g.get("cell") or {}
        op = c.get("operator")
        if not op:
            continue
        where = f"Balise GSM {_mhz(g['f_mhz'])} MHz ({op})"
        q = c.get("si2quater")
        own = lte_by_op.get(op) or set()
        if q is None:
            if c.get("si2quater_ind") is False and own:
                out.append(_finding("moyen", "gsm_sans_4g", f"{where} : n'annonce aucune porteuse 4G (pas de SI2quater, "
                                    f"d'après son SI3), alors que l'opérateur a {len(own)} porteuse(s) 4G reçue(s) ici : "
                                    "une station 2G qui ne renvoie pas vers la 4G garde les téléphones."))
            continue
        eu = q.get("eutran") or []
        if not eu:
            if own:
                out.append(_finding("moyen", "gsm_sans_4g", f"{where} : SI2quater sans porteuse 4G, alors que l'opérateur "
                                    f"a {len(own)} porteuse(s) 4G reçue(s) ici."))
            continue
        gp = q.get("geran_priority")
        ep = [e["priority"] for e in eu if e.get("priority") is not None]
        if gp is not None and ep and gp > max(ep):
            out.append(_finding("moyen", "gsm_retrogradation", f"{where} : priorité de la 2G ({gp}) au-dessus de celle des "
                                f"porteuses 4G annoncées ({max(ep)} au plus) : les téléphones restent en 2G."))
        listed = {e["f_mhz"] for e in eu if e.get("f_mhz") is not None}
        if own and listed and not (own & listed) and len(q.get("parts") or []) >= (q.get("count") or 0) + 1:
            out.append(_finding("faible", "gsm_4g_autres", f"{where} : les {len(listed)} porteuses 4G annoncées "
                                "(SI2quater complet) ne sont aucune de celles de l'opérateur reçues ici."))
        if not any(f["code"] in ("gsm_retrogradation", "gsm_4g_autres") and f["text"].startswith(where) for f in out):
            out.append(_finding("info", "gsm_sans_4g", f"{where} : renvoie vers {len(eu)} porteuse(s) 4G (SI2quater)"
                                + (f", en priorité {max(ep)} contre {gp} pour la 2G." if ep and gp is not None else ".")))
    return out
