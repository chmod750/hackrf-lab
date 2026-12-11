"""Assistant d'analyse propulsé par Claude.

Claude reçoit le contexte de la capture (métadonnées, sélection, dernière analyse,
image du spectrogramme) et peut appeler deux outils pour vérifier ses hypothèses :
- detecter_activite : où et quand il y a du signal dans la capture ;
- analyser_signal   : extraction d'un canal + décodage OOK/FSK (comme le bouton ⚙ Analyser).

Les conversations sont gardées en mémoire côté serveur (les blocs de réponse sont
renvoyés tels quels à l'API, ce qui préserve la réflexion de Claude entre les tours).
"""
import json
import os
import threading
import time
import uuid

from . import analysis, packets

MODEL = os.environ.get("HACKRF_LAB_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("HACKRF_LAB_EFFORT", "medium")  # low | medium | high | xhigh | max
MAX_TOOL_ROUNDS = 8

SYSTEM = """Tu es l'assistant d'analyse intégré à « HackRF Lab », un outil web local qui aide un débutant à apprendre la radio logicielle avec un HackRF One équipé d'un PortaPack (firmware Mayhem). Tu réponds en français, en tutoyant, comme un mentor patient et précis.

Ce que tu reçois :
- les métadonnées de la capture IQ ouverte (fréquence centrale, échantillonnage, durée, gains utilisés), la sélection courante sur le spectrogramme et, si elle existe, la dernière analyse calculée par l'outil ;
- souvent une image du spectrogramme (fréquence en abscisse, temps vers le bas, couleurs = puissance) et parfois celle de l'enveloppe.

Tes outils exécutent les vrais calculs du labo sur le fichier IQ. Utilise-les pour vérifier une hypothèse plutôt que de deviner : repère d'abord les signaux avec detecter_activite, puis essaie analyser_signal sur une salve précise (en OOK et/ou en FSK, avec une largeur de canal adaptée). Distingue toujours ce que tu as mesuré de ce que tu supposes, et dis-le quand tu n'es pas sûr d'un fait sur un protocole ou un fabricant : n'invente pas de spécifications.

Pour aider l'apprentissage, explique le « pourquoi » (ce que montre la courbe, pourquoi tel réglage), et termine par une ou deux actions concrètes à faire dans l'outil (onglet, réglage, sélection à tracer, mode à choisir). L'outil propose : onglets Live (spectre, cascade, écoute WFM/NFM/AM, enregistrement), Balayage, Captures & analyse (sélection rectangulaire, Analyser en Auto/OOK/FSK/Zigbee/ADS-B/LoRa, seuil, anti-rebond, Écouter, Export .cs8/PortaPack), Apprendre.

Le labo ne fait que recevoir. Recevoir et analyser ses propres appareils, c'est très bien. Si on te demande d'aider à rejouer, brouiller ou contourner la sécurité d'un appareil qui n'appartient pas à l'utilisateur (portail, voiture, alarme d'autrui…), refuse brièvement en rappelant le cadre légal français, puis propose une alternative pédagogique. Reste concis : quelques paragraphes courts, du gras pour l'essentiel, pas de longs préambules."""

# interface en anglais : même rôle, réponse en anglais (le contexte et les outils restent en français)
SYSTEM_EN = "\n\nThe user has switched the interface to English: always answer in English, in the same friendly mentor tone, even though the capture context and tool results below are written in French. When you cite legal rules, they are still those of France."

TOOLS = [
    {
        "name": "detecter_activite",
        "description": (
            "Repère dans la capture les zones (temps × fréquence) où un signal dépasse le bruit de fond, "
            "ainsi que les porteuses continues. Renvoie pour chaque région : t0/t1 (s depuis le début du fichier), "
            "f_low_hz/f_high_hz/f_peak_hz/f_center_hz (fréquences absolues ; pour une FSK, centre le canal sur f_center_hz, pas sur f_peak_hz qui tombe sur l'un des deux tons), niveau crête et marge au-dessus du bruit. "
            "À appeler en premier pour savoir où regarder."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "t0": {"type": "number", "description": "Début de la plage à examiner (s). Facultatif."},
                "t1": {"type": "number", "description": "Fin de la plage à examiner (s). Facultatif."},
                "marge_db": {"type": "number", "description": "Seuil au-dessus du bruit de fond en dB (défaut 12)."},
            },
            "additionalProperties": False,
        },
        "eager_input_streaming": True,
    },
    {
        "name": "analyser_signal",
        "description": (
            "Extrait un canal (translation à freq_centre_hz, filtre de largeur largeur_hz, décimation) sur la plage "
            "de temps [t0, t1] puis mesure les impulsions et tente des décodages, exactement comme le bouton "
            "⚙ Analyser du labo. Mode 'ook' : seuil sur l'amplitude. Mode 'fsk' : seuil sur la fréquence instantanée. "
            "Renvoie : contraste signal/bruit, durées « haut »/« bas » regroupées (µs), unité de temps la plus courte, "
            "déviation FSK, paquets avec bits PWM/PPM/NRZ et hexadécimal, nombre de répétitions identiques. "
            "Conseil : une salve à la fois, largeur ≈ 1,5 × la bande occupée."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "t0": {"type": "number", "description": "Début (s depuis le début du fichier)."},
                "t1": {"type": "number", "description": "Fin (s)."},
                "freq_centre_hz": {"type": "number", "description": "Fréquence absolue du centre du canal (Hz)."},
                "largeur_hz": {"type": "number", "description": "Largeur du canal à extraire (Hz)."},
                "mode": {"type": "string", "enum": ["auto", "ook", "fsk", "zigbee", "adsb", "lora", "lte", "tetra"], "description": "auto : essaie ADS-B, Zigbee, LoRa, TETRA puis LTE si la bande le permet, garde le premier qui trouve quelque chose, sinon choisit OOK ou FSK d'après la fréquence instantanée (le résultat indique le mode retenu et les essais). lora : détecte et décode les salves LoRa dans la sélection (SF, largeur, IQ inversée, mot de synchro : 0x34 LoRaWAN, 0x2B Meshtastic, 0x12 MeshCore/privé ; en-tête, données, en-tête MAC LoRaWAN). zigbee : décodeur IEEE 802.15.4 O-QPSK 2,4 GHz (capture ≥ 8 MHz) ; se cale sur le canal Zigbee le plus proche de freq_centre_hz. adsb : décodeur ADS-B / Mode S à 1090 MHz (capture ≥ 2 MHz contenant 1090 MHz ; freq_centre_hz et largeur_hz ignorés) : avions, indicatifs, altitudes, vitesses. lte : cellules 4G des bandes descendantes (capture ≥ 2 MHz ; bande, largeur, antennes, qualité, opérateur lu dans le SIB1 ; les identifiants qui situeraient l'antenne ne sont pas transmis). tetra : relais TETRA (380–470 MHz, capture ≥ 50 kHz) : identité de réseau lue dans les salves de synchronisation (pays seulement : le numéro de réseau et le code de couleur, qui situeraient le lieu, ne sont pas transmis), salves lues, usage de chaque créneau lu dans l'AACH (control, assigned, traffic, free) et ses changements, services et sécurité de la cellule lus dans les messages de diffusion SYSINFO (chiffrement de l'interface radio, voix, données) et décompte des PDU du canal de contrôle par type — les PDU adressées ne sont jamais ouvertes (zone de localisation et porteuse non transmises). Qualité de la modulation."},
                "seuil": {"type": "number", "description": "Seuil d'amplitude manuel (OOK). Facultatif : auto par défaut."},
                "anti_rebond_us": {"type": "number", "description": "Fusionne les plages plus courtes (µs). Défaut 0."},
            },
            "required": ["t0", "t1", "freq_centre_hz", "largeur_hz", "mode"],
            "additionalProperties": False,
        },
        "eager_input_streaming": True,
    },
    {
        "name": "comparer_paquets",
        "description": (
            "Démodule en NRZ à débit fixe, cherche un mot de synchro (tolérance d'erreurs), aligne les trames et les "
            "regroupe par émetteur : octets variables, CRC (vérifié ou localisé), compteur. Profil 'x3d' pour Delta Dore "
            "(868,95 MHz, 40 kbauds, synchro 02D32CFD). Renvoie aussi les repères posés par l'utilisateur (ses gestes horodatés), "
            "à rapprocher des trames pour interpréter les champs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "profil": {"type": "string", "enum": ["x3d", "personnalise"]},
                "t0": {"type": "number"}, "t1": {"type": "number"},
                "freq_hz": {"type": "number"}, "largeur_hz": {"type": "number"}, "debit_bauds": {"type": "number"},
                "synchro_hex": {"type": "string"}, "longueur_octets": {"type": "integer"},
            },
            "additionalProperties": False,
        },
        "eager_input_streaming": True,
    },
]


