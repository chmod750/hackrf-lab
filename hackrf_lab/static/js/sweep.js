"use strict";
const Sweep = {
  running: false, last: null, hold: null, dbMin: -90, dbMax: -20, autoDone: false,

  init() {
    this.spec = new Plot("#sw-spec", { range: (pl) => { pl.y0 = this.dbMin; pl.y1 = this.dbMax; } });
    this.wfPlot = new Plot("#sw-wf", { yticks: false, hoverFmt: (x) => fmtHz(x) });
    this.wf = new Waterfall(this.wfPlot, 300);
    this.spec.drawFn = (c, a) => this.draw(c, a);
    this.setRange();
    $("#sw-preset").onchange = (e) => {
      if (!e.target.value) return;
      const [a, b] = e.target.value.split(":");
      $("#sw-f0").value = a; $("#sw-f1").value = b;
      this.setRange();
      if (this.running) this.start();
    };
    $("#sw-f0").onchange = $("#sw-f1").onchange = () => this.setRange();
    for (const k of ["lna", "vga", "gain"]) $(`#sw-${k}`).oninput = (e) => ($(`#sw-${k}-v`).textContent = e.target.value + " dB");
    $("#sw-start").onclick = () => this.start();
    $("#sw-stop").onclick = () => this.stop();
    $("#sw-auto").onclick = () => this.autoScale();
    $("#sw-clear").onclick = () => (this.hold = null);
    const rng = () => {
      this.dbMin = +$("#sw-min").value; this.dbMax = Math.max(this.dbMin + 5, +$("#sw-max").value);
      $("#sw-range-v").textContent = `${this.dbMin} … ${this.dbMax}`;
      this.spec.requestRender();
    };
    $("#sw-min").oninput = rng; $("#sw-max").oninput = rng;
    const go = (pl) => (e) => {
      const f = pl.pxX(pl._pos(e).px);
      if (confirm(L(`Écouter ${fmtHz(f)} en live ?`))) this.toLive(f);
    };
    this.spec.cv.addEventListener("click", go(this.spec));
    this.wfPlot.cv.addEventListener("click", go(this.wfPlot));
    $("#inv-go").onclick = () => this.runInventory();
    $("#inv-list").onchange = () => this.showInventory();
    $("#inv-cmp").onchange = () => this.showInventory();
    $("#inv-del").onclick = () => this.deleteInventory();
    this.loadInventories();
    WS.on("sweep", (m) => this.onSweep(m));
    WS.on("sweep_error", (m) => { toast("Balayage : " + m.error, true); this.markStopped(); });
  },
  setRange() {
    const f0 = +$("#sw-f0").value * 1e6, f1 = +$("#sw-f1").value * 1e6;
    for (const pl of [this.spec, this.wfPlot]) { pl.x0 = f0; pl.x1 = Math.max(f1, f0 + 1e6); pl.render(); }
    this.hold = null; this.wf.reset();
  },
  async start() {
    this.setRange();
    const body = {
      f0: Math.floor(+$("#sw-f0").value), f1: Math.ceil(+$("#sw-f1").value), bin: +$("#sw-bin").value,
      lna: +$("#sw-lna").value, vga: +$("#sw-vga").value, amp: $("#sw-amp").checked, gain: +$("#sw-gain").value,
    };
    await api("/api/sweep/start", { method: "POST", body });
    this.running = true; this.autoDone = false;
    Live.onStatus({ mode: null, params: Live.p });
    setPill("sweep");
    $("#sw-start").disabled = true; $("#sw-stop").disabled = false;
  },
  async stop() { await api("/api/sweep/stop", { method: "POST" }); this.markStopped(); setPill(null); },
  markStopped() { this.running = false; $("#sw-start").disabled = false; $("#sw-stop").disabled = true; },
  onSweep(m) {
    this.last = m;
    const db = m.db;
    if (!this.hold || this.hold.length !== db.length) this.hold = Float32Array.from(db);
    else for (let i = 0; i < db.length; i++) this.hold[i] = Math.max(this.hold[i], db[i]);
    if (!this.autoDone) { this.autoDone = true; this.autoScale(); }
    this.wf.add(db, m.f0, m.f1, this.dbMin, this.dbMax);
    this.spec.requestRender(); this.wfPlot.requestRender();
    this.peaks();
  },
  xs(i, n) { return this.last.f0 + (i / (n - 1)) * (this.last.f1 - this.last.f0); },
  draw(c, a) {
    const pl = this.spec;
    if (!this.last) return;
    const n = this.last.db.length, xs = (i) => this.xs(i, n);
    if (this.hold) pl.line(c, xs, this.hold, "#ffd166aa", 1);
    pl.line(c, xs, this.last.db, "#3ddc97", 1.1);
  },
  autoScale() {
    if (!this.last) return;
    const s = [...this.last.db].sort((a, b) => a - b);
    this.dbMin = Math.round(s[Math.floor(s.length * 0.2)] - 8);
    this.dbMax = Math.round(Math.max(s[s.length - 1] + 5, this.dbMin + 30));
    $("#sw-min").value = this.dbMin; $("#sw-max").value = this.dbMax;
    $("#sw-range-v").textContent = `${this.dbMin} … ${this.dbMax}`;
  },
  peaks() {
    const h = this.hold, n = h.length;
    const s = [...h].sort((a, b) => a - b), floor = s[Math.floor(n / 2)];
    const win = Math.max(3, Math.floor(n / 200)), out = [];
    for (let i = 0; i < n; i++) {
      if (h[i] < floor + 10) continue;
      let isMax = true;
      for (let j = Math.max(0, i - win); j <= Math.min(n - 1, i + win); j++) if (h[j] > h[i]) { isMax = false; break; }
      if (isMax) out.push([i, h[i]]);
    }
    out.sort((a, b) => b[1] - a[1]);
    const tb = $("#sw-peaks");
    tb.innerHTML = "";
    for (const [i, v] of out.slice(0, 12)) {
      const f = this.xs(i, n), tr = document.createElement("tr");
      tr.innerHTML = `<td>${frNum((f / 1e6), 3)} MHz</td><td>${frNum(v, 1)} dB</td>`;
      tr.onclick = () => this.toLive(f);
      tb.appendChild(tr);
    }
  },
  async loadInventories(select) {
    const list = await api("/api/inventory").catch(() => []);
    for (const id of ["#inv-list", "#inv-cmp"]) {
      const el = $(id), keep = el.value;
      el.innerHTML = '<option value="">—</option>' + list.map((x) =>
        `<option value="${x.id}">${new Date(x.created * 1000).toLocaleString(I18N.locale, { dateStyle: "short", timeStyle: "short" })} · ${x.params.f0}–${x.params.f1} MHz${x.note ? " · " + x.note.replace(/[<>&]/g, "") : ""}</option>`).join("");
      el.value = keep;
    }
    $("#inv-del").disabled = !$("#inv-list").value;
    if (select) { $("#inv-list").value = select; this.showInventory(); }
  },
  async deleteInventory() {
    const el = $("#inv-list"), id = el.value;
    if (!id) return;
    const label = el.options[el.selectedIndex].textContent;
    if (!confirm(L(`Supprimer définitivement cet inventaire ?\n\n${label}`))) return;
    await api(`/api/inventory/${id}`, { method: "DELETE" });
    toast("Inventaire supprimé.");
    $("#inv-out").hidden = true;
    await this.loadInventories();     // le choix « Comparer avec » est vidé s'il visait cet inventaire
    if ($("#inv-list").value) this.showInventory();
  },
  async runInventory() {
    const [a, b] = $("#inv-range").value === "cur" ? [+$("#sw-f0").value, +$("#sw-f1").value] : $("#inv-range").value.split(":").map(Number);
    const body = { f0: a, f1: b, sweeps: +$("#inv-n").value || 25, note: $("#inv-note").value,
      lna: +$("#sw-lna").value, vga: +$("#sw-vga").value, amp: $("#sw-amp").checked, gain: +$("#sw-gain").value, bin_hz: (b - a) > 1500 ? 500000 : 250000 };
    if (this.running) await this.stop();
    $("#inv-go").disabled = true; $("#inv-go").textContent = "Inventaire en cours…";
    try {
      const r = await api("/api/inventory", { method: "POST", body });
      toast(`Inventaire terminé en ${frNum(r.duration_s)} s : ${r.active_bands} bande(s) active(s).`);
      await this.loadInventories(r.id);
    } finally { $("#inv-go").disabled = false; $("#inv-go").textContent = "📋 Lancer l'inventaire"; }
  },
  async showInventory() {
    const id = $("#inv-list").value, box = $("#inv-out");
    $("#inv-del").disabled = !id;
    if (!id) { box.hidden = true; return; }
    const cmp = $("#inv-cmp").value && $("#inv-cmp").value !== id ? $("#inv-cmp").value : "";
    const d = await api(`/api/inventory/${id}${cmp ? "?compare_to=" + cmp : ""}`);
    const esc = (v) => String(v ?? "").replace(/[<>&]/g, "");
    const delta = {};
    for (const x of (d.comparison && d.comparison.bands) || []) delta[x.f0 + ":" + x.f1] = x;
    const sgn = (v, unit) => v == null ? "" : `<span class="${v > 0 ? "dpos" : v < 0 ? "dneg" : ""}">${v > 0 ? "+" : ""}${v}${unit}</span>`;
    let h = `<h3>📋 Inventaire du ${new Date(d.created * 1000).toLocaleString(I18N.locale)} ${d.note ? "— " + esc(d.note) : ""}</h3>
      <span class="pill">${d.params.f0}–${d.params.f1} MHz</span><span class="pill">${d.params.sweeps} passes en ${frNum(d.duration_s)} s</span>
      <span class="pill">${d.params.radio === "bladerf" ? `bladeRF · gain ${d.params.gain} dB` : `LNA ${d.params.lna} / VGA ${d.params.vga}${d.params.amp ? " / ampli" : ""}`}</span><span class="pill">bruit ${frNum(d.noise_floor_db)} dB</span>
      <span class="pill"><b>${d.active_bands}</b> bande(s) avec un signal à plus de 10 dB du bruit</span>`;
    h += `<table style="margin-top:8px"><thead><tr><th>Bande</th><th>MHz</th><th>Crête</th><th>Marge</th><th>Occupée</th><th>Activité</th>${cmp ? "<th>Écart (marge / occupée)</th>" : ""}<th></th></tr></thead><tbody>`;
    for (const b of d.bands) {
      if (b.margin_db < 10 && !cmp) continue;
      const x = delta[b.f0 + ":" + b.f1];
      h += `<tr class="inv-band" data-f0="${b.f0}" data-f1="${b.f1}" data-name="${esc(b.name)}" title="Explorer cette bande : qui émet, où et quand"><td>${esc(b.name)}</td><td class="num">${b.f0}–${b.f1}</td><td class="num">${frNum(b.peak_db)}</td><td class="num">+${frNum(b.margin_db)}</td>
        <td class="num">${frNum(b.occupied_pct)} %</td><td class="num">${frNum(b.activity_pct)} %</td>${cmp ? `<td class="num">${x ? sgn(x.d_margin_db, " dB") + " / " + sgn(x.d_occupied_pct, " %") : ""}</td>` : ""}<td><button class="inv-exp">🔍 Explorer</button></td></tr>`;
    }
    h += "</tbody></table>";
    const real = d.carriers.filter((c) => !c.artefact), fake = d.carriers.filter((c) => c.artefact);
    h += `<p style="margin:10px 0 4px"><b>Émetteurs permanents</b> (médiane à plus de 15 dB du bruit) : ` +
      (real.map((c) => `<span class="tag" style="cursor:pointer" data-f="${c.f_mhz}">${c.f_mhz} MHz +${frNum(c.above_floor_db)} dB</span>`).join(" ") || "aucun") + "</p>";
    if (fake.length) h += `<div class="hint">Écartés comme artefacts probables : ${fake.map((c) => `${c.f_mhz} MHz (${esc(c.artefact)})`).join(", ")}</div>`;
    h += `<div class="hint">Clique sur une bande pour l'explorer (émetteurs séparés, rythme, type probable, puis écoute ou capture), ou sur un émetteur permanent pour l'ouvrir dans l'onglet Live.</div>`;
    box.innerHTML = h; box.hidden = false;
    const gains = d.params.radio === "bladerf" ? { gain: d.params.gain } : { lna: d.params.lna, vga: d.params.vga, amp: !!d.params.amp };
    $$("tr.inv-band", box).forEach((tr) => (tr.onclick = () =>
      Explore.start({ f0: +tr.dataset.f0, f1: +tr.dataset.f1, name: tr.dataset.name }, gains)));
    $$(".tag[data-f]", box).forEach((t) => (t.onclick = () => this.toLive(+t.dataset.f * 1e6)));
  },
  async toLive(f) {
    if (this.running) await this.stop();
    Live.p.demod_offset = 0;
    Live.goto(Math.round(f / 1e3) * 1e3);
    toast("Clique sur ▶ Démarrer pour recevoir à cette fréquence.");
  },
};
