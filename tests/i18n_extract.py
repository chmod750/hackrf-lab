"""Extraction des textes français affichés par l'interface, pour le catalogue de traduction.

Les textes sont découpés comme le navigateur les présente : un morceau par nœud de texte
(entre deux balises HTML), plus les attributs title / placeholder. Les parties variables
(``${…}`` en JS, ``{…}`` des f-strings en Python) deviennent ``{}``.

    python tests/i18n_extract.py            # textes sans traduction
    python tests/i18n_extract.py --all      # tous les textes extraits
"""
import ast
import html
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "hackrf_lab" / "static"
CATALOG = STATIC / "js" / "i18n-en.js"
# fichiers Python dont les textes arrivent dans l'interface (les outils en ligne de commande sont exclus)
PY_SKIP = {"lora_watch.py", "reference.py", "nr_tables.py", "lte_tx.py", "nr_tx.py", "gsm_tx.py", "umts_tx.py", "i18n.py"}
JS_SKIP = {"i18n.js", "i18n-en.js", "learn.js", "learn-en.js"}

ACCENTS = set("éèêëàâäîïôöûüùçœÉÈÊÀÂÎÔÛÇ«»")
FR_WORDS = set("""le la les des du de un une et ou pas sur avec pour dans au aux est sont par plus
moins aucun aucune sans entre cette ce ces qui que dont lu lue lus vue vues seul seule tous toutes
tout chaque fois tour tours recherche cellule cellules porteuse porteuses capture captures bande
bandes signal fréquence choisir choisis lancer arrêter supprimer ouvrir afficher enregistrer
analyser comparer chercher appel appels""".split())
ATTRS = ("title", "placeholder", "aria-label", "alt", "data-tip")


def norm(s):
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _english_words():
    for f in ("/usr/share/dict/words", "/usr/share/dict/british-english"):
        try:
            return {w.strip().lower() for w in open(f) if w.strip()}
        except OSError:
            pass
    return None


ENGLISH = _english_words()   # facultatif : repère aussi les mots français sans accent (« Balayage »)
# mots techniques ou noms propres qui ne sont pas dans le dictionnaire anglais
TECH = set("""hackrf portapack mayhem lora lorawan zigbee adsb ook fsk lte gsm iq dbfs ppm vga lna sib mib pci tac
eci nci plmn bsic arfcn earfcn gscn ssb coreset tdd fdd rsb snr fft wfm nfm am fm khz mhz ghz dbm hz nrz pwm crc
cs8 cu8 cs16 cf32 txt sdr rtl ism dab tnt tetra bluetooth wifi tydom delta dore x3d replay hex json api claude
anthropic arcep srsran openbts osmocom thread mqtt zigbee2mqtt rrc asn uper pycrate fcch sch bcch ccch pdcch
pdsch pbch pss sss crs dci rnti imsi tmsi vigie""".split())


def frenchish(s):
    if len(s) < 2 or not re.search(r"[A-Za-zÀ-ÿ]{2}", s):
        return False
    if re.fullmatch(r"[{}\s\W\d]*", s):
        return False
    if re.search(r"=>|\$\(|\bconst\b|\bfunction\b|\.js\b|^#|^\.|^[a-z_]+$|^/api/|^attachment;", s):
        return False
    if " " not in s and not any(c in ACCENTS for c in s) and (re.search(r"[a-z][A-Z]|[-_\d]", s) or not re.search(r"[a-z]", s)):
        return False   # identifiant (camelCase, champ ASN.1, sigle) : pas du texte
    if any(c in ACCENTS for c in s):
        return True
    words = re.findall(r"[a-zà-ÿ]+", s.lower())
    if any(w in FR_WORDS for w in words):
        return True
    if ENGLISH and re.search(r"[A-Z ]", s):   # identifiants de code (sans espace ni majuscule) écartés
        return any(len(w) >= 4 and w not in ENGLISH and w not in TECH for w in words)
    return False


def split_markup(s):
    """Morceaux de texte d'une chaîne qui peut contenir du HTML, + valeurs des attributs."""
    out = []
    for m in re.finditer(r"<[^<>]*>", s):
        for a in ATTRS:
            for v in re.findall(a + r"""\s*=\s*"([^"]*)\"""", m.group(0)) + re.findall(a + r"\s*=\s*'([^']*)'", m.group(0)):
                out.append(v)
    for piece in re.split(r"<[^<>]*>", s):
        out.append(piece)
    res = []
    markup = bool(re.search(r"<[^<>]*>", s))   # dans du HTML, un retour à la ligne n'est qu'un espace
    for p in out:
        for line in ([p] if markup else p.split("\n")):
            t = norm(line)
            if t and frenchish(t):
                res.append(t)
    return res