# ------------------------------------------------------------------ outils
def _num(d, k, default=None, lo=None, hi=None):
    v = d.get(k, default)
    if v is None:
        return None
    v = float(v)
    if lo is not None and v < lo or hi is not None and v > hi:
        raise ValueError(f"{k}={v} hors plage [{lo}, {hi}]")
    return v


def compact_analysis(r):
    """Résumé d'une analyse, assez court pour être lu par Claude."""
    out = _compact_analysis(r)
    if r.get("auto"):
        out["choix_auto"] = r["auto"]
    return out


def _compact_analysis(r):
    d = r["decode"]
    packets = []
    for p in d.get("packets", [])[:10]:
        packets.append(dict(
            debut_ms=p["start_ms"], duree_ms=p["dur_ms"], impulsions=p["n_pulses"], repetitions=p["repeats"],
            decodages={k: dict(bits=v["bits"][:256] + ("…" if len(v["bits"]) > 256 else ""), n_bits=len(v["bits"]), hex=v["hex"][:64])
                       for k, v in p["decodes"].items()},
            durees_brutes_us=" ".join(f"{k}{us:g}" for k, us in p["raw"][:60]),
        ))
    out = dict(
        plage_s=[round(r["t0"], 5), round(r["t1"], 5)], debit_canal_hz=r["rate"], mode=r["mode"],
        tronquee=bool(r.get("truncated")),
        contraste_db=r["snr_db"], signal_continu=r.get("always_on"), seuil=round(r["threshold"], 5),
        signal_present_pct=r["active_pct"], impulsions=d.get("pulses", 0), n_paquets=d.get("n_packets", 0),
        durees_haut_us=d.get("high_clusters"), durees_bas_us=d.get("low_clusters"),
        unite_us=d.get("unit_us"), limite_silence_paquet_us=d.get("gap_limit_us"), paquets=packets,
    )
    if d.get("fsk"):
        out["fsk"] = {k: round(v) for k, v in d["fsk"].items()}
    if d.get("adsb"):
        a = d["adsb"]
        # positions (latitude/longitude) volontairement omises : elles situeraient l'utilisateur
        keep = ("icao", "callsign", "category", "alt_ft", "speed_kt", "track_deg", "vrate_fpm", "squawk",
                "heading_deg", "airspeed_kt", "emergency", "on_ground", "n", "first_s", "last_s", "rssi_db", "dfs")
        return dict(plage_s=out["plage_s"], mode="adsb", preambules=a["candidates"], messages=a["n_messages"],
                    adsb=a["adsb_ok"], corriges=a["corrected"], par_df=a["by_df"], bruit_dbfs=a["noise_db"],
                    avions=[dict({k: p.get(k) for k in keep}, n_positions=len(p["positions"])) for p in a["aircraft"][:40]],
                    exemples=[{k: m.get(k) for k in ("t_ms", "df", "icao", "type", "text", "hex")} for m in a["messages"][:25]])
    if d.get("lora"):
        lo = d["lora"]
        keep = ("t_s", "f_mhz", "sf", "bw", "iq_inverted", "sync", "sync_name", "frame_valid", "same_slope", "n_preamble", "airtime_s", "peak_db",
                "lorawan_text")
        return dict(plage_s=out["plage_s"], mode="lora", zones=lo["candidates"], salves=lo["n"], par_synchro=lo["by_sync"],
                    entetes_ok=lo["n_header_ok"], crc_ok=lo["n_crc_ok"],
                    trames=[dict({k: b.get(k) for k in keep},
                                 entete={k: (b.get("packet") or {}).get(k) for k in ("header_ok", "length", "cr", "has_crc", "crc_ok", "corrected")},
                                 donnees_hex=(b.get("packet") or {}).get("payload", "")[:128]) for b in lo["bursts"][:40]])
    if d.get("lte"):
        # PCI, TAC et identité de cellule volontairement omis : avec la fréquence, ils situeraient l'utilisateur
        cells = []
        for c in d["lte"]["cells"]:
            plmn = (c.get("sib1") or {}).get("plmn") or []
            cells.append(dict(confirmee=c.get("confirmed"), freq_mhz=round(c["f_dl_hz"] / 1e6, 1),
                              bande=(c.get("band") or {}).get("band"), largeur_mhz=(c.get("mib") or {}).get("bw_mhz"),
                              antennes=(c.get("mib") or {}).get("ports"), rsb_db=c.get("snr_db"),
                              rsrp_dbfs=c.get("rsrp_dbfs"), operateur=[p.get("operator") or f"{p['mcc']}-{p['mnc']}" for p in plmn],
                              sib1=c.get("sib1_status"), ecart_hz=c.get("cfo_hz"),
                              autres_sib=[dict(sibs=(m.get("message") or {}).get("sibs") or m["scheduled_sibs"],
                                               statut=m["status"]) for m in c.get("si") or []]))
        return dict(plage_s=out["plage_s"], mode="lte", candidats=d["lte"]["candidates"], cellules=cells,
                    erreur_horloge_hackrf_ppm=d["lte"].get("ppm"))
    if d.get("tetra"):
        # numéro de réseau (MNC), code de couleur, zone de localisation et porteuse principale volontairement omis :
        # un réseau ou une cellule locale situerait l'utilisateur. On ne transmet que les services et la sécurité diffusés.
        te = d["tetra"]
        def _diffusion(c):
            b = c.get("broadcast") or {}
            si = b.get("sysinfo")
            if not si:
                return None
            return dict(services=[k for k, v in si["services"].items() if v],
                        chiffrement_propose=bool(si["services"]["air_encryption"]),
                        adressees_par_chiffrement=b.get("addressed"),
                        pdu_canal_controle=b.get("pdu"), blocs_lus=b.get("n_blocks"), sysinfo_lus=b.get("n_sysinfo"))
        relais = [dict(freq_mhz=round(c["f_hz"] / 1e6, 2), pays_mcc=sorted({i["mcc"] for i in c["identities"]}),
                       sync_lus=c["n_sync"], sync_rejetes=c["n_bad"], creneaux=c["timeslots"], qualite=c["quality"],
                       ecart_hz=c["cfo_hz"], porteuse=(c["identities"][0]["sharing"] if c["identities"] else None),
                       usage_creneaux=(c.get("usage") or {}).get("slots"), changements=(c.get("usage") or {}).get("changes"),
                       diffusion=_diffusion(c))
                  for c in te["carriers"]]
        return dict(plage_s=out["plage_s"], mode="tetra", porteuses_examinees=te["candidates"], relais=relais,
                    nombre_de_reseaux=len(te["networks"]))
    if d.get("zigbee"):
        out = dict(plage_s=out["plage_s"], mode="zigbee", canaux=[])
        for c in d["zigbee"]:
            out["canaux"].append(dict(
                canal=c["channel"], freq_hz=c["freq_hz"], salves=c["bursts"], echecs=c["failed"], fcs_ok=c["fcs_ok"],
                trames=[dict(t_ms=f["t_ms"], longueur=f["length"], fcs_ok=f["fcs_ok"], qualite=f["quality"],
                             ecart_freq_khz=f["cfo_khz"], mac={k: v for k, v in (f["mac"] or {}).items() if k != "payload_hex"},
                             contenu=(f.get("app") or {}).get("text"),
                             de=(f.get("app") or {}).get("src_name"), vers=(f.get("app") or {}).get("dst_name"),
                             psdu_hex=f["psdu_hex"][:150] if not f.get("app") else None) for f in c["frames"][:30]],
            ))
    return out


