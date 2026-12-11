"use strict";
const Caps = {
  list: [], cur: null, ov: null, sel: null, view: null, img: null, res: null,

  init() {
    document.addEventListener("click", (e) => { const b = e.target.closest(".dx-btn"); if (b) this.dxToggle(b); });
    document.addEventListener("mouseover", (e) => {
      const c = e.target.closest(".dx-chip"), blk = e.target.closest(".dx-block");
      if (!blk) return;
      blk.querySelectorAll("tr.dx-hl, .dx-chip.dx-hl").forEach((x) => x.classList.remove("dx-hl"));
      if (c) { c.classList.add("dx-hl"); const r = blk.querySelector(`tr[data-i="${c.dataset.i}"]`); if (r) r.classList.add("dx-hl"); }
    });
    this.sp = new Plot("#an-spectro", { yInvert: true, yfmt: timeTick, pad: { l: 58 },
      hoverFmt: (x, y) => `${fmtHz(x)}  t=${fmtDur(y)}` });
    this.avg = new Plot("#an-avg", { pad: { l: 58 } });
    const msTick = (v, st) => timeTick(v / 1e3, (st || 1) / 1e3);   // axes en ms → unité adaptée
    this.env = new Plot("#an-env", { xfmt: msTick, pad: { l: 58 },
      hoverFmt: (x, y) => `t=${frNum(x, 3)} ms  amplitude=${frNum(y, 3)}` });
    this.fq = new Plot("#an-freq", { xfmt: msTick, yfmt: (v, st) => frNum(v / 1e3, tickDec(st / 1e3)) + "k", pad: { l: 58 },
      hoverFmt: (x, y) => `t=${frNum(x, 3)} ms  f=${fmtHz(y)}` });
    this.iq = new Plot("#an-iq", { xfmt: (v) => frNum(v, 1), yfmt: (v) => frNum(v, 1), pad: { l: 40 } });
    this.cs = new Plot("#an-cspec", { pad: { l: 48 } });
    this.sp.drawFn = (c, a) => this.drawSpectro(c, a);
    this.avg.drawFn = (c, a) => this.drawAvg(c, a);
    this.env.drawFn = (c, a) => this.drawEnv(c, a);
    this.fq.drawFn = (c, a) => this.drawFreq(c, a);
    this.iq.drawFn = (c, a) => this.drawIQ(c, a);
    this.cs.drawFn = (c, a) => this.drawCSpec(c, a);
    this.initSelection();

    $("#an-nfft").onchange = () => this.load();
    $("#an-agg").onchange = () => this.load();
    $("#an-lo").oninput = $("#an-hi").oninput = () => { this.buildImage(); this.sp.render(); };
    $("#an-zoom").onclick = () => { if (this.sel) { this.view = [this.sel.t0, this.sel.t1]; this.load(); } };
    $("#an-full").onclick = () => { this.view = null; this.load(); };
    $("#an-go").onclick = () => this.analyze();
    $("#an-stop").onclick = () => api("/api/analyze/cancel", { method: "POST" });
    $("#an-listen").onclick = () => this.listen();
    $("#an-exp-cs8").onclick = () => this.exportSel("cs8");
    $("#an-exp-mh").onclick = () => this.exportSel("mayhem");
    $("#an-raw").onclick = () => (location.href = `/api/captures/${this.cur.id}/raw`);
    $("#an-del").onclick = () => this.del();
    $("#an-name").onchange = (e) => this.patch({ name: e.target.value });
    $("#an-notes").onchange = (e) => this.patch({ notes: e.target.value });
    $("#imp-btn").onclick = () => this.import();
    $("#mk-add").onclick = () => this.addMarker();
    $("#mk-l").onkeydown = (e) => { if (e.key === "Enter") this.addMarker(); };
    $("#cap-search").oninput = () => this.renderList();
    $("#cap-del-sel").onclick = () => this.deleteChecked();
    $("#an-crop").onclick = () => this.crop();
    $("#an-ant").onchange = (e) => { this.patch({ antenna: e.target.value }); this.antHint({ ...this.cur, antenna: e.target.value }); };
    $("#an-filt").onchange = (e) => { this.patch({ rf_filter: e.target.value }); this.antHint({ ...this.cur, antenna: $("#an-ant").value, rf_filter: e.target.value }); };
    $("#pk-profile").onchange = () => $$(".pk-custom").forEach((d) => (d.hidden = !!$("#pk-profile").value));
    $("#pk-go").onclick = () => this.comparePackets();
    $("#pk-bursts").onchange = () => this.pk && this.renderPacketsCmp();
    WS.on("tab", (t) => { if (t === "caps") this.refresh(); });
    this.refresh();
  },

  // ------------------------------------------------------------ liste
  async refresh() {
    this.list = await api("/api/captures");
    this.checked = new Set([...(this.checked || [])].filter((id) => this.list.some((m) => m.id === id)));
    this.renderList();
  },
  renderList() {
    const box = $("#cap-list"), q = ($("#cap-search").value || "").toLowerCase();
    const total = this.list.reduce((a, m) => a + (m.size || 0), 0);
    $("#cap-total").textContent = `${this.list.length} capture(s), ${fmtBytes(total)} sur le disque`;
    $("#cap-del-sel").hidden = !this.checked.size;
    $("#cap-del-sel").textContent = `🗑 Supprimer la sélection (${this.checked.size})`;
    const shown = this.list.filter((m) => !q || [m.name, m.notes, m.antenna, m.rf_filter, (m.fc / 1e6).toFixed(3), frNum(m.fc / 1e6, 3)].join(" ").toLowerCase().includes(q));
    box.innerHTML = shown.length ? "" : `<div class="hint">${this.list.length ? "Aucune capture ne correspond." : "Aucune capture pour l'instant."}</div>`;
    for (const m of shown) {
      const d = document.createElement("div");
      d.className = "cap" + (this.cur && this.cur.id === m.id ? " sel" : "");
      const date = new Date(m.created * 1000).toLocaleString(I18N.locale, { dateStyle: "short", timeStyle: "short" });
      d.innerHTML = `<input type="checkbox" class="cb" title="Sélectionner (suppression groupée)"><div class="body"><div class="n"></div>
        <div class="m">${frNum((m.fc / 1e6), 3)} MHz · ${fmtHz(m.sr, 1)} · ${fmtDur(m.duration || 0)} · ${fmtBytes(m.size || 0)}<br>${date} · ${m.format}</div></div>`;
      $(".n", d).textContent = m.name;
      d.title = m.name + (m.notes ? "\n\n" + m.notes : "");  // nom complet au survol (il peut être tronqué)
      const cb = $(".cb", d);
      cb.checked = this.checked.has(m.id);
      cb.onclick = (e) => { e.stopPropagation(); cb.checked ? this.checked.add(m.id) : this.checked.delete(m.id); this.renderList(); };
      d.onclick = () => this.open(m.id);
      box.appendChild(d);
    }
  },
  async deleteChecked() {
    const ids = [...this.checked], names = this.list.filter((m) => this.checked.has(m.id)).map((m) => m.name);
    if (!ids.length || !confirm(L(`Supprimer définitivement ${ids.length} capture(s) ?\n\n${names.join("\n")}`))) return;
    const failed = [];
    for (const id of ids) {
      try { await api(`/api/captures/${id}`, { method: "DELETE" }); this.checked.delete(id); }
      catch (e) { failed.push(this.list.find((m) => m.id === id)?.name || id); }
    }
    if (this.cur && ids.includes(this.cur.id) && !this.checked.has(this.cur.id)) { this.cur = null; $("#an-main").hidden = true; $("#an-empty").hidden = false; }
    if (failed.length) toast(`${failed.length} capture(s) non supprimée(s) (elles restent sélectionnées) : ${failed.join(", ")}`, true);
    await this.refresh();
  },
  async crop() {
    const r = this.sel ? [this.sel.t0, this.sel.t1] : this.view;
    if (!r) { toast("Sélectionne d'abord une plage de temps (ou zoome) sur le spectrogramme.", true); return; }
    const m = await api(`/api/captures/${this.cur.id}/crop`, { method: "POST", body: { t0: r[0], t1: r[1] } });
    toast(`Nouvelle capture : ${m.name} (${fmtBytes(m.samples * ({ cs8: 2, cu8: 2, cs16: 4, cf32: 8 }[m.format]))}). L'original est conservé.`);
    await this.refresh();
    this.open(m.id);
  },
  async open(id) {
    this.cur = this.list.find((m) => m.id === id);
    this.sel = null; this.view = null; this.res = null;
    $("#mk-t").value = ""; $("#mk-t1").value = "";
    $("#an-empty").hidden = true; $("#an-main").hidden = false; $("#an-results").hidden = true;
    $("#an-audio").hidden = true;
    this.renderList();
    const m = this.cur;
    $("#an-name").value = m.name;
    $("#an-notes").value = m.notes || "";
    $("#an-ant").value = m.antenna || "";
    this.antHint(m);
    $("#an-filt").value = m.rf_filter || "";
    // profil X3D proposé seulement si la capture couvre sa fréquence (868,95 MHz), sinon réglages personnalisés
    const x3d = Math.abs(m.fc - 868.95e6) < m.sr / 2 - 125e3;
    $("#pk-profile").value = x3d ? "x3d" : "";
    $$(".pk-custom").forEach((d) => (d.hidden = x3d));
    const gains = (m.radio === "bladerf" ? " · bladeRF" : "") + (m.gain != null && m.lna == null ? ` · gain ${m.gain} dB`
      : m.lna != null ? ` · LNA ${m.lna} dB · VGA ${m.vga} dB${m.amp ? " · ampli" : ""}` : "");
    $("#an-info").textContent = `${fmtHz(m.fc)} · échantillonnage ${fmtHz(m.sr, 2)} · ${fmtDur(m.duration)} · ${fmtInt(m.samples)} échantillons · ${fmtBytes(m.samples * ({ cs8: 2, cu8: 2, cs16: 4, cf32: 8 }[m.format]))}${gains}${m.usb_drops ? ` · ⚠ ${m.usb_drops} blocs perdus` : ""}${m.clip_max_pct ? ` · ${m.clip_max_pct > 0.2 ? "⚠ " : ""}saturation max ${frNum(m.clip_max_pct)} %` : ""}`;
    this.updSel();
    this.pk = null; $("#pk-out").innerHTML = "";
    this.renderMarkers();
    await this.load();
  },
  async patch(d) {
    const m = await api(`/api/captures/${this.cur.id}`, { method: "PATCH", body: d });
    Object.assign(this.cur, m);
    this.refresh();
  },
  async del() {
    if (!confirm(L(`Supprimer définitivement « ${this.cur.name} » ?`))) return;
    await api(`/api/captures/${this.cur.id}`, { method: "DELETE" });
    this.cur = null;
    $("#an-main").hidden = true; $("#an-empty").hidden = false;
    this.refresh();
  },
  async import() {
    const f = $("#imp-file").files[0];
    if (!f) return toast("Choisis un fichier IQ.", true);
    const fd = new FormData();
    fd.append("file", f);
    if ($("#imp-txt").files[0]) fd.append("txt", $("#imp-txt").files[0]);
    if ($("#imp-fc").value) fd.append("fc", +$("#imp-fc").value * 1e6);
    if ($("#imp-sr").value) fd.append("sr", +$("#imp-sr").value * 1e3);
    if ($("#imp-fmt").value) fd.append("fmt", $("#imp-fmt").value);
    $("#imp-btn").disabled = true; $("#imp-btn").textContent = "Envoi…";
    try {
      const m = await api("/api/import", { method: "POST", body: fd });
      toast("Importé : " + m.name);
      await this.refresh();
      this.open(m.id);
    } finally { $("#imp-btn").disabled = false; $("#imp-btn").textContent = "Importer"; }
  },

  // ------------------------------------------------------------ spectrogramme
  async load() {
    const m = this.cur;
    const q = new URLSearchParams({ nfft: $("#an-nfft").value, rows: 500, agg: $("#an-agg").value });
    if (this.view) { q.set("t0", this.view[0]); q.set("t1", this.view[1]); }
    this.sp.readout.textContent = "calcul…";
    const ov = await api(`/api/captures/${m.id}/overview?${q}`);
    this.ov = ov;
    const rowTxt = ov.row_ms >= 1 ? frNum(ov.row_ms, ov.row_ms < 10 ? 1 : 0) + " ms" : frNum((ov.row_ms * 1000), 0) + " µs";
    $("#an-spectro-title").textContent = `Spectrogramme (fréquence → / temps ↓) — 1 ligne = ${rowTxt}, ${ov.agg === "max" ? "crête" : "moyenne"}` +
      (ov.coverage_pct < 99.5 ? `, ${frNum(ov.coverage_pct)} % des données calculées (zoome pour tout voir)` : ", 100 % des données");
    this.sp.x0 = this.avg.x0 = m.fc - m.sr / 2;
    this.sp.x1 = this.avg.x1 = m.fc + m.sr / 2;
    this.sp.y0 = ov.t0; this.sp.y1 = ov.t1;
    this.buildImage();
    const raw = atob(ov.data);
    this.sp.readout.textContent = "";
    const s = ov.stats;
    const clipMax = Math.max(s.clip_pct, s.clip_burst_pct || 0);
    const clipC = clipMax > 1 ? "badc" : clipMax > 0.05 ? "warnc" : "ok";
    $("#an-stats").innerHTML =
      `<span class="pill">Niveau RMS ${frNum(s.rms_dbfs)} dBFS</span><span class="pill">Bruit de fond ${frNum(s.noise_floor_db)} dB</span>` +
      `<span class="pill">Pic ${frNum(s.peak_db)} dB à ${fmtHz(m.fc + s.peak_offset_hz)}</span>` +
      `<span class="pill ${clipC}">Saturation ${frNum(s.clip_pct)} %${s.clip_burst_pct ? ` (${frNum(s.clip_burst_pct)} % pendant les salves)` : ""}</span>` +
      (clipMax > 1 ? '<div class="hint warn">Cette capture sature : le gain était trop fort, la forme du signal est déformée.</div>' : "") +
      (s.rms_dbfs < -45 ? '<div class="hint">Signal faible par rapport à la pleine échelle : tu pourrais monter le gain la prochaine fois.</div>' : "");
    this.avg.y0 = Math.min(...ov.avg) - 3; this.avg.y1 = Math.max(...ov.max) + 3;
    this.sp.render(); this.avg.render();
  },
  buildImage() {
    const ov = this.ov;
    if (!ov) return;
    const raw = this._raw && this._rawSrc === ov.data ? this._raw : (this._raw = Uint8Array.from(atob(ov.data), (c) => c.charCodeAt(0)));
    this._rawSrc = ov.data;
    const lo = +$("#an-lo").value, hi = Math.max(lo + 5, +$("#an-hi").value), k = 255 / (hi - lo);
    const c = (this.img ||= document.createElement("canvas"));
    c.width = ov.nfft; c.height = ov.rows;
    const ctx = c.getContext("2d"), im = ctx.createImageData(ov.nfft, ov.rows), d = im.data;
    for (let i = 0; i < raw.length; i++) {
      const v = Math.max(0, Math.min(255, (raw[i] - lo) * k)) | 0;
      d[i * 4] = LUT[v * 3]; d[i * 4 + 1] = LUT[v * 3 + 1]; d[i * 4 + 2] = LUT[v * 3 + 2]; d[i * 4 + 3] = 255;
    }
    ctx.putImageData(im, 0, 0);
  },
  drawSpectro(c, a) {
    if (this.img) { c.imageSmoothingEnabled = false; c.drawImage(this.img, a.x, a.y, a.w, a.h); }
    for (const mk of (this.cur && this.cur.markers) || []) {  // repères : ligne (instant) ou bande (plage)
      const end = mk.t1 ?? mk.t;
      if (end < this.sp.y0 || mk.t > this.sp.y1) continue;
      const y = Math.round(this.sp.yPx(Math.max(mk.t, this.sp.y0))) + 0.5;
      if (mk.t1 != null) {
        const y1 = Math.round(this.sp.yPx(Math.min(end, this.sp.y1))) + 0.5;
        c.fillStyle = "#4aa3ff22"; c.fillRect(a.x, y, a.w, Math.max(1, y1 - y));
        c.strokeStyle = "#4aa3ff"; c.beginPath(); c.moveTo(a.x, y1); c.lineTo(a.x + a.w, y1); c.stroke();
      }
      c.strokeStyle = "#4aa3ff"; c.setLineDash([6, 4]); c.beginPath(); c.moveTo(a.x, y); c.lineTo(a.x + a.w, y); c.stroke(); c.setLineDash([]);
      c.font = "12px system-ui"; c.textAlign = "left"; c.textBaseline = "alphabetic";
      const w = c.measureText("📍 " + mk.label).width + 10;
      c.fillStyle = "#0a0e13cc"; c.fillRect(a.x + 4, y - 16, w, 15); c.fillStyle = "#8cc8ff"; c.fillText("📍 " + mk.label, a.x + 8, y - 4);
    }
    const s = this.drag || this.sel;
    if (s) {
      const x0 = this.sp.xPx(s.f0), x1 = this.sp.xPx(s.f1), y0 = this.sp.yPx(s.t0), y1 = this.sp.yPx(s.t1);
      c.strokeStyle = "#fff"; c.lineWidth = 1.5; c.setLineDash([5, 3]);
      c.strokeRect(x0, y0, x1 - x0, y1 - y0); c.setLineDash([]);
    }
  },
  drawAvg(c, a) {
    const ov = this.ov;
    if (!ov) return;
    const m = this.cur, n = ov.avg.length, xs = (i) => m.fc - m.sr / 2 + ((i + 0.5) * m.sr) / n;
    if (this.sel) {
      c.fillStyle = "#4aa3ff22";
      c.fillRect(this.avg.xPx(this.sel.f0), a.y, this.avg.xPx(this.sel.f1) - this.avg.xPx(this.sel.f0), a.h);
    }
    this.avg.line(c, xs, ov.max, "#ffd166aa", 1);
    this.avg.line(c, xs, ov.avg, "#4aa3ff", 1.3);
  },
  initSelection() {
    const pl = this.sp, cv = pl.cv;
    let start = null;
    cv.addEventListener("mousedown", (e) => {
      const p = pl._pos(e);
      if (!pl.inArea(p)) return;
      start = p;
    });
    window.addEventListener("mousemove", (e) => {
      if (!start) return;
      const p = pl._pos(e), a = pl.area;
      p.px = Math.max(a.x, Math.min(a.x + a.w, p.px)); p.py = Math.max(a.y, Math.min(a.y + a.h, p.py));
      this.drag = this.rect(start, p);
      pl.render();
    });
    window.addEventListener("mouseup", (e) => {
      if (!start) return;
      const p = pl._pos(e);
      const big = Math.abs(p.px - start.px) > 4 && Math.abs(p.py - start.py) > 4;
      this.sel = big ? this.drag : null;
      this.drag = null; start = null;
      this.updSel();
      pl.render(); this.avg.render();
    });
  },
  rect(a, b) {
    const pl = this.sp;
    const f0 = pl.pxX(Math.min(a.px, b.px)), f1 = pl.pxX(Math.max(a.px, b.px));
    const t0 = pl.pxY(Math.min(a.py, b.py)), t1 = pl.pxY(Math.max(a.py, b.py));
    return { f0, f1, t0: Math.max(0, t0), t1 };
  },
  selParams() {
    const m = this.cur, s = this.sel;
    if (!s) return { t0: this.view ? this.view[0] : null, t1: this.view ? this.view[1] : null, f_off: 0, bw: null };
    return { t0: s.t0, t1: s.t1, f_off: (s.f0 + s.f1) / 2 - m.fc, bw: s.f1 - s.f0 };
  },
  updSel() {
    const s = this.sel;
    $("#an-zoom").disabled = !s;
    if (s) { $("#mk-t").value = s.t0.toFixed(3); $("#mk-t1").value = s.t1.toFixed(3); }  // repère : plage de la sélection
    $("#an-sel").textContent = s
      ? `${fmtDur(s.t0)} → ${fmtDur(s.t1)} (durée ${fmtDur(s.t1 - s.t0)}) · centre ${fmtHz((s.f0 + s.f1) / 2)} · largeur ${fmtHz(s.f1 - s.f0, 1)}`
      : "aucune — vue courante, pleine bande";
  },

  // ------------------------------------------------------------ analyse
  async analyze() {
    const p = this.selParams();
    const thr = $("#an-thr").value;
    const body = { ...p, mode: $("#an-mode").value, min_us: +$("#an-min").value || 0, threshold: thr ? +thr : null };
    $("#an-go").disabled = true; $("#an-go").textContent = "Calcul…"; $("#an-stop").hidden = false;
    let res;
    try {
      res = await api(`/api/captures/${this.cur.id}/analyze`, { method: "POST", body });
    } catch (e) {
      return;   // déjà signalé par api() (dont « Analyse arrêtée »)
    } finally { $("#an-go").disabled = false; $("#an-go").textContent = "⚙ Analyser"; $("#an-stop").hidden = true; }
    this.res = res;
    const r = this.res;
    $("#an-results").hidden = false;
    if (r.mode === "lora" && r.decode.lora.truncated)
      toast("LoRa : décodage limité aux 400 premiers millions d'échantillons : sélectionne une plage pour décoder la suite.", true);
    else if (r.mode === "adsb" && r.decode.adsb.truncated)
      toast("ADS-B : décodage limité aux 400 premiers millions d'échantillons : sélectionne une plage pour décoder la suite.", true);
    else if (r.decode.runs_truncated)
      toast(`Signal très haché (${fmtInt(r.decode.runs_total)} passages au-dessus/au-dessous du seuil : du bruit ou du Wi-Fi plutôt qu'un code) : impulsions examinées jusqu'à ${frNum(r.decode.runs_end_ms, 1)} ms seulement. Sélectionne une salve précise.`, true);
    else if (r.truncated && !["adsb", "lora", "lte", "tetra"].includes(r.mode))
      toast(`Analyse limitée à ${fmtDur(r.max_analyze_s)} (de ${fmtDur(r.t0)} à ${fmtDur(r.t1)}) au lieu de ${fmtDur(r.t1_requested)} : sélectionne une plage plus courte pour analyser la suite.`, true);
    const ms0 = r.t0 * 1000, ms1 = r.t1 * 1000;
    for (const pl of [this.env, this.fq]) { pl.x0 = ms0; pl.x1 = ms1; }
    this.env.y0 = 0; this.env.y1 = Math.max(...r.env_max) * 1.05 || 1;
    const fv = r.freq.filter((v) => v !== null);
    const lim = fv.length ? Math.max(...fv.map(Math.abs)) * 1.1 : r.rate / 2;
    this.fq.y0 = -lim || -1; this.fq.y1 = lim || 1;
    this.iq.x0 = this.iq.y0 = -1.1; this.iq.x1 = this.iq.y1 = 1.1;
    const fc = this.cur.fc + r.f_off;
    this.cs.x0 = fc - r.rate / 2; this.cs.x1 = fc + r.rate / 2;
    this.cs.y0 = Math.min(...r.spectrum) - 3; this.cs.y1 = Math.max(...r.spectrum) + 3;
    $("#an-thr").placeholder = "auto = " + r.threshold_auto.toFixed(4);
    [this.env, this.fq, this.iq, this.cs].forEach((p) => p.render());
    this.renderSummary();
    if (r.auto) {
      const h = $("#an-summary h3");
      if (h) h.insertAdjacentHTML("afterend", this.autoNote(r));
      else $("#an-summary").insertAdjacentHTML("afterbegin", this.autoNote(r));
    }
    this.renderPackets();
    $("#an-results").scrollIntoView({ behavior: "smooth", block: "start" });
  },
  drawEnv(c, a) {
    const r = this.res;
    if (!r) return;
    const pl = this.env, n = r.env_max.length, ms0 = r.t0 * 1000, dt = (r.t1 - r.t0) * 1000 / n;
    const xs = (i) => ms0 + (i + 0.5) * dt;
    c.beginPath();
    for (let i = 0; i < n; i++) c.lineTo(pl.xPx(xs(i)), pl.yPx(r.env_max[i]));
    for (let i = n - 1; i >= 0; i--) c.lineTo(pl.xPx(xs(i)), pl.yPx(r.env_min[i]));
    c.fillStyle = "#3ddc9755"; c.fill();
    pl.line(c, xs, r.env_max, "#3ddc97", 1);
    c.strokeStyle = "#ff5d5d"; c.setLineDash([6, 4]);
    const y = pl.yPx(r.threshold);
    c.beginPath(); c.moveTo(a.x, y); c.lineTo(a.x + a.w, y); c.stroke(); c.setLineDash([]);
    // paquets détectés
    c.fillStyle = "#ffd16633";
    for (const p of r.decode.packets || []) {
      const x0 = pl.xPx(ms0 + p.start_ms), x1 = pl.xPx(ms0 + p.start_ms + p.dur_ms);
      c.fillRect(x0, a.y, Math.max(1, x1 - x0), 6);
    }
  },
  drawFreq(c, a) {
    const r = this.res;
    if (!r) return;
    const n = r.freq.length, ms0 = r.t0 * 1000, dt = (r.t1 - r.t0) * 1000 / n;
    const pl = this.fq;
    c.strokeStyle = "#ffffff33";
    c.beginPath(); c.moveTo(a.x, pl.yPx(0)); c.lineTo(a.x + a.w, pl.yPx(0)); c.stroke();
    pl.line(c, (i) => ms0 + (i + 0.5) * dt, r.freq, "#4aa3ff", 1.2);
    if (r.decode.fsk) {
      c.strokeStyle = "#ff5d5d"; c.setLineDash([6, 4]);
      const y = pl.yPx(r.decode.fsk.mid);
      c.beginPath(); c.moveTo(a.x, y); c.lineTo(a.x + a.w, y); c.stroke(); c.setLineDash([]);
    }
  },
  drawIQ(c, a) {
    const r = this.res;
    if (!r) return;
    const pl = this.iq;
    c.fillStyle = "#4aa3ff99";
    for (let i = 0; i < r.iq_i.length; i++) c.fillRect(pl.xPx(r.iq_i[i]) - 1, pl.yPx(r.iq_q[i]) - 1, 2, 2);
  },
  drawCSpec(c, a) {
    const r = this.res;
    if (!r) return;
    const n = r.spectrum.length, f0 = this.cs.x0;
    this.cs.line(c, (i) => f0 + ((i + 0.5) * r.rate) / n, r.spectrum, "#3ddc97", 1.2);
  },
  // ------------------------------------------------------------ dissection champ par champ
  dxBtn(blocks) {
    if (!blocks || !blocks.length) return "";
    this.dxStore = this.dxStore || new Map();
    this.dxN = (this.dxN || 0) + 1;
    if (this.dxStore.size > 5000) this.dxStore.clear();
    this.dxStore.set(this.dxN, blocks);
    return `<button class="dx-btn" data-dx="${this.dxN}" title="Détail champ par champ">🔍</button>`;
  },
  dxToggle(btn) {
    const tr = btn.closest("tr"), next = tr.nextElementSibling;
    if (next && next.classList.contains("dx-row")) { next.remove(); btn.classList.remove("on"); return; }
    const row = document.createElement("tr");
    row.className = "dx-row";
    row.innerHTML = `<td colspan="${tr.children.length}">${this.dxHtml(this.dxStore.get(+btn.dataset.dx) || [])}</td>`;
    tr.after(row);
    btn.classList.add("on");
  },
  dxHtml(blocks) {
    const esc = (v) => String(v ?? "").replace(/[<>&"]/g, "");
    const CLS = { "norme": "norme", "déduit": "deduit", "hypothèse": "hyp", "inconnu": "inc", "chiffré": "chif" };
    const HELP = { "norme": "défini par une spécification publiée", "déduit": "établi par nos observations répétées",
      "hypothèse": "piste plausible, pas encore vérifiée", "inconnu": "sens inconnu", "chiffré": "illisible sans la clé" };
    const pos = (f) => {
      if (f.b == null) return '<span class="hint">radio</span>';
      if (f.b % 8 === 0 && f.n % 8 === 0) { const a = f.b / 8, z = (f.b + f.n) / 8 - 1; return a === z ? `${a}` : `${a}–${z}`; }
      return `<span class="hint">bits</span> ${f.b}–${f.b + f.n - 1}`;
    };
    const legend = Object.entries(HELP).map(([k, v]) => `<span class="dx-c dx-${CLS[k]}" title="${v}">${k}</span>`).join("");
    return `<div class="dx">${blocks.map((b) => {
      const pct = Object.entries(b.stats).filter(([, v]) => v).map(([k, v]) =>
        `<span class="dx-c dx-${CLS[k]}" title="${HELP[k]}">${k} ${Math.round(100 * v / b.nbits)} %</span>`).join("");
      const strip = b.fields.map((f, i) => f.b == null ? "" :
        `<span class="dx-chip dx-${CLS[f.cert]}" data-i="${i}" title="${esc(L(f.name))}${f.value ? " : " + esc(L(String(f.value))) : ""}">${esc(f.raw)}</span>`).join("");
      const rows = b.fields.map((f, i) => `<tr data-i="${i}" class="dx-f-${CLS[f.cert]}"><td>${pos(f)}</td>
        <td class="bits">${esc(f.raw.length > 48 ? f.raw.slice(0, 47) + "…" : f.raw)}</td><td><b>${esc(L(f.name))}</b></td>
        <td>${esc(L(String(f.value ?? "")))}</td><td class="hint">${esc(L(f.info || ""))}</td><td><span class="dx-c dx-${CLS[f.cert]}">${f.cert}</span></td></tr>`).join("");
      return `<div class="dx-block"><div class="dx-head"><b>${esc(L(b.title))}</b>${b.nbits ? ` <span class="hint">${b.nbits / 8} octets</span> ${pct}` : ""}</div>
        ${strip ? `<div class="dx-strip">${strip}</div>` : ""}
        <table class="dx-table"><thead><tr><th>Octet(s)</th><th>Brut</th><th>Champ</th><th>Valeur</th><th>Explication</th><th>Certitude</th></tr></thead><tbody>${rows}</tbody></table></div>`;
    }).join("")}<div class="dx-legend hint">Certitude : ${legend} · survole un morceau de la bande pour voir son champ.</div></div>`;
  },
  autoNote(r) {
    const names = { ook: "OOK / ASK", fsk: "FSK", zigbee: "Zigbee", adsb: "ADS-B / Mode S", lora: "LoRa", lte: "LTE / 4G", tetra: "TETRA" };
    // chaque morceau traduit à part (L) : assemblés, ils ne correspondent plus à aucune entrée du catalogue
    const tried = r.auto.steps.map((s) => s.mode === "zone"
      ? L(`zone active la plus forte : ${fmtHz(s.f_hz)}, largeur ${fmtHz(s.bw_hz, 1)}`)
      : `${names[s.mode]} : ${s.found} ${L(s.found > 1 ? s.what : s.what.replace(/s$/, ""))}`);
    let why = "";
    if (r.auto.dip !== undefined)
      why = " " + (r.mode === "fsk"
        ? L("La fréquence instantanée saute entre deux valeurs (creux au milieu de son histogramme), donc FSK.")
        : L("La fréquence instantanée reste sur une seule valeur, donc OOK."));
    return `<p class="hint">Auto → <b>${names[r.mode]}</b>.<span>${why}</span>${tried.length ? `<span> ${L("Essais :")} ${tried.join(" · ")}.</span>` : ""}</p>`;
  },
  renderSummary() {
    $("#an-packets-title").textContent = ({ tetra: "Relais TETRA", lte: "Cellules 4G" })[this.res.mode] || "Paquets décodés";
    if (this.res.mode === "zigbee") return this.renderZigbee();
    if (this.res.mode === "adsb") return this.renderAdsb();
    if (this.res.mode === "lora") return this.renderLora();
    if (this.res.mode === "lte") return this.renderLte();
    if (this.res.mode === "tetra") return this.renderTetra();
    const r = this.res, d = r.decode;
    const us = (cl) => cl.map((c) => `<span class="tag">${frNum(c.us)} µs ×${c.count}</span>`).join("") || "—";
    let guess = "";
    const hc = d.high_clusters || [], lc = d.low_clusters || [];
    if (!d.pulses) guess = "Aucune impulsion au-dessus du seuil. Sélectionne le signal plus précisément ou baisse le seuil.";
    else if (hc.length === 2) guess = "Deux durées d'impulsion → codage par <b>largeur d'impulsion (PWM)</b>, typique des télécommandes 433 MHz (puces EV1527, PT2262…). La colonne PWM est sans doute la bonne.";
    else if (hc.length === 1 && lc.length >= 2) guess = "Impulsions de durée fixe, silences de deux longueurs → codage par <b>position d'impulsion (PPM)</b>, fréquent dans les capteurs météo.";
    else if (hc.length === 1 && lc.length === 1) guess = "Impulsions et silences réguliers : peut-être un préambule, ou du codage <b>Manchester</b> (regarde la colonne NRZ, où chaque bit devient « 10 » ou « 01 »).";
    else guess = "Plusieurs durées : codage <b>NRZ</b> probable (chaque « unité » de temps vaut un bit). Colonne NRZ.";
    const fsk = d.fsk ? `<span class="pill">Déviation FSK ±${fmtHz(d.fsk.shift / 2, 1)}</span>` : "";
    $("#an-summary").innerHTML = `
      <h3>Résumé</h3>
      <span class="pill">Débit du canal ${fmtHz(r.rate, 1)}</span>
      <span class="pill">${r.always_on ? "Signal continu (pas de silence détecté)" : `Contraste signal/bruit ≈ ${frNum(r.snr_db)} dB`}</span>
      <span class="pill">Signal présent ${frNum(r.active_pct)} % du temps</span>
      <span class="pill">${d.pulses || 0} impulsions, ${d.n_packets || 0} paquets</span>${fsk}
      <p style="margin:8px 0 4px">Durées « haut » : ${us(hc)}</p>
      <p style="margin:4px 0">Durées « bas » : ${us(lc)}</p>
      <p style="margin:4px 0">Unité de temps la plus courte : <b>${d.unit_us ? d.unit_us + " µs" : "—"}</b>${d.unit_us ? ` (≈ ${frNum((1e6 / d.unit_us), 0)} bauds)` : ""}</p>
      <p class="hint" style="font-size:13px">💡 ${guess}</p>`;
  },
  renderPackets() {
    if (["zigbee", "adsb", "lora", "lte", "tetra"].includes(this.res.mode)) return;
    const d = this.res.decode, box = $("#an-packets");
    if (!d.packets || !d.packets.length) { box.innerHTML = '<div class="hint">Aucun paquet.</div>'; return; }
    const esc = (s) => s.replace(/[<>&]/g, "");
    let h = `<table><thead><tr><th>#</th><th>Début</th><th>Durée</th><th>Imp.</th><th>Répét.</th><th>Décodages</th></tr></thead><tbody>`;
    d.packets.forEach((p, i) => {
      const dec = Object.entries(p.decodes).map(([k, v]) =>
        `<div><span class="tag">${k}</span> <b>${v.hex ? "0x" + v.hex : ""}</b> <span class="hint">(${v.bits.length} bits)</span><br>${esc(v.bits)}</div>`).join("");
      const raw = p.raw.map(([k, us]) => `${k}${us}`).join(" ");
      h += `<tr><td>${i + 1}</td><td>${frNum(p.start_ms)} ms</td><td>${frNum(p.dur_ms)} ms</td><td>${p.n_pulses}</td><td>${p.repeats > 1 ? "×" + p.repeats : ""}</td>
        <td class="bits">${dec}<details><summary class="hint">durées brutes (µs)</summary>${raw}</details></td></tr>`;
    });
    h += "</tbody></table>";
    if (d.n_packets > d.packets.length) h += `<div class="hint">… ${d.n_packets - d.packets.length} autres paquets non affichés.</div>`;
    box.innerHTML = h;
  },
  renderZigbee() {
    const esc = (v) => String(v ?? "").replace(/[<>&]/g, "");
    const chans = this.res.decode.zigbee || [];
    const total = chans.reduce((a, c) => a + c.frames.length, 0), ok = chans.reduce((a, c) => a + c.fcs_ok, 0);
    let h = `<h3>Zigbee / IEEE 802.15.4</h3>` + chans.map((c) =>
      `<span class="pill">Canal ${c.channel ?? "?"} (${frNum((c.freq_hz / 1e6), 0)} MHz) : ${c.bursts} salve(s), ${c.frames.length} trame(s), <b>${c.fcs_ok} FCS OK</b></span>`).join("");
    const dc = chans[0] && chans[0].decrypt;
    if (dc && dc.enabled) h += `<span class="pill ${dc.failed ? "warnc" : "ok"}">🔓 Déchiffrement : ${dc.ok} trame(s) OK${dc.failed ? `, ${dc.failed} échec(s)` : ""}</span>`;
    else if (total) h += `<span class="pill">🔒 Pas de clé réseau : contenu chiffré (ajoute ZIGBEE_NETWORK_KEY dans .env pour ton propre réseau)</span>`;
    if (!total) {
      h += `<p class="hint" style="font-size:13px">💡 Aucune trame décodée. Vérifie : un échantillonnage d'au moins 8 MHz ; le bon canal (sélectionne le signal, ou capture la bande entière) ;
        un signal assez fort (au moins 6 dB au-dessus du bruit).<br>Des salves non décodées ne sont pas forcément du Zigbee : la bande 2,4 GHz est partagée avec le <b>Wi-Fi</b> (blocs de 20 MHz)
        et le <b>Bluetooth</b> (traits de 1 MHz, par exemple à 2402, 2426 et 2480 MHz pour le Bluetooth Low Energy). Le Zigbee fait 2 MHz de large, centré pile sur 2405 + 5×(N−11) MHz.
        Ton réseau est peut-être sur un autre canal (11, 20, 25…) : repère-le dans l'onglet Balayage.</p>`;
    } else {
      h += `<p class="hint" style="font-size:13px">💡 Chaque trame suit la structure : préambule → SFD <code>0xA7</code> → longueur → en-tête MAC → données → FCS (CRC-16).
        « FCS OK » veut dire que la trame est arrivée intacte. Une trame <b>chiffrée</b> laisse lire ses en-têtes (adresses, numéro de séquence), mais pas son contenu (AES-128 avec la clé du réseau).
        Les accusés de réception (ACK) répondent à une trame qui portait le même numéro de séquence.</p>`;
    }
    $("#an-summary").innerHTML = h;
    if (!total) { $("#an-packets").innerHTML = '<div class="hint">Aucune trame.</div>'; return; }
    let t = `<table><thead><tr><th>Temps</th><th>Canal</th><th>Long.</th><th>FCS</th><th>Qualité</th><th>Type</th><th>Séq.</th><th>PAN</th><th>Source → destination</th><th>Détails</th><th></th></tr></thead><tbody>`;
    for (const c of chans) for (const f of c.frames) {
      const m = f.mac || {};
      let det = [];
      if (m.security) det.push('<span class="tag">🔒 chiffré (MAC)</span>');
      if (m.ack_request) det.push('<span class="tag">ACK demandé</span>');
      if (m.mac_command) det.push(`<span class="tag">${esc(m.mac_command)}</span>`);
      if (m.protocol) det.push(`<span class="tag">🌐 ${esc(m.protocol)}</span>`);
      if (m.nwk) det.push(`<span class="tag">NWK ${esc(m.nwk.type)} v${m.nwk.version} ${esc(m.nwk.src)}→${esc(m.nwk.dst)} rayon ${m.nwk.radius}${m.nwk.securise ? " 🔒 chiffré" : ""}</span>`);
      if (f.app) {
        const who = f.app.src_name || f.app.nwk_src, to = f.app.dst_name || f.app.nwk_dst;
        det.push(`<div style="margin:2px 0">${f.app.decrypted ? "🔓" : ""} <b>${esc(who)}</b> → ${esc(to)} : ${esc(f.app.text)}</div>`);
      } else if (m.payload_len) det.push(`<span class="hint">${m.payload_len} o de données</span>`);
      t += `<tr><td>${frNum(f.t_ms)} ms</td><td>${c.channel ?? "?"}</td><td>${f.length}</td><td>${f.fcs_ok ? '<span class="ok">✓</span>' : '<span class="badc">✗</span>'}</td>
        <td>${Math.round(f.quality * 100)} %</td><td>${esc(m.type)}</td><td>${m.seq ?? ""}</td><td>${esc(m.dst_pan || m.src_pan || "")}</td>
        <td class="bits">${esc(m.src || "—")} → ${esc(m.dst || "—")}</td>
        <td class="bits">${det.join(" ")}<details><summary class="hint">octets (hex)</summary>${esc(f.psdu_hex)}</details></td><td>${this.dxBtn(f.dissect)}</td></tr>`;
    }
    $("#an-packets").innerHTML = t + "</tbody></table>";
  },
  renderLora() {
    const esc = (v) => String(v ?? "").replace(/[<>&]/g, "");
    const d = this.res.decode.lora, bs = d.bursts || [];
    const tags = Object.entries(d.by_sync).map(([k, n]) => `<span class="tag">${esc(k)} ×${n}</span>`).join("");
    let h = `<h3>LoRa</h3>
      <span class="pill">${d.candidates} zone(s) d'activité examinée(s)</span>
      <span class="pill"><b>${d.n} salve(s) LoRa</b></span>
      <span class="pill">${d.n_header_ok} en-tête(s) valide(s)</span>
      ${d.n_crc_ok ? `<span class="pill">${d.n_crc_ok} CRC correct(s)</span>` : ""}
      <div style="margin:6px 0">${tags}</div>`;
    h += d.n ? `<p class="hint" style="font-size:13px">💡 Le LoRa code chaque symbole par la position de départ d'un <b>chirp</b> (balayage de fréquence) :
        un SF de N donne 2<sup>N</sup> positions, donc N bits par symbole, et chaque symbole dure 2<sup>N</sup>/BW. Une trame : préambule (chirps identiques),
        2 symboles de <b>synchro</b> (0x34 LoRaWAN public, 0x2B Meshtastic, 0x12 MeshCore et LoRa privé), 2,25 chirps descendants, puis l'en-tête
        (longueur, taux de codage CR, présence d'un CRC, protégé par une somme de contrôle) et les données (Gray, entrelacement, Hamming, blanchiment).
        <b>IQ inversée</b> = chirps dans l'autre sens : c'est ainsi que les passerelles LoRaWAN parlent aux objets (descendant).
        En LoRaWAN, l'en-tête MAC (type, adresse DevAddr, compteur FCnt, FPort) est en clair ; le contenu est chiffré.</p>`
      : `<p class="hint" style="font-size:13px">💡 Aucune salve LoRa reconnue. Les signaux LoRa forment des traits obliques réguliers dans le spectrogramme ;
        sélectionne-en un (temps et fréquence) et relance. Préréglage Live conseillé : « LoRa 869,4–869,65 MHz » ou « ISM 868 MHz ».</p>`;
    $("#an-summary").innerHTML = h;
    const box = $("#an-packets");
    if (!bs.length) { box.innerHTML = '<div class="hint">Aucune salve.</div>'; return; }
    let t = `<table><thead><tr><th>Temps</th><th>Fréquence</th><th>Modulation</th><th>Synchro</th><th>En-tête</th><th>Contenu</th><th>Signal</th><th>Données (hex)</th><th></th></tr></thead><tbody>`;
    for (const b of bs) {
      const p = b.packet || {};
      const head = p.header_ok ? `${p.length} o · CR 4/${4 + p.cr}${p.has_crc ? " · CRC " + (p.crc_ok ? '<span class="ok">OK</span>' : '<span class="badc">faux</span>') : " · sans CRC"}`
        : p.header_ok === false ? '<span class="badc">en-tête invalide</span>' : "—";
      const err = p.corrected ? ` <span class="tag warnc">${p.corrected} bit(s) faux</span>` : "";
      t += `<tr><td>${fmtDur(b.t_s)}<br><span class="hint">${b.airtime_s ? frNum((b.airtime_s * 1000), 0) + " ms" : ""}</span></td>
        <td>${frNum(b.f_mhz, 4)} MHz</td>
        <td>SF${b.sf} · ${b.bw / 1000} kHz${b.frame_valid ? "" : " <span class='hint'>(à confirmer)</span>"}${b.iq_inverted ? "<br><span class='hint'>IQ inversée</span>" : ""}${p.ldro ? '<br><span class="hint">LDRO</span>' : ""}</td>
        <td>${b.frame_valid ? `0x${b.sync.toString(16).toUpperCase().padStart(2, "0")}<br><span class="hint">${esc(b.sync_name)}</span>`
          : `— <span class="tag warnc">non confirmée</span><br><span class="hint" title="morceau de salve : préambule incomplet, synchro illisible">même pente : ${esc((b.same_slope || []).join(", "))}</span>`}</td>
        <td>${head}${err}<br><span class="hint">préambule ${b.n_preamble}</span></td>
        <td>${esc(b.lorawan_text || "")}</td><td>+${frNum(b.peak_db)} dB</td>
        <td class="bits" style="word-break:break-all">${esc(p.payload || "")}</td><td>${this.dxBtn(b.dissect)}</td></tr>`;
    }
    box.innerHTML = t + "</tbody></table>";
  },
  // Antenne notée sur la capture : adaptée à sa fréquence ?
  antHint(m) {
    const id = Antennas.fromText(m.antenna), fm = /fm/i.test(m.rf_filter || "");
    const a = Antennas.advise(m.fc, id, { capture: true, fm });
    $("#an-ant-hint").innerHTML = id || fm ? a.html.replace("📡 Antenne conseillée", "📡 Antenne conseillée pour cette capture") : "";
  },
  renderLte() {
    const d = this.res.decode.lte, cells = d.cells || [];
    const conf = cells.filter((c) => c.confirmed);
    let h = `<h3>LTE / 4G</h3>
      <span class="pill">${d.candidates} fréquence(s) examinée(s)</span>
      <span class="pill"><b>${conf.length} cellule(s)</b> confirmée(s) (MIB lu)</span>
      ${d.ppm != null ? `<span class="pill">horloge de la radio : ${d.ppm > 0 ? "+" : ""}${d.ppm} ppm</span>` : ""}
      ${d.truncated ? '<span class="pill">0,5 premières secondes seulement</span>' : ""}`;
    h += conf.length ? "" : `<p class="hint" style="font-size:13px">💡 Aucune cellule confirmée. Il faut une capture d'au moins 2 MHz de large
      dans une bande descendante 4G (700, 800, 900, 1800, 2100 ou 2600 MHz), et pour lire le SIB1 la porteuse entière dans la capture
      (jusqu'à 20 MHz). L'onglet « 📶 Antennes relais » fait tout cela automatiquement.</p>`;
    $("#an-summary").innerHTML = h;
    const box = $("#an-packets");
    box.innerHTML = Cells.table(cells) + Cells.help();
    Cells.bind(box);
  },
  renderTetra() {
    const r = this.res, d = r.decode.tetra, cs = d.carriers || [];
    const country = (mcc) => ({ 208: "France", 1: "réseau de test" })[mcc] || "";
    let h = `<h3>TETRA (radio professionnelle numérique)</h3>
      <span class="pill">${d.candidates} porteuse(s) examinée(s)</span>
      <span class="pill"><b>${cs.length} relais identifié(s)</b></span>
      <span class="pill">${d.networks.length} réseau(x)</span>
      ${d.truncated ? '<span class="pill">3 premières secondes seulement</span>' : ""}
      ${cs.length ? `<span class="pill" title="L'enveloppe, la fréquence instantanée, la constellation et le spectre du canal portent sur une seule porteuse">Graphiques ci-dessous : porteuse ${fmtHz(this.cur.fc + r.f_off, 4)}</span>` : ""}`;
    if (!cs.length) {
      h += `<p class="hint" style="font-size:13px">💡 Aucun relais identifié. Il faut une capture d'une porteuse principale de relais TETRA
        (émission permanente de 25 kHz, en général entre 380 et 470 MHz), échantillonnée à 50 kHz au moins, reçue à 10 dB au moins
        au-dessus du bruit. Les terminaux (émissions brèves) et les porteuses de trafic ne portent pas de salve de synchronisation.</p>`;
      $("#an-summary").innerHTML = h; $("#an-packets").innerHTML = ""; return;
    }
    h += `<p class="hint" style="font-size:13px">💡 Chaque relais diffuse en clair, pour tous les terminaux, son <b>identité de réseau</b> :
      indicatif de pays (MCC), numéro de réseau (MNC) et code de couleur (qui distingue les relais voisins d'un même réseau).
      Elle est lue dans ses salves de synchronisation (π/4-DQPSK, 18 000 symboles/s) ; les communications ne sont jamais lues.
      Chaque salve porte aussi l'<b>AACH</b>, qui dit à quoi sert son créneau : <b>contrôle</b> (signalisation, où passent aussi
      les messages courts), <b>trafic</b> (une communication en cours) ou <b>libre</b>. On voit donc l'occupation du relais
      sans rien lire de ce qui s'y dit.</p>`;
    $("#an-summary").innerHTML = h;
    const net = (c) => c.identities.map((i) => `<b>${i.mcc}-${i.mnc}</b>${country(i.mcc) ? ` <span class="hint">${country(i.mcc)}</span>` : ""}`).join("<br>");
    let t = `<table><thead><tr><th>Fréquence</th><th>Réseau (MCC-MNC)</th><th title="Distingue les relais voisins d'un même réseau">Code de couleur</th>
      <th title="Salves de synchronisation lues avec un CRC correct (rejetées)">SYNC lus</th><th title="Usage de chaque créneau (1 à 4) lu dans l'AACH de chaque salve : contrôle (signalisation, messages courts), trafic (communication en cours), libre. Le pourcentage apparaît quand l'usage a changé pendant la capture.">Usage des créneaux</th>
      <th title="Netteté de la modulation π/4-DQPSK (1 = parfaite)">Qualité</th><th title="Écart de fréquence mesuré, erreur d'horloge de la radio comprise">Écart de fréquence</th></tr></thead><tbody>`;
    for (const c of cs) {
      const cc = c.identities.map((i) => i.colour_code).join("<br>");
      const U = { control: "contrôle", assigned: "contrôle assigné", traffic: "trafic", free: "libre", reserved: "réservé" };
      const us = c.usage ? c.usage.slots : {};
      const slots = Object.keys(us).length ? Object.entries(us).map(([k, m]) => {
        const tot = Object.values(m).reduce((a, b) => a + b, 0), e = Object.entries(m);
        const txt = e.length === 1 ? U[e[0][0]] : e.map(([u, n]) => `${U[u]} ${Math.round(100 * n / tot)} %`).join(", ");
        return `<span class="tag" title="${c.timeslots[k] || 0} salve(s) de synchronisation sur ce créneau">créneau ${k} : ${txt}</span>`;
      }).join(" · ") : Object.entries(c.timeslots).map(([k, n]) => `<span class="tag">créneau ${k} : ${n}</span>`).join(" · ");
      const chg = c.usage && c.usage.changes.length ? `<div class="hint" style="font-size:12px">${c.usage.changes.map((x) =>
        `à ${frNum(x.t_s, 2)} s, créneau ${x.slot} : ${U[x.before]} → ${U[x.after]}`).join(" · ")}</div>` : "";
      t += `<tr><td style="white-space:nowrap">${fmtHz(c.f_hz, 4)}</td><td>${net(c)}</td><td>${cc}</td><td>${c.n_sync}${c.capped ? ` <span class="hint" title="Le décodeur s'arrête après ${c.n_sync} messages par porteuse pour aller vite : le relais en a émis davantage">(limite atteinte)</span>` : ""}${c.n_bad ? ` <span class="hint">(${c.n_bad})</span>` : ""}</td>
        <td>${slots}${chg}</td><td>${frNum(c.quality, 2)}</td><td style="white-space:nowrap">${c.cfo_hz > 0 ? "+" : ""}${c.cfo_hz} Hz</td></tr>`;
    }
    t += `</tbody></table>`;
    // Messages de diffusion (SYSINFO) : un relais par ligne ; les PDU adressées sont seulement comptées
    const br = cs.filter((c) => c.broadcast && c.broadcast.sysinfo);
    if (br.length) {
      const SVC = { voice: "voix", circuit_data: "données circuit", packet_data: "données paquet",
        registration: "enregistrement obligatoire", wide_services: "services étendus", migration: "migration",
        priority_cell: "cellule prioritaire", minimum_mode: "mode minimal", advanced_link: "lien avancé",
        deregistration: "désenregistrement", air_encryption: "chiffrement radio" };
      const MAIN = ["voice", "circuit_data", "packet_data"];
      t += `<h3 style="margin-top:14px">Messages de diffusion (SYSINFO)</h3>
        <p class="hint" style="font-size:13px">💡 Chaque relais diffuse vers <b>tous les terminaux</b> la description de sa cellule, comme les SIB en 4G :
        paramètres radio, services offerts et <b>chiffrement proposé</b>. Ces messages de diffusion restent <b>toujours en clair</b>, même sur un réseau chiffré :
        le chiffrement se décide message par message et ne couvre que les messages adressés et les communications. Les messages <b>adressés</b> à un terminal
        (signalisation point à point, messages courts) sont seulement comptés, selon leur mode de chiffrement lu dans l'en-tête, avant l'adresse : leur contenu
        et leur destinataire sont une correspondance privée, jamais ouverte.</p>
        <table><thead><tr><th>Fréquence</th><th>Réseau (MCC-MNC)</th><th title="Le relais annonce s'il propose le chiffrement de l'interface radio. Ce n'est pas la part chiffrée : voir la colonne des messages">Chiffrement radio</th>
        <th title="Services annoncés par le relais">Services</th>
        <th title="Messages lus sur le créneau de contrôle : diffusés à tous (SYSINFO…, toujours en clair) et adressés à un terminal (comptés selon le mode de chiffrement de leur en-tête, jamais ouverts)">Messages du canal de contrôle</th>
        <th title="Regroupement de cellules du réseau. Ne pas publier : situe le lieu">Zone de localisation</th>
        <th title="Porteuse qui porte le canal de contrôle de la cellule (numéro de canal au survol)">Porteuse principale</th></tr></thead><tbody>`;
      for (const c of br) {
        const b = c.broadcast, si = b.sysinfo, sv = si.services;
        const main = MAIN.filter((k) => sv[k]).map((k) => `<span class="tag">${SVC[k]}</span>`).join(" ");
        const other = Object.keys(SVC).filter((k) => sv[k] && !MAIN.includes(k) && k !== "air_encryption").map((k) => SVC[k]);
        const more = other.length ? `<div class="hint" style="font-size:12px"><span>aussi :</span> ${other.map((n) => `<span>${n}</span>`).join(", ")}</div>` : "";
        // porteuse principale : moins d'un demi-canal (12,5 kHz) d'écart = la porteuse analysée
        const same = si.main_carrier_hz && Math.abs(si.main_carrier_hz - c.f_hz) < 10e3;
        const mainc = !si.main_carrier_hz ? `canal ${si.main_carrier}`
          : same ? `cette porteuse` : `${fmtHz(si.main_carrier_hz, 4)} <span class="hint">(autre porteuse)</span>`;
        let diff = 0, adr = 0;
        for (const [k, n] of Object.entries(b.pdu || {})) k.startsWith("broadcast") ? (diff += n) : (adr += n);
        // part chiffrée des messages adressés : mode de chiffrement de l'en-tête MAC ; les blocs vides (sans destinataire) à part
        const a = b.addressed || {}, real = (a.encrypted || 0) + (a.clear || 0);
        const enc = !real ? (a.null ? `<div class="hint" style="font-size:12px">${a.null} vide(s) (remplissage)</div>` : "")
          : `<div style="font-size:12px"><span>🔒 ${a.encrypted || 0} chiffré(s) · 🔓 ${a.clear || 0} en clair</span>`
            + ` <span class="hint">(${frNum(100 * (a.encrypted || 0) / real, 0)} % chiffrés)</span>`
            + `${a.null ? ` <span class="hint">· ${a.null} vide(s) (remplissage)</span>` : ""}</div>`;
        t += `<tr title="${b.n_sysinfo} SYSINFO lus ; champs retenus par vote majoritaire (constants pour une cellule)">
          <td style="white-space:nowrap">${fmtHz(c.f_hz, 4)}</td><td>${net(c)}</td>
          <td style="white-space:nowrap">${sv.air_encryption ? "🔒 proposé" : "🔓 non proposé"}</td><td>${main || "—"}${more}</td>
          <td>diffusés : ${diff} <span class="hint">(en clair)</span> · adressés : ${adr} <span class="hint">(non ouverts)</span>${enc}</td>
          <td>${si.location_area}</td><td title="canal ${si.main_carrier}${si.main_carrier_hz ? ` = ${fmtHz(si.main_carrier_hz, 4)}` : ""}" style="white-space:nowrap">${mainc}</td></tr>`;
      }
      t += `</tbody></table>`;
    }
    $("#an-packets").innerHTML = t + `<p class="hint" style="font-size:12px">⚠️ Le numéro de réseau et la zone de localisation d'un réseau local
      (ville, transports) situent le lieu de réception : ne les publie pas. L'assistant ne les reçoit pas.</p>`;
  },
  renderAdsb() {
    const esc = (v) => String(v ?? "").replace(/[<>&]/g, "");
    const d = this.res.decode.adsb, planes = d.aircraft || [];
    const ft = (v) => v == null ? "" : `${fmtInt(v)} ft`;
    const dfs = Object.entries(d.by_df).map(([k, n]) => `<span class="tag">DF${k} ×${n}</span>`).join("");
    let h = `<h3>ADS-B / Mode S (1090 MHz)</h3>
      <span class="pill">${d.candidates} préambule(s) candidat(s)</span>
      <span class="pill"><b>${d.n_messages} message(s) valides</b>, dont ${d.adsb_ok} ADS-B${d.corrected ? ` (${d.corrected} corrigé(s) d'un bit)` : ""}</span>
      <span class="pill">${planes.length} avion(s)</span>${d.noise_db != null ? `<span class="pill">Bruit ${frNum(d.noise_db)} dBFS</span>` : ""}
      <div style="margin:6px 0">${dfs}</div>`;
    if (!d.n_messages) {
      h += `<p class="hint" style="font-size:13px">💡 Aucun message valide. Vérifie : une capture centrée sur 1090 MHz (préréglage Live « ADS-B »), échantillonnée à 2 MHz ou plus ;
        une antenne dehors ou près d'une fenêtre, verticale (les avions émettent en polarisation verticale) ; un gain assez haut (LNA 32, VGA 30, ampli si c'est loin) mais sans saturer.
        Les avions passent par vagues : enregistre au moins 30 s. ${d.candidates ? `Des préambules ont été vus (${d.candidates}) mais aucun message n'avait un CRC correct : le signal est sans doute trop faible.` : ""}</p>`;
    } else {
      h += `<p class="hint" style="font-size:13px">💡 Chaque message commence par un préambule de 4 impulsions (8 µs), puis 56 ou 112 bits en <b>modulation par position d'impulsion</b>
        (impulsion dans la 1re moitié de la µs = 1, dans la 2de = 0), et finit par un CRC de 24 bits. Les messages <b>ADS-B (DF17)</b> sont émis spontanément par l'avion (indicatif, position, vitesse) ;
        les <b>réponses radar</b> (DF4/5/20/21) répondent à une interrogation : leur CRC est mélangé à l'adresse de l'avion, on ne les garde que pour un avion déjà identifié.
        La position est codée en <b>CPR</b> : il faut une trame paire et une impaire (à moins de 10 s d'écart) pour la première position, puis chaque trame suffit.</p>`;
    }
    if (planes.some((a) => a.positions.length >= 2)) h += `<canvas id="adsb-map" style="width:100%;height:320px;display:block;margin-top:6px"></canvas>
      <div class="hint" style="font-size:12px">Trajectoires vues pendant la capture (vue de dessus, nord en haut, sans fond de carte). Le point marque la dernière position.</div>`;
    if (planes.length) {
      h += `<table style="margin-top:8px"><thead><tr><th>Adresse</th><th>Indicatif</th><th>Squawk</th><th>Altitude</th><th>Vitesse</th><th>Route</th><th>V. verticale</th><th>Position</th><th>Messages</th><th>Vu</th><th>Signal</th></tr></thead><tbody>`;
      planes.forEach((a, i) => {
        const pos = a.lat != null ? `${frNum(a.lat, 3)}, ${frNum(a.lon, 3)} <span class="hint">(${a.positions.length})</span>` : "";
        const sq = a.squawk ? (["7500", "7600", "7700"].includes(a.squawk) ? `<b class="badc">${a.squawk} ⚠</b>` : a.squawk) : "";
        h += `<tr><td class="bits"><span style="color:${this.adsbColor(i)}">●</span> ${esc(a.icao)}</td><td><b>${esc(a.callsign || "")}</b>${a.category ? `<br><span class="hint">${esc(a.category)}</span>` : ""}</td>
          <td>${sq}${a.emergency ? `<br><span class="badc">${esc(a.emergency)}</span>` : ""}</td><td>${a.on_ground ? "au sol" : ft(a.alt_ft)}</td>
          <td>${a.speed_kt != null ? Math.round(a.speed_kt) + " kt" : a.airspeed_kt != null ? a.airspeed_kt + " kt (air)" : ""}</td>
          <td>${a.track_deg != null ? Math.round(a.track_deg) + "°" : a.heading_deg != null ? Math.round(a.heading_deg) + "° (cap)" : ""}</td>
          <td>${a.vrate_fpm != null ? (a.vrate_fpm > 0 ? "+" : "") + a.vrate_fpm + " ft/min" : ""}</td><td class="bits">${pos}</td>
          <td>${a.n}</td><td>${fmtDur(a.first_s)} → ${fmtDur(a.last_s)}</td><td>${frNum(a.rssi_db)} dBFS</td></tr>`;
      });
      h += "</tbody></table>";
    }
    $("#an-summary").innerHTML = h;
    if ($("#adsb-map")) this.drawAdsbMap(planes);
    const box = $("#an-packets");
    if (!d.messages.length) { box.innerHTML = '<div class="hint">Aucun message.</div>'; return; }
    let t = `<table><thead><tr><th>Temps</th><th>Type</th><th>Adresse</th><th>Contenu</th><th>Signal</th><th>Message (hex)</th><th></th></tr></thead><tbody>`;
    for (const m of d.messages)
      t += `<tr><td>${frNum(m.t_ms, 3)} ms</td><td><span class="tag">DF${m.df}</span> ${esc(m.type)}</td><td class="bits">${esc(m.icao)}</td>
        <td>${esc(m.text)}${m.lat != null ? ` <span class="hint">→ ${frNum(m.lat, 4)}, ${frNum(m.lon, 4)}</span>` : ""}${m.corrected ? ' <span class="tag warnc">1 bit corrigé</span>' : ""}</td>
        <td>${frNum(m.rssi_db)} dBFS</td><td class="bits">${esc(m.hex)}</td><td>${this.dxBtn(m.dissect)}</td></tr>`;
    if (d.n_messages > d.messages.length) t += `<tr><td colspan="7" class="hint">… ${d.n_messages - d.messages.length} autres messages non affichés.</td></tr>`;
    box.innerHTML = t + "</tbody></table>";
  },
  adsbColor(i) { return ["#4aa3ff", "#3ddc97", "#ffb347", "#ff6b8b", "#b48cff", "#5ee0e0", "#e0d45e", "#ff8f5e"][i % 8]; },
  drawAdsbMap(planes) {
    const cv = $("#adsb-map"), dpr = window.devicePixelRatio || 1;
    const W = cv.clientWidth, H = cv.clientHeight;
    cv.width = W * dpr; cv.height = H * dpr;
    const c = cv.getContext("2d");
    c.scale(dpr, dpr);
    const pts = planes.flatMap((a) => a.positions);
    const lat0 = pts.reduce((s, p) => s + p.lat, 0) / pts.length, lon0 = pts.reduce((s, p) => s + p.lon, 0) / pts.length;
    const kx = 111.32 * Math.cos(lat0 * Math.PI / 180), ky = 110.57;  // km par degré
    const xy = (p) => [(p.lon - lon0) * kx, (p.lat - lat0) * ky];
    let ext = 5;
    for (const p of pts) { const [x, y] = xy(p); ext = Math.max(ext, Math.abs(x) * 1.1, Math.abs(y) * 1.1 * W / H); }
    const s = (W / 2 - 20) / ext, X = (x) => W / 2 + x * s, Y = (y) => H / 2 - y * s;
    c.fillStyle = "#0d1117"; c.fillRect(0, 0, W, H);
    // échelle
    const step = [1, 2, 5, 10, 20, 50, 100, 200].find((v) => v * s > 60) || 500;
    c.strokeStyle = "#8b949e"; c.fillStyle = "#8b949e"; c.font = "11px system-ui"; c.lineWidth = 1;
    c.beginPath(); c.moveTo(12, H - 14); c.lineTo(12 + step * s, H - 14); c.stroke();
    c.fillText(`${step} km`, 12, H - 20);
    c.fillText("N ↑", W - 32, 16);
    planes.forEach((a, i) => {
      if (!a.positions.length) return;
      const col = this.adsbColor(i);
      c.strokeStyle = col; c.fillStyle = col; c.lineWidth = 1.5;
      c.beginPath();
      a.positions.forEach((p) => { const [x, y] = xy(p); c.lineTo(X(x), Y(y)); });
      c.stroke();
      const [x, y] = xy(a.positions[a.positions.length - 1]);
      c.beginPath(); c.arc(X(x), Y(y), 3.5, 0, 2 * Math.PI); c.fill();
      c.fillText(a.callsign || a.icao, X(x) + 6, Y(y) - 4);
    });
  },
  // ------------------------------------------------------------ repères
  renderMarkers() {
    const mks = (this.cur && this.cur.markers) || [], box = $("#mk-cap-list");
    if (!mks.length) { box.textContent = "Aucun repère."; return; }
    box.innerHTML = "";
    mks.forEach((mk, i) => {
      const s = document.createElement("span");
      s.className = "mk-item tag";
      s.textContent = `📍 ${frNum(mk.t, 2)}${mk.t1 != null ? "–" + frNum(mk.t1, 2) : ""} s — ${mk.label}`;
      s.title = "Cliquer pour resélectionner ce moment sur le spectrogramme";
      s.style.cursor = "pointer";
      s.onclick = (e) => { if (e.target === s) this.selectMarker(mk); };
      const b = document.createElement("button");
      b.textContent = "✕"; b.title = "Supprimer ce repère";
      b.onclick = () => this.saveMarkers(mks.filter((_, j) => j !== i));
      s.appendChild(b); box.appendChild(s);
    });
  },
  async saveMarkers(list) {
    const m = await api(`/api/captures/${this.cur.id}`, { method: "PATCH", body: { markers: list } });
    this.cur.markers = m.markers || [];
    this.renderMarkers(); this.sp.render();
    if (this.pk) { this.pk.markers = this.cur.markers; this.renderPacketsCmp(); }
  },
  selectMarker(mk) {
    const m = this.cur, half = 0.05;
    const t0 = mk.t1 != null ? mk.t : Math.max(0, mk.t - half), t1 = mk.t1 != null ? mk.t1 : mk.t + half;
    const keep = this.sel && { f0: this.sel.f0, f1: this.sel.f1 };
    this.sel = { t0, t1, ...(keep || { f0: m.fc - m.sr / 2, f1: m.fc + m.sr / 2 }) };
    this.updSel(); this.sp.render(); this.avg.render();
    $("#an-spectro").scrollIntoView({ behavior: "smooth", block: "center" });
  },
  addMarker() {
    const t = parseFloat($("#mk-t").value), t1 = parseFloat($("#mk-t1").value);
    if (!(t >= 0)) { toast("Sélectionne une zone du spectrogramme, ou indique le début du repère en secondes (ex. 12.5).", true); return; }
    const mk = { t, label: $("#mk-l").value.trim() || "Repère" };
    if (t1 > t) mk.t1 = t1;
    this.saveMarkers([...((this.cur && this.cur.markers) || []), mk]);
    $("#mk-t").value = ""; $("#mk-t1").value = ""; $("#mk-l").value = "";
  },

  // ------------------------------------------------------------ comparaison de paquets
  async comparePackets() {
    const body = {};
    if (this.sel) { body.t0 = this.sel.t0; body.t1 = this.sel.t1; }
    else if (this.view) { body.t0 = this.view[0]; body.t1 = this.view[1]; }
    const prof = $("#pk-profile").value;
    if (prof) body.profile = prof;
    else {
      Object.assign(body, {
        freq_hz: (+$("#pk-f").value || (this.sel ? (this.sel.f0 + this.sel.f1) / 2e6 : this.cur.fc / 1e6)) * 1e6,
        bw_hz: +$("#pk-bw").value * 1e3, baud: +$("#pk-baud").value, mode: $("#pk-mode").value,
        sync_hex: $("#pk-sync").value.replace(/[^0-9a-fA-F]/g, ""), max_err: +$("#pk-err").value, length: +$("#pk-len").value,
        group: $("#pk-group").value.split(",").map((g) => g.trim()).filter(Boolean).map((g) => g.split("-").map(Number)),
      });
      if (!body.sync_hex) { toast("Indique le mot de synchro en hexadécimal.", true); return; }
    }
    $("#pk-go").disabled = true; $("#pk-go").textContent = "Calcul…";
    try { this.pk = await api(`/api/captures/${this.cur.id}/packets`, { method: "POST", body }); }
    finally { $("#pk-go").disabled = false; $("#pk-go").textContent = "🧩 Comparer"; }
    this.renderPacketsCmp();
  },
  renderPacketsCmp() {
    const r = this.pk, esc = (v) => String(v ?? "").replace(/[<>&]/g, "");
    const COLORS = ["#3ddc97", "#4aa3ff", "#ffd166", "#ff7aa2", "#b388ff", "#ff9f43", "#5ce1e6", "#c0ca33"];
    const big = r.groups.filter((g) => g.count >= 3), small = r.groups.filter((g) => g.count < 3);
    big.forEach((g, i) => (g.color = COLORS[i % COLORS.length]));
    small.forEach((g) => (g.color = "#666"));
    let h = `<p style="margin:8px 0 4px"><b>${r.n_frames}</b> trame(s) dans ${r.n_regions} salve(s), <b>${big.length}</b> émetteur(s)/type(s) :</p>`;
    h += big.map((g) => `<span class="pill"><span class="gdot" style="background:${g.color}"></span>${esc(g.key)} — ${g.count} trames, ${frNum(g.first_t, 1)}–${frNum(g.last_t, 1)} s` +
      (g.crc_ok ? `, CRC OK ${g.crc_ok}` : "") + (g.crc_located ? `, CRC localisé (trame de ${g.crc_located.length} o)` : "") + `</span>`).join("");
    if (small.length) h += `<div class="hint">${small.length} groupe(s) de 1 ou 2 trames ignorés (erreurs de réception probables).</div>`;
    // chronologie : trames (regroupées par salve si demandé) + repères
    const rows = [];
    for (const g of big) {
      const vb = new Set(g.variable_bytes);
      let burst = null;
      for (const f of g.frames) {
        if ($("#pk-bursts").checked && burst && f.t - burst.last < 0.15) { burst.n++; burst.last = f.t; burst.crc = burst.crc || f.crc_ok; continue; }
        burst = { kind: "f", t: f.t, last: f.t, n: 1, g, f, vb, crc: f.crc_ok };
        rows.push(burst);
      }
    }
    for (const mk of r.markers || []) rows.push({ kind: "m", t: mk.t, mk });
    rows.sort((a, b) => a.t - b.t);
    let t = `<div class="scroll"><table><thead><tr><th>Temps</th><th>Émetteur / type</th><th>Compteur</th><th>CRC</th><th>Octets (surlignés : changent chez cet émetteur)</th><th></th></tr></thead><tbody>`;
    for (const row of rows) {
      if (row.kind === "m") { t += `<tr class="mk-row"><td>${frNum(row.t, 2)}${row.mk.t1 != null ? "–" + frNum(row.mk.t1, 2) : ""} s</td><td colspan="5">📍 ${esc(row.mk.label)}</td></tr>`; continue; }
      const inMk = (r.markers || []).filter((mk) => mk.t1 != null && row.f.t >= mk.t - 0.001 && row.f.t <= mk.t1 + 0.001);
      const bytes = row.f.hex.split(" ").map((b, i) => row.vb.has(i) ? `<span class="hexv">${b}</span>` : b).join(" ");
      const crc = row.f.crc_ok === undefined && row.f.crc_consistent === undefined ? "—"
        : (row.f.crc_ok || row.f.crc_consistent) ? '<span class="ok">✓</span>' : '<span class="badc">✗</span>';
      t += `<tr><td>${frNum(row.t, 3)} s${row.n > 1 ? ` <span class="hint">×${row.n}</span>` : ""}${inMk.map((mk) => `<br><span class="tag mk-tag">📍 ${esc(mk.label)}</span>`).join("")}</td>
        <td><span class="gdot" style="background:${row.g.color}"></span>${esc(row.g.key)}</td><td>${row.f.counter ?? ""}</td><td>${crc}</td>
        <td class="pk-hex">${bytes}</td><td>${this.dxBtn(row.f.dissect)}</td></tr>`;
    }
    $("#pk-out").innerHTML = h + t + "</tbody></table></div>";
  },
  listen() {
    const p = this.selParams();
    const q = new URLSearchParams({ mode: $("#an-dm").value, f_off: p.f_off });
    if (p.t0 != null) q.set("t0", p.t0);
    if (p.t1 != null) q.set("t1", p.t1);
    const au = $("#an-audio");
    au.hidden = false;
    au.src = `/api/captures/${this.cur.id}/demod.wav?${q}`;
    au.play().catch(() => {});
    if (!this.sel) toast("Astuce : sélectionne d'abord le signal sur le spectrogramme pour l'écouter isolé.");
  },
  exportSel(fmt) {
    const p = this.selParams(), q = new URLSearchParams({ fmt });
    if (p.t0 != null) q.set("t0", p.t0);
    if (p.t1 != null) q.set("t1", p.t1);
    location.href = `/api/captures/${this.cur.id}/export?${q}`;
  },
};
