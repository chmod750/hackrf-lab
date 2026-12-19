"""Vigie : briques communes (niveaux, règles, référence des recherches précédentes, nombres à la française)."""
from __future__ import annotations

from .. import cells as C

LEVELS = ("info", "faible", "moyen", "fort")
# PLMN des réseaux de test (001 : srsRAN par défaut ; 999 : réservé aux réseaux internes), jamais diffusés par
# un opérateur. (L'exemple d'OpenAirInterface utilise un vrai PLMN étranger : relevé par la règle « étranger ».)
TEST_PLMNS = set()
TEST_MCC = {"001", "999"}
HISTORY_WINDOW = 60   # référence : les 60 recherches précédentes au plus (la veille en produit beaucoup)
STRONG_DB = 10   # RSB d'une cellule « forte » : une fausse antenne est proche, donc reçue fort


def _key(c):
    return (round(c["f_dl_hz"] / 1e5), c.get("pci"))


def fr(x, spec=".1f"):
    """Nombre à la française : fr(2.5) → « 2,5 », fr(-0.123, "+.2f") → « -0,12 »."""
    return format(x, spec).replace(".", ",")


def _mhz(f):
    return fr(f)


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
# Nom lisible de chaque signe, affiché à la place du code (identifiant interne) dans le journal et « Ce qui a changé ».
SIGN_NAMES = {
    # 4G
    "barred": "cellule interdite", "bw": "porteuse plus étroite", "dc": "raie au centre de la porteuse",
    "eci_change": "identité de cellule changée", "eci_clone": "identité de cellule copiée",
    "fantome": "fantôme du récepteur", "fort_signal": "nouvelle et forte",
    "freq_autre": "fréquence d'un autre opérateur", "freq_inconnue": "porteuse inconnue",
    "heure_reseau": "heure diffusée", "horloge": "horloge décalée", "lte_desynchro": "station 4G désynchronisée",
    "nouvelle": "cellule nouvelle", "paging_absent": "aucun appel de recherche", "paging_imsi": "appels par IMSI",
    "pci_jumeau": "PCI en double", "plmn_etranger": "réseau étranger", "plmn_inconnu": "réseau inconnu",
    "plmn_test": "réseau de test", "ports": "une seule antenne", "priorite": "priorité inhabituelle",
    "qrxlevmin": "seuil d'accès bas", "retrogradation": "renvoi vers la 2G ou la 3G", "rs_faible": "puissance annoncée très basse",
    "sib7": "2G annoncée", "sib_incomplet": "SIB1 incomplet", "sib_minimal": "configuration minimale",
    "signature": "réglages d'exemple (srsRAN, OAI)", "signature_nsa": "sans indicateur 5G NSA",
    "signature_volte": "sans exemptions VoLTE/SMS", "station_inconnue": "station de base inventée",
    "tac": "zone jamais vue", "tac_isole": "zone isolée", "ul_acces": "accès nombreux sur la voie montante",
    "brouillage_4g": "brouillage de la 4G",
    # 2G
    "gsm_4g_autres": "2G : porteuses 4G annoncées absentes", "gsm_acces": "2G : salves d'accès nombreuses",
    "gsm_alerte": "2G : message d'alerte", "gsm_assignations": "2G : inscriptions à la chaîne",
    "gsm_aucune": "2G : aucune balise", "gsm_barred": "2G : cellule interdite",
    "gsm_canal_autre": "2G : canal d'un autre opérateur", "gsm_canal_hors_plage": "2G : canal hors de la plage de l'opérateur",
    "gsm_clone": "2G : identité copiée", "gsm_connue": "2G : balise connue", "gsm_cro": "2G : décalage de resélection",
    "gsm_groupes": "2G : groupes d'appel nombreux", "gsm_horloge": "2G : horloge décalée",
    "gsm_lac_change": "2G : zone changée", "gsm_lac_cycle": "2G : zone qui change sans cesse", "gsm_lac_isole": "2G : zone isolée",
    "gsm_non_verifie": "2G non vérifiée", "gsm_nouvelle": "2G : balise nouvelle",
    "gsm_paging_absent": "2G : aucun appel de recherche", "gsm_paging_imsi": "2G : appels par IMSI",
    "gsm_passage": "2G : balise de passage", "gsm_plmn_etranger": "2G : réseau étranger",
    "gsm_plmn_inconnu": "2G : réseau inconnu", "gsm_plmn_test": "2G : réseau de test",
    "gsm_premiere": "2G : référence en cours", "gsm_retrogradation": "2G : priorité au-dessus de la 4G",
    "gsm_sans_4g": "2G : aucune porteuse 4G annoncée", "gsm_sans_gprs": "2G : sans données mobiles",
    "gsm_sans_voisines": "2G : sans voisines", "gsm_t3212": "2G : réinscription très fréquente",
    "gsm_voisine_ignoree": "2G : voisines sans retour",
    # 3G
    "umts_absente": "3G : porteuse annoncée absente", "umts_barred": "3G : cellule interdite",
    "umts_horloge": "3G : horloge décalée", "umts_lue": "3G : cellule lue", "umts_plmn_autre": "3G : autre opérateur",
    "umts_plmn_inconnu": "3G : réseau inconnu", "umts_plmn_test": "3G : réseau de test",
    "umts_retrogradation": "3G : priorité au-dessus de la 4G",
    # 5G
    "nr_autre_bloc": "5G : opérateur dans le bloc d'un autre", "nr_barred": "5G : cellule interdite",
    "nr_desynchro": "5G : station désynchronisée", "nr_dss": "5G partagée avec la 4G", "nr_horloge": "5G : horloge décalée",
    "nr_hors_bloc": "5G : SSB hors des blocs attribués", "nr_minimale": "5G : configuration minimale",
    "nr_nci": "5G : identité de cellule changée", "nr_nouvelle": "5G : cellule nouvelle",
    "nr_plmn_etranger": "5G : réseau étranger", "nr_plmn_inconnu": "5G : réseau inconnu", "nr_plmn_test": "5G : réseau de test",
    "nr_porteuse_hors_bloc": "5G : porteuse hors du bloc de l'opérateur", "nr_reservee": "5G : cellule réservée",
    "nr_sans_4g": "5G : aucune porteuse 4G annoncée", "nr_seule": "5G à part entière", "nr_sib2_change": "5G : SIB2 changé",
    "nr_tac": "5G : zone jamais vue",
}