def run_tool(store, meta, name, inp):
    if not isinstance(inp, dict):
        raise ValueError("entrée d'outil invalide")
    dur = meta["samples"] / meta["sr"]
    if name == "detecter_activite":
        return analysis.activity(store, meta, _num(inp, "t0", None, 0, dur), _num(inp, "t1", None, 0, dur),
                                 _num(inp, "marge_db", 12, 3, 40))
    if name == "analyser_signal":
        t0, t1 = _num(inp, "t0", None, 0, dur), _num(inp, "t1", None, 0, dur)
        if t0 is None or t1 is None or t1 <= t0:
            raise ValueError("t0 et t1 requis, avec t1 > t0")
        fcen = _num(inp, "freq_centre_hz")
        bw = _num(inp, "largeur_hz", None, 1e3, meta["sr"])
        if fcen is None or bw is None:
            raise ValueError("freq_centre_hz et largeur_hz requis")
        if abs(fcen - meta["fc"]) > meta["sr"] / 2:
            raise ValueError("freq_centre_hz en dehors de la bande capturée")
        mode = inp.get("mode", "ook")
        if mode not in ("auto", "ook", "fsk", "zigbee", "adsb", "lora", "lte", "tetra"):
            raise ValueError("mode doit être 'auto', 'ook', 'fsk', 'zigbee', 'adsb', 'lora' ou 'lte'")
        r = analysis.analyze(store, meta, t0, t1, fcen - meta["fc"], bw, mode,
                             _num(inp, "seuil"), _num(inp, "anti_rebond_us", 0, 0, 1e6) or 0)
        return compact_analysis(r)
    if name == "comparer_paquets":
        prof = inp.get("profil", "x3d")
        r = packets.compare(store, meta, _num(inp, "t0", None, 0, dur), _num(inp, "t1", None, 0, dur),
                            profile=None if prof == "personnalise" else prof, freq_hz=_num(inp, "freq_hz"),
                            bw_hz=_num(inp, "largeur_hz"), baud=_num(inp, "debit_bauds"),
                            sync_hex=inp.get("synchro_hex"), length=inp.get("longueur_octets"))
        return dict(trames=r["n_frames"], reperes=r["markers"], groupes=[
            dict(cle=g["key"], nombre=g["count"], debut_s=g["first_t"], fin_s=g["last_t"], octets_variables=g["variable_bytes"],
                 crc_ok=g["crc_ok"], crc_localise=g["crc_located"],
                 trames=[dict(t=f["t"], hex=f["hex"], compteur=f.get("counter"), crc_ok=f.get("crc_ok")) for f in g["frames"][:10]])
            for g in r["groups"] if g["count"] >= 2])
    raise ValueError(f"outil inconnu : {name}")


