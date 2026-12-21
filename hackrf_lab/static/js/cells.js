"use strict";
// Onglet « Antennes relais » : recherche des cellules 4G, et tableau des cellules (aussi utilisé par l'analyse des captures).
const Cells = {
  BANDS: [
    ["B28", "700 MHz", "758–788", 773e6], ["B20", "800 MHz", "791–821", 806e6], ["B8", "900 MHz", "925–960", 942e6],
    ["B3", "1800 MHz", "1805–1880", 1842e6], ["B1", "2100 MHz", "2110–2170", 2140e6], ["B7", "2600 MHz", "2620–2690", 2655e6],
    ["n78", "5G 3,5 GHz", "3400–3800", 3600e6],
  ],
  running: false,
  cur: null,
  opFilter: "",
  UNKNOWN: "opérateur non lu",
  opOf(c) {
    if (c.operator) return c.operator;
    const p = ((c.sib1 || {}).plmn || [])[0];
    return p ? p.operator || `${p.mcc}-${p.mnc}` : this.UNKNOWN;
  },
  setOp(op) { this.opFilter = op; if (this.cur) this.render(this.cur); },

  init() {
    $("#cl-bands").innerHTML = this.BANDS.map(([t, n, r]) =>
      `<label class="check"><input type="checkbox" data-band="${t}" checked> <b>${n}</b> <span class="hint">${t} · ${r}</span> <span class="cl-ant" data-band="${t}"></span></label>`).join("");
    $$("#cl-bands input").forEach((c) => (c.onchange = () => this.updAnt()));
    WS.on("antenna", () => this.updAnt());
    $("#cl-cmp").onchange = () => this.show($("#cl-list").value);
    this.updAnt();
    $("#cl-all").onclick = () => { $$("#cl-bands input").forEach((c) => (c.checked = true)); this.updAnt(); };
    $("#cl-none").onclick = () => { $$("#cl-bands input").forEach((c) => (c.checked = false)); this.updAnt(); };
    for (const k of ["lna", "vga", "gain"]) $(`#cl-${k}`).oninput = (e) => ($(`#cl-${k}-v`).textContent = e.target.value + " dB");
    $("#cl-sec").oninput = (e) => ($("#cl-sec-v").textContent = (+e.target.value).toFixed(2).replace(".", I18N.dec) + " s");
    $("#cl-start").onclick = () => this.start();
    $("#cl-stop").onclick = () => this.stop();
    $("#cl-list").onchange = () => this.show($("#cl-list").value);
    $("#cl-unconf").onchange = () => this.cur && this.render(this.cur);
    $("#cl-op").onchange = (e) => this.setOp(e.target.value);
    $("#cl-del").onclick = () => this.del();
    WS.on("cells", (m) => this.onProgress(m));
    WS.on("cells_done", (m) => this.onDone(m));
    WS.on("cells_error", (m) => { toast("Antennes relais : " + m.error, true); this.markStopped(); });
    WS.on("tab", (t) => t === "cells" && this.load());
    this.load();
    Veille.init();
    Garde.init();
  },
  // Conseil d'antenne par bande, et bilan pour les bandes cochées
  updAnt() {
    const ant = Antennas.cur(), bad = [];
    for (const [t, n, , f] of this.BANDS) {
      const a = Antennas.advise(f, ant, { short: true });
      const el = $(`.cl-ant[data-band="${t}"]`);
      el.innerHTML = ant ? (a.ok ? '<span class="ok" title="antenne branchée adaptée">✓</span>'
        : `<span class="warnc" title="montage conseillé : ${Antennas.bestSetups(f).replace(/<[^>]+>/g, "")}">⚠ ${a.best.map((x) => Antennas.label(x)).join(" / ")}</span>`)
        : `<span class="hint">→ ${a.best.map((x) => Antennas.label(x)).join(" / ")}</span>`;
      if (ant && !a.ok && $(`#cl-bands input[data-band="${t}"]`).checked) bad.push(n);
    }
    const box = $("#cl-ant-hint");
    if (!ant) box.innerHTML = "📡 Indique le montage branché (en haut à droite) : l'outil le note avec la recherche et te prévient s'il ne convient pas.";
    else if (!bad.length) box.innerHTML = `📡 <span class="ok">${Antennas.setupLabel(ant, Antennas.fmFilter())} : adapté à toutes les bandes cochées.</span>`;
    else box.innerHTML = `⚠️ Avec l'<b>${Antennas.label(ant)}</b>, ${bad.join(", ")} ${bad.length > 1 ? "seront mal reçues" : "sera mal reçue"}.
      Pour une recherche complète, l'<b>antenne 4G LTE</b> est la meilleure, sans filtre FM : elle trouve le plus de cellules (17, contre 15 et 16 avec l'ANT500 et le dipôle), vaut l'ANT500 sous 1 GHz et la dépasse au-dessus ; le filtre a coûté des cellules à chaque antenne (mesuré le 06/12).`;
    return bad;
  },
  async start() {
    const bands = $$("#cl-bands input").filter((c) => c.checked).map((c) => c.dataset.band);
    if (!bands.length) return toast("Choisis au moins une bande.", true);
    const bad = this.updAnt();
    if (bad.length && !confirm(L(`Le montage branché (${Antennas.setupLabel(Antennas.cur(), Antennas.fmFilter())}) est mal adapté à ${bad.join(", ")}. Chercher quand même ?`))) return;
    if (Sweep.running) await Sweep.stop();
    const body = { bands, lna: +$("#cl-lna").value, vga: +$("#cl-vga").value, amp: $("#cl-amp").checked, gain: +$("#cl-gain").value,
      seconds: +$("#cl-sec").value, keep: $("#cl-keep").checked, note: $("#cl-note").value, si: $("#cl-si").checked, targeted: $("#cl-tgt").checked,
      umts: $("#cl-umts").checked, uplink: $("#cl-ul").checked,
      antenna: Antennas.cur() ? Antennas.byId(Antennas.cur()).name : "",
      rf_filter: Antennas.fmFilter() ? "coupe-bande FM 88–108 MHz" : "" };
    await api("/api/cells/start", { method: "POST", body });
    Live.onStatus({ mode: null, params: Live.p });
    this.markRunning();
    this.onProgress({ step: 0, steps: 1, message: "démarrage…" });
  },
  async stop() { await api("/api/cells/stop", { method: "POST" }); this.markStopped(); },
  markRunning() {
    this.running = true; setPill("cells");
    $("#cl-start").disabled = true; $("#cl-stop").disabled = false; $("#cl-progress").hidden = false;
  },
  markStopped() {
    this.running = false; setPill(null);
    $("#cl-start").disabled = false; $("#cl-stop").disabled = true; $("#cl-progress").hidden = true;
  },
  onProgress(m) {
    if (!this.running) this.markRunning();
    const pct = m.steps ? Math.min(100, (100 * m.step) / m.steps) : 0;
    $("#cl-bar").style.width = pct + "%";
    $("#cl-msg").textContent = `${m.message || ""}${m.n_cells != null ? ` — ${m.n_cells} cellule(s) vue(s)` : ""}`;
  },
  async onDone(m) {
    this.markStopped();
    toast(`Recherche terminée en ${m.duration_s} s.`);
    await this.load(m.id);
  },
  async load(select) {
    const list = await api("/api/cells").catch(() => []);
    const el = $("#cl-list"), keep = select || el.value;
    const opts = list.map((x) =>
      `<option value="${x.id}">${new Date(x.created * 1000).toLocaleString(I18N.locale, { dateStyle: "short", timeStyle: "short" })} · ${x.n_cells} cellule(s)${x.antenna ? " · " + cellsEsc(x.antenna) : ""}${x.operators.length ? " · " + x.operators.map(cellsEsc).join(", ") : ""}${x.note ? " · " + cellsEsc(x.note) : ""}</option>`).join("");
    el.innerHTML = '<option value="">—</option>' + opts;
    const cmp = $("#cl-cmp"), keepCmp = cmp.value;
    cmp.innerHTML = '<option value="">—</option>' + opts;
    cmp.value = list.some((x) => x.id === keepCmp) ? keepCmp : "";
    el.value = keep && list.some((x) => x.id === keep) ? keep : (list[0] ? list[0].id : "");
    if (el.value && (!this.cur || this.cur.id !== el.value)) this.show(el.value);
  },
  async show(id) {
    if (!id) return;
    const cmp = $("#cl-cmp").value;
    this.cur = await api(`/api/cells/${id}${cmp && cmp !== id ? "?compare_to=" + cmp : ""}`);
    this.render(this.cur);
  },
  async del() {
    const id = $("#cl-list").value;
    if (!id || !confirm(L("Supprimer cette recherche ?"))) return;
    await api(`/api/cells/${id}`, { method: "DELETE" });
    this.cur = null;
    $("#cl-out").innerHTML = '<div class="hint">Recherche supprimée.</div>';
    this.load();
  },
  render(d) {
    const showAll = $("#cl-unconf").checked;
    // filtre par opérateur : opérateurs des cellules affichées ; la sélection est gardée si l'opérateur est là
    const shown = showAll ? d.cells : d.cells.filter((c) => c.confirmed);
    const nrOps = (d.nr_ssb || []).concat(d.nr_low || [], d.nbiot || []).filter((e) => e.operator).map((e) => e.operator)
      .concat(((d.umts || {}).carriers || []).flatMap((c) => (c.cells || []).map((x) => x.operator).filter(Boolean)));
    const opsHere = [...new Set(shown.map((c) => this.opOf(c)).concat(nrOps))].sort((a, b) => (a === this.UNKNOWN) - (b === this.UNKNOWN) || a.localeCompare(b));
    if (this.opFilter && !opsHere.includes(this.opFilter)) this.opFilter = "";
    const sel = $("#cl-op");
    sel.innerHTML = '<option value="">Tous</option>' + opsHere.map((o) => `<option value="${cellsEsc(o)}">${cellsEsc(o)} (${shown.filter((c) => this.opOf(c) === o).length}${nrOps.includes(o) ? " + autres" : ""})</option>`).join("");
    sel.value = this.opFilter;
    const F = this.opFilter, keep = (c) => !F || this.opOf(c) === F;
    const conf = d.cells.filter((c) => c.confirmed && keep(c)), unconf = d.cells.filter((c) => !c.confirmed && keep(c));
    let h = `<h3>📶 Recherche du ${new Date(d.created * 1000).toLocaleString(I18N.locale)}${d.note ? " — " + cellsEsc(d.note) : ""}</h3>
      <span class="pill">${d.params.bands.join(" · ")}</span><span class="pill">${d.captures.length} capture(s) en ${d.duration_s} s</span>
      <span class="pill"><b>${conf.length} cellule(s)</b> confirmée(s)</span>
      ${d.ppm != null ? `<span class="pill" title="Écart mesuré entre la fréquence reçue et le raster exact (100 kHz) des antennes, précises à 0,05 ppm : c'est l'erreur d'horloge de ta radio.">horloge de la radio : ${d.ppm > 0 ? "+" : ""}${frNum(d.ppm)} ppm${d.calibration_saved ? " · retenue comme correction" : ""}</span>` : ""}
      ${d.params.antenna ? `<span class="pill">📡 ${cellsEsc(d.params.antenna)}${d.params.rf_filter ? " + " + cellsEsc(d.params.rf_filter) : ""}</span>` : ""}
      ${d.stopped ? '<span class="pill warnc">arrêtée avant la fin</span>' : ""}
      ${d.clock ? `<span class="pill" title="Horloge mesurée finement sur le CRS de chaque cellule (${d.clock.n} mesures) : la courbe commune est la dérive de la radio ; les vraies stations de base s'en écartent de moins de 0,05 ppm.">dérive de la radio ${String(d.clock.start_ppm).replace(".", I18N.dec)} → ${String(d.clock.end_ppm).replace(".", I18N.dec)} ppm en ${Math.round(d.clock.span_s)} s · dispersion ±${String(d.clock.scatter_ppm).replace(".", I18N.dec)} ppm</span>` : ""}`;
    if (F) h += `<span class="pill">filtre : <b>${cellsEsc(F)}</b> <button class="cl-op-clear" title="Retirer le filtre">✕</button></span>`;
    h += this.vigieHtml(d);
    if (d.comparison) h += this.compareHtml(d);
    const ops = Object.entries(d.summary || {}).filter(([op]) => !F || op === F);
    if (ops.length) h += `<div class="cl-ops">${ops.map(([op, v]) => `<div class="cl-op${F === op ? " cl-op-on" : ""}" data-op="${cellsEsc(op)}" title="${F === op ? "Retirer le filtre" : "Ne montrer que " + cellsEsc(op)}"><b>${cellsEsc(op)}</b>${(v.plmns || []).length ? ` <span class="tag" title="PLMN = MCC (pays) - MNC (réseau)">${v.plmns.map(cellsEsc).join(" · ")}</span>` : ""}<br>
      <span class="hint">${v.cells ? `${v.cells} cellule(s) 4G · ${v.carriers.map((f) => frNum(f, 1)).join(" · ")} MHz · ${v.bands.join(", ")}` : "aucune cellule 4G lue"}${(v.nr_ssb || []).length ? ` · 5G : ${v.nr_ssb.length} SSB` : ""}${(v.nr_low || []).length ? ` · 5G sous 3 GHz : ${v.nr_low.length}` : ""}${(v.umts || []).length ? ` · 3G : ${v.umts.length} porteuse(s)` : ""}${(v.nbiot || []).length ? ` · NB-IoT : ${v.nbiot.length}` : ""}</span></div>`).join("")}</div>`;
    h += this.overviewHtml(d, conf);
    h += this.sitesHtml(d);
    h += this.announcedHtml(d);
    // détail par génération (2G, 3G, 4G, 5G), puis objets connectés et synchronisation ; les sections ajoutées
    // depuis la recherche 4G sont repliées (la vue d'ensemble les résume), leur état est gardé d'un rendu à l'autre
    h += this.fold("gsm", this.gsmHtml(d), true);
    h += this.fold("umts", this.umtsHtml(d));
    const lteRows = showAll ? conf.concat(unconf) : conf;
    if (lteRows.length || unconf.length) {
      h += `<details class="cl-overview cl-lte"${this.lteOpen ? " open" : ""}><summary><b>📶 4G : détail par cellule</b> <span class="hint">: ${conf.length} cellule(s) — largeur, antennes, station, signal, SIB lus ; 🔍 pour le SIB1 complet</span></summary>`;
      h += this.table(lteRows, { capture: true, vigie: d.vigie });
      if (!showAll && unconf.length) h += `<p class="hint">${unconf.length} détection(s) de synchronisation sans MIB lisible (cellule trop faible ou fausse alarme) : coche « Montrer aussi les détections non confirmées ».</p>`;
      h += this.help() + "</details>";
    }
    h += this.fold("nr", this.nrHtml(d), true);
    h += this.fold("nr_low", this.nrLowHtml(d));
    h += this.fold("iot", this.nbiotHtml(d));
    h += this.fold("sync", this.syncHtml(d));
    $("#cl-out").innerHTML = h;
    $$(".cl-sec[data-sec]", $("#cl-out")).forEach((el) => (el.ontoggle = () => (this.secOpen[el.dataset.sec] = el.open)));
    if (typeof Garde !== "undefined") Garde.flag();
    this.bind($("#cl-out"));
    const lte = $(".cl-lte", $("#cl-out"));
    if (lte) lte.ontoggle = () => (this.lteOpen = lte.open);
    $$(".cl-op[data-op]", $("#cl-out")).forEach((el) => (el.onclick = () => this.setOp(this.opFilter === el.dataset.op ? "" : el.dataset.op)));
    const clr = $(".cl-op-clear", $("#cl-out"));
    if (clr) clr.onclick = () => this.setOp("");
  },
  // Section repliable : le titre <h3> de tête devient le résumé d'un <details> (ouvert par défaut si open)
  secOpen: {},
  fold(key, html, open = false) {
    if (!html) return "";
    const m = html.match(/^\s*<h3[^>]*>([\s\S]*?)<\/h3>/);
    if (!m) return html;
    const isOpen = this.secOpen[key] ?? open, t = m[1], i = t.indexOf("<span");
    const title = i >= 0 ? `<b>${t.slice(0, i).trim()}</b> ${t.slice(i)}` : `<b>${t}</b>`;
    return `<details class="cl-overview cl-sec" data-sec="${key}"${isOpen ? " open" : ""}><summary>${title}</summary>${html.slice(m[0].length)}</details>`;
  },
  // Vue d'ensemble : une ligne par cellule, de la 2G à la 5G et NB-IoT, dans le même format (détails dans les sections suivantes)
  // Charge d'une cellule 4G : part des RB occupés (énergie seulement), mesure au meilleur RSB
  loadOf(c) {
    const ms = c.load || [], key = (m) => [m.snr_db ?? -99, parseInt(String(m.rb_used || "0/1"), 10), m.subframes || 0];
    const better = (m, a) => { const x = key(m), y = key(a), i = x.findIndex((v, k) => v !== y[k]); return i >= 0 && x[i] > y[i]; };
    return ms.length ? ms.reduce((a, m) => (better(m, a) ? m : a)) : null;
  },
  loadHtml(c, full) {
    const m = this.loadOf(c), fr = (v) => String(v).replace(".", I18N.dec);
    if (!m) return `<span class="hint" title="Non mesurée : aucune capture ne contenait toute la porteuse, ou signal trop faible">—</span>`;
    const weak = (m.snr_db ?? 99) < LOAD_WEAK_DB || m.foreign;
    const tip = `Part des blocs de ressources (RB) du canal de données qui portent du signal, sur ${m.subframes} sous-trames (${m.subframes} ms), ${m.rb_used} RB exploitables. Énergie seulement : aucun téléphone n'est distingué.`
      + (m.foreign ? " L'énergie mesurée dépasse ce que la cellule peut émettre seule : des voisines sur la même porteuse s'y ajoutent, la valeur est un majorant."
        : weak ? " Signal faible : les cellules voisines sur la même porteuse ajoutent leur énergie, la valeur est un majorant." : "");
    const v = `<span title="${tip}">${weak ? "≤ " : ""}${fr(Math.round(m.load_pct))} %</span>`;
    if (!full && c.ul && c.ul.load_pct != null) {
      const u = c.ul;
      return `${v}<br><span class="hint" style="white-space:nowrap">pointe ${fr(Math.round(m.peak_pct))} %</span><br><span class="hint" style="white-space:nowrap" title="Voie montante (téléphones → station), énergie seulement">↑ ${fr(u.load_pct)} %${u.access_bursts ? ` · ${u.access_bursts} accès` : ""}</span>`;
    }
    return full ? `${v} en moyenne, ${fr(Math.round(m.peak_pct))} % dans la sous-trame la plus chargée ; zone de contrôle ${fr(m.cfi_mean)} symbole(s) en moyenne (CFI, 1 à 3)
      <span class="hint">— ${m.subframes} sous-trames, ${m.rb_used} RB exploitables${weak ? " ; majorant (cellules voisines sur la même porteuse)" : ""}</span>`
      : `${v}<br><span class="hint" style="white-space:nowrap">pointe ${fr(Math.round(m.peak_pct))} %</span>`;
  },
  // Voie montante (téléphones → station) : énergie par RB et par ms, rien de décodé
  ulHtml(c) {
    const u = c.ul, fr = (v) => String(v).replace(".", I18N.dec);
    if (!u) return '<span class="hint">non mesurée</span>';
    if (u.error || u.load_pct == null) return `<span class="hint">${cellsEsc(u.error || "capture trop courte")}</span>`;
    return `${fr(u.f_mhz)} MHz : données ${fr(u.load_pct)} % des RB (pointe ${fr(u.peak_pct)} %, ${fr(u.active_ms_pct)} % des ms actives), contrôle aux bords ${fr(u.pucch_pct)} %, ${u.access_bursts} salve(s) d'accès en ${fr(u.seconds)} s
      <span class="hint">— énergie seulement, vue d'ici : un téléphone proche de l'antenne domine</span>`;
  },
  overviewHtml(d, lte) {
    const F = this.opFilter, fr = (v) => String(v).replace(".", I18N.dec), rows = [];
    const glob = (d.vigie && d.vigie.global_findings) || [];
    const worst = (fs) => ["fort", "moyen", "faible"].find((lv) => fs.some((f) => f.level === lv));
    const vig = (fs) => { const w = worst(fs); return w ? `<span class="tag lv-${w}" title="${cellsEsc(fs.filter((f) => f.level !== "info").map((f) => L(f.text)).join(" · "))}">🛡️ ${w}</span>` : ""; };
    const clk = (v, weak) => v == null ? "—" : weak ? `<span class="hint" title="mesurée sur moins de 3 SSB : indicative">≈ ${v > 0 ? "+" : ""}${fr(v.toFixed(2))}</span>`
      : `<span class="${Math.abs(v) > 0.1 ? "warnc" : ""}">${v > 0 ? "+" : ""}${fr(v.toFixed(3))}</span>`;
    for (const c of lte) {
      const s = c.sib1 || {}, p = (s.plmn || [])[0] || {}, vg = this.vigieOf(c, d.vigie);
      rows.push({ g: "4G", f: c.f_dl_hz / 1e6, op: this.opOf(c), plmn: p.mcc ? `${p.mcc}-${p.mnc}` : "", id: `PCI ${c.pci}`,
        zone: s.tac != null ? `TAC ${s.tac}` : "—", cell: s.cell_identity != null ? `ECI ${s.cell_identity}` : "—", snr: c.snr_db,
        clock: c.clock_dev_ppm, vig: vg ? vig(vg.findings) : "", band: c.band && c.band.band ? `B${c.band.band}` : "", load: this.loadHtml(c) });
    }
    for (const g of (d.gsm && d.gsm.carriers) || []) {
      const x = g.cell || {}, op = x.operator || (x.mcc ? `${x.mcc}-${x.mnc}` : this.UNKNOWN), key = `${fr(g.f_mhz.toFixed(1))} MHz`;
      rows.push({ g: "2G", f: g.f_mhz, op, plmn: x.mcc ? `${x.mcc}-${x.mnc}` : "", id: x.bsic != null ? `BSIC ${x.bsic}` : "—",
        zone: x.lac != null ? `LAC ${x.lac}` : "—", cell: x.cell_id != null ? `CI ${x.cell_id}` : "—", snr: g.snr_db,
        clock: g.clock_dev_ppm, vig: vig(glob.filter((f) => f.code.startsWith("gsm") && f.text.includes(key))), band: cellsEsc(g.band || "") });
    }
    for (const e of d.nr_ssb || []) {
      for (const c of e.cells) {
        const p = ((c.sib1 || {}).plmn || [])[0] || {}, key = `${fr(e.ss_ref_mhz.toFixed(1))} MHz (PCI ${c.pci}`;
        rows.push({ g: "5G", f: e.ss_ref_mhz, op: e.operator || this.UNKNOWN, plmn: p.mcc ? `${p.mcc}-${p.mnc}` : "", id: `PCI ${c.pci}`,
          zone: p.tac != null ? `TAC ${p.tac}` : "—", cell: p.nci != null ? `NCI ${p.nci}` : "—", snr: c.snr_db,
          clock: c.clock_dev_ppm, weak: c.clock_weak, vig: vig(glob.filter((f) => f.code.startsWith("nr") && f.text.includes(key))), band: "n78",
          load: ((c.sib1_read || {}).load || {}).ok ? `<span title="Vue partielle : ${c.sib1_read.load.rb} RB de la porteuse">≈ ${Math.round(c.sib1_read.load.load_pct)} %</span><br><span class="hint">vue partielle</span>` : "" });
      }
    }
    const dev = (ppm) => ppm != null && d.ppm != null ? ppm - d.ppm : null;
    for (const car of (d.umts && d.umts.carriers) || []) {
      const key = `3G ${fr(car.f_mhz.toFixed(1))} MHz`;
      for (const c of car.cells || []) {
        const sb = c.sib || {};
        rows.push({ g: "3G", f: car.f_mhz, op: c.operator || this.UNKNOWN, plmn: sb.mcc ? `${sb.mcc}-${sb.mnc}` : "", id: `code ${c.code}`,
          zone: "—", cell: sb.rnc != null ? `RNC ${sb.rnc} · C-ID ${sb.c_id}` : "—", snr: null, extra: c.ec_io_db != null ? `Ec/Io ${fr(c.ec_io_db)} dB` : "", clock: dev(c.ppm),
          vig: vig(glob.filter((f) => f.code.startsWith("umts") && f.text.includes(key))), band: cellsEsc(car.band || "") });
      }
    }
    for (const e of d.nr_low || []) {
      for (const c of e.cells || []) {
        rows.push({ g: "5G", f: e.ss_ref_mhz, op: e.operator || this.UNKNOWN, plmn: "", id: `PCI ${c.pci}`, zone: "—", cell: "—",
          snr: c.snr_db, clock: dev(c.ppm), band: cellsEsc(e.band) + (e.lte_f_mhz != null ? " · DSS" : ""),
          vig: vig(glob.filter((f) => f.code.startsWith("nr_") && f.text.includes(`(${e.band}), PCI ${c.pci}`))) });
      }
    }
    for (const e of d.nbiot || []) {
      rows.push({ g: "NB-IoT", f: e.f_mhz, op: e.operator || this.UNKNOWN, plmn: "", id: (e.pcis || []).length ? `PCI ${e.pcis.join(", ")}` : "—",
        zone: "—", cell: "—", snr: null, clock: null, band: cellsEsc(e.band || ""), vig: "" });
    }
    const shown = rows.filter((r) => !F || r.op === F).sort((a, b) => a.g.localeCompare(b.g) || a.f - b.f);
    if (!shown.length) return "";
    const n = (g) => shown.filter((r) => r.g === g).length;
    const counts = ["2G", "3G", "4G", "5G", "NB-IoT"].filter((g) => n(g) || g === "4G").map((g) => `${g} ${n(g)}`).join(" · ");
    let h = `<details class="cl-overview" open><summary><b>🪪 Vue d'ensemble</b> <span class="hint"><span>: ${shown.length} cellule(s)</span> — ${counts} — <span>détails dans les sections suivantes</span></span></summary>
      <table class="lte"><thead><tr><th>Génération</th><th>Fréquence</th><th>Opérateur</th><th>Identifiant radio</th><th>Zone</th><th>Cellule</th><th>RSB</th><th title="Écart à la dérive de la radio ; une station de base tient ±0,05 ppm">Horloge (ppm)</th><th title="Part des blocs de ressources occupés (charge descendante) ; 5G : sur la largeur captée seulement">Charge</th><th>Vigie</th></tr></thead><tbody>`;
    for (const r of shown) {
      h += `<tr><td><span class="tag">${r.g}</span></td><td>${fr(r.f.toFixed(r.g === "5G" ? 2 : r.g === "NB-IoT" ? 4 : 1))} MHz <span class="hint">${r.band}</span></td>
        <td>${r.op === this.UNKNOWN ? '<span class="hint">non lu</span>' : `<b>${cellsEsc(r.op)}</b>`}${r.plmn ? `<br><span class="hint">${cellsEsc(r.plmn)}</span>` : ""}</td>
        <td>${cellsEsc(r.id)}</td><td>${cellsEsc(r.zone)}</td><td>${cellsEsc(r.cell)}</td><td>${r.snr != null ? fr(r.snr) + " dB" : (r.extra ? `<span class="hint">${r.extra}</span>` : "—")}</td><td>${clk(r.clock, r.weak)}</td><td>${r.load || '<span class="hint">—</span>'}</td><td>${r.vig || '<span class="hint">—</span>'}</td></tr>`;
    }
    return h + "</tbody></table></details>";
  },
  // Stations de base 4G : cellules regroupées par eNB (ECI = station × 256 + secteur), par opérateur
  sitesHtml(d) {
    const S = d.sites;
    if (!S) return "";
    if (S.error) return `<p class="hint">🗼 Stations indisponibles : ${cellsEsc(S.error)}</p>`;
    const F = this.opFilter, list = S.sites.filter((s) => !F || s.operator === F);
    if (!list.length) return "";
    const fr = (v) => String(v).replace(".", I18N.dec);
    const byOp = {};
    for (const s of list) byOp[s.operator] = (byOp[s.operator] || 0) + 1;
    let h = `<details class="cl-overview" open><summary><b>🗼 Stations de base 4G</b> <span class="hint">: ${list.length} station(s) — ${Object.entries(byOp).map(([o, n]) => `${cellsEsc(o)} ${n}`).join(" · ")}</span></summary>
      <table class="lte"><thead><tr><th>Opérateur</th><th title="N° de station (eNB) = identité de cellule (ECI) ÷ 256">Station (eNB)</th><th>Bandes</th><th title="Une ligne par cellule : fréquence, n° de secteur (reste de l'ECI ÷ 256), PCI, RSB, charge">Cellules</th><th>Meilleur RSB</th><th title="Recherches plus anciennes, parmi celles qui ont exploré au moins une de ses bandes, où la station a été vue">Déjà vue</th></tr></thead><tbody>`;
    for (const s of list) {
      const cl = s.cells.map((c) => `${fr(c.f_mhz.toFixed(1))} MHz <span class="hint">${cellsEsc(c.band || "")}</span> · ${L("secteur")} ${c.sector ?? "—"} · PCI ${c.pci ?? "—"}`
        + ` <span class="hint">${c.snr_db != null ? fr(c.snr_db) + " dB" : ""}${c.load_pct != null ? ` · ${L("charge")} ${Math.round(c.load_pct)} %` : ""}</span>`).join("<br>");
      h += `<tr><td><b>${cellsEsc(s.operator)}</b></td><td>${s.enb_id}${s.tacs.length ? `<br><span class="hint">TAC ${s.tacs.join(", ")}</span>` : ""}</td>
        <td>${s.bands.map((b) => `<span class="tag">${cellsEsc(b)}</span>`).join(" ")}</td><td>${cl}</td>
        <td>${s.best_snr_db != null ? fr(s.best_snr_db) + " dB" : "—"}</td>
        <td>${s.of ? `${s.seen} / ${s.of}` : '<span class="hint">—</span>'}</td></tr>`;
    }
    h += `</tbody></table><p class="hint">Une station porte souvent plusieurs bandes et trois secteurs (directions) ; seules les cellules reçues ici apparaissent. L'opérateur numérote les secteurs à sa façon (souvent un chiffre par direction et un par bande).${S.unassigned ? ` ${S.unassigned} cellule(s) confirmée(s) sans SIB1 lu ne sont rattachées à aucune station.` : ""} Ces numéros situent les antennes : ne pas les publier.</p>
      <p class="hint">Regroupement en 4G seulement : la norme y découpe l'identité de cellule en n° de station × 256 + n° de secteur. En 5G, la part réservée à la station (22 à 32 bits) est choisie par chaque opérateur et n'est pas diffusée ; en 3G, l'identité donne le contrôleur (RNC), qui pilote de nombreux sites, pas la station ; en 2G, elle n'a pas de structure normalisée.</p></details>`;
    return h;
  },
  // Comparaison cellule par cellule avec une autre recherche (référence = A, recherche affichée = B)
  compareHtml(d) {
    if (this.opFilter) {   // lignes de l'opérateur choisi, et bilan par bande recalculé sur ces lignes
      const rows = d.comparison.rows.filter((r) => (r.operator || this.UNKNOWN) === this.opFilter), by = new Map();
      for (const r of rows) {
        const g = by.get(r.band) || { band: r.band, dl: [], only_a: 0, only_b: 0, sib1_a: 0, sib1_b: 0 };
        if (r.delta_db != null) g.dl.push(r.delta_db);
        g.only_a += r.seen_a && !r.seen_b; g.only_b += r.seen_b && !r.seen_a; g.sib1_a += r.sib1_a; g.sib1_b += r.sib1_b;
        by.set(r.band, g);
      }
      const order = d.comparison.bands.map((b) => b.band);
      const bands = [...by.values()].sort((a, b) => order.indexOf(a.band) - order.indexOf(b.band)).map(({ dl, ...g }) =>
        Object.assign(g, { n: dl.length, mean_delta_db: dl.length ? Math.round(10 * dl.reduce((x, y) => x + y, 0) / dl.length) / 10 : null }));
      d = Object.assign({}, d, { comparison: Object.assign({}, d.comparison, { rows, bands }) });
    }
    const c = d.comparison;
    const nameA = cellsEsc(c.other_antenna || c.other_note || "recherche de référence");
    const nameB = cellsEsc(d.params.antenna || d.note || "cette recherche");
    const sg = (v) => v == null ? "—" : `<span class="${v > 1 ? "dpos" : v < -1 ? "dneg" : ""}">${v > 0 ? "+" : ""}${frNum(v)} dB</span>`;
    let h = `<div class="card" style="margin:10px 0;background:var(--panel2)"><h3>⚖️ Comparaison : <b>${nameB}</b> par rapport à <b>${nameA}</b>
      <span class="hint">(${new Date(c.other_created * 1000).toLocaleString(I18N.locale, { dateStyle: "short", timeStyle: "short" })})</span></h3>
      <table><thead><tr><th>Bande</th><th>Écart moyen de RSB</th><th>Cellules comparées</th><th>Vues seulement avec A</th><th>Vues seulement avec B</th><th>SIB1 lus A → B</th></tr></thead><tbody>`;
    for (const b of c.bands)
      h += `<tr><td>${cellsEsc(b.band)}</td><td>${sg(b.mean_delta_db)}</td><td class="num">${b.n}</td><td class="num">${b.only_a || ""}</td><td class="num">${b.only_b || ""}</td><td class="num">${b.sib1_a} → ${b.sib1_b}</td></tr>`;
    h += `</tbody></table><details style="margin-top:6px"><summary class="hint">Détail par cellule</summary><table><thead><tr><th>Fréquence</th><th>Bande</th><th>Opérateur</th><th>RSB A</th><th>RSB B</th><th>Écart</th><th>SIB1 A / B</th></tr></thead><tbody>`;
    for (const r of c.rows)
      h += `<tr><td>${frNum(r.f_mhz, 1)} MHz</td><td>${cellsEsc(r.band)}</td><td>${cellsEsc(r.operator || "—")}</td>
        <td class="num">${r.seen_a ? frNum(r.snr_a) + " dB" : "non vue"}</td><td class="num">${r.seen_b ? frNum(r.snr_b) + " dB" : "non vue"}</td><td>${sg(r.delta_db)}</td>
        <td>${r.sib1_a ? "✓" : "—"} / ${r.sib1_b ? "✓" : "—"}</td></tr>`;
    return h + `</tbody></table></details><p class="hint">On compare le <b>rapport signal/bruit</b> (RSB), qui ne dépend pas du gain (le VGA s'ajuste tout seul). Écarts de ±2 dB : variation normale d'une recherche à l'autre.</p></div>`;
  },
  // Tableau des cellules (onglet Antennes relais et analyse des captures)
  table(cells, opts = {}) {
    if (!cells.length) return '<p class="hint">Aucune cellule.</p>';
    const fr = (v) => String(v).replace(".", I18N.dec);
    let t = `<table class="lte" style="margin-top:8px"><thead><tr><th>Fréquence</th><th>Largeur</th><th>PCI</th><th title="Ports d'antenne (diversité d'émission)">Ant.</th>
      <th>Opérateur</th><th>TAC</th><th>Station (eNB) · secteur</th><th title="Puissance du signal de référence (dBFS) et rapport signal/bruit">Signal</th><th title="Part des blocs de ressources occupés (charge descendante)">Charge</th><th>SIB1</th><th></th></tr></thead><tbody>`;
    cells.forEach((c, i) => {
      const m = c.mib || {}, s = c.sib1 || {}, b = c.band || {};
      const plmn = (s.plmn || []).map((p, k) => `${k ? '<span class="hint" title="PLMN supplémentaire : réseau partagé, ou code secondaire du même opérateur">+ </span>' : ""}${p.operator ? `<b>${cellsEsc(p.operator)}</b>` : `<b>${cellsEsc(p.mcc)}-${cellsEsc(p.mnc)}</b> <span class="hint">(inconnu)</span>`}
        <span class="hint" title="PLMN = MCC (indicatif du pays${p.country ? " : " + cellsEsc(p.country) : ""}) - MNC (numéro du réseau)">${cellsEsc(p.mcc)}-${cellsEsc(p.mnc)}</span>${p.reserved_for_operator ? ' <span class="tag warnc" title="Réservée aux usages de l\'opérateur (pas aux abonnés)">réservée opérateur</span>' : ""}`).join("<br>");
      let st = c.sib1 ? '<span class="ok">lu ✓</span>' : `<span class="hint">${cellsEsc(c.sib1_status || c.sib1_error || "—")}</span>`;
      if (c.si && c.si.length) {
        const ok = c.si.filter((m) => m.status === "lu").length;
        st += `<br><span class="${ok === c.si.length ? "ok" : "hint"}">autres SIB : ${ok}/${c.si.length}</span>`;
      }
      const sc = this.sibContent(c), tags = [];
      if (sc["2"] && sc["2"].nr_nsa) tags.push('<span class="tag" title="SIB2 : upperLayerIndication — le téléphone peut afficher 5G (5G NSA accrochée à la 4G)">5G NSA</span>');
      if (sc["24"]) tags.push('<span class="tag" title="SIB24 : fréquences 5G autonome (SA)">5G SA</span>');
      if (sc["6"] && sc["6"].utra_fdd.length) tags.push('<span class="tag" title="SIB6 : voisines 3G annoncées">3G</span>');
      if (sc["7"]) tags.push('<span class="tag" title="SIB7 : voisines 2G annoncées">2G</span>');
      if (sc["12"] || sc["10"] || sc["11"]) tags.push('<span class="tag warnc" title="SIB10/11/12 : message d\'alerte diffusé">⚠ alerte</span>');
      const vg = this.vigieOf(c, opts.vigie);
      if (vg && vg.verdict !== "info") tags.push(`<span class="tag lv-${vg.verdict}" title="${L("Vigie")} : ${cellsEsc(vg.findings.filter((x) => x.level !== "info").map((x) => L(x.text)).join(" · "))}">🛡️ ${vg.verdict}</span>`);
      if ((c.pci_twins || []).length) {
        // vu dans une seule des captures de la cellule : détection fortuite probable (pas une copie, qui émet en continu)
        const obs = c.twin_obs, once = obs && obs.length >= 2 && c.pci_twins.every((t) => obs.filter((o) => o.some((u) => Math.abs(u.dt_us - t.dt_us) <= 10)).length < 2);
        tags.push(once ? `<span class="tag" title="Second émetteur de même PCI vu dans une seule capture sur ${obs.length} : détection fortuite probable">👯 même PCI ×2 (une fois)</span>`
          : '<span class="tag warnc" title="Un second émetteur de même PCI, à un autre instant de trame : trace d\'une copie de cellule">👯 même PCI ×2</span>');
      }
      if (c.ghost) tags.push('<span class="tag" title="Fantôme du récepteur : absente d\'une capture décalée de 3 MHz (image ou raie de la radio, pas un émetteur)">👻 fantôme</span>');
      if (c.found_by === "SIB5") tags.push('<span class="tag" title="Trouvée par la recherche ciblée, grâce à l\'annonce d\'une autre cellule (SIB5)">ciblée</span>');
      if (tags.length) st += "<br>" + tags.join(" ");
      t += `<tr class="${c.confirmed ? "" : "cl-unconf"}"><td>${fr((c.f_dl_hz / 1e6).toFixed(1))} MHz${b.band ? ` <span class="hint" title="${cellsEsc(b.name || "")}">B${b.band}</span>` : ""}${b.earfcn != null ? `<br><span class="hint">EARFCN ${b.earfcn}</span>` : ""}</td>
        <td>${m.bw_mhz ? m.bw_mhz + " MHz" : "—"}</td>
        <td>${c.pci ?? "—"}${c.confirmed ? "" : '<br><span class="tag warnc">non confirmée</span>'}</td>
        <td>${m.ports ?? "—"}</td>
        <td>${plmn || "—"}</td>
        <td>${s.tac != null ? s.tac : "—"}</td>
        <td>${s.enb_id != null ? `${s.enb_id} · ${s.local_cell_id}<br><span class="hint">ECI ${s.cell_identity}</span>` : "—"}</td>
        <td style="white-space:nowrap">${c.rsrp_dbfs != null ? `${fr(c.rsrp_dbfs)} dBFS<br><span class="hint">RSB ${fr(c.snr_db)} dB</span>` : "—"}</td>
        <td>${c.confirmed ? this.loadHtml(c) : "—"}</td>
        <td>${st}</td>
        <td>${c.sib1 ? `<button data-cl="${i}" title="Détail du SIB1">🔍</button>` : (c.clock_hist || []).length >= 2 ? `<button data-cl="${i}" title="Détail de la cellule (SIB1 non lu) : horloge au fil des recherches">🔍</button>` : ""}</td></tr>
        <tr class="cl-detail" data-cld="${i}" hidden><td colspan="11">${this.detail(c)}</td></tr>`;
    });
    return t + "</tbody></table>";
  },
  detail(c) {
    const s = c.sib1 || {}, m = c.mib || {};
    const sched = (s.scheduling || []).map((x) => `SIB ${x.sibs.join(", ")} toutes les ${x.period_frames * 10} ms`).join(" · ");
    const rows = [
      ["Identifiant physique (PCI)", `${c.pci} = 3 × ${c.nid1} + ${c.nid2} (groupe SSS ${c.nid1}, racine PSS ${c.nid2})`],
      ["MIB", `${m.bw_mhz} MHz (${m.n_rb} blocs de ressources), ${m.ports} antenne(s), PHICH ${m.phich_duration} Ng = ${m.phich_ng_txt}, trame n° ${m.sfn} ; lu sur ${c.mib_frames} trames${m.lte_m ? " ; LTE-M annoncé (SIB1 des objets, catégorie M1)" : ""}`],
      ["Réseaux (PLMN)", (s.plmn || []).map((p, k) => `${k ? "" : "<b>principal</b> : "}${cellsEsc(p.operator || "opérateur inconnu")} — PLMN <b>${cellsEsc(p.mcc)}-${cellsEsc(p.mnc)}</b> (identité ${cellsEsc(p.mcc)}${cellsEsc(p.mnc)}) : MCC ${cellsEsc(p.mcc)}${p.country ? " = " + cellsEsc(p.country) : ""}, MNC ${cellsEsc(p.mnc)} (${String(p.mnc).length} chiffres)${p.reserved_for_operator ? ' ; <span class="warnc">réservé à l\'opérateur</span>' : ""}`).join("<br>")
        + ((s.plmn || []).length > 1 ? '<br><span class="hint">Plusieurs PLMN : la cellule sert plusieurs réseaux (partage d\'antennes, ou code secondaire du même opérateur).</span>' : "")],
      ["Zone (TAC)", s.tac != null ? `${s.tac} (0x${s.tac.toString(16)})` : "—"],
      ["Identité de cellule (ECI, 28 bits)", s.cell_identity != null ? `${s.cell_identity} = station ${s.enb_id} × 256 + secteur ${s.local_cell_id}` : "—"],
      ["Bande annoncée", s.freq_band ? `B${s.freq_band}` : "—"],
      ["Accès", !c.sib1 ? '<span class="hint">SIB1 non lu</span>' : `${s.barred ? "interdite (barred)" : "autorisée"}${s.csg ? ", groupe fermé (CSG)" : ""} ; niveau minimal ${s.q_rxlevmin_dbm} dBm${s.p_max_dbm != null ? ` ; puissance max. des téléphones ${s.p_max_dbm} dBm` : ""}`],
      ["Autres SIB", sched || "—"],
      ["Réglages mesurés", `écart de fréquence ${frNum(c.cfo_hz)} Hz (${frNum(c.ppm)} ppm), qualité PSS ${c.pss_score}, SSS ${c.sss_conf}`],
      ["Horloge de l'émetteur", this.clockHtml(c)],
      ["Horloge au fil des recherches", this.clockHistHtml(c)],
      ["Centre de la porteuse", (c.dc || []).length ? (c.dc || []).map((m) => `${m.excess_db > 0 ? "+" : ""}${String(m.excess_db).replace(".", I18N.dec)} dB au-dessus du bruit (capture à ${(m.fc / 1e6).toFixed(1).replace(".", I18N.dec)} MHz)`).join(" · ")
        + ` <span class="hint">— la norme laisse cette sous-porteuse vide ; une raie (≥ +8 dB) trahit la fuite d'oscillateur d'une radio logicielle</span>` : '<span class="hint">non mesuré (porteuse au centre ou au bord de toutes les captures)</span>'],
      ["Signature logicielle", (c.sig || []).length ? c.sig.map((x) => `${cellsEsc(x.name)} : ${x.same}/${x.n} réglages identiques`).join(" · ")
        + ' <span class="hint">— exemples fournis avec les stations de base logicielles ; un opérateur en partage peu (vraies cellules : 10 à 30 %)</span>' : '<span class="hint">SIB2 non lu</span>'],
      ["Autre émetteur de même PCI", (c.pci_twins || []).length ? c.pci_twins.map((t) => `trames décalées de ${String(t.dt_us).replace(".", I18N.dec)} µs, ${String(t.rel_db).replace(".", I18N.dec)} dB`).join(" · ")
        : '<span class="hint">aucun (recherché jusqu\'à −20 dB, hors ±62 µs de la cellule)</span>'],
      ["Charge", this.loadHtml(c, true)],
      ["Voie montante", this.ulHtml(c)],
      ["Appels de recherche", c.paging ? `${c.paging.records} appel(s) en ${String(c.paging.seconds).replace(".", I18N.dec)} s (${c.paging.s_tmsi} par identité temporaire, ${c.paging.imsi} par IMSI${c.paging.other ? ", " + c.paging.other + " autres" : ""})`
        + ` <span class="hint">— ${c.paging.occasions} occasions lues (nB ${cellsEsc(c.paging.nB)}, cycle ${c.paging.T} trames) ; aucune identité n'est gardée</span>` : '<span class="hint">non lus (SIB2 inconnu)</span>'],
      ["SIB1 brut (hex)", `<span class="bits">${cellsEsc(c.sib1_hex || "")}</span>`],
    ];
    for (const si of c.si || []) {
      const m = si.message || {}, roles = m.roles || {};
      const sibs = (m.sibs && m.sibs.length ? m.sibs : si.scheduled_sibs).map((x) => `SIB${x}${roles[x] ? ` <span class="hint">(${cellsEsc(roles[x])})</span>` : ""}`).join(", ");
      const more = m.list_complete === false ? ` <span class="hint">+ ${m.n_sibs - m.sibs.length} autre(s) (contenu à décoder : installe pycrate)</span>` : "";
      rows.push([`Message SI n° ${si.index + 1}<br><span class="hint">toutes les ${si.period_frames * 10} ms</span>`,
        si.status === "lu" ? `${sibs}${more}${this.sibHtml(m.content)}<br><span class="bits hint">${cellsEsc(si.hex)}</span>`
          : `<span class="hint">${cellsEsc(si.status)} (${si.windows} fenêtre(s), ${si.attempts} sous-trame(s) essayée(s))</span> — prévu : ${si.scheduled_sibs.map((x) => "SIB" + x).join(", ")}`]);
    }
    if (c.si_error) rows.push(["Autres SIB", `<span class="hint">${cellsEsc(c.si_error)}</span>`]);
    return `<table class="dx-table">${rows.map(([k, v]) => `<tr><td><b>${k}</b></td><td>${v}</td></tr>`).join("")}</table>`;
  },
  // Écart de l'horloge de la cellule à la dérive de la radio (mesure fine sur le CRS)
  clockHtml(c) {
    if (c.clock_dev_ppm == null) return '<span class="hint">non mesurée (recherche antérieure, ou cellule trop faible)</span>';
    const fr = (v, d) => (v > 0 ? "+" : "") + v.toFixed(d).replace(".", I18N.dec);
    const a = Math.abs(c.clock_dev_ppm);
    const st = a <= 0.05 ? '<span class="ok">✓ conforme (norme ±0,05 ppm)</span>'
      : a <= 0.1 ? '<span class="lv-faible">à la limite</span>' : '<span class="lv-moyen">hors tolérance</span>';
    const chk = { "confirmée": "confirmé par une 2e capture décalée", "non confirmée": `non retrouvé à la 2e capture (${c.clock_recheck_ppm != null ? fr(c.clock_recheck_ppm, 3) + " ppm" : "—"})`,
      "absente": "absente de la 2e capture décalée : fantôme du récepteur", "sans mesure": "2e capture sans mesure" }[c.clock_check];
    return `${fr(c.clock_dev_ppm, 4)} ppm (${fr(c.clock_dev_hz, 0)} Hz) par rapport à la dérive de la radio · ${st}${chk ? " · " + chk : ""}
      <span class="hint">(${(c.clock || []).length} mesure(s))</span>`;
  },
  // Horloge de la même cellule (même fréquence, même groupe de PCI) dans les recherches précédentes et celle-ci
  clockHistHtml(c) {
    const pts = (c.clock_hist || []).filter((p) => p.ppm != null);
    if (pts.length < 2) return '<span class="hint">pas encore d\'autre mesure de cette cellule (il faut au moins deux recherches)</span>';
    const fr = (v, d) => (v > 0 ? "+" : "") + v.toFixed(d).replace(".", I18N.dec);
    const day = (t) => new Date(t * 1000).toLocaleDateString(I18N.locale, { day: "2-digit", month: "2-digit" });
    const when = (t) => new Date(t * 1000).toLocaleString(I18N.locale, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    const vals = pts.map((p) => p.ppm), lo = Math.min(...vals), hi = Math.max(...vals);
    const sorted = [...vals].sort((a, b) => a - b), med = sorted[Math.floor(sorted.length / 2)];
    const W = 320, H = 70, n = pts.length, top = Math.max(0.1, Math.abs(lo), Math.abs(hi)) * 1.1;
    const x = (i) => (n > 1 ? (i * (W - 10)) / (n - 1) + 5 : W / 2), y = (v) => H / 2 - (v / top) * (H / 2 - 4);
    const weak = (p) => p.snr_db != null && p.snr_db < 3;
    let svg = `<svg width="${W}" height="${H}" style="vertical-align:middle" role="img" aria-label="Horloge de la cellule au fil des recherches">`
      + `<rect x="0" y="${y(0.05).toFixed(1)}" width="${W}" height="${(y(-0.05) - y(0.05)).toFixed(1)}" fill="currentColor" fill-opacity=".08"/>`
      + `<line x1="0" x2="${W}" y1="${y(0).toFixed(1)}" y2="${y(0).toFixed(1)}" stroke="currentColor" stroke-opacity=".3" stroke-dasharray="3 3"/>`
      + `<polyline fill="none" stroke="currentColor" stroke-opacity=".5" stroke-width="1.2" points="${pts.map((p, i) => `${x(i).toFixed(1)},${y(p.ppm).toFixed(1)}`).join(" ")}"/>`;
    pts.forEach((p, i) => {
      const out = Math.abs(p.ppm) > 0.05, col = out ? "#d9534f" : "currentColor";
      const tip = [when(p.t), `${fr(p.ppm, 3)} ppm`, p.snr_db != null ? `RSB ${p.snr_db.toFixed(1).replace(".", I18N.dec)} dB` : null,
        p.pci != null && p.pci !== c.pci ? `lue PCI ${p.pci}` : null, p.check ? `2e capture : ${p.check}` : null, p.current ? "cette recherche" : null].filter(Boolean).join(" · ");
      svg += `<circle cx="${x(i).toFixed(1)}" cy="${y(p.ppm).toFixed(1)}" r="${p.current ? 3.6 : 2.6}" fill="${weak(p) ? "none" : col}" stroke="${col}" stroke-width="1.2"><title>${cellsEsc(tip)}</title></circle>`;
    });
    svg += `<text x="2" y="10" font-size="9" fill="currentColor" fill-opacity=".6">${fr(top, 2)}</text><text x="2" y="${H - 2}" font-size="9" fill="currentColor" fill-opacity=".6">${fr(-top, 2)} ppm</text></svg>`;
    const spread = hi - lo;
    const verdict = spread > 0.3 ? '<span class="lv-moyen">instable d\'une recherche à l\'autre : mesure peu sûre plutôt qu\'une horloge décalée</span>'
      : vals.every((v) => Math.abs(v) > 0.1 && v * vals[0] > 0) ? '<span class="lv-moyen">écart stable et hors tolérance à chaque recherche</span>'
      : vals.every((v) => Math.abs(v) <= 0.05) ? '<span class="ok">✓ toujours dans la tolérance (±0,05 ppm)</span>'
      : '<span class="hint">mesures dispersées autour de la tolérance</span>';
    return `${svg}<br><span>${n} mesures depuis le ${day(pts[0].t)} : de ${fr(lo, 3)} à ${fr(hi, 3)} ppm, médiane ${fr(med, 3)}</span> · ${verdict}
      <br><span class="hint">Bande grise : ±0,05 ppm (norme) ; rond creux : signal faible (RSB < 3 dB), mesure peu fiable ; gros point : cette recherche. Même cellule = même fréquence et même groupe de PCI.</span>`;
  },
  // Balises 2G (GSM) : détectées en 1re passe, lues (SCH, messages système, paging) sur une capture de 2 s
  gsmHtml(d) {
    const g = d.gsm;
    if (!g || !(g.carriers || []).length) return "";
    const F = this.opFilter, fr = (v) => String(v).replace(".", I18N.dec);
    const rows = g.carriers.filter((c) => !F || ((c.cell || {}).operator || ((c.cell || {}).mcc ? `${c.cell.mcc}-${c.cell.mnc}` : this.UNKNOWN)) === F);
    if (!rows.length) return "";
    let h = `<h3 style="margin-top:12px">📡 Balises 2G (GSM) <span class="hint">(${rows.length})</span></h3>
      <table class="lte"><thead><tr><th>Fréquence</th><th>Opérateur</th><th>LAC</th><th>Cellule</th><th>BSIC</th><th>Messages lus</th>
      <th>Resélection</th><th>Voisines</th><th title="SI2quater : porteuses 4G et 3G vers lesquelles la balise renvoie les téléphones, et priorités (0–7, la plus haute est préférée)">Retour 4G</th><th>Paging</th><th>Horloge</th></tr></thead><tbody>`;
    for (const c of rows) {
      const x = c.cell || {}, cc = x.ccch || {};
      const op = x.mcc ? `${x.operator ? `<b>${cellsEsc(x.operator)}</b><br>` : ""}<span class="hint">PLMN ${cellsEsc(x.mcc)}-${cellsEsc(x.mnc)}</span>` : '<span class="hint">non lu</span>';
      const pg = cc.decoded ? `${fr((cc.paging_ids / Math.max(cc.seconds || 1, 0.1)).toFixed(1))} /s<br><span class="hint">${cc.tmsi} TMSI, ${cc.imsi} IMSI · ${cc.decoded}/${cc.blocks} blocs</span>` : '<span class="hint">—</span>';
      const nb = x.neighbours ? `${x.neighbours.length}${x.ba_ext && !x.neighbours.length ? ' <span class="hint">(suite non lue)</span>' : ""}` : "—";
      const cro = x.cell_reselect_offset_db != null ? `CRO ${x.cell_reselect_offset_db} dB<br><span class="hint">accès ≥ ${x.rxlev_access_min_dbm} dBm</span>` : (x.rxlev_access_min_dbm != null ? `<span class="hint">accès ≥ ${x.rxlev_access_min_dbm} dBm</span>` : "—");
      const clk = c.clock_dev_ppm != null ? `${c.clock_dev_ppm > 0 ? "+" : ""}${fr(c.clock_dev_ppm.toFixed(2))} ppm`
        + (c.clock_recheck_ppm != null ? `<br><span class="hint">2e capture : ${c.clock_recheck_ppm > 0 ? "+" : ""}${fr(c.clock_recheck_ppm.toFixed(2))}</span>` : "") : "—";
      h += `<tr><td>${fr(c.f_mhz.toFixed(1))} MHz<br><span class="hint">ARFCN ${c.arfcn} · ${cellsEsc(c.band)}</span></td><td>${op}</td>
        <td>${x.lac ?? "—"}</td><td>${x.cell_id ?? "—"}</td><td>${x.bsic ?? "—"}</td>
        <td>${(x.si || []).map(cellsEsc).join(", ") || (c.cell_error ? `<span class="hint">${cellsEsc(c.cell_error)}</span>` : '<span class="hint">aucun (trop faible ?)</span>')}</td>
        <td>${cro}</td><td>${nb}</td><td>${this.gsmReturnHtml(x)}</td><td>${pg}</td><td>${clk}</td></tr>`;
      if (x.cbch) h += `<tr class="detail"><td></td><td colspan="10">${this.cbchHtml(x.cbch)}</td></tr>`;
    }
    return h + `</tbody></table><p class="hint">Lues sur une capture de 2 s (un cycle des messages système). LAC et identité de cellule localisent la station, comme le TAC et l'ECI : à ne pas publier. Les appels de recherche sont comptés, jamais identifiés.</p>`;
  },
  // Synchronisation entre stations au fil des recherches : part des paires alignées (4G par opérateur, 5G TDD)
  syncHtml(d) {
    const pts = Array.isArray(d.sync) ? d.sync : [];
    if (!pts.length) return "";
    const F = this.opFilter, fr = (v) => String(v).replace(".", I18N.dec);
    const ops = [...new Set(pts.flatMap((p) => Object.keys(p.lte || {})))].filter((o) => !F || o === F).sort();
    const hasNr = !F && pts.some((p) => p.nr);
    if (!ops.length && !hasNr) return "";
    const cell = (s) => s ? `<span class="${s.aligned_pct >= 90 ? "" : "warnc"}">${s.aligned_pct} %</span> <span class="hint">${s.pairs} paire(s), médiane ${fr(s.median_us)} µs</span>` : '<span class="hint">—</span>';
    const W = 220, H = 36, n = pts.length;
    const spark = (get) => {
      const xs = pts.map((p, i) => [n > 1 ? (i * (W - 4)) / (n - 1) + 2 : W / 2, get(p)]).filter((x) => x[1] != null);
      if (!xs.length) return "";
      const y = (v) => H - 3 - (v / 100) * (H - 6);
      return `<svg width="${W}" height="${H}" style="vertical-align:middle"><line x1="0" x2="${W}" y1="${y(90)}" y2="${y(90)}" stroke="currentColor" stroke-opacity=".25" stroke-dasharray="3 3"/>`
        + `<polyline fill="none" stroke="currentColor" stroke-width="1.5" points="${xs.map(([a, b]) => `${a.toFixed(1)},${y(b).toFixed(1)}`).join(" ")}"/>`
        + xs.map(([a, b]) => `<circle cx="${a.toFixed(1)}" cy="${y(b).toFixed(1)}" r="2.2" fill="${b >= 90 ? "currentColor" : "#d9534f"}"/>`).join("") + "</svg>";
    };
    const last = pts[pts.length - 1];
    let h = `<h3 style="margin-top:12px">⏱️ Synchronisation entre stations <span class="hint">(${n} recherche(s))</span></h3>
      <table class="lte"><thead><tr><th>Réseau</th><th title="Part des paires de cellules alignées à 40 µs près dans une même capture">Cette recherche</th><th>Au fil des recherches <span class="hint">(part alignée, ligne : 90 %)</span></th></tr></thead><tbody>`;
    for (const op of ops) h += `<tr><td>4G <b>${cellsEsc(op)}</b></td><td>${cell((last.lte || {})[op])}</td><td>${spark((p) => ((p.lte || {})[op] || {}).aligned_pct)}</td></tr>`;
    if (hasNr) h += `<tr><td>5G 3,5 GHz (TDD, tous opérateurs)</td><td>${cell(last.nr)}</td><td>${spark((p) => (p.nr || {}).aligned_pct)}</td></tr>`;
    return h + `</tbody></table><p class="hint">4G : écart d'instant de trame (modulo 10 ms) entre deux cellules d'un même opérateur d'une même capture ; 5G : écart de début de demi-trame des SSB (modulo 5 ms), que tous les opérateurs doivent tenir en TDD. Un réseau calé sur le GPS reste aligné à quelques dizaines de µs ; une baisse durable de la part alignée signale une station qui ne l'est pas.</p>`;
  },
  // Objets connectés : NB-IoT (porteuses de 180 kHz) et LTE-M (annoncé dans le MIB des cellules 4G)
  nbiotHtml(d) {
    const F = this.opFilter, fr = (v) => String(v).replace(".", I18N.dec);
    const nb = (d.nbiot || []).filter((e) => !F || (e.operator || this.UNKNOWN) === F);
    const ltem = (d.cells || []).filter((c) => c.confirmed && !c.ghost && c.mib && c.mib.lte_m && (!F || (c.operator || this.UNKNOWN) === F));
    if (!nb.length && !ltem.length) return "";
    let h = `<h3 style="margin-top:12px">📟 Objets connectés <span class="hint">(${nb.length} porteuse(s) NB-IoT, ${ltem.length} cellule(s) 4G avec LTE-M)</span></h3>`;
    if (nb.length) {
      h += `<table class="lte"><thead><tr><th>NB-IoT</th><th>Bande</th><th title="Dans une porteuse 4G (in-band), dans sa bande de garde, ou seul">Place</th><th>Porteuse 4G</th><th title="Identifiant de cellule lu dans le NSSS ; plusieurs : sites différents entendus">Cellule(s)</th><th title="Corrélation du NPSS (0 à 1), moyenne sur les trames">NPSS</th></tr></thead><tbody>`;
      for (const e of nb) {
        h += `<tr><td>${fr(e.f_mhz)} MHz</td><td>${cellsEsc(e.band)}</td><td>${cellsEsc(e.mode || "")}</td>
          <td>${e.lte_f_mhz != null ? `${fr(e.lte_f_mhz)} MHz${e.operator ? ` · <b>${cellsEsc(e.operator)}</b>` : ""}` : "—"}</td>
          <td>${(e.pcis || []).length ? e.pcis.join(", ") : '<span class="hint">non lu</span>'}</td><td>${fr(e.q)}</td></tr>`;
      }
      h += `</tbody></table>`;
    }
    if (ltem.length) {
      h += `<p style="margin:6px 0;font-size:13px">LTE-M annoncé par : ${ltem.map((c) => `${fr((c.f_dl_hz / 1e6).toFixed(1))} MHz PCI ${c.pci}${c.operator ? ` (${cellsEsc(c.operator)})` : ""}`).join(" ; ")}</p>`;
    }
    return h + `<p class="hint">NB-IoT : synchronisation NPSS cherchée tous les 100 kHz (±2,5 / ±7,5 kHz) dans les captures des bandes 800, 900 et 700 MHz ; identifiant de cellule par le NSSS. Les opérateurs le placent dans une porteuse 4G ou dans sa bande de garde : l'opérateur affiché est celui de la porteuse voisine. LTE-M : champ schedulingInfoSIB1-BR du MIB des cellules 4G (un SIB1 dédié aux objets est diffusé).</p>`;
  },

  // SSB dans une porteuse 4G annoncée (SIB5) mais absente : porteuse sans doute passée en 5G
  nrLowAnnounced(e) {
    const mhz = String(e.announced_f_mhz).replace(".", I18N.dec);
    return `<span class="hint">${mhz} MHz annoncée (SIB5), absente : sans doute passée en 5G</span>` + (e.operator ? ` · <b>${cellsEsc(e.operator)}</b>` : "");
  },
  // 5G sous 3 GHz (souvent partagée avec la 4G, DSS) : SSB à 15 kHz trouvés pendant la recherche des cellules 4G
  nrLowHtml(d) {
    const L0 = d.nr_low;
    if (!L0 || !L0.length) return "";
    const F = this.opFilter, fr = (v) => String(v).replace(".", I18N.dec);
    const rows = L0.filter((e) => !F || (e.operator || this.UNKNOWN) === F);
    if (!rows.length) return "";
    let h = `<h3 style="margin-top:12px">📶 5G sous 3 GHz <span class="hint">(${rows.length} fréquence(s) SSB, 15 kHz)</span></h3>
      <table class="lte"><thead><tr><th>SSB</th><th>Bande</th><th title="Porteuse 4G qui contient le SSB : en DSS, 4G et 5G partagent la porteuse">Dans la 4G</th><th>PCI</th><th>Faisceaux</th><th>MIB</th><th>RSB</th><th>Horloge</th></tr></thead><tbody>`;
    for (const e of rows) {
      for (const c of e.cells || []) {
        const m = c.mib, dev = d.ppm != null && c.ppm != null ? c.ppm - d.ppm : null;
        const host = e.lte_f_mhz != null ? `${fr(e.lte_f_mhz)} MHz${e.operator ? ` · <b>${cellsEsc(e.operator)}</b>` : ""}`
          : e.announced_f_mhz != null ? this.nrLowAnnounced(e)
          : e.listed_by_nr ? `<span class="hint">aucune ; listée par la 5G 3,5 GHz (SIB4)</span>${e.operator ? ` · <b>${cellsEsc(e.operator)}</b>` : ""}`
          : '<span class="hint">aucune : porteuse 5G à part entière</span>';
        h += `<tr><td>${fr(e.ss_ref_mhz)} MHz<br><span class="hint">GSCN ${e.gscn}</span></td><td>${cellsEsc(e.band)}</td>
          <td>${host}</td>
          <td>${c.pci}</td><td>${(c.ssb_indices || []).join(", ")}${e.period_ms ? ` <span class="hint">/ ${fr(e.period_ms)} ms</span>` : ""}</td>
          <td>${m ? `trame ${m.sfn}${m.cell_barred ? ' · <span class="warnc">interdite</span>' : ""}` : '<span class="hint">non lu</span>'}</td>
          <td>${fr(c.snr_db)} dB</td><td>${dev != null ? `${dev > 0 ? "+" : ""}${fr(dev.toFixed(2))} ppm` : "—"}</td></tr>`;
      }
    }
    return h + `</tbody></table><p class="hint">Sous 3 GHz, la 5G partage une porteuse 4G (DSS) ou occupe sa propre porteuse : SSB à 15 kHz, 4 faisceaux au plus (cas A), cherchés sur la grille GSCN de chaque bande dans les captures de la recherche 4G. En DSS, l'opérateur est celui de la porteuse 4G qui contient le SSB ; sinon il reste inconnu (le SIB1 5G à 15 kHz n'est pas lu). Horloge : écart à la dérive de la radio.</p>`;
  },
  // 3G (UMTS) : porteuses annoncées par les SIB6 4G, capturées et lues (code primaire, Ec/Io, MIB, SIB3, SIB19)
  umtsHtml(d) {
    const u = d.umts;
    if (!u || !(u.carriers || []).length) return "";
    const F = this.opFilter, fr = (v) => String(v).replace(".", I18N.dec);
    const rows = u.carriers.filter((c) => !F || (c.operators || []).includes(F) || (c.cells || []).some((x) => x.operator === F));
    if (!rows.length) return "";
    let h = `<h3 style="margin-top:12px">📻 3G (UMTS) <span class="hint">(${rows.length} porteuse(s) annoncée(s))</span></h3>
      <table class="lte"><thead><tr><th>Fréquence</th><th title="Opérateurs dont les cellules 4G annoncent cette porteuse (SIB6)">Annoncée par</th><th>Opérateur lu</th><th title="Code d'embrouillage primaire (0–511) ; dessous, l'identité de la cellule (SIB3) : n° du contrôleur RNC, qui pilote de nombreux sites, et n° de cellule (C-ID)">Code</th><th title="Énergie du pilote (CPICH) rapportée à la puissance reçue">Ec/Io</th><th>SIB lus</th><th title="SIB19 : priorités de resélection (0–7, la plus haute est préférée)">Priorités</th><th>Horloge</th></tr></thead><tbody>`;
    for (const c of rows) {
      const cells = c.found ? c.cells || [] : [];
      const ann = cellsEsc((c.operators || []).join(", ")) + (c.priority != null ? ` <span class="hint">prio ${c.priority}</span>` : "");
      const fcell = `${fr(c.f_mhz.toFixed(1))} MHz${c.uarfcn != null ? `<br><span class="hint">UARFCN ${c.uarfcn}${c.band ? " · " + cellsEsc(c.band) : ""}</span>` : ""}`;
      if (!cells.length) {
        h += `<tr><td>${fcell}</td><td>${ann}</td><td colspan="6"><span class="hint">${c.error ? cellsEsc(c.error) : "aucune cellule 3G : fréquence sans doute rendue à la 4G"}</span></td></tr>`;
        continue;
      }
      for (const x of cells) {
        const s = x.sib || {}, eu = s.eutra || [];
        const op = s.mcc ? `${x.operator ? `<b>${cellsEsc(x.operator)}</b><br>` : ""}<span class="hint">PLMN ${cellsEsc(s.mcc)}-${cellsEsc(s.mnc)}</span>` : '<span class="hint">MIB non lu</span>';
        const pr = s.priority != null ? `3G ${s.priority}${eu.length ? ` · 4G ${eu.map((e) => `${e.priority}`).join("/")} <span class="hint">(${eu.map((e) => fr(e.f_mhz ?? e.earfcn) + (e.f_mhz != null ? " MHz" : "")).join(", ")})</span>` : ""}${s.gsm_priority != null ? ` · 2G ${s.gsm_priority}` : ""}` : '<span class="hint">—</span>';
        const dev = d.ppm != null && x.ppm != null ? x.ppm - d.ppm : null;
        h += `<tr><td>${fcell}</td><td>${ann}</td><td>${op}${s.cell_barred ? '<br><span class="tag warnc">interdite</span>' : ""}</td>
          <td>${x.code}${s.rnc != null ? `<br><span class="hint">RNC ${s.rnc} · C-ID ${s.c_id}</span>` : ""}</td><td>${fr(x.ec_io_db)} dB</td>
          <td>${(s.read || []).map(cellsEsc).join(", ") || "—"}<br><span class="hint">BCH ${x.tti_ok}/${x.tti_total}</span></td>
          <td>${pr}</td><td>${dev != null ? `${dev > 0 ? "+" : ""}${fr(dev.toFixed(2))} ppm` : "—"}</td></tr>`;
      }
    }
    return h + `</tbody></table><p class="hint">Chaque porteuse 3G annoncée par une cellule 4G (SIB6) est captée ${fr(0.8)} s : synchronisation (P-SCH), code d'embrouillage (512 essayés sur le pilote), puis canal de diffusion (BCH) : MIB (opérateur), SIB3 (identité de cellule, accès) et SIB19 (priorités vers la 4G). Une porteuse annoncée mais absente a généralement été rendue à la 4G. Horloge : écart à la dérive de la radio mesurée sur la 4G.</p>`;
  },
  // SI2quater d'une balise 2G : porteuses 4G (et 3G) annoncées pour repartir de la 2G
  // CBCH : canal de diffusion cellulaire annoncé dans le SI4 (nom de zone, alertes publiques)
  cbchHtml(cb) {
    // chaque morceau dans son élément : la traduction travaille nœud de texte par nœud de texte
    let h = `<b>Diffusion cellulaire (CBCH)</b> : <span>${cellsEsc(cb.kind || "?")} n° ${cb.sub ?? "?"}, intervalle ${cb.tn ?? "?"}</span>`
      + (cb.hopping ? ' <span class="hint">(saut de fréquence : non lu)</span>' : "");
    if (cb.blocks != null) h += ` · <span>${cb.decoded}/${cb.blocks} blocs lus</span>${cb.null ? `<span>, ${cb.null} vides</span>` : ""}`;
    const msgs = cb.messages || [];
    if (msgs.length) {
      h += "<ul style=\"margin:4px 0\">" + msgs.map((m) => `<li><span>message ${m.message_id}</span>${m.id_name ? ` — <span class="hint">${cellsEsc(m.id_name)}</span>` : ""}`
        + `${m.pages > 1 ? ` · <span>page ${m.page}/${m.pages}</span>` : ""} : ${m.text != null ? `« ${cellsEsc(m.text)} »` : `<span class="hint">${cellsEsc(m.alphabet)}</span>`}</li>`).join("") + "</ul>";
    } else if (cb.blocks) {
      h += ' <span class="hint">: aucun message pendant la capture</span>';
    }
    return h;
  },
  gsmReturnHtml(x) {
    const q = x.si2quater, fr = (v) => String(v).replace(".", I18N.dec);
    if (!q) return x.si2quater_ind === false ? '<span class="warnc" title="Le SI3 indique qu\'aucun SI2quater n\'est diffusé">aucun (SI3)</span>' : '<span class="hint">—</span>';
    const ep = q.eutran.map((e) => e.priority).filter((p) => p != null), li = [];
    li.push(`4G : ${q.eutran.length ? q.eutran.map((e) => e.f_mhz != null ? fr(e.f_mhz) + " MHz" : "EARFCN " + e.earfcn).join(", ") : "aucune"}${ep.length ? ` <span class="hint">(prio ${Math.max(...ep)})</span>` : ""}`);
    if (q.utran.length) li.push(`3G : ${q.utran.length} porteuse(s)`);
    if (q.geran_priority != null) li.push(`<span class="hint">2G en prio ${q.geran_priority}</span>`);
    if (q.count != null && q.parts.length < q.count + 1) li.push(`<span class="hint">${q.parts.length}/${q.count + 1} messages lus</span>`);
    return li.join("<br>");
  },
  // 5G n78 : blocs occupés (balayage), puis blocs de synchronisation (SSB) lus sur des captures de 45 ms
  nrHtml(d) {
    if (!d.nr) return "";
    const fr = (v) => String(v).replace(".", I18N.dec);
    let h = `<h3 style="margin-top:12px">📶 5G 3,5 GHz (n78)</h3><p style="margin:6px 0"><span title="Puissance moyenne : la nuit, une cellule peu chargée peut ne rien montrer ici et être lue quand même par ses SSB">Blocs occupés</span> : ${d.nr.length ? d.nr.map(([a, b, m]) => `<span class="tag">${fr(a)}–${fr(b)} MHz +${fr(m)} dB</span>`).join(" ") : '<span class="hint">aucun</span>'}</p>`;
    const S = d.nr_ssb;
    if (!S) return h + (d.nr.length ? '<p class="hint">Blocs de synchronisation non lus (recherche antérieure à leur décodage).</p>' : "");
    if (!S.length) return h + '<p class="hint">Aucun bloc de synchronisation (SSB) trouvé entre 3400 et 3800 MHz.</p>';
    const F = this.opFilter, rows = S.filter((e) => !F || (e.operator || this.UNKNOWN) === F);
    if (!rows.length) return h + `<p class="hint">Aucun bloc de synchronisation (SSB) de ${cellsEsc(F)}.</p>`;
    const fromSib = (e) => (e.operator_source || "").startsWith("SIB1");
    const opCell = (e) => e.operator === undefined ? "—" : e.operator
      ? `<b>${cellsEsc(e.operator)}</b><br>${fromSib(e) ? `<span class="hint" title="Lu dans le SIB1 5G (PLMN), diffusé par la cellule">d'après le SIB1</span>${e.operator_freq && e.operator_freq !== e.operator ? `<br><span class="warnc" title="Bloc de fréquences attribué par l'Arcep à un autre opérateur">bloc de ${cellsEsc(e.operator_freq)} !</span>` : ""}` : `<span class="hint" title="Le SSB ne porte pas l'opérateur : il est déduit du bloc de fréquences que l'Arcep lui a attribué (3490–3800 MHz) ; le SIB1 n'a pas pu être lu">d'après la fréquence${(e.operator_source || "").includes("supposée") ? " (France supposée)" : ""}</span>`}${e.operator_nsa ? '<br><span class="tag" title="Les cellules 4G de cet opérateur annoncent la 5G NSA (SIB2)">4G : 5G NSA ✓</span>' : ""}${(e.operator_sa_mhz || []).length ? '<br><span class="tag" title="Porteuse 5G autonome annoncée par la 4G de cet opérateur (SIB24)">SIB24 ✓</span>' : ""}`
      : '<span class="hint">hors des blocs attribués</span>';
    h += `<table class="lte"><thead><tr><th>SSB</th><th>Opérateur</th><th>Cellule (PCI)</th><th>Faisceaux</th><th>Période</th><th>RSB</th><th>MIB</th></tr></thead><tbody>`;
    for (const e of rows) {
      const f = `${fr(e.ss_ref_mhz.toFixed(2))} MHz<br><span class="hint">GSCN ${e.gscn}</span>`;
      const per = e.period_ms != null ? `${fr(e.period_ms)} ms` : "—";
      if (!e.cells.length) {
        h += `<tr><td>${f}</td><td>${opCell(e)}</td><td colspan="2"><span class="hint">plusieurs cellules synchronisées se superposent : signal attesté, identité illisible</span></td>
          <td>${per}</td><td>—</td><td>—</td></tr>`;
        continue;
      }
      for (const c of e.cells) {
        const m = c.mib;
        const mib = m ? `trame ${m.sfn}${m.cell_barred ? ' · <span class="warnc">barrée</span>' : ""}<br><span class="hint">CORESET#0 ${m.coreset0}, espace ${m.search_space0}, k<sub>SSB</sub> ${m.k_ssb}${c.mib_combined ? ` · ${c.mib_combined} faisceaux combinés` : ""}</span>`
          : '<span class="hint">non lu</span>';
        h += `<tr><td>${f}</td><td>${opCell(e)}</td><td>${c.pci}</td><td>${c.ssb_indices.join(", ")}<br><span class="hint">${e.beams} par salve</span></td>
          <td>${per}</td><td>${fr(c.snr_db)} dB</td><td>${mib}</td></tr>`;
        const more = [c.sib1_read ? this.nrSib1Html(c, c.sib1_read) : "", this.nrSiHtml(c), this.nrActivityHtml(c), this.nrClockHtml(c)].filter(Boolean);
        if (more.length) h += `<tr><td></td><td colspan="6">${more.join("<br>")}</td></tr>`;
      }
    }
    return h + `</tbody></table><p class="hint">Le SSB ne porte ni opérateur ni identité : ils sont lus dans le SIB1 5G (PDCCH puis PDSCH, capture centrée de 0,36 s), puis les SIB2 à 5 (resélection, porteuses 5G et 4G annoncées) dans leur fenêtre, avec une 2e capture si elle tombe plus loin. L'horloge de chaque cellule est mesurée sur ses SSB. Activité, sur la capture du SIB1 : charge (part des RB occupés, sur la largeur captée seulement) et appels de recherche (comptés, jamais identifiés ; en 5G NSA, les téléphones sont appelés par la 4G). Faute de SIB1, l'opérateur est déduit du bloc de fréquences attribué par l'Arcep (SFR 3490–3570, Bouygues Telecom 3570–3640, Free 3640–3710, Orange 3710–3800 MHz), valable en métropole. Zone (TAC) et identité (NCI) localisent la station : à ne pas publier. En 5G NSA, le téléphone est d'abord accroché à la 4G.</p>`;
  },
  // SIB2 à 5 (message SI) d'une cellule 5G
  // Activité 5G (capture du SIB1) : charge sur la largeur du CORESET#0 et appels de recherche (comptes seulement)
  nrActivityHtml(c) {
    const r = c.sib1_read || {}, ld = r.load, pg = r.paging, fr = (v) => String(v).replace(".", I18N.dec), li = [];
    if (ld && ld.ok) li.push(`<span title="Part des blocs de ressources occupés dans les créneaux descendants, sur ${ld.slots} créneaux, mesurée sur ${ld.rb} RB${ld.carrier_rb ? " des " + ld.carrier_rb + " de la porteuse" : ""} (largeur captée). Énergie seulement ; les faisceaux dirigés ailleurs sont moins vus.">charge ≈ ${fr(Math.round(ld.load_pct))} % <span class="hint">(pointe ${fr(Math.round(ld.peak_pct))} %, vue partielle : ${ld.rb}${ld.carrier_rb ? "/" + ld.carrier_rb : ""} RB)</span></span>`);
    if (pg && !pg.why) li.push(`<span title="Appels de recherche (paging) aux occasions annoncées dans le SIB1, faisceau le mieux reçu ; en 5G NSA, les téléphones sont appelés par la 4G : seuls ceux en 5G autonome (SA) le sont ici. Aucune identité n'est gardée.">paging : ${pg.messages} message(s), ${pg.records} appel(s) sur ${pg.slots} occasion(s) en ${fr(pg.seconds)} s${pg.short ? `, ${pg.short} message(s) court(s)${pg.si_change ? " (modification des SI)" : ""}${pg.etws_cmas ? " (⚠ alerte ETWS/CMAS)" : ""}` : ""}${pg.undecoded ? `, ${pg.undecoded} illisible(s)` : ""}</span>`);
    else if (pg && pg.why) li.push(`<span class="hint">paging non lu : ${cellsEsc(pg.why)}</span>`);
    return li.length ? `📈 <b>Activité</b> : ${li.join(" · ")}` : "";
  },
  nrSiHtml(c) {
    const r = c.si_read, x = c.nr_si;
    if (!r && !x) return "";
    const fr = (v) => String(v).replace(".", I18N.dec);
    if (!x || !Object.keys(x).length) return `<span class="hint">SIB2 à 5 non lus : ${cellsEsc((r && r.why) || "?")}</span>`;
    const li = [], s2 = x.sib2;
    if (s2) li.push(`resélection : priorité ${s2.priority ?? "?"}${s2.sub_priority ? ` (+${fr(s2.sub_priority)})` : ""}${s2.q_hyst_db != null ? `, hystérésis ${s2.q_hyst_db} dB` : ""}${s2.q_rxlevmin_dbm != null ? `, accès ≥ ${s2.q_rxlevmin_dbm} dBm` : ""}`);
    if (x.sib3) li.push(`voisines 5G listées : ${x.sib3.neighbours.length}${x.sib3.excluded ? `, ${x.sib3.excluded} exclue(s)` : ""}`);
    if (x.sib4) li.push(`autres porteuses 5G : ${x.sib4.length ? x.sib4.map((f) => `${fr(f.f_mhz)} MHz (${f.bands.map((b) => "n" + b).join(", ")}, priorité ${f.priority ?? "?"})`).join(", ") : "aucune"}`);
    if (x.sib9) li.push(`heure du réseau ${this.netTimeHtml(x.sib9)}`);
    if (x.sib5) li.push(`porteuses 4G annoncées : ${x.sib5.length ? x.sib5.map((f) => `${f.f_mhz != null ? fr(f.f_mhz) + " MHz" : "EARFCN " + f.earfcn} (B${f.band ?? "?"}, priorité ${f.priority ?? "?"})`).join(", ") : "aucune"}`);
    const m = (r && r.messages || []).filter((m) => m.ok);
    return `📜 <b>SIB${Object.keys(x).map((k) => k.slice(3)).sort().join(", ")}</b> : ${li.join(" · ")}${m.length ? ` <span class="hint">(RSB du PDSCH ${fr(m[0].pdsch_snr_db)} dB, ${m[0].tbs} bits${m[0].combined > 1 ? `, ${m[0].combined} réceptions combinées` : ""})</span>` : ""}`;
  },
  // Horloge d'une cellule 5G : écart à la dérive de la radio (4G) ou aux autres cellules 5G
  nrClockHtml(c) {
    if (c.clock_dev_ppm == null) return "";
    const fr = (v) => String(v).replace(".", I18N.dec);
    const d = c.clock_dev_ppm, bad = !c.clock_weak && Math.abs(d) > (c.clock_thr_ppm || 0.2);
    return `⏱️ horloge <span class="${bad ? "warnc" : "ok"}">${d > 0 ? "+" : ""}${fr(d.toFixed(3))} ppm</span> <span class="hint">(${d > 0 ? "+" : ""}${Math.round(c.clock_dev_hz)} Hz, par rapport ${c.clock_ref === "4G" ? "à la dérive de la radio mesurée en 4G" : "aux autres cellules 5G"}${c.clock_err_ppm != null ? `, ± ${fr(c.clock_err_ppm.toFixed(3))} ppm` : ""}${c.clock_check ? ` · 2e capture : ${cellsEsc(c.clock_check)}` : ""}${c.clock_weak ? " · mesurée sur moins de 3 SSB : indicative, ignorée par la vigie" : ""} ; seuil de la vigie ${fr((c.clock_thr_ppm || 0.2).toFixed(2))} ppm ; station de base : ±0,05 ppm)</span>`;
  },
  // Contenu du SIB1 5G d'une cellule (ou raison de l'échec)
  nrSib1Html(c, sr) {
    const fr = (v) => String(v).replace(".", I18N.dec);
    if (!sr.ok) return `<span class="hint">SIB1 non lu : ${cellsEsc(sr.why || "?")}${sr.pdcch ? ` (${sr.pdcch} annonce(s) PDCCH lue(s))` : ""}</span>`;
    const s = c.sib1 || {}, li = [];
    const pl = (s.plmn || []).map((p) => `${cellsEsc(p.mcc)}-${cellsEsc(p.mnc)}${p.operator ? " " + cellsEsc(p.operator) : ""}${p.reserved ? " (réservée)" : ""}`);
    if (pl.length) li.push(`<b>PLMN</b> ${pl.join(" · ")}`);
    const p0 = (s.plmn || [])[0];
    if (p0 && p0.tac != null) li.push(`TAC ${p0.tac} · NCI ${p0.nci}`);
    if (sr.carrier_mhz) li.push(`porteuse ${fr(sr.carrier_mhz[0])}–${fr(sr.carrier_mhz[1])} MHz (${fr(Math.round((sr.carrier_mhz[1] - sr.carrier_mhz[0]) * 10) / 10)} MHz, ${s.carrier_prb} RB)`);
    if (s.tdd) li.push(`TDD ${cellsEsc(s.tdd.period).replace("ms", "").replace("p", ",")} ms : ${s.tdd.dl_slots} créneaux descendants, ${s.tdd.ul_slots} montants`
      + (s.tdd.pattern2 ? ` + motif 2 (${cellsEsc(s.tdd.pattern2.period).replace("ms", "").replace("p", ",")} ms : ${s.tdd.pattern2.dl_slots} D, ${s.tdd.pattern2.ul_slots} U)` : ""));
    if (s.ssb_power_dbm != null) li.push(`SSB ${s.ssb_power_dbm} dBm${s.ssb_beams ? `, ${s.ssb_beams} faisceaux` : ""}`);
    if (s.q_rxlevmin_dbm != null) li.push(`accès ≥ ${s.q_rxlevmin_dbm} dBm`);
    if ((s.sibs || []).length) li.push(`SIB ${s.sibs.join(", ")} annoncés`);
    else if (s.sibs) li.push("aucun autre SIB annoncé");
    return `📜 <b>SIB1</b> : ${li.join(" · ")} <span class="hint">(RSB du PDSCH ${fr(sr.pdsch_snr_db)} dB, MCS ${sr.mcs}, ${sr.tbs} bits${sr.combined > 1 ? `, ${sr.combined} répétitions combinées` : ""})</span>`;
  },
  vigieOf(c, v) {
    if (!v || !v.cells) return null;
    return v.cells.find((x) => x.f_mhz === Math.round(c.f_dl_hz / 1e5) / 10 && x.pci === c.pci) || null;
  },
  // Vigie : signes de fausse antenne relais, comparés à la référence (recherches plus anciennes)
  vigieHtml(d) {
    const v = d.vigie;
    if (!v) return "";
    if (v.error) return `<p class="hint">🛡️ Vigie indisponible : ${cellsEsc(v.error)}</p>`;
    const F = this.opFilter, lvName = { fort: "signes forts", moyen: "signes moyens", faible: "signes faibles" };
    const flagged = v.cells.filter((c) => (!F || c.operator === F) && c.verdict !== "info");
    const infos = v.cells.filter((c) => (!F || c.operator === F) && c.verdict === "info");
    const glob = v.global_findings || [];
    const gWorst = ["fort", "moyen", "faible"].find((l) => glob.some((g) => g.level === l));
    const worst = ["fort", "moyen", "faible"].find((l) => flagged.some((c) => c.verdict === l) || gWorst === l);
    const fmt = (t) => new Date(t * 1000).toLocaleDateString(I18N.locale, { day: "numeric", month: "short" });
    const ref = v.reference || {};
    const rule = vigieRule, li = vigieLi;
    let h = `<div class="cl-vigie lvb-${worst || "ok"}"><h3>🛡️ Vigie <span class="hint">(fausses antennes relais : IMSI catcher, SMS blaster)</span>
      ${worst ? `<span class="tag lv-${worst}">${lvName[worst]}</span>` : '<span class="tag ok">rien d\'anormal</span>'}</h3>
      <p class="hint">Référence : ${ref.n_searches ? `${ref.n_searches} recherche(s) plus ancienne(s), du ${fmt(ref.first)} au ${fmt(ref.last)}, ${ref.n_cells} cellules` : "aucune recherche plus ancienne : seules les règles sans référence s'appliquent (PLMN de test, 2G annoncée…). Refais des recherches à des jours et heures différents."}
      · ${v.n_cells} cellule(s) confirmée(s) examinée(s).</p>`;
    h += '<p id="cl-gd-flag"></p>';     // rempli par Garde.flag() : alerte récente de la garde 2G
    const pf = v.profile;
    if (pf) {
      const why = (pf.why || []).filter((w) => w.kind === pf.kind || pf.kind === "les_deux");
      // d'où vient le profil : les cellules (ou la recherche entière) qui portent ces signes, détaillés ci-dessous
      const codes = new Set(why.map((w) => w.code));
      const src = v.cells.filter((c) => c.findings.some((x) => codes.has(x.code))).map((c) => `${frNum(c.f_mhz, 1)} MHz · PCI ${c.pci ?? "—"}`);
      if (glob.some((g) => codes.has(g.code))) src.push(L("signe général de la recherche"));
      h += `<p class="cl-vg-profile"><b>Profil probable :</b> <span class="tag lv-${worst}">${L(Cells.PROFILE[pf.kind])}</span> — ${cellsEsc(L(pf.text))}
        ${src.length ? `<br><span class="hint"><span>d'après les signes de</span> ${src.map(cellsEsc).join(" ; ")}</span>` : ""}
        <br><span class="hint">Seuls quelques signes distinguent les deux usages (inscriptions à la chaîne et brouillage de la 4G pour le SMS blaster ; fausse cellule 4G/5G, appels par IMSI, réenregistrement fréquent pour l'IMSI catcher) : profil à prendre comme une piste.</span></p>`;
    }
    if (flagged.length) h += flagged.map((c) => `<div class="cl-vg-cell"><b>${frNum(c.f_mhz, 1)} MHz</b> ${cellsEsc(c.band)} · ${cellsEsc(c.operator)} · PCI ${c.pci ?? "—"} <span class="tag lv-${c.verdict}">${c.verdict}</span>
      <ul>${c.findings.map(li).join("")}</ul></div>`).join("");
    const gl = glob.filter((g) => g.level !== "info"), gi = glob.filter((g) => g.level === "info");
    if (gl.length) h += `<ul>${gl.map(li).join("")}</ul>`;
    if (gi.length || infos.length) {
      h += `<details><summary class="hint">Informations (${gi.length + infos.length})</summary><ul>${gi.map(li).join("")}${infos.map((c) => c.findings.map((x) => `<li${rule(x)}><span class="lv-info">info</span> — ${frNum(c.f_mhz, 1)} MHz ${cellsEsc(L(c.operator))} : ${cellsEsc(L(x.text))}</li>`).join("")).join("")}</ul></details>`;
    }
    h += `<p class="hint">Réception seule : la vigie juge ce que les antennes diffusent (identité, zone, configuration, balises 2G), pas ce qu'une antenne fait à un téléphone. Aucun signe n'est une preuve (nouvelle antenne, travaux) ; une fausse antenne ne tourne souvent que quelques minutes (un SMS blaster passe souvent en voiture), d'où l'intérêt de recherches régulières. Deux signes moyens comptent comme un fort.</p></div>`;
    return h;
  },
  // Heure diffusée par le réseau (SIB16 4G, SIB9 5G) ; l'écart à l'horloge du PC est jugé par la vigie
  netTimeHtml(v) {
    if (!v || !v.time) return '<span class="hint">annoncée sans heure</span>';
    const d = new Date(v.utc_unix * 1000), off = v.local_offset_min;
    const iso = d.toISOString().replace("T", " ").slice(0, 22).replace(".", I18N.dec);
    return `${iso} UTC${off != null ? ` <span class="hint">(heure locale UTC${off >= 0 ? "+" : "−"}${Math.abs(off) / 60 % 1 ? String(Math.abs(off) / 60).replace(".", I18N.dec) : Math.abs(off) / 60} h${v.dst && v.dst !== "aucune" ? ", heure d'été " + cellsEsc(v.dst) : ""})</span>` : ""}${v.leap_s != null ? ` <span class="hint">GPS−UTC ${v.leap_s} s</span>` : ""}`;
  },
  PROFILE: { imsi_catcher: "IMSI catcher", sms_blaster: "SMS blaster", les_deux: "IMSI catcher ou SMS blaster", indetermine: "type indéterminé" },
  sibContent(c) {
    const out = {};
    for (const si of c.si || []) Object.assign(out, (si.message || {}).content || {});
    return out;
  },
  // Contenu lisible d'un message SI (pycrate). Les PCI des voisines ne sont pas transmis : seulement leur nombre.
  sibHtml(content) {
    if (!content) return "";
    const f = (x) => (x == null ? "?" : String(x).replace(".", I18N.dec));
    const pr = (p) => (p != null ? ` <span class="hint">prio ${p}</span>` : "");
    const li = [];
    for (const [k, v] of Object.entries(content)) {
      if (k === "2") li.push(`<b>SIB2</b> : signal de référence ${f(v.rs_power_dbm)} dBm par sous-porteuse${v.ul ? ` ; montant ${f(v.ul.f_mhz)} MHz${v.ul_bw_mhz ? " (" + f(v.ul_bw_mhz) + " MHz)" : ""}` : " ; montant : écart duplex standard"}
        ; 5G NSA ${v.nr_nsa ? '<span class="ok">oui</span>' : "non"}${v.barring ? ` ; restrictions d'accès : ${Object.entries(v.barring).map(([a, b]) => a === "urgences" ? (b ? "urgences bloquées" : "urgences libres") : `${a} ${cellsEsc(b)}`).join(", ")}` : " ; pas de restriction d'accès"}${v.volte_skip ? " (exemptions VoLTE/SMS)" : ""}${v.mbsfn ? " ; MBSFN (diffusion)" : ""}`);
      else if (k === "3") li.push(`<b>SIB3</b> : priorité de cette porteuse ${f(v.priority)} (0–7, la plus haute est préférée en veille) ; niveau minimal ${f(v.q_rxlevmin_dbm)} dBm ; mesure les voisines sous ${f(v.s_intra_search_db)} dB${v.t_reselection_s != null ? ` ; changement après ${v.t_reselection_s} s` : ""}`);
      else if (k === "4") li.push(`<b>SIB4</b> : ${v.n_neighbors} voisine(s) sur la même fréquence listée(s)${v.n_excluded ? `, ${v.n_excluded} exclue(s)` : ""} <span class="hint">(identifiants non affichés)</span>`);
      else if (k === "5") li.push(`<b>SIB5</b> : autres porteuses 4G : ${v.carriers.map((x) => `${f(x.f_mhz)} MHz${x.band ? " B" + x.band : ""}${pr(x.priority)}`).join(" · ") || "aucune"}`);
      else if (k === "6") li.push(`<b>SIB6</b> : 3G (UMTS) : ${v.utra_fdd.map((x) => `${f(x.f_mhz)} MHz${x.name ? " " + cellsEsc(x.name) : ""}${pr(x.priority)}`).join(" · ") || "aucune"}`);
      else if (k === "7") li.push(`<b>SIB7</b> : 2G (GSM) : ${v.geran.map((x) => `${f(x.f_mhz)} MHz (${x.band})${x.following ? ` + ${x.following}` : ""}${pr(x.priority)}`).join(" · ")}`);
      else if (k === "24") li.push(`<b>SIB24</b> : 5G autonome (SA) : ${v.nr.map((x) => `${f(x.f_mhz)} MHz${pr(x.priority)}`).join(" · ")}`);
      else if (k === "16") li.push(`<b>SIB16</b> : heure du réseau ${this.netTimeHtml(v)}`);
      else if (k === "12") li.push(`<b>SIB12</b> : <span class="warnc">alerte FR-Alert (CMAS) diffusée</span>, segment ${v.segment}`);
      else if (k === "10" || k === "11") li.push(`<b>SIB${k}</b> : <span class="warnc">alerte ETWS diffusée</span>`);
      else li.push(`<b>SIB${cellsEsc(k)}</b> <span class="hint">(contenu non résumé)</span>`);
    }
    return li.length ? `<ul class="cl-sib">${li.map((x) => `<li>${x}</li>`).join("")}</ul>` : "";
  },
  // Ce que les cellules lues annoncent, par opérateur (SIB2, 5, 6, 7, 24) + résultat de la recherche ciblée
  announcedHtml(d) {
    const a = d.announced || {};
    if (!a.operators || !a.operators.length) {
      return d.pycrate === false && d.cells.some((c) => (c.si || []).some((s) => s.hex))
        ? '<p class="hint">Le contenu des SIB 2 et suivants demande le décodeur ASN.1 <b>pycrate</b> : <code>.venv/bin/pip install pycrate</code>, puis relance le serveur.</p>' : "";
    }
    const f = (x) => String(x).replace(".", I18N.dec), F = this.opFilter;
    const shownOps = a.operators.filter((o) => !F || o.operator === F);
    if (!shownOps.length) return "";
    let h = `<h3 style="margin-top:12px">📣 Ce que le réseau annonce <span class="hint">(SIB 2 à 24 des cellules lues)</span></h3><div class="cl-ops">`;
    for (const o of shownOps) {
      const car = o.carriers.map((x) => `<span class="tag ${x.found ? "" : "warnc"}" title="${x.found ? "reçue" + (x.snr_db != null ? ", RSB " + frNum(x.snr_db) + " dB" : "") : "annoncée mais pas trouvée"}${x.priority != null ? " · priorité " + x.priority : ""}${x.meas_bw_mhz ? " · mesure sur " + x.meas_bw_mhz + " MHz" : ""}">${x.found ? "✓" : "✗"} ${f(x.f_mhz)}${x.band ? " B" + x.band : ""}${x.priority != null ? " · p" + x.priority : ""}</span>`).join(" ");
      const lines = [`4G : ${car || "—"}`,
        `5G : ${o.nr_nsa === true ? '<span class="ok">NSA (accrochée à la 4G)</span>' : o.nr_nsa === false ? "non annoncée" : "?"}${o.nr.length ? " · SA " + o.nr.map((x) => f(x.f_mhz) + " MHz").join(", ") : ""}`,
        `3G : ${o.utra.length ? o.utra.map((x) => `${f(x.f_mhz)} MHz`).join(", ") : "non annoncée"}`,
        `2G : ${o.geran.length ? o.geran.map((x) => `${f(x.f_mhz)} MHz`).join(", ") : "non annoncée"}`];
      if (o.alerts.length) lines.push(`<span class="warnc">⚠ ${o.alerts.join(", ")}</span>`);
      h += `<div class="cl-op"><b>${cellsEsc(o.operator)}</b><br>${lines.map((x) => `<span class="hint">${x}</span>`).join("<br>")}</div>`;
    }
    h += "</div>";
    const targeted = (d.targeted || []).filter((t) => !F || t.operators.includes(F));
    if (targeted.length) {
      h += `<p style="margin:6px 0">🎯 Recherche ciblée : ${targeted.map((t) => `<span class="tag ${t.found ? "" : "warnc"}">${f(t.f_mhz)} MHz (${t.operators.map(cellsEsc).join(", ")}) : ${t.found ? "trouvée ✓" : "pas reçue"}</span>`).join(" ")}</p>`;
    } else if (!(d.targeted || []).length && a.missing && a.missing.length) {
      h += `<p class="hint">${a.missing.length} porteuse(s) annoncée(s) pas trouvée(s) (✗) : coche « Chercher ensuite les porteuses annoncées » pour une capture ciblée plus sensible.</p>`;
    }
    h += `<p class="hint">✓ reçue ici · ✗ annoncée mais pas trouvée : l'opérateur la configure, mais elle n'est pas émise par les sites que tu reçois, ou trop faible ici (une même liste sert souvent à toute une région). « p » = priorité de resélection (0–7) : en veille, le téléphone préfère la plus haute quand elle est assez forte.</p>`;
    return h;
  },
  bind(box) {
    $$("button[data-cl]", box).forEach((b) => (b.onclick = () => {
      const r = $(`tr[data-cld="${b.dataset.cl}"]`, box);
      r.hidden = !r.hidden;
    }));
  },
  help() {
    return `<p class="hint" style="font-size:13px;margin-top:10px">💡 <b>PCI</b> : identifiant physique (0–503), réutilisé de loin en loin ; il se lit dans les signaux de synchronisation.
      <b>EARFCN</b> : numéro de canal de la porteuse. <b>TAC</b> : zone de suivi (groupe de stations où un téléphone en veille peut bouger sans se signaler).
      <b>ECI</b> : identité unique de la cellule chez l'opérateur = n° de station (eNB) × 256 + n° de secteur. <b>Antennes</b> : 2 ou 4 = diversité d'émission.
      <b>Signal</b> : puissance du signal de référence (relative au maximum de la radio) et rapport signal/bruit mesurés.
      Un SIB1 « illisible » sur une porteuse où deux cellules du même site arrivent à niveau égal est normal : leurs données se superposent (déplace l'antenne).<br>
      ⚠️ TAC + ECI permettent de retrouver l'emplacement exact des antennes sur les cartes publiques, donc à peu près le tien : ne les publie pas.</p>`;
  },
};

// Veille : recherches relancées à intervalle régulier, jugées par la vigie (journal + alertes)
const Veille = {
  st: null,
  init() {
    $("#vl-start").onclick = () => this.start();
    $("#vl-stop").onclick = () => this.stop();
    $("#vl-now").onclick = async () => this.show(await api("/api/veille/now", { method: "POST" }));
    WS.on("veille", (m) => this.show(m));
    WS.on("veille_round", () => this.load());
    $("#vl-dg-h").onchange = () => this.digest();
    $("#vl-clear").onclick = () => this.del(null);
    WS.on("veille_alert", (m) => this.alert(m));
    this.load();
    setInterval(() => this.st && this.st.running && this.showStatus(this.st), 15000);
  },
  async start() {
    const bands = $$("#cl-bands input").filter((c) => c.checked).map((c) => c.dataset.band);
    if (!bands.length) return toast("Choisis au moins une bande.", true);
    if (window.Notification && Notification.permission === "default") Notification.requestPermission();
    const body = { interval_min: +$("#vl-int").value, bands, targeted: $("#vl-tgt").checked,
      antenna: Antennas.cur() ? Antennas.byId(Antennas.cur()).name : "", rf_filter: Antennas.fmFilter() ? "coupe-bande FM 88–108 MHz" : "" };
    this.show(await api("/api/veille/start", { method: "POST", body }));
    toast("Veille démarrée : premier tour tout de suite.");
  },
  async stop() { this.show(await api("/api/veille/stop", { method: "POST" })); },
  // Retire des tours du journal (times : heures des tours ; null : tout), et si la case est cochée leurs recherches
  async del(times) {
    const searches = $("#vl-del-s").checked;
    const n = times ? times.length : (this.rows || []).length;
    const msg = (times ? "Retirer ce tour du journal de la veille ?" : `Vider le journal de la veille (${n} ligne(s)) ?`)
      + (searches ? "\n\nLes recherches faites par ces tours seront aussi supprimées (le résumé « Ce qui a changé » en dépend)."
        : "\n\nLes recherches restent dans la liste et dans le résumé « Ce qui a changé ».");
    if (!n || !confirm(L(msg))) return;
    const r = await api("/api/veille/journal/delete", { method: "POST", body: { times, searches } });
    toast(L(`${r.removed} ligne(s) retirée(s) du journal`) + (searches ? L(`, ${r.searches} recherche(s) supprimée(s)`) : "") + ".");
    if (r.searches) Cells.load();
    this.load();
  },
  async load() {
    const d = await api("/api/veille").catch(() => null);
    if (!d) return;
    this.show(d.status);
    this.journal(d.journal);
    this.digest();
  },
  // Résumé d'une période : cellules nouvelles, disparues, intermittentes (vues dans combien de recherches), signes
  // de la vigie (persistants ou isolés), charge 4G par opérateur, comparés à la période précédente
  async digest() {
    const d = await api(`/api/veille/digest?hours=${$("#vl-dg-h").value}`).catch(() => null);
    $("#vl-dg-card").hidden = !d || !d.n_searches;
    this.sec();
    if (!d || !d.n_searches) return;
    const fr = (v) => String(v).replace(".", I18N.dec);
    const per = { 1: "l'heure précédente", 6: "les 6 h précédentes", 24: "les 24 h précédentes", 168: "la semaine précédente" }[$("#vl-dg-h").value] || "la période précédente";
    const ref = d.ref_kind === "aucune" ? "aucune recherche plus ancienne : rien à comparer"
      : `comparé à ${d.ref_kind === "période précédente" ? per : "toutes les recherches plus anciennes"} (${d.n_ref} recherche${d.n_ref > 1 ? "s" : ""})`;
    const row = (x, extra) => `<tr><td>${x.gen}</td><td>${fr(x.f_mhz.toFixed(x.gen === "5G" ? 2 : 1))} MHz</td><td>${cellsEsc(x.ident)}</td><td>${cellsEsc(x.operator)}</td>
      <td class="num">${x.seen}/${x.covered}</td><td class="num">${extra}</td><td class="num">${x.snr_db != null ? fr(x.snr_db) + " dB" : "—"}</td></tr>`;
    const table = (title, xs, col, val, hint) => !xs.length ? "" : `<h4>${title} (${xs.length})</h4><p class="hint">${hint}</p><table><thead><tr><th></th><th>Fréquence</th><th>Identité</th><th>Opérateur</th><th>Vue</th><th>${col}</th><th>RSB max</th></tr></thead><tbody>${xs.map((x) => row(x, val(x))).join("")}</tbody></table>`;
    let h = `<p class="hint">${d.n_searches} recherche${d.n_searches > 1 ? "s" : ""} sur la période, ${ref} · ${d.n_steady} cellule(s) régulières sans changement. « Vue » : nombre de recherches où la cellule a été vue, sur celles qui exploraient sa bande.</p>`;
    h += table("🆕 Nouvelles et régulières", d.new, "Avant", (x) => x.before || "—", "Vues dans au moins la moitié des recherches de la période, jamais avant : nouvel émetteur (ou nouveau réglage de l'opérateur). C'est la liste à regarder.");
    h += table("👋 Disparues", d.gone, "Maintenant", (x) => x.now, "Régulières avant, plus vues du tout : arrêt (maintenance, veille nocturne) ou émetteur qui n'était que de passage.");
    h += table("〰️ Intermittentes", d.intermittent, "Avant", (x) => x.before || "—", "Vues moins d'une fois sur deux : en général des cellules lointaines, à la limite de la réception. Ce sont elles qui « apparaissent » et « disparaissent » dans le journal.");
    if (!d.new.length && !d.gone.length) h += `<p class="ok">Aucune cellule nouvelle ni disparue parmi les cellules régulières.</p>`;
    const st = d.stations;
    if (st) {
      const srow = (x, extra) => `<tr><td>${cellsEsc(x.operator)}</td><td>${x.enb_id}</td><td>${x.bands.map((b) => `<span class="tag">${cellsEsc(b)}</span>`).join(" ")}</td>
        <td class="num">${x.n_cells}</td><td class="num">${x.seen}/${x.covered}</td><td class="num">${extra}</td><td class="num">${x.snr_db != null ? fr(x.snr_db) + " dB" : "—"}</td></tr>`;
      const stable = (title, xs, col, val, hint) => !xs.length ? "" : `<h4>${title} (${xs.length})</h4><p class="hint">${hint}</p><table><thead><tr><th>Opérateur</th><th>Station (eNB)</th><th>Bandes</th><th>Cellules</th><th>Vue</th><th>${col}</th><th>RSB max</th></tr></thead><tbody>${xs.map((x) => srow(x, val(x))).join("")}</tbody></table>`;
      h += stable("🗼 Stations nouvelles", st.new, "Avant", (x) => x.before, "Stations de base 4G vues dans au moins la moitié des recherches de la période, jamais avant alors que leurs bandes étaient explorées. Une vraie nouvelle station est rare : à regarder, surtout si elle est reçue fort.");
      h += stable("🗼 Stations disparues", st.gone, "Maintenant", (x) => x.now, "Régulières avant, plus vues du tout : arrêt, travaux, ou station qui n'était que de passage.");
      if (!st.new.length && !st.gone.length && st.n_steady) h += `<p class="ok">${st.n_steady} station(s) de base 4G régulières, aucune nouvelle ni disparue.</p>`;
    }
    if (d.signs.length) {
      h += `<h4>🛡️ Signes de la vigie (${d.signs.length})</h4><table><thead><tr><th>Niveau</th><th>Signe</th><th>Recherches</th><th>Détail</th></tr></thead><tbody>`;
      for (const s of d.signs) h += `<tr><td><span class="tag lv-${s.level}">${s.level}</span></td><td>${cellsEsc(s.name || s.code)}${s.where ? `<br><span class="hint">${cellsEsc(s.where)}</span>` : ""}</td>
        <td class="num">${s.n}/${d.n_searches}${s.persistent ? "" : ' <span class="hint">(isolé)</span>'}</td><td class="hint">${cellsEsc(L(s.text))}</td></tr>`;
      h += `</tbody></table><p class="hint">Un signe vu dans une seule recherche est souvent une mesure perturbée ; un signe qui revient mérite d'ouvrir les recherches concernées.</p>`;
    } else h += `<p class="ok">Aucun signe de la vigie sur la période.</p>`;
    const loads = d.loads.filter((l) => l.operator !== Cells.UNKNOWN);
    if (loads.length) h += `<h4>📈 Charge 4G moyenne</h4><p>${loads.map((l) => `${cellsEsc(l.operator)} : <b>${fr(Math.round(l.load_pct))} %</b>${l.before_pct != null ? ` <span class="hint">(avant : ${fr(Math.round(l.before_pct))} %)</span>` : ""}`).join(" · ")}</p>`;
    $("#vl-digest").innerHTML = h;
  },
  // Section « Veille » (sous la recherche, repliée) : visible s'il y a un résumé ou un journal ; résumé d'une ligne dans le titre
  sec() {
    const rows = this.rows || [], done = rows.filter((r) => r.status === "fait");
    $("#vl-sec").hidden = $("#vl-dg-card").hidden && $("#vl-card").hidden;
    const last = done[0], alerts = done.filter((r) => r.verdict === "moyen" || r.verdict === "fort").length;
    $("#vl-sum").innerHTML = !last ? "" : ` : ${done.length} tour(s), dernier le ${new Date(last.t * 1000).toLocaleString(I18N.locale, { dateStyle: "short", timeStyle: "short" })}`
      + (alerts ? ` · <span class="lv-moyen">${alerts} alerte(s)</span>` : " · aucune alerte");
  },
  show(st) {
    this.st = st;
    $("#vl-start").disabled = !!st.running;
    $("#vl-stop").disabled = !st.running;
    $("#vl-now").disabled = !st.running;
    this.showStatus(st);
  },
  showStatus(st) {
    let t = st.running ? `<b>en marche</b> · ${st.rounds} tour(s) · ${cellsEsc(L(st.message || ""))}` : "arrêtée";
    if (st.running && st.next_at) {
      const s = Math.max(0, Math.round(st.next_at - Date.now() / 1000));
      t += " · " + (s > 0 ? L(`prochain tour dans ${Math.floor(s / 60)} min ${s % 60} s`) : L("prochain tour maintenant"));
    }
    $("#vl-status").innerHTML = t;
  },
  journal(rows) {
    $("#vl-card").hidden = !rows.length;
    this.rows = rows;
    this.sec();
    if (!rows.length) return;
    const tm = (t) => new Date(t * 1000).toLocaleString(I18N.locale, { dateStyle: "short", timeStyle: "short" });
    const lv = (v) => v && v !== "info" ? `<span class="tag lv-${v}">${v}</span>` : '<span class="tag ok">rien</span>';
    const fr = (v) => String(v).replace(".", I18N.dec);
    const cl = (xs) => !xs.length ? "—" : `<span title="${xs.map((c) => `${fr(c.f_mhz.toFixed(1))} MHz ${cellsEsc(c.operator)}`).join(" · ")}">${xs.length}</span>`;
    let h = this.chart(rows) + this.loadChart(rows) + `<table><thead><tr><th>Heure</th><th>Vigie</th><th>Cellules</th><th>Signes</th><th title="Cellules vues à ce tour mais pas au précédent (liste au survol)">Apparues</th><th title="Cellules vues au tour précédent mais pas à celui-ci (liste au survol)">Disparues</th><th></th></tr></thead><tbody>`;
    const bin = (r) => `<td><button class="vl-del inline" data-t="${r.t}" title="Retirer ce tour du journal">🗑</button></td>`;
    for (const r of rows.slice(0, 100)) {
      if (r.status !== "fait") {
        h += `<tr><td>${tm(r.t)}</td><td colspan="5" class="hint">${cellsEsc(r.status)} : ${cellsEsc(r.reason || "")}</td>${bin(r)}</tr>`;
        continue;
      }
      const signs = r.flagged.map((c) => `${fr(c.f_mhz.toFixed(1))} ${cellsEsc(c.operator)} <span class="lv-${c.verdict}">${c.verdict}</span> <span class="hint">(${(c.sign_names || c.signs).map(cellsEsc).join(", ")})</span>`)
        .concat(r.global_findings.map((g) => `<span class="lv-${g.level}">${g.level}</span> <span class="hint">${cellsEsc(g.name || g.code)}</span>`)).join("<br>");
      const gone = r.exists === false;
      h += `<tr${gone ? ' title="Recherche supprimée depuis"' : ` class="vl-row" data-id="${cellsEsc(r.id)}" title="Ouvrir cette recherche"`}><td>${tm(r.t)}${r.stopped ? ' <span class="hint">(interrompue)</span>' : ""}${gone ? ' <span class="hint">(recherche supprimée)</span>' : ""}</td><td>${lv(r.verdict)}${r.profile ? `<br><span class="hint">${L(Cells.PROFILE[r.profile])}</span>` : ""}</td>
        <td class="num">${r.n_cells ?? "—"}</td><td>${signs || "—"}</td><td class="num">${cl(r.appeared)}</td><td class="num">${cl(r.gone)}</td>${bin(r)}</tr>`;
    }
    $("#vl-journal").innerHTML = h + `</tbody></table><p class="hint">Clic sur une ligne : ouvre la recherche. Apparues et disparues : survol pour la liste ; la plupart sont des cellules lointaines vues un tour sur deux — le résumé « Ce qui a changé » ne garde que les changements durables.</p>`;
    $$(".vl-row", $("#vl-journal")).forEach((tr) => (tr.onclick = () => { $("#cl-list").value = tr.dataset.id; Cells.show(tr.dataset.id); }));
    $$(".vl-del", $("#vl-journal")).forEach((b) => (b.onclick = (e) => { e.stopPropagation(); this.del([+b.dataset.t]); }));
  },
  // Historique de la veille : nombre de cellules par tour (courbe) et verdict de la vigie (points colorés)
  chart(rows) {
    const pts = rows.filter((r) => r.status === "fait" && r.n_cells != null).sort((a, b) => b.t - a.t).slice(0, 288).reverse();
    if (pts.length < 2) return "";
    const W = 720, H = 120, L = 34, R = 8, T = 10, B = 22;
    const t0 = pts[0].t, t1 = pts[pts.length - 1].t, ns = pts.map((r) => r.n_cells);
    const nmax = Math.max(...ns) + 1, nmin = Math.max(0, Math.min(...ns) - 2);     // échelle resserrée : les variations se voient
    const X = (t) => L + (W - L - R) * (t1 > t0 ? (t - t0) / (t1 - t0) : 0.5), Y = (n) => H - B - (H - T - B) * (n - nmin) / (nmax - nmin);
    const col = { fort: "var(--bad)", moyen: "var(--warn)", faible: "#e3d26f" };
    const tm = (t) => new Date(t * 1000).toLocaleString(I18N.locale, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    let s = `<svg class="vl-chart" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Cellules et verdicts de la vigie au fil des tours">
      <line x1="${L}" y1="${Y(nmin)}" x2="${W - R}" y2="${Y(nmin)}" stroke="currentColor" stroke-opacity=".3"/>
      <text x="${L - 4}" y="${Y(nmax) + 4}" text-anchor="end" font-size="10" fill="currentColor" opacity=".7">${nmax}</text>
      <text x="${L - 4}" y="${Y(nmin) + 4}" text-anchor="end" font-size="10" fill="currentColor" opacity=".7">${nmin}</text>
      <text x="${L}" y="${H - 6}" font-size="10" fill="currentColor" opacity=".7">${tm(t0)}</text>
      <text x="${W - R}" y="${H - 6}" text-anchor="end" font-size="10" fill="currentColor" opacity=".7">${tm(t1)}</text>
      <polyline fill="none" stroke="var(--accent2)" stroke-width="1.5" points="${pts.map((r) => `${X(r.t).toFixed(1)},${Y(r.n_cells).toFixed(1)}`).join(" ")}"/>`;
    for (const r of pts) {
      const c = col[r.verdict];
      s += `<circle cx="${X(r.t).toFixed(1)}" cy="${Y(r.n_cells).toFixed(1)}" r="${c ? 4 : 2}" fill="${c || "var(--accent2)"}"><title>${tm(r.t)} : ${r.n_cells} cellule(s), vigie ${r.verdict && r.verdict !== "info" ? r.verdict : "rien"}</title></circle>`;
    }
    return s + `</svg><p class="hint">Courbe : cellules confirmées à chaque tour (${pts.length} derniers tours) · points colorés : signes faibles, moyens ou forts relevés par la vigie.</p>`;
  },
  // Charge 4G au fil des tours : une courbe par opérateur (moyenne de ses cellules mesurées), détail au survol.
  // Teintes : palette catégorielle de référence (pas sombre), ordre fixe par opérateur, jamais selon le rang.
  OP_COLORS: { "Bouygues Telecom": "#338ced", Orange: "#e76624", SFR: "#00a888", Free: "#d28e05" },
  loadChart(rows) {
    const pts = rows.filter((r) => r.status === "fait" && (r.loads || []).length).sort((a, b) => b.t - a.t).slice(0, 288).reverse();
    if (pts.length < 2) return "";
    const fr = (v) => String(v).replace(".", I18N.dec);
    const tm = (t) => new Date(t * 1000).toLocaleString(I18N.locale, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    // par tour et par opérateur : moyenne des cellules au signal suffisant (les faibles seulement s'il n'y en a pas d'autre)
    const series = new Map();
    for (const r of pts) {
      const by = new Map();
      for (const c of r.loads) by.set(c.operator, [...(by.get(c.operator) || []), c]);
      for (const [op, cs] of by) {
        const use = cs.some((c) => !c.weak) ? cs.filter((c) => !c.weak) : cs;
        const v = use.reduce((a, c) => a + c.load_pct, 0) / use.length;
        series.set(op, [...(series.get(op) || []), { t: r.t, v, cs }]);
      }
    }
    const ops = [...series.keys()].filter((op) => series.get(op).length >= 2)
      .sort((a, b) => Object.keys(this.OP_COLORS).indexOf(a) - Object.keys(this.OP_COLORS).indexOf(b));
    if (!ops.length) return "";
    const color = (op) => this.OP_COLORS[op] || "#9887ef";
    const W = 720, H = 150, L = 34, R = 120, T = 10, B = 22;
    const t0 = pts[0].t, t1 = pts[pts.length - 1].t;
    const X = (t) => L + (W - L - R) * (t1 > t0 ? (t - t0) / (t1 - t0) : 0.5), Y = (v) => H - B - (H - T - B) * v / 100;
    let s = `<svg class="vl-chart" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Charge 4G moyenne par opérateur au fil des tours">`;
    for (const g of [0, 50, 100]) {
      s += `<line x1="${L}" y1="${Y(g)}" x2="${W - R}" y2="${Y(g)}" stroke="currentColor" stroke-opacity="${g ? 0.12 : 0.3}"/>
        <text x="${L - 4}" y="${Y(g) + 4}" text-anchor="end" font-size="10" fill="currentColor" opacity=".7">${g} %</text>`;
    }
    s += `<text x="${L}" y="${H - 6}" font-size="10" fill="currentColor" opacity=".7">${tm(t0)}</text>
      <text x="${W - R}" y="${H - 6}" text-anchor="end" font-size="10" fill="currentColor" opacity=".7">${tm(t1)}</text>`;
    const ends = [];
    for (const op of ops) {
      const sr = series.get(op);
      s += `<polyline fill="none" stroke="${color(op)}" stroke-width="2" stroke-linejoin="round" points="${sr.map((p) => `${X(p.t).toFixed(1)},${Y(p.v).toFixed(1)}`).join(" ")}"/>`;
      for (const p of sr) {
        const det = p.cs.map((c) => `${fr(c.f_mhz.toFixed(1))} MHz : ${c.weak ? "≤ " : ""}${fr(Math.round(c.load_pct))} %`).join("\n");
        s += `<circle cx="${X(p.t).toFixed(1)}" cy="${Y(p.v).toFixed(1)}" r="4" fill="${color(op)}" stroke="var(--panel)" stroke-width="2"><title>${tm(p.t)} — ${cellsEsc(op)} : ${fr(Math.round(p.v))} % en moyenne\n${det}</title></circle>`;
      }
      ends.push({ op, y: Y(sr[sr.length - 1].v) });
    }
    // étiquettes directes en bout de courbe, écartées d'au moins 12 px
    ends.sort((a, b) => a.y - b.y).forEach((e, i, a) => { if (i && e.y - a[i - 1].y < 12) e.y = a[i - 1].y + 12; });
    for (const e of ends) s += `<text x="${W - R + 8}" y="${(e.y + 4).toFixed(1)}" font-size="11" fill="var(--text)"><tspan fill="${color(e.op)}">●</tspan> ${cellsEsc(e.op)}</text>`;
    const legend = ops.map((op) => `<span style="white-space:nowrap"><span style="color:${color(op)}">●</span> ${cellsEsc(op)}</span>`).join(" · ");
    return s + `</svg><p class="hint">Charge 4G descendante : part moyenne des blocs de ressources occupés, par opérateur (${legend}). Survol d'un point : détail par cellule. Les cellules au signal faible (« ≤ », majorant) ne comptent que si l'opérateur n'en a pas d'autre.</p>`;
  },
  alert(m) {
    const what = m.flagged.filter((c) => ["moyen", "fort"].includes(c.verdict)).map((c) => `${frNum(c.f_mhz, 1)} MHz ${c.operator} (${c.verdict})`)
      .concat(m.global_findings.filter((g) => ["moyen", "fort"].includes(g.level)).map((g) => L(g.text).slice(0, 80)));
    const msg = `🛡️ Vigie : signes ${m.verdict}s${m.profile ? ` (${L(Cells.PROFILE[m.profile])})` : ""} — ${what.join(" ; ")}`;
    toast(msg, true);
    if (window.Notification && Notification.permission === "granted") new Notification("HackRF Lab — vigie", { body: L(msg) });
  },
};
const LOAD_WEAK_DB = 6;   // sous ce RSB, la charge est un majorant (voisines sur la même porteuse)
function cellsEsc(v) { return String(v ?? "").replace(/[<>&"]/g, ""); }

// ------------------------------------------------------------------ garde 2G (balises GSM en continu)
// un signe de la vigie : niveau coloré, texte, et règle au survol (ⓘ) — carte Vigie et journal de la garde
function vigieRule(x) {
  return x.rule ? ` title="${cellsEsc(`${L("Règle")} ${x.code} v${x.rule.v} · ${L("d'après")} ${L(x.rule.src)} · ${L("fausses alertes connues")} : ${L(x.rule.fp)}`)}"` : "";
}
function vigieLi(x) {
  return `<li${vigieRule(x)}><span class="lv-${x.level}">${x.level}</span> — ${cellsEsc(L(x.text))}${x.rule ? ' <span class="hint">ⓘ</span>' : ""}</li>`;
}

const Garde = {
  st: null, rows: [],
  init() {
    $("#gd-start").onclick = () => this.start();
    $("#gd-stop").onclick = async () => this.show(await api("/api/garde/stop", { method: "POST" }));
    $("#gd-clear").onclick = async () => {
      if (!this.rows.length || !confirm(L(`Vider le journal de la garde (${this.rows.length} événement(s)) ?`))) return;
      await api("/api/garde/journal/clear", { method: "POST" });
      this.load();
    };
    WS.on("garde", (m) => this.show(m));
    WS.on("garde_event", () => this.load());
    WS.on("garde_alert", (m) => this.alert(m));
    this.load();
  },
  async start() {
    const bands = [["900", "#gd-900"], ["1800", "#gd-1800"]].filter(([, id]) => $(id).checked).map(([b]) => b);
    if (!bands.length) return toast("Choisis au moins une bande GSM.", true);
    if (window.Notification && Notification.permission === "default") Notification.requestPermission();
    this.show(await api("/api/garde/start", { method: "POST", body: { interval_s: +$("#gd-int").value, bands, uplink: $("#gd-ul").checked } }));
    toast("Garde 2G démarrée : les balises connues sont celles des recherches enregistrées, puis celles que la garde voit longtemps.");
  },
  async load() {
    const d = await api("/api/garde").catch(() => null);
    if (!d) return;
    this.rows = d.journal;
    this.show(d.status);
    this.journal(d.journal);
    this.flag();
  },
  // ligne de la carte Vigie : dernière alerte de la garde (moyen ou fort) des dernières 24 h
  flag() {
    const el = $("#cl-gd-flag");
    if (!el) return;
    const e = this.rows.find((r) => (r.verdict === "moyen" || r.verdict === "fort") && r.t > Date.now() / 1000 - 86400);
    if (!e) { el.innerHTML = ""; return; }
    const tm = new Date(e.t * 1000).toLocaleTimeString(I18N.locale, { hour: "2-digit", minute: "2-digit" });
    el.innerHTML = `<a href="#" class="lv-${e.verdict}">${L(`📡 Garde 2G : alerte à ${tm}, balise ${frNum(e.f_mhz, 1)} MHz`)}</a> <span class="tag lv-${e.verdict}">${e.verdict}</span>${e.profile ? ` <span class="tag lv-${e.verdict}">${L(Cells.PROFILE[e.profile])}</span>` : ""} <span class="hint">${L("voir les événements")}</span>`;
    el.querySelector("a").onclick = (ev) => { ev.preventDefault(); const s = $("#gd-sec"); s.hidden = false; s.open = true; s.scrollIntoView({ behavior: "smooth" }); };
  },
  show(st) {
    this.st = st;
    $("#gd-start").disabled = !!st.running;
    $("#gd-stop").disabled = !st.running;
    const n = (st.beacons || []).length, nw = (st.beacons || []).filter((b) => b.new).length;
    $("#gd-status").innerHTML = st.running
      ? `<b>en marche</b> · ${st.cycles} passage(s) · ${n} balise(s)${nw ? ` · <span class="lv-moyen">${nw} nouvelle(s)</span>` : ""} · ${cellsEsc(L(st.message || ""))}`
      : "arrêtée";
    $("#gd-sec").hidden = !st.running && !this.rows.length;
    if (!Radio.mode) setPill(null);    // en-tête : « Garde 2G en cours » ou radio inactive
    $("#gd-sum").innerHTML = st.running ? ` : ${n} balise(s) vue(s), ${st.n_known} connue(s)` : (this.rows.length ? ` : ${this.rows.length} événement(s)` : "");
    this.beacons(st.beacons || []);
  },
  beacons(bs) {
    if (!this.st || !this.st.running) {
      $("#gd-beacons").innerHTML = '<p class="hint">Garde arrêtée : la démarrer depuis la carte 📡 Garde 2G du panneau de gauche. Les événements passés restent ci-dessous.</p>';
      return;
    }
    if (!bs.length) { $("#gd-beacons").innerHTML = '<p class="hint">Aucune balise vue au dernier passage.</p>'; return; }
    const st = (b) => b.verdict && b.verdict !== "info" ? `<span class="tag lv-${b.verdict}">${b.verdict}</span>${b.profile ? ` <span class="hint">${L(Cells.PROFILE[b.profile])}</span>` : ""}`
      : b.new ? (b.read ? '<span class="hint">nouvelle, lue : rien d\'anormal</span>' : '<span class="lv-moyen">nouvelle</span>') : '<span class="hint">connue</span>';
    $("#gd-beacons").innerHTML = `<table><thead><tr><th>Fréquence</th><th>Canal</th><th title="Ton FCCH au-dessus du bruit">RSB</th><th>Opérateur</th><th>État</th></tr></thead><tbody>`
      + bs.map((b) => `<tr><td>${frNum(b.f_mhz, 1)} MHz</td><td class="num">${b.arfcn}</td><td class="num">${b.snr_db != null ? frNum(b.snr_db, 0) + " dB" : "—"}</td><td>${cellsEsc(b.operator || "—")}</td><td>${st(b)}</td></tr>`).join("")
      + "</tbody></table>";
  },
  journal(rows) {
    if (!rows.length) { $("#gd-journal").innerHTML = '<p class="hint">Aucun événement : la garde note les balises nouvelles lues en détail, leur passage et les erreurs.</p>'; return; }
    const tm = (t) => new Date(t * 1000).toLocaleString(I18N.locale, { dateStyle: "short", timeStyle: "medium" });
    const rule = vigieRule, li = vigieLi;
    const kind = { lecture: "🔎 Lecture détaillée", passage: "🚗 Passage terminé", erreur: "⚠️ Erreur" };
    const ul = (u, r) => u ? `<br><span class="hint">Voie montante : ${frNum(u.access_per_s, 1)} salve(s) d'accès/s${r ? `, contre ${frNum(r.access_per_s, 1)} sur la balise ${frNum(r.f_mhz, 1)} MHz` : ""}.</span>` : "";
    // passage : seul son propre signe ; les autres sont ceux de la lecture détaillée, déjà affichés plus bas
    const own = (e) => e.kind === "passage" ? (e.findings || []).filter((x) => x.code === "gsm_passage") : (e.findings || []);
    $("#gd-journal").innerHTML = rows.slice(0, 100).map((e) => {
      if (e.kind === "erreur") return `<div class="cl-vg-cell"><b>${tm(e.t)}</b> ${L(kind.erreur)} <span class="hint">${cellsEsc(L(e.reason || ""))}</span></div>`;
      const v = e.verdict && e.verdict !== "info" ? `<span class="tag lv-${e.verdict}">${e.verdict}</span>` : '<span class="tag ok">rien d\'anormal</span>';
      const pf = e.profile ? ` <span class="tag lv-${e.verdict}">${L(Cells.PROFILE[e.profile])}</span>` : "";
      const dur = e.kind === "passage" ? ` <span class="hint">(${L(`vue ${Math.max(1, Math.round((e.last - e.first) / 60))} min`)})</span>` : "";
      const fs = own(e), more = (e.findings || []).length - fs.length;
      const note = more ? `<br><span class="hint">${L(`Verdict d'ensemble, avec les ${more} signe(s) de la lecture détaillée.`)}</span>` : "";
      return `<div class="cl-vg-cell"><b>${tm(e.t)}</b> ${L(kind[e.kind] || e.kind)} · <b>${frNum(e.f_mhz, 1)} MHz</b> (canal ${e.arfcn})${e.operator ? " · " + cellsEsc(e.operator) : ""}${dur} ${v}${pf}
        ${ul(e.ul, e.ul_ref)}${note}${fs.length ? `<ul>${fs.map(li).join("")}</ul>` : ""}</div>`;
    }).join("");
  },
  alert(m) {
    const msg = `📡 Garde 2G : balise ${frNum(m.f_mhz, 1)} MHz, signes ${m.verdict}s${m.profile ? ` (${L(Cells.PROFILE[m.profile])})` : ""}`;
    toast(msg, true);
    if (window.Notification && Notification.permission === "granted") new Notification("HackRF Lab — garde 2G", { body: L(msg) });
  },
};