# ------------------------------------------------------------------ HTML
class _H(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        for k, v in attrs:
            if k in ATTRS and v and frenchish(norm(v)):
                self.out.append(norm(v))

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1

    def handle_data(self, d):
        if not self.skip and frenchish(norm(d)):
            self.out.append(norm(d))


def from_html(path):
    p = _H()
    p.feed(path.read_text())
    return p.out


# ------------------------------------------------------------------ JS
def js_strings(src):
    """Littéraux de chaîne d'un source JS ; les gabarits ont leurs ${…} remplacés par {}.
    Les gabarits imbriqués dans ${…} sont rendus à part."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "/" and src.startswith("//", i):
            i = src.find("\n", i)
            i = n if i < 0 else i
            continue
        if c == "/" and src.startswith("/*", i):
            i = src.find("*/", i) + 2
            continue
        if c in "\"'":
            j, buf = i + 1, []
            while j < n and src[j] != c:
                if src[j] == "\\":
                    buf.append({"n": "\n", "t": "\t"}.get(src[j + 1], src[j + 1]))
                    j += 2
                    continue
                if src[j] == "\n":
                    break
                buf.append(src[j])
                j += 1
            out.append("".join(buf))
            i = j + 1
            continue
        if c == "`":
            s, i = _template(src, i + 1, out)
            out.append(s)
            continue
        i += 1
    return out


def _template(src, i, out):
    buf = []
    while i < len(src):
        c = src[i]
        if c == "\\":
            buf.append({"n": "\n", "t": "\t", "`": "`", "$": "$"}.get(src[i + 1], src[i + 1]))
            i += 2
        elif c == "`":
            return "".join(buf), i + 1
        elif c == "$" and src.startswith("${", i):
            depth, j = 1, i + 2
            start = j
            while depth:
                ch = src[j]
                if ch == "`":
                    s, j = _template(src, j + 1, out)
                    out.append(s)
                    continue
                if ch in "\"'":
                    k = j + 1
                    while src[k] != ch:
                        k += 2 if src[k] == "\\" else 1
                    out.append(re.sub(r"\\(.)", r"\1", src[j + 1:k]))
                    j = k + 1
                    continue
                depth += {"{": 1, "}": -1}.get(ch, 0)
                j += 1
            buf.append("{}")
            i = j
        else:
            buf.append(c)
            i += 1
    return "".join(buf), i


def from_js(path):
    res = []
    for s in js_strings(path.read_text()):
        res += split_markup(s)
    return res


# ------------------------------------------------------------------ Python
def _flat(node):
    """Opérandes d'une chaîne d'additions."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _flat(node.left) + _flat(node.right)
    return [node]


def _text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    return None


def from_py(path):
    tree = ast.parse(path.read_text())
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skip.add(id(first.value))
        if isinstance(node, ast.JoinedStr):
            skip.update(id(v) for v in node.values)
    texts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and id(node) not in skip:
            parts = _flat(node)
            if any(_text(x) is not None for x in parts):
                for sub in ast.walk(node):
                    if isinstance(sub, ast.BinOp):
                        skip.add(id(sub))
                for x in parts:
                    if _text(x) is not None:
                        skip.add(id(x))
                texts.append("".join(_text(x) if _text(x) is not None else "{}" for x in parts))
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        t = _text(node)
        if t is not None:
            texts.append(t)
    res = []
    for s in texts:
        s = re.sub(r"%(\.\d+)?[sdfg]", "{}", s)
        res += split_markup(s)
    return res


def extract():
    found = {}
    def add(items, where):
        for t in items:
            found.setdefault(t, where)
    add(from_html(STATIC / "index.html"), "index.html")
    for p in sorted((STATIC / "js").glob("*.js")):
        if p.name not in JS_SKIP:
            add(from_js(p), p.name)
    for p in sorted((ROOT / "hackrf_lab").rglob("*.py")):
        if p.name not in PY_SKIP:
            add(from_py(p), str(p.relative_to(ROOT / "hackrf_lab")))
    return found


def load_catalog():
    txt = CATALOG.read_text()
    body = txt[txt.index("{", txt.index("window.I18N_EN")):txt.rindex("}") + 1]
    return json.loads(body)


if __name__ == "__main__":
    found = extract()
    cat = load_catalog() if CATALOG.exists() else {"en": {}, "same": []}
    known = set(cat["en"]) | set(cat["same"])
    rows = [(w, t) for t, w in found.items() if "--all" in sys.argv or t not in known]
    for w, t in sorted(rows):
        print(f"{w}\t{t}")
    print(len(rows), "texte(s)", file=sys.stderr)