# ------------------------------------------------------------------ contexte
def context_text(meta, ctx):
    m = meta
    lines = [
        "## Capture ouverte",
        f"- Nom : {m['name']}",
        f"- Fréquence centrale : {m['fc']:.0f} Hz ; échantillonnage : {m['sr']:.0f} éch/s "
        f"(bande visible {m['fc'] - m['sr']/2:.0f} → {m['fc'] + m['sr']/2:.0f} Hz)",
        f"- Durée : {m['samples'] / m['sr']:.4f} s ; format {m['format']} ; source : {m.get('source', '?')}",
    ]
    if m.get("lna") is not None:
        lines.append(f"- Gains à l'enregistrement : LNA {m['lna']} dB, VGA {m['vga']} dB, ampli RF {'oui' if m.get('amp') else 'non'}")
    if m.get("usb_drops"):
        lines.append(f"- ⚠ {m['usb_drops']} blocs USB perdus pendant l'enregistrement")
    if m.get("notes"):
        lines.append(f"- Notes de l'utilisateur : {m['notes']}")
    if m.get("markers"):
        lines.append("- Repères (gestes de l'utilisateur, s depuis le début) : " + "; ".join(f"{x['t']}" + (f"–{x['t1']}" if x.get("t1") is not None else "") + f" s « {x['label']} »" for x in m["markers"]))
    ctx = ctx or {}
    if ctx.get("stats"):
        lines.append(f"- Statistiques globales : {json.dumps(ctx['stats'], ensure_ascii=False)}")
    if ctx.get("view"):
        lines.append(f"- Vue zoomée sur {ctx['view'][0]:.4f} → {ctx['view'][1]:.4f} s")
    s = ctx.get("selection")
    if s:
        lines.append(f"- Sélection courante : t {s['t0']:.5f} → {s['t1']:.5f} s, fréquences {s['f0']:.0f} → {s['f1']:.0f} Hz")
    else:
        lines.append("- Aucune sélection sur le spectrogramme.")
    if ctx.get("analysis"):
        lines.append("## Dernière analyse affichée dans l'outil")
        lines.append(json.dumps(ctx["analysis"], ensure_ascii=False))
    if ctx.get("images"):
        lines.append(f"(Images jointes : {', '.join(ctx['images'])}. Les axes sont gradués en MHz et en temps.)")
    return "\n".join(lines)


