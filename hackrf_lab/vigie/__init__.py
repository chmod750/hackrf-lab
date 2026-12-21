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

Organisation : `commun` (niveaux, règles, référence), `lte`, `nr` et `gsm` (signes par génération), `heure`
(heure diffusée par le réseau), `umts` (3G), `montante` (voie
montante 4G),
`profil` (IMSI catcher ou SMS blaster), `analyse` (une recherche entière). Tout reste importable depuis
`hackrf_lab.vigie`, comme avant le découpage.
"""
from __future__ import annotations

from .commun import (  # noqa: F401
    SIGN_NAMES,
    sign_name,
    LEVELS,
    TEST_PLMNS,
    TEST_MCC,
    HISTORY_WINDOW,
    STRONG_DB,
    _key,
    fr,
    _mhz,
    _f,
    _plmns,
    _ops,
    _sched,
    _entries,
    _band,
    Reference,
    RULES,
    _sec,
    _finding,
    verdict,
)
from .lte import (  # noqa: F401
    SIGNATURES,
    _prio_max,
    downgrade_findings,
    check_cell,
    clock_findings,
    dc_findings,
    signature_match,
    signature_findings,
    paging_findings,
    TWIN_DT_TOL_US,
    twin_findings,
    tac_alone,
    SYNC_OK_US,
    SYNC_BAD_US,
    _circ,
    _frame_pairs,
    lte_sync_findings,
    _gain_db,
    _band_level,
    JAM_LOST,
    JAM_RISE_DB,
    jamming_findings,
)
from .nr import (  # noqa: F401
    nr_findings,
    nr_clock_findings,
    _nr_cells,
    _nr_ident,
    nr_history_findings,
    SSB_SYM_MS,
    _ssb_phase,
    nr_sync_findings,
    nr_low_findings,
)
from .synchro import sync_point, sync_timeline  # noqa: F401
from .gsm import (  # noqa: F401
    _cgi,
    paging_groups,
    gsm_cell_findings,
    gprs_findings,
    UL_MIN_ACCESS,
    uplink_findings,
    _gsm_obs,
    gsm_history_findings,
    ASSIGN_MIN_BLOCKS,
    ASSIGN_SHARE,
    _assign_share,
    assignment_findings,
    lte_return_findings,
)
from .profil import (  # noqa: F401
    SMS_SIGNS,
    IMSI_SIGNS,
    WEIGHT,
    PROFILE_TEXT,
    profile,
)
from .analyse import (  # noqa: F401
    analyse,
    clock_history,
    same_cell,
)
from .heure import (  # noqa: F401
    broadcast_times,
    time_findings,
)
from .umts import (  # noqa: F401
    UMTS_CLOCK_PPM,
    umts_findings,
)
from .montante import (  # noqa: F401
    ul_findings,
)
