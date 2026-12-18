"""Vigie : profil probable de la fausse antenne (IMSI catcher, SMS blaster, les deux, indéterminé)."""
from __future__ import annotations


# Profil probable de la fausse antenne. Signes propres à un usage ; les autres valent pour les deux.
SMS_SIGNS = {"gsm_assignations", "brouillage_4g", "gsm_lac_cycle", "gsm_passage", "gsm_sans_4g", "gsm_retrogradation"}
IMSI_SIGNS = {"gsm_paging_imsi", "gsm_t3212", "paging_imsi"}
# signes du matériel (station logicielle) : ils disent « fausse station possible », pas à quoi elle sert ;
# comptés à moitié (une fausse cellule 4G n'en reste pas moins le cas de l'IMSI catcher)
NEUTRAL_SIGNS = {"horloge", "dc", "nr_horloge", "lte_desynchro", "signature"}
WEIGHT = {"fort": 3, "moyen": 2, "faible": 1}
PROFILE_TEXT = {
    "imsi_catcher": "Fausse antenne qui relève l'identité des téléphones proches (et peut les suivre).",
    "sms_blaster": "Fausse station 2G qui envoie un SMS (souvent d'hameçonnage) à tous les "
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
        if f["code"] in NEUTRAL_SIGNS:
            w = w / 2          # un seul de ces signes ne suffit pas à dire l'usage ; deux forts, oui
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