# ------------------------------------------------------------------ conversations
class Assistant:
    def __init__(self, store):
        self.store = store
        self.convs = {}  # id -> dict(capture, messages, updated)
        self.lock = threading.Lock()
        self._client = None

    def available(self):
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False, "Le paquet Python « anthropic » n'est pas installé (pip install anthropic)."
        if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                or os.environ.get("ANTHROPIC_PROFILE") or os.path.isdir(os.path.expanduser("~/.config/anthropic"))):
            return False, ("Aucune clé API Claude trouvée. Crée une clé sur console.anthropic.com, puis mets "
                           "ANTHROPIC_API_KEY=... dans le fichier .env du projet et relance ./run.sh.")
        return True, f"Modèle {MODEL}, effort {EFFORT}"

    @property
    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic()
        return self._client

    def _gc(self):
        now = time.time()
        for k in [k for k, v in self.convs.items() if now - v["updated"] > 6 * 3600]:
            del self.convs[k]

    def chat(self, cid, conv_id, question, ctx, images, lang="fr"):
        """Générateur d'événements (dict) : text, tool, tool_result, error, done."""
        import anthropic

        meta = self.store.get(cid)
        with self.lock:
            self._gc()
            conv = self.convs.get(conv_id) if conv_id else None
            if conv is None or conv["capture"] != cid:
                conv_id = uuid.uuid4().hex
                conv = dict(capture=cid, messages=[], updated=time.time())
                self.convs[conv_id] = conv
        yield dict(type="conv", id=conv_id)

        content = []
        names = []
        for img in images or []:
            data = img.get("data", "")
            if data.startswith("data:image/png;base64,"):
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                            "data": data.split(",", 1)[1]}})
                names.append(img.get("name", "image"))
        ctx = dict(ctx or {}, images=names)
        content.append({"type": "text", "text": context_text(meta, ctx) + "\n\n## Question\n" + question})
        messages = conv["messages"]
        start = len(messages)  # en cas d'échec, on revient à cet état (historique toujours valide)
        messages.append({"role": "user", "content": content})

        def fail(msg):
            del messages[start:]
            return dict(type="error", error=msg)

        for _ in range(MAX_TOOL_ROUNDS):
            try:
                with self.client.beta.messages.stream(
                    model=MODEL,
                    max_tokens=32000,
                    system=SYSTEM + (SYSTEM_EN if lang == "en" else ""),
                    tools=TOOLS,
                    messages=messages,
                    output_config={"effort": EFFORT},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                ) as stream:
                    for event in stream:
                        if event.type == "content_block_delta" and event.delta.type == "text_delta":
                            yield dict(type="text", text=event.delta.text)
                    final = stream.get_final_message()
            except ValueError as e:  # entrée d'outil illisible dans le flux
                yield fail(f"Réponse illisible de Claude : {e}")
                break
            except anthropic.AuthenticationError:
                yield fail("Clé API refusée : vérifie ANTHROPIC_API_KEY.")
                break
            except anthropic.RateLimitError:
                yield fail("Limite de requêtes atteinte : réessaie dans un moment.")
                break
            except anthropic.APIStatusError as e:
                yield fail(f"Erreur de l'API Claude ({e.status_code}) : {e.message}")
                break
            except anthropic.APIConnectionError:
                yield fail("Impossible de joindre l'API Claude (connexion Internet ?).")
                break

            messages.append({"role": "assistant", "content": final.content})
            conv["updated"] = time.time()

            if final.stop_reason == "refusal":
                yield fail("Claude a refusé de répondre à cette demande.")
                break
            if final.stop_reason == "max_tokens":
                yield fail("Réponse tronquée (trop longue) : pose une question plus ciblée.")
                break
            if final.stop_reason == "pause_turn":
                continue
            tool_uses = [b for b in final.content if b.type == "tool_use"]
            if final.stop_reason != "tool_use" or not tool_uses:
                break

            results = []
            for tu in tool_uses:
                yield dict(type="tool", name=tu.name, input=tu.input)
                try:
                    res = run_tool(self.store, meta, tu.name, tu.input)
                    text = json.dumps(res, ensure_ascii=False)
                    if len(text) > 30000:
                        text = text[:30000] + "… (tronqué)"
                    results.append({"type": "tool_result", "tool_use_id": tu.id, "content": text})
                    yield dict(type="tool_result", name=tu.name, input=tu.input, summary=_summary(tu.name, res))
                except Exception as e:
                    results.append({"type": "tool_result", "tool_use_id": tu.id,
                                    "content": f"Erreur : {e}", "is_error": True})
                    yield dict(type="tool_result", name=tu.name, input=tu.input, summary=f"erreur : {e}")
            messages.append({"role": "user", "content": results})
            yield dict(type="text", text="\n\n")
        else:
            yield fail("Trop d'appels d'outils d'affilée : la réponse a été interrompue.")
        yield dict(type="done")

    def reset(self, conv_id):
        with self.lock:
            self.convs.pop(conv_id, None)


