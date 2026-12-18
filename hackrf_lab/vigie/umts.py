"""Vigie : signes 3G (porteuses annoncées par les SIB6 4G, lues : opérateur du MIB, priorités du SIB19, horloge)."""
from __future__ import annotations

from .commun import TEST_MCC, _finding, _mhz, fr

UMTS_CLOCK_PPM = 0.3     # écart d'horloge d'une cellule 3G à la dérive de la radio, au-delà : suspect


def umts_findings(result):
    u = result.get("umts")
    if not u:
        return []
    out = []
    ref_ppm = result.get("ppm")
    for c in u.get("carriers", []):
        where = f"3G {_mhz(c['f_mhz'])} MHz"
        ops = ", ".join(c.get("operators") or [])
        if not c.get("found"):
            out.append(_finding("info", "umts_absente", f"{where}, annoncée par {ops} (SIB6), absente : la fréquence a "
                                "sans doute été rendue à la 4G ; l'annonce est restée."))
            continue
        for x in c.get("cells", []):
            s = x.get("sib") or {}
            mcc, mnc = s.get("mcc"), s.get("mnc")
            here = f"{where} (code {x['code']})"
            if mcc in TEST_MCC:
                out.append(_finding("fort", "umts_plmn_test", f"{here} : PLMN de test {mcc}-{mnc}, jamais diffusé par "
                                    "un opérateur."))
            elif mcc and not x.get("operator"):
                out.append(_finding("moyen", "umts_plmn_inconnu", f"{here} : PLMN {mcc}-{mnc} inconnu."))
            elif mcc and x.get("operator") and ops and x["operator"] not in (c.get("operators") or []):
                out.append(_finding("faible", "umts_plmn_autre", f"{here} : cellule de {x['operator']} sur une "
                                    f"fréquence annoncée par {ops} (réseau partagé ?)."))
            eu = [e["priority"] for e in s.get("eutra") or [] if e.get("priority") is not None]
            gp, up = s.get("gsm_priority"), s.get("priority")
            if eu and ((gp is not None and gp > max(eu)) or (up is not None and up > max(eu))):
                rat = "2G" if gp is not None and gp > max(eu) else "3G"
                out.append(_finding("moyen", "umts_retrogradation", f"{here} : priorité de la {rat} au-dessus de la 4G "
                                    f"({max(eu)} au plus, SIB19) : les téléphones ne remontent pas vers la 4G."))
            if ref_ppm is not None and x.get("ppm") is not None and x.get("tti_ok"):
                dev = x["ppm"] - ref_ppm
                if abs(dev) > UMTS_CLOCK_PPM:
                    out.append(_finding("faible", "umts_horloge", f"{here} : horloge à {fr(dev, '+.2f')} ppm de la "
                                        "dérive de la radio mesurée sur la 4G (une station d'opérateur tient ±0,05 ppm)."))
            if s.get("cell_barred"):
                out.append(_finding("info", "umts_barred", f"{here} : cellule interdite aux abonnés (SIB3)."))
            if mcc and not any(f["text"].startswith(here) and f["level"] != "info" for f in out):
                n_eu = len(s.get("eutra") or [])
                out.append(_finding("info", "umts_lue", f"{here}, {x.get('operator') or f'{mcc}-{mnc}'} : Ec/Io "
                                    f"{fr(x['ec_io_db'])} dB" + (f", renvoie vers {n_eu} porteuse(s) 4G (SIB19)" if n_eu else "")
                                    + "."))
    return out
