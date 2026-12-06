"use strict";
// Exploration d'une bande de l'inventaire : balayage fin et long de cette seule bande, liste des émetteurs
// (fréquence, largeur, niveau, rythme, type probable), puis, pour un émetteur : écoute dans le Live, ou capture
// centrée sur lui, ouverte dans l'onglet Captures avec l'analyse automatique.
const Explore = {
  res: null,
  band: null,
  gains: {},
  busy: false,

  // band : { f0, f1, name } en MHz ; gains : réglages de l'inventaire (mêmes niveaux que lui)
  async start(band, gains) {
    if (this.busy) { toast("Exploration déjà en cours."); return; }
    this.band = band; this.gains = gains || {};
    const sec = +(localStorage.getItem("exp-sec") || 30);
    const box = $("#exp-out");
    box.hidden = false;
    box.innerHTML = `<h3>🔍 Exploration : ${this.esc(band.name)} <span class="hint">${band.f0}–${band.f1} MHz</span></h3>
      <div class="row" style="align-items:center;gap:8px;flex-wrap:wrap">
        <label style="margin:0">Durée</label>
        <select id="exp-sec">${[15, 30, 60, 120].map((s) => `<option value="${s}"${s === sec ? " selected" : ""}>${s} s</option>`).join("")}</select>
        <button id="exp-go" class="primary">▶ Explorer</button><button id="exp-stop" disabled>■ Arrêter (garde le début)</button>
        <span id="exp-state" class="hint"></span>
      </div>
      <div class="hint">Balayage fin de cette seule bande : chaque émetteur est séparé, et on voit quand il émet. Plus c'est long, plus on attrape les appareils qui n'émettent que de temps en temps (capteurs, télécommandes). Arrête la réception en cours.</div>
      <div id="exp-res"></div>`;
    $("#exp-sec").onchange = (e) => { try { localStorage.setItem("exp-sec", e.target.value); } catch (x) {} };
    $("#exp-go").onclick = () => this.run();
    $("#exp-stop").onclick = () => api("/api/explore/stop", { method: "POST" });
    box.scrollIntoView({ behavior: "smooth", block: "start" });
    this.run();
  },

  esc(v) { return String(v ?? "").replace(/[<>&"]/g, ""); },

  async run() {
    const sec = +$("#exp-sec").value, b = this.band;
    this.busy = true;
    $("#exp-go").disabled = true; $("#exp-stop").disabled = false; $("#exp-res").innerHTML = "";
    const t0 = Date.now();
    const tick = setInterval(() => {
      const el = (Date.now() - t0) / 1000;
      $("#exp-state").textContent = `Balayage en cours… ${Math.min(sec, el).toFixed(0)} / ${sec} s` + (el > sec + 1 ? " · analyse" : "");
    }, 250);
    if (typeof Sweep !== "undefined" && Sweep.running) await Sweep.stop();
    setPill("sweep");
    try {
      this.res = await api("/api/explore", { method: "POST", body: { f0: b.f0, f1: b.f1, seconds: sec, name: b.name, ...this.gains } });
      this.render();
    } catch (e) {
      $("#exp-res").innerHTML = "";
    } finally {
      clearInterval(tick);
      setPill(null);
      this.busy = false;
      $("#exp-go").disabled = false; $("#exp-stop").disabled = true;
      $("#exp-state").textContent = this.res ? `${this.res.sweeps} passes en ${this.res.duration_s} s${this.res.stopped ? " (arrêtée)" : ""} · point de ${fmtHz(this.res.params.bin_hz, 1)} · bruit ${this.res.noise_floor_db} dB` : "";
    }
  },

  render() {
    const r = this.res, esc = this.esc;
    let h = `<div class="plot" id="exp-wf" style="height:220px;position:relative"><canvas></canvas><div class="title">Cascade de la bande : le temps s'écoule vers le bas (${r.waterfall.seconds} s)</div></div>`;
    if (!r.emitters.length) {
      h += `<p>Aucun émetteur à plus de 10 dB du bruit pendant ce balayage. Essaie plus long, ou une autre antenne (📡 en haut à droite).</p>`;
      $("#exp-res").innerHTML = h; this.drawWf(); return;
    }
    h += `<p style="margin:10px 0 4px"><b>${r.emitters.length}</b> émetteur(s)${r.more ? ` (et ${r.more} plus faibles, non listés)` : ""}, du plus fort au plus faible. Survole une ligne pour le repérer sur la cascade.</p>
      <table class="exp-table"><thead><tr><th>Fréquence</th><th>Largeur</th><th>Marge</th><th>Activité dans le temps</th><th>Rythme</th><th>Type probable</th><th></th></tr></thead><tbody>`;
    r.emitters.forEach((e, i) => {
      h += `<tr data-i="${i}"><td class="num">${(e.f_hz / 1e6).toFixed(4)} MHz</td><td class="num">${fmtHz(e.width_hz, 1)}</td>
        <td class="num">+${e.margin_db} dB</td><td>${this.strip(e.strip)}<div class="hint">${e.activity_pct} % du temps${e.bursts > 1 ? ` · ${e.bursts} émissions` : ""}${e.burst_s != null && e.kind !== "permanent" ? ` · durée ≈ ${e.burst_s < 0.15 ? "< 0,15" : e.burst_s} s` : ""}</div></td>
        <td>${esc(e.text)}</td><td>${esc(e.type)}</td>
        <td style="white-space:nowrap"><button data-a="listen" title="Ouvrir dans le Live, réglé sur cet émetteur${e.demod ? " (" + e.demod.toUpperCase() + ")" : ""}">🎧 Écouter</button>
        <button data-a="cap" title="Enregistrer cet émetteur puis l'analyser (onglet Captures)">⏺ Capturer et analyser</button></td></tr>`;
    });
    h += "</tbody></table>";
    if (r.artefacts.length) h += `<div class="hint">Écartés comme artefacts probables du balayage : ${r.artefacts.map((a) => `${(a.f_hz / 1e6).toFixed(3)} MHz`).join(", ")}</div>`;
    h += `<div class="hint">Rythme et activité viennent du balayage : une émission plus courte que 0,1 s compte pour une tranche de 0,1 s. Plusieurs appareils sur la même fréquence apparaissent ici comme un seul émetteur ; la capture et l'analyse les séparent par leurs trames.</div>`;
    $("#exp-res").innerHTML = h;
    $$("#exp-res tr[data-i]").forEach((tr) => {
      const e = r.emitters[+tr.dataset.i];
      tr.onmouseenter = () => this.drawWf(e);
      tr.onmouseleave = () => this.drawWf();
      tr.querySelector('[data-a="listen"]').onclick = () => this.listen(e);
      tr.querySelector('[data-a="cap"]').onclick = (ev) => this.capture(e, ev.target);
    });
    this.drawWf();
  },

  // Petite bande d'activité : une case par tranche de temps, plus claire quand l'émetteur est fort
  strip(v) {
    const max = Math.max(20, ...v);
    return `<span class="exp-strip">${v.map((x) => `<i style="opacity:${x < 8 ? 0.08 : (0.35 + 0.65 * Math.min(1, x / max)).toFixed(2)}"></i>`).join("")}</span>`;
  },

  drawWf(hl) {
    const wf = this.res && this.res.waterfall, box = $("#exp-wf");
    if (!wf || !box) return;
    const cv = box.querySelector("canvas"), W = box.clientWidth, H = box.clientHeight;
    cv.width = W; cv.height = H;
    const c = cv.getContext("2d"), img = c.createImageData(wf.cols, wf.rows);
    const raw = atob(wf.data);
    for (let i = 0; i < raw.length; i++) {
      const v = raw.charCodeAt(i) * 3;
      img.data[i * 4] = LUT[v]; img.data[i * 4 + 1] = LUT[v + 1]; img.data[i * 4 + 2] = LUT[v + 2]; img.data[i * 4 + 3] = 255;
    }
    const tmp = document.createElement("canvas");
    tmp.width = wf.cols; tmp.height = wf.rows;
    tmp.getContext("2d").putImageData(img, 0, 0);
    c.imageSmoothingEnabled = false;
    c.drawImage(tmp, 0, 0, W, H);
    const x = (f) => ((f - wf.f0_hz) / (wf.f1_hz - wf.f0_hz)) * W;
    c.fillStyle = "#ddd"; c.font = "11px sans-serif";
    for (const t of niceTicks(wf.f0_hz / 1e6, wf.f1_hz / 1e6, 8)) c.fillText(t.toFixed(t % 1 ? 3 : 0).replace(/0+$/, "").replace(/\.$/, ""), x(t * 1e6) + 2, H - 4);
    if (hl) {
      c.strokeStyle = "#fff"; c.lineWidth = 1.5; c.setLineDash([4, 3]);
      const a = x(hl.f0_hz), b = Math.max(x(hl.f1_hz), a + 3);
      c.strokeRect(a - 2, 1, b - a + 4, H - 2);
    }
  },

  listen(e) {
    const s = e.listen;
    $("#lv-sr").value = s.sr; Live.p.sr = s.sr; Live.updRes && Live.updRes();
    Live.setDemod(s.demod || "", false);
    Live.p.demod_offset = s.demod ? s.offset : 0;
    Live.goto(Math.round((e.f_hz - (s.demod ? s.offset : 0)) / 1e3) * 1e3);
    toast(s.demod ? `Réglé en ${s.demod.toUpperCase()} sur ${fmtHz(e.f_hz)} : clique sur ▶ Démarrer.`
      : `Centré sur ${fmtHz(e.f_hz)} (pas de démodulation audio pour ce type d'émission) : clique sur ▶ Démarrer.`);
  },

  async capture(e, btn) {
    const b = this.band;
    btn.disabled = true; const label = btn.textContent;
    const secs = e.kind === "permanent" ? 2 : e.interval_s ? Math.min(20, Math.max(3, 2.2 * e.interval_s + 1)) : 15;
    btn.textContent = `Enregistrement ≈ ${Math.round(secs)} s…`;
    let r;
    try {
      r = await api("/api/explore/capture", { method: "POST", body: {
        f_hz: e.f_hz, width_hz: e.width_hz, behaviour: { kind: e.kind, interval_s: e.interval_s }, ...this.gains,
        name: `${b.name.split(" (")[0]} ${(e.f_hz / 1e6).toFixed(4)} MHz`,
        notes: `Exploration de la bande ${b.f0}–${b.f1} MHz : ${e.type} ; ${e.text} ; largeur ${fmtHz(e.width_hz, 1)}, +${e.margin_db} dB.`,
        antenna: $("#rec-ant") ? $("#rec-ant").value : "", rf_filter: $("#rec-filt") ? $("#rec-filt").value : "" } });
    } catch (x) {
      return;
    } finally { btn.disabled = false; btn.textContent = label; }
    const m = r.meta;
    Tabs.show("caps");
    await Caps.refresh();
    await Caps.open(m.id);
    const pad = Math.max(0.25 * e.width_hz, 5e3), f0 = e.f0_hz - pad, f1 = e.f1_hz + pad;
    // la salve la plus forte (avec une marge), sinon le début : l'analyse porte sur le signal, pas sur le silence
    const b0 = (r.bursts || [])[0];
    const t0 = b0 ? Math.max(0, b0.t0 - 0.01) : 0;
    const t1 = b0 ? Math.min(m.duration, b0.t1 + 0.01) : Math.min(m.duration, 0.5);
    Caps.sel = { t0, t1, f0, f1 };
    Caps.updSel();
    Caps.sp && Caps.sp.render(); Caps.avg && Caps.avg.render();
    const nb = (r.bursts || []).length;
    const found = nb ? `${nb} salve(s) trouvée(s), la plus forte est sélectionnée` : "aucune salve nette : début de la capture sélectionné";
    if ($("#pk-profile").value) {
      // profil connu (X3D) : comparaison des trames sur toute la capture, qui sépare les appareils
      Caps.sel = { t0: 0, t1: m.duration, f0, f1 };
      Caps.updSel();
      toast(`Capture « ${m.name} » : ${found}. Comparaison des trames (sépare les appareils) puis analyse de la plus forte.`);
      await Caps.comparePackets();
      Caps.sel = { t0, t1, f0, f1 };
      Caps.updSel();
      Caps.sp && Caps.sp.render();
    }
    if (e.mode) {
      $("#an-mode").value = e.mode;
      if (!$("#pk-profile").value) toast(`Capture « ${m.name} » : ${found}, analyse en cours.`);
      Caps.analyze();
    } else {
      toast(`Capture « ${m.name} » ouverte (${found}). Pas de décodeur pour ce type d'émission : écoute-la (🔊) ou regarde le spectrogramme.`);
    }
  },
};