def _summary(name, res):
    if name == "detecter_activite":
        return f"{res['n_regions']} région(s) active(s), {len(res['continuous_carriers'])} porteuse(s) continue(s)"
    if res.get("mode") == "adsb":
        return f"{res['messages']} message(s) Mode S, dont {res['adsb']} ADS-B, {len(res['avions'])} avion(s)"
    if res.get("mode") == "lora":
        return f"{res['salves']} salve(s) LoRa, {res['entetes_ok']} en-tête(s) valide(s)"
    if res.get("mode") == "lte":
        return f"{sum(1 for c in res['cellules'] if c['confirmee'])} cellule(s) 4G confirmée(s)"
    if res.get("mode") == "tetra":
        return f"{len(res['relais'])} relais TETRA identifié(s), {res['nombre_de_reseaux']} réseau(x)"
    if res.get("mode") == "zigbee":
        return ", ".join(f"canal {c['canal']} : {len(c['trames'])} trame(s), {c['fcs_ok']} FCS OK" for c in res["canaux"]) or "aucun canal"
    if "groupes" in res:
        return f"{res['trames']} trame(s), {len(res['groupes'])} émetteur(s)/type(s), {len(res['reperes'])} repère(s)"
    return (f"{res['n_paquets']} paquet(s), {res['impulsions']} impulsions, unité {res['unite_us']} µs"
            + (f", déviation ±{res['fsk']['shift'] / 2e3:.1f} kHz" if res.get("fsk") else ""))
