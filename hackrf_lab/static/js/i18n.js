"use strict";
// ------------------------------------------------------------------ langue de l'interface
// Le texte source est en français. En anglais, chaque texte affiché (HTML de la page, textes
// produits par le code ou envoyés par le serveur) est cherché dans le catalogue i18n-en.js :
// d'abord tel quel, puis comme gabarit dont les {} sont des parties variables (elles-mêmes
// traduites si besoin). Un MutationObserver traduit ce qui est ajouté ou modifié dans la page ;
// L() sert aux textes qui ne passent pas par la page (confirmations, notifications).
const I18N = (() => {
  const saved = localStorage.getItem("lang");
  const lang = saved === "fr" || saved === "en" ? saved : ((navigator.language || "fr").toLowerCase().startsWith("fr") ? "fr" : "en");
  const cat = (window.I18N_EN && window.I18N_EN.en) || {};
  const exact = new Map(), index = new Map(), loose = [], cache = new Map(), outs = new Set(), missing = new Set();
  const esc = (s) => s.replace(/[.*+?^$()|[\]\\]/g, "\\$&");
  const words = (s) => (s.toLowerCase().match(/[a-zà-ÿœ]{4,}/g) || []);

  // parties variables collées (« {}{} ») : une seule partie, si l'anglais les garde collées pareil
  const runs = (x) => (x.match(/(\{\})+/g) || []).map((r) => r.length).join();
  const variants = (fr, en) => {
    const out = [[fr, en]];
    if (/\{\d/.test(en)) return out;
    const a = /^\{\} /, z = /\s*(\{\})+$/;
    if (a.test(fr) && a.test(en)) out.push([fr.replace(a, ""), en.replace(a, "")]);
    for (const [f, e] of out.slice()) if (z.test(f) && z.test(e) && f.replace(z, "").includes("{}") === e.replace(z, "").includes("{}")) out.push([f.replace(z, "").trim(), e.replace(z, "").trim()]);
    return out;
  };
  for (const [fr0, en0] of Object.entries(cat)) {
    if (!fr0.includes("{}")) { exact.set(fr0, en0); continue; }
    for (let [fr, en] of variants(fr0, en0)) {
    if (!fr.includes("{}")) { if (fr.length >= 8 && !exact.has(fr)) exact.set(fr, en); continue; }
    if (fr.includes("{}{}") && !/\{\d/.test(en) && runs(fr) === runs(en)) { fr = fr.replace(/(\{\})+/g, "{}"); en = en.replace(/(\{\})+/g, "{}"); }
    const lits = fr.split("{}");
    if (!/[A-Za-zÀ-ÿ]{2}/.test(lits.join(""))) continue;   // gabarit sans mot : trop vague
    const tpl = { re: new RegExp("^" + lits.map(esc).join("([\\s\\S]*?)") + "$"), en, size: lits.join("").length, dot: fr.includes(" · ") };
    // mot d'index : jamais un mot collé à une partie variable (« recherche{} » s'affiche « recherches »)
    const L_ = /[A-Za-zÀ-ÿœ]+/.source;
    const whole = lits.map((seg, i) => seg.replace(i > 0 ? new RegExp("^" + L_) : /$^/, "").replace(i < lits.length - 1 ? new RegExp(L_ + "$") : /$^/, ""));
    const w = words(whole.join(" ")).sort((a, b) => b.length - a.length)[0];
    if (w) (index.get(w) || index.set(w, []).get(w)).push(tpl); else loose.push(tpl);
    }
  }
  for (const l of index.values()) l.sort((a, b) => b.size - a.size);
  // Le code coupe souvent une phrase autour d'une balise (<b>…</b>) : chaque segment fixe d'un
  // gabarit sert aussi d'entrée (« Certitude : {} · survole… » donne « · survole… »), si
  // l'anglais a les mêmes parties variables dans le même ordre.
  const clean = (x) => x.replace(/\s+/g, " ").trim();
  for (const [fr, en] of Object.entries(cat)) {
    const sep = /^[;,:·—] /;
    if (sep.test(fr) && !fr.includes("{}")) { const k = clean(fr.slice(2)); if (k && !exact.has(k)) exact.set(k, clean(en.replace(sep, ""))); }
    if (!fr.includes("{}") || /\{\d/.test(en) || en.split("{}").length !== fr.split("{}").length) continue;
    const fs = fr.split("{}"), es = en.split("{}");
    fs.forEach((seg, i) => {
      const k = clean(seg);
      if (k.length >= 8 && /[A-Za-zÀ-ÿ]{4}/.test(k) && !exact.has(k)) exact.set(k, clean(es[i]));
      const k2 = clean(seg.replace(sep, ""));
      if (k2 !== k && k2.length >= 8 && /[A-Za-zÀ-ÿ]{4}/.test(k2) && !exact.has(k2)) exact.set(k2, clean(es[i].replace(sep, "")));
    });
  }

  function fill(en, groups, depth) {
    let i = 0;
    return en.replace(/\{(\d*)\}/g, (_, k) => core(groups[k === "" ? i++ : +k] ?? "", depth + 1));
  }
  function match(t, body) {
    const g = t.re.exec(body);
    if (!g) return null;
    const v = g.slice(1);
    return !t.dot && v.some((x) => x.includes(" · ")) ? null : v;
  }
  // dernier groupe entre parenthèses (imbrications comprises) : [tête, « (…) »] ou null
  function lastParen(b) {
    if (!b.endsWith(")")) return null;
    let d = 0;
    for (let i = b.length - 1; i >= 0; i--) {
      if (b[i] === ")") d++;
      else if (b[i] === "(" && --d === 0) return i > 0 ? [b.slice(0, i), b.slice(i)] : null;
    }
    return null;
  }
  const FR = /[éèêàùçâîôû«»]|\b(le|la|les|de|des|du|une|et|pour|avec|dans|sur|pas|par|aucun|aucune)\b/g;
  const french = (x) => (x.match(FR) || []).length;
  // essaie de traduire des morceaux ; null si aucun n'a changé
  function pieces(parts, depth) {
    const out = parts.map((p, i) => (i % 2 ? p.replace(" ; ", "; ") : core(p, depth + 1)));
    return out.some((p, i) => p !== parts[i]) ? out.join("") : null;
  }
  function core(s, depth = 0) {
    if (!s || depth > 5) return s;
    const m = /^(\s*)([\s\S]*?)(\s*)$/.exec(s);
    const body = m[2].replace(/[^\S\u202f]+/g, " ");   // espace fine gardée : milliers (fmtInt)
    if (!body || !/[A-Za-zÀ-ÿ]/.test(body)) return s;
    let r = exact.get(body);
    if (r == null) {
      // tous les gabarits des mots du texte, du plus précis (le plus de texte fixe) au plus vague
      const cand = new Set();
      for (const w of new Set(words(body))) for (const t of index.get(w) || []) cand.add(t);
      for (const t of [...cand].sort((a, b) => b.size - a.size)) {
        const g = match(t, body);
        if (g) { r = fill(t.en, g, depth); break; }
      }
      if (r == null) for (const t of loose) { const g = match(t, body); if (g) { r = fill(t.en, g, depth); break; } }
    }
    // texte sur plusieurs lignes (confirmations, infobulles) : ligne par ligne
    if (r == null && /\n/.test(m[2])) r = pieces(m[2].split(/(\n+)/), depth);
    // morceaux joints par le code (« a · b », « a ; b », « a — b »)
    if (r == null) { const p = body.split(/( · | ; | — )/); if (p.length > 1) r = pieces(p, depth); }
    // plusieurs phrases : chacune à part (avant les virgules, qui couperaient une phrase en morceaux mal traduits)
    if (r == null) {
      const p = body.split(/(?<=[.!?…]) (?=[A-ZÀ-Ý«])/);
      if (p.length > 1) {
        // le plus long groupe de phrases qui se traduit (un gabarit peut couvrir deux phrases)
        const out = [];
        for (let i = 0; i < p.length;) {
          let j = p.length, t = null;
          for (; j > i; j--) { const x = p.slice(i, j).join(" "); if (j - i < p.length) { t = core(x, depth + 1); if (t !== x) break; } t = null; }
          if (t == null) { out.push(p[i]); i++; } else { out.push(t); i = j; }
        }
        const t = out.join(" ");
        if (t !== body) r = t;
      }
    }
    // identifiant hexadécimal en tête (« 0x0402 Température », « be f0 = commande… », « 97 78 : proche de… »)
    if (r == null) {
      const p = /^((?:0x[0-9A-Fa-f]+|[0-9a-f]{2}(?: [0-9a-f]{2})+)(?: [=:])? )([\s\S]*[A-Za-zÀ-ÿ][\s\S]*)$/.exec(body);
      if (p) { const t = core(p[2], depth + 1); if (t !== p[2]) r = p[1] + t; }
    }
    // symboles en tête (« — », « · », « : », pictogramme) : le reste à part
    if (r == null) {
      const p = /^([^A-Za-zÀ-ÿ0-9«(]+)([\s\S]+)$/.exec(body);
      if (p) { const t = core(p[2], depth + 1); if (t !== p[2]) r = p[1].replace(/^ ?: ?$/, ": ").replace(/ :\s*$/, ": ") + t; }
    }
    // énumération (« a (x, y), b ») : coupe aux virgules hors parenthèses, chaque morceau garde la sienne
    if (r == null && /, /.test(body)) {
      const p = []; let d = 0, st = 0;
      for (let i = 0; i < body.length; i++) {
        const c = body[i];
        if (c === "(") d++; else if (c === ")") d--;
        else if (c === "," && d === 0 && body[i + 1] === " " && i > st) { p.push(body.slice(st, i)); st = i; }
      }
      p.push(body.slice(st));
      if (p.length > 1) { const t = p.map((x) => core(x, depth + 1)); if (t.some((x, i) => x !== p[i])) r = t.join(""); }
    }
    // « (…) » entier, ou terminé par « (…) »
    if (r == null && /^\(.*\)$/.test(body) && lastParen(" " + body)) { const t = core(body.slice(1, -1), depth + 1); if (t !== body.slice(1, -1)) r = "(" + t + ")"; }
    if (r == null) { const p = lastParen(body); if (p) { const h = core(p[0], depth + 1), q = core(p[1], depth + 1); if (h !== p[0] || q !== p[1]) r = h.replace(/\s+$/, "") + " " + q; } }
    // valeur chiffrée en tête (« 775,5 MHz opérateur non lu », « 15 trames »)
    if (r == null) { const p = /^([-+−]?\d[\d.,]*(?:\s?(?:[kMG]Hz|dBm?|ppm|ms|s|%|o))?\s+)([^\d\s][\s\S]*)$/.exec(body); if (p) { const t = core(p[2], depth + 1); if (t !== p[2]) r = p[1] + t; } }
    // « a → b » (« Rapport d'attributs → Température = 21,34 °C ») : après les virgules, qui gardent « appareil → contrôleur »
    if (r == null) { const p = body.split(/( → )/); if (p.length > 1) r = pieces(p, depth); }
    // « libellé : valeur »
    if (r == null && body.includes(" : ")) {
      let best = null, score = french(body);
      for (let i = body.indexOf(" : "); i >= 0; i = body.indexOf(" : ", i + 1)) {
        const t = core(body.slice(0, i), depth + 1) + ": " + core(body.slice(i + 3), depth + 1), sc = french(t);
        if (sc < score) { best = t; score = sc; }
      }
      r = best;
    }
    // « libellé = valeur » (champs décodés : « Température = 21,34 °C »)
    if (r == null && body.includes(" = ")) {
      const i = body.indexOf(" = "), a = core(body.slice(0, i), depth + 1), b = core(body.slice(i + 3), depth + 1);
      if (a !== body.slice(0, i) || b !== body.slice(i + 3)) r = a + " = " + b;
    }
    // nombre en fin de texte (« non confirmée ×1 », « chiffré 38 % »)
    if (r == null) { const p = /^(.*?[A-Za-zÀ-ÿ)])(\s*[×x]?[-+]?\d[\d\s.,%/]*)$/.exec(body); if (p) { const t = core(p[1], depth + 1); if (t !== p[1]) r = t + p[2]; } }
    if (r == null) {
      // ponctuation finale à la française (« Note : », « Fini. »)
      const p = /^([\s\S]*?)(\s?[:.!?…·;,])$/.exec(body);
      if (p && p[1]) { const t = core(p[1], depth + 1); if (t !== p[1]) r = t + (/[·]/.test(p[2]) ? " ·" : p[2].trim()); }
    }
    if (r == null) {
      if (depth === 0 && french(body) && !/^[0-9a-f ]+$/i.test(body)) missing.add(body);
      return s;
    }
    return m[1] + r + m[3];
  }
  function tr(s) {
    if (lang === "fr" || typeof s !== "string") return s;
    if (outs.has(s)) return s;   // notre propre traduction, revue par l'observateur
    let r = cache.get(s);
    if (r === undefined) {
      if (cache.size > 20000) { cache.clear(); outs.clear(); }
      r = core(s);
      // virgule décimale → point ; pas d'espace avant « ; » ni « : » en anglais
      // pas d'espace avant « ; » ni « : » en anglais (aussi en début de nœud : « <b>X</b> : y ») ;
      // virgule décimale → point
      r = r.replace(/(\S|^) ([;:])(?=\s|$)/g, "$1$2").replace(/(\d),(\d)/g, "$1.$2").replace(/(\d)[\u202f\u00a0](?=\d{3}(?!\d))/g, "$1,");
      cache.set(s, r);
      outs.add(r);
    }
    return r;
  }

  const ATTRS = ["title", "placeholder", "aria-label", "alt"];
  const SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "CANVAS", "CODE", "PRE"]);
  const skipped = (el) => !el || SKIP.has(el.nodeName) || (el.closest && el.closest("[data-i18n-skip],[contenteditable]"));
  function text(n) {
    const v = n.nodeValue;
    if (!v || !/[A-Za-zÀ-ÿ]/.test(v) || skipped(n.parentElement)) return;
    const r = tr(v);
    if (r === v) return;
    const p = n.parentElement;
    // une option sans value prend son texte pour valeur : on garde le texte français
    if (p && p.nodeName === "OPTION" && !p.hasAttribute("value")) p.setAttribute("value", v.trim());
    n.nodeValue = r;
  }
  function attrs(el) {
    for (const a of ATTRS) {
      const v = el.getAttribute(a);
      if (v && /[A-Za-zÀ-ÿ]/.test(v)) { const r = tr(v); if (r !== v) el.setAttribute(a, r); }
    }
  }
  function walk(root) {
    if (root.nodeType === 3) return text(root);
    if (root.nodeType !== 1 || skipped(root)) return;
    attrs(root);
    const it = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: (n) => (n.nodeType === 1 && skipped(n) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    for (let n = it.nextNode(); n; n = it.nextNode()) n.nodeType === 3 ? text(n) : attrs(n);
  }
  function start() {
    document.documentElement.lang = lang;
    const sel = document.getElementById("lang-sel");
    if (sel) {
      sel.value = lang;
      sel.onchange = () => { localStorage.setItem("lang", sel.value); location.reload(); };
    }
    if (lang === "fr") return;
    document.title = tr(document.title);
    walk(document.body);
    new MutationObserver((ms) => {
      for (const m of ms) {
        if (m.type === "characterData") text(m.target);
        else if (m.type === "attributes") { if (!skipped(m.target)) attrs(m.target); }
        else m.addedNodes.forEach(walk);
      }
    }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  }
  // diagnostic (console) : gabarits candidats pour un texte
  const why = (s) => words(s).flatMap((w) => (index.get(w) || []).map((t) => [w, t.re.source.slice(0, 80), !!t.re.exec(s)]));
  return { lang, tr, start, missing, why, locale: lang === "en" ? "en-GB" : "fr-FR", dec: lang === "en" ? "." : "," };
})();
const L = I18N.tr;
I18N.start();   // traduction explicite (confirmations, notifications)
