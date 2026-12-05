"""Traduction anglaise de l'interface : catalogue complet et cohérent.

Le navigateur traduit chaque texte affiché d'après hackrf_lab/static/js/i18n-en.js (voir i18n.js).
`translate` reproduit ici sa recherche (texte exact, puis gabarit à parties variables, puis
morceaux séparés par « · » ou « ; ») pour vérifier des textes réels du serveur.
"""
import re

import pytest

from i18n_extract import STATIC as ROOT_STATIC, extract, load_catalog

CAT = load_catalog()
EN, SAME = CAT["en"], set(CAT["same"])


def _templates():
    out = []
    for fr, en in EN.items():
        if "{}" in fr:
            lits = fr.split("{}")
            if re.search(r"[A-Za-zÀ-ÿ]{2}", "".join(lits)):
                rx = re.compile("^" + "(.*?)".join(re.escape(x) for x in lits) + "$", re.S)
                out.append((len("".join(lits)), rx, en))
    return sorted(out, key=lambda t: -t[0])


TPL = _templates()


def translate(s, depth=0):
    body = re.sub(r"\s+", " ", s).strip()
    if depth > 4 or not re.search(r"[A-Za-zÀ-ÿ]", body):
        return body
    if body in EN:
        return EN[body]
    for _, rx, en in TPL:
        m = rx.match(body)
        if m:
            groups = iter(m.groups())
            return re.sub(r"\{(\d*)\}", lambda k: re.sub(r"(\d),(\d)", r"\1.\2", translate(next(groups), depth + 1)), en)
    parts = re.split(r"( · | ; | — )", body)
    if len(parts) > 1:
        return "".join(p if i % 2 else translate(p, depth + 1) for i, p in enumerate(parts))
    return body


def test_catalogue_couvre_tous_les_textes():
    """Chaque texte français de l'interface et du serveur a sa traduction (ou est marqué identique)."""
    missing = sorted(t for t in extract() if t not in EN and t not in SAME)
    assert not missing, f"{len(missing)} texte(s) sans traduction (python tests/i18n_extract.py) : {missing[:10]}"


def test_parties_variables_conservees():
    for fr, en in EN.items():
        n = fr.count("{}")
        idx = re.findall(r"\{(\d+)\}", en)
        if idx:
            # une partie peut manquer si c'est la marque du pluriel (« recherche{} » → « search(es) »)
            plural = {i for i, part in enumerate(fr.split("{}")[:-1]) if re.search(r"[a-zé]$", part)}
            got = set(int(i) for i in idx)
            assert got <= set(range(n)) and set(range(n)) - got <= plural, fr
        else:
            assert en.count("{}") == n, fr


def test_traductions_sans_francais():
    """Les traductions ne gardent pas de mots français courants (oubli de traduction)."""
    fr_words = re.compile(r"\b(les|des|une|avec|pour|dans|sur|pas|est|sont|cette|aucun|aucune)\b")
    allowed = ("Arcep", "Réunion", "Tydom", "Delta Dore", "FR-Alert")
    bad = [en for en in EN.values() if fr_words.search(en) and not any(a in en for a in allowed)]
    assert not bad, bad[:5]


@pytest.mark.parametrize("fr,en", [
    ("Cellule jamais vue dans les 5 recherches précédentes, et reçue fort.",
     "Cell never seen in the 5 previous searches, and received strongly."),
    ("Horloge décalée de +0,14 ppm par rapport aux autres cellules (au-delà des ±0,05 ppm d'une station de base ; pas de contre-vérification).",
     "Clock offset by +0.14 ppm relative to the other cells (beyond a base station's ±0.05 ppm; no cross-check)."),
    ("Inventaire terminé en 18,8 s : 48 bande(s) active(s).", "Survey finished in 18.8 s: 48 active band(s)."),
    ("reçue, RSB 12,5 dB · priorité 5", "received, SNR 12.5 dB · priority 5"),
    ("fort", "strong"),
])
def test_textes_du_serveur(fr, en):
    assert translate(fr) == en


def test_guide_anglais_meme_structure():
    """Le guide « Apprendre » anglais suit le français : mêmes sections, mêmes listes, mêmes liens."""
    js = ROOT_STATIC / "js"
    fr = (js / "learn.js").read_text(encoding="utf-8")
    fr = fr[fr.index("`") + 1:fr.index("`;")]
    en = (js / "learn-en.js").read_text(encoding="utf-8")
    en = en[en.index("`") + 1:en.rindex("`;")]
    for tag in ("<h2>", "<h3>", "<li>", "<tr>", "<ol>", "<ul>", "<table>", 'class="callout"', "<a "):
        assert fr.count(tag) == en.count(tag), tag
    assert re.findall(r'href="([^"]+)"', fr) == re.findall(r'href="([^"]+)"', en)
