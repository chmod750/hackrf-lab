"use strict";
// Mini rendu Markdown (sûr : tout est échappé avant mise en forme)
function md(src) {
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const inline = (s) => esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<i>$2</i>");
  const out = [];
  const blocks = src.split(/```/);
  blocks.forEach((b, i) => {
    if (i % 2 === 1) { out.push(`<pre><code>${esc(b.replace(/^\w*\n/, ""))}</code></pre>`); return; }
    let list = null;
    const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
    for (const line of b.split("\n")) {
      let m;
      if ((m = line.match(/^#{1,4}\s+(.*)/))) { close(); out.push(`<h4>${inline(m[1])}</h4>`); }
      else if ((m = line.match(/^\s*[-*•]\s+(.*)/))) { if (list !== "ul") { close(); out.push("<ul>"); list = "ul"; } out.push(`<li>${inline(m[1])}</li>`); }
      else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); out.push("<ol>"); list = "ol"; } out.push(`<li>${inline(m[1])}</li>`); }
      else if (line.trim() === "") { close(); }
      else { close(); out.push(`<p>${inline(line)}</p>`); }
    }
    close();
  });
  return out.join("");
}

const AI = {
  conv: null, busy: false, available: false, capture: null,

  async init() {
    $("#ai-send").onclick = () => this.send();
    $("#ai-new").onclick = () => this.reset();
    $("#ai-q").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); this.send(); }
    });
    $$("#ai-chips button").forEach((b) => (b.onclick = () => { $("#ai-q").value = b.dataset.q; this.send(); }));
    // nouvelle capture ouverte -> nouvelle conversation
    const open = Caps.open.bind(Caps);
    Caps.open = async (id) => { if (id !== this.capture) { this.capture = id; this.reset(false); } return open(id); };
    try {
      const s = await api("/api/assistant/status");
      this.available = s.available;
      $("#ai-status").textContent = s.available ? "— " + s.info : "";
      $("#ai-setup").hidden = s.available;
      $("#ai-setup").textContent = s.available ? "" : "⚠ " + s.info;
    } catch (e) { this.available = false; }
    this.updButtons();
  },
  updButtons() {
    $("#ai-send").disabled = this.busy || !this.available;
    $$("#ai-chips button").forEach((b) => (b.disabled = this.busy || !this.available));
  },
  reset(server = true) {
    if (server && this.conv) api("/api/assistant/reset", { method: "POST", body: { conversation: this.conv } }).catch(() => {});
    this.conv = null;
    $("#ai-log").innerHTML = "";
  },

  compactAnalysis() {
    const r = Caps.res;
    if (!r) return null;
    const d = r.decode;
    if (d.zigbee) return {
      plage_s: [r.t0, r.t1], mode: "zigbee",
      canaux: d.zigbee.map((c) => ({ canal: c.channel, freq_hz: c.freq_hz, salves: c.bursts, echecs: c.failed, fcs_ok: c.fcs_ok,
        trames: c.frames.slice(0, 15).map((f) => ({ t_ms: f.t_ms, longueur: f.length, fcs_ok: f.fcs_ok, qualite: f.quality,
          type: f.mac && f.mac.type, seq: f.mac && f.mac.seq, src: f.mac && f.mac.src, dst: f.mac && f.mac.dst,
          pan: f.mac && (f.mac.dst_pan || f.mac.src_pan), chiffre: f.mac && f.mac.security, nwk: f.mac && f.mac.nwk, protocole: f.mac && f.mac.protocol, contenu: f.app && f.app.text, de: f.app && f.app.src_name, vers: f.app && f.app.dst_name })) })),
    };
    return {
      plage_s: [r.t0, r.t1], centre_hz: Caps.cur.fc + r.f_off, largeur_hz: r.bw, debit_canal_hz: r.rate, mode: r.mode,
      contraste_db: r.snr_db, signal_continu: r.always_on, signal_present_pct: r.active_pct,
      impulsions: d.pulses, n_paquets: d.n_packets, durees_haut_us: d.high_clusters, durees_bas_us: d.low_clusters,
      unite_us: d.unit_us, fsk: d.fsk || null,
      paquets: (d.packets || []).slice(0, 6).map((p) => ({
        debut_ms: p.start_ms, duree_ms: p.dur_ms, impulsions: p.n_pulses, repetitions: p.repeats,
        decodages: Object.fromEntries(Object.entries(p.decodes).map(([k, v]) => [k, { bits: v.bits.slice(0, 256), hex: v.hex.slice(0, 64), n_bits: v.bits.length }])),
      })),
    };
  },
  images() {
    if (!$("#ai-img").checked) return [];
    const out = [];
    const grab = (sel, name) => {
      const cv = $(sel + " canvas");
      if (cv && cv.width && cv.offsetParent !== null) out.push({ name, data: cv.toDataURL("image/png") });
    };
    grab("#an-spectro", "spectrogramme de la capture");
    if (Caps.res && !$("#an-results").hidden) grab("#an-env", "enveloppe de la dernière analyse");
    return out;
  },

  bubble(cls, html) {
    const d = document.createElement("div");
    d.className = "ai-msg " + cls;
    if (html !== undefined) d.innerHTML = html;
    $("#ai-log").appendChild(d);
    d.scrollIntoView({ block: "nearest" });
    return d;
  },

  async send() {
    const q = $("#ai-q").value.trim();
    if (!q || this.busy || !Caps.cur) return;
    $("#ai-q").value = "";
    const u = this.bubble("ai-user");
    u.textContent = q;
    const bot = this.bubble("ai-bot");
    let seg = null, text = "", raf = 0;
    const newSeg = () => { seg = document.createElement("div"); seg.className = "ai-wait"; bot.appendChild(seg); text = ""; };
    const flush = () => { raf = 0; seg.innerHTML = md(text); $("#ai-log").scrollTop = $("#ai-log").scrollHeight; };
    newSeg();
    this.busy = true; this.updButtons();
    const body = {
      capture: Caps.cur.id, question: q, conversation: this.conv,
      context: { stats: Caps.ov ? Caps.ov.stats : null, view: Caps.view, selection: Caps.sel, analysis: this.compactAnalysis() },
      images: this.images(), lang: I18N.lang,
    };
    try {
      const r = await fetch("/api/assistant", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!r.ok) {
        let m = r.statusText;
        try { m = (await r.json()).detail || m; } catch (e) {}
        throw new Error(m);
      }
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const line = buf.slice(0, i).trim();
          buf = buf.slice(i + 2);
          if (!line.startsWith("data:")) continue;
          const ev = JSON.parse(line.slice(5));
          if (ev.type === "conv") this.conv = ev.id;
          else if (ev.type === "text") { text += ev.text; if (!raf) raf = requestAnimationFrame(flush); }
          else if (ev.type === "tool") {
            flush(); seg.classList.remove("ai-wait");
            const t = document.createElement("div");
            t.className = "ai-tool";
            t.textContent = "🔧 " + this.describeTool(ev.name, ev.input) + " …";
            bot.appendChild(t);
            this.lastTool = t;
          } else if (ev.type === "tool_result") {
            const t = this.lastTool;
            if (t) {
              t.textContent = "🔧 " + this.describeTool(ev.name, ev.input) + " → " + ev.summary;
              if (ev.name === "analyser_signal" && !ev.summary.startsWith("erreur")) {
                const b = document.createElement("button");
                b.textContent = "Afficher dans l'outil";
                b.onclick = () => this.showAnalysis(ev.input);
                t.appendChild(b);
              }
            }
            newSeg();
          } else if (ev.type === "error") {
            const e = document.createElement("div");
            e.className = "ai-err";
            e.textContent = "⚠ " + ev.error;
            bot.appendChild(e);
          }
        }
      }
    } catch (e) {
      const d = document.createElement("div");
      d.className = "ai-err"; d.textContent = "⚠ " + e.message;
      bot.appendChild(d);
    } finally {
      if (raf) cancelAnimationFrame(raf);
      flush();
      $$(".ai-wait", bot).forEach((s) => { s.classList.remove("ai-wait"); if (!s.textContent.trim()) s.remove(); });
      this.busy = false; this.updButtons();
    }
  },

  describeTool(name, inp) {
    if (name === "detecter_activite") return "Recherche des zones d'activité" + (inp.t0 != null ? ` (${fmtDur(inp.t0)} → ${fmtDur(inp.t1)})` : "");
    if (name === "analyser_signal")
      return `Analyse ${String(inp.mode || "").toUpperCase()} · ${fmtHz(inp.freq_centre_hz)} ± ${fmtHz(inp.largeur_hz / 2, 1)} · ${fmtDur(inp.t0)} → ${fmtDur(inp.t1)}`;
    return name;
  },
  async showAnalysis(inp) {
    Caps.sel = { t0: inp.t0, t1: inp.t1, f0: inp.freq_centre_hz - inp.largeur_hz / 2, f1: inp.freq_centre_hz + inp.largeur_hz / 2 };
    Caps.updSel(); Caps.sp.render(); Caps.avg.render();
    $("#an-mode").value = inp.mode;
    $("#an-thr").value = inp.seuil ?? "";
    $("#an-min").value = inp.anti_rebond_us ?? 0;
    await Caps.analyze();
  },
};
AI.init();