def sign_name(code):
    """Nom lisible d'un signe de la vigie (le code reste l'identifiant interne)."""
    return SIGN_NAMES.get(code, code)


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
    "gsm_sans_4g": dict(v=1, src="HackRF Lab (SI2quater ; méthode publiée des SMS blasters : garder les téléphones en 2G)",
                        fp="SI2quater non lu (balise faible, capture courte : jugé seulement si le SI3 dit qu'il n'est "
                           "pas diffusé) ; aucun cas réel vu, la 2G étant arrêtée sur le lieu des essais."),
    "gsm_retrogradation": dict(v=1, src="HackRF Lab (pendant 2G de « retrogradation »)",
                               fp="Aucune connue : les opérateurs mettent la 2G en priorité basse."),
    "gsm_4g_autres": dict(v=1, src="HackRF Lab", fp="Station en limite de deux régions de fréquences ; 4G de "
                                                     "l'opérateur reçue ici sur d'autres bandes que celles annoncées."),
    "umts_absente": dict(v=1, src="HackRF Lab", fp="Porteuse 3G trop faible pour la synchronisation ici (antenne, "
                                                    "bâtiment) : vue arrêtée alors qu'elle émet."),
    "umts_retrogradation": dict(v=1, src="HackRF Lab (pendant 3G de « retrogradation »)", fp="Aucune connue."),
    "umts_horloge": dict(v=1, src="HackRF Lab", fp="Porteuse 3G faible (peu de blocs BCH lus) : mesure moins précise."),
    "ul_acces": dict(v=1, src="HackRF Lab (voie montante 4G, énergie seulement)",
                     fp="Téléphone qui se connecte près de l'antenne de réception ; heure de pointe ; seuils non "
                        "calibrés sur une vraie fausse antenne."),
    "heure_reseau": dict(v=1, src="HackRF Lab (heure du SIB16 4G et du SIB9 5G, réglée par GPS chez les opérateurs)",
                         fp="Horloge du PC décalée (toutes les cellules alors décalées ensemble : noté info) ; aucun "
                            "opérateur français ne diffusait l'heure lors des essais (décembre 2026)."),
    "nr_horloge": dict(v=2, src="HackRF Lab", fp="Raies du HackRF dans le bloc SSB, et HackRF qui chauffe : corrigé "
                                                 "(raies retirées, horloge 4G remesurée après la 5G)."),
}


def _sec(s):
    """Durée en secondes, à la française (« 2,0 »)."""
    return "?" if s is None else fr(s)


def _finding(level, code, text):
    out = dict(level=level, code=code, text=text)
    if code in RULES:
        out["rule"] = RULES[code]
    return out


def verdict(findings):
    """Niveau d'ensemble : le plus haut ; deux signes moyens ou plus valent un fort."""
    lv = [f["level"] for f in findings]
    if "fort" in lv or lv.count("moyen") >= 2:
        return "fort"
    for x in ("moyen", "faible", "info"):
        if x in lv:
            return x
    return None
