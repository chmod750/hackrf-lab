"use strict";
// ------------------------------------------------------------------ utilitaires
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

function toast(msg, err = false) {
  const d = document.createElement("div");
  d.textContent = msg;
  if (err) d.className = "err";
  $("#toast").appendChild(d);
  setTimeout(() => d.remove(), err ? 7000 : 3500);
}

async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.body && !(o.body instanceof FormData)) {
    o.headers = { "Content-Type": "application/json" };
    o.body = JSON.stringify(o.body);
  }
  const r = await fetch(path, o);
  if (!r.ok) {
    let m = r.statusText;
    try { m = (await r.json()).detail || m; } catch (e) {}
    toast(typeof m === "string" ? m : JSON.stringify(m), true);
    throw new Error(m);
  }
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r;
}

function fmtHz(hz, dec) {
  const a = Math.abs(hz);
  if (a >= 1e9) return frNum(hz / 1e9, dec ?? 6) + " GHz";
  if (a >= 1e6) return frNum(hz / 1e6, dec ?? 4) + " MHz";
  if (a >= 1e3) return frNum(hz / 1e3, dec ?? 2) + " kHz";
  return frNum(hz, dec ?? 0) + " Hz";
}
// nombre avec le séparateur décimal de la langue (virgule en français) ; d : nombre de décimales (sinon tel quel)
function frNum(v, d) { return (d == null ? String(v) : Number(v).toFixed(d)).replace(/^-(?=0(\.0*)?$)/, "").replace(".", I18N.dec); }
// entier groupé par milliers à la française (espace fine) ; la traduction anglaise en fait des virgules
function fmtInt(v) { return Math.round(v).toLocaleString("fr-FR"); }
function fmtDur(s) {
  if (s < 1e-3) return frNum(s * 1e6, 0) + " µs";
  if (s < 1) return frNum(s * 1e3, 1) + " ms";
  return frNum(s, 2) + " s";
}
// graduation d'un axe de temps (secondes) : une seule unité pour tout l'axe, choisie d'après l'écart entre graduations
function timeTick(v, step) {
  const a = Math.abs(v), st = step || 1;
  if (st >= 0.1) return frNum(a, tickDec(st)) + " s";
  if (st >= 1e-4) return frNum(a * 1e3, tickDec(st * 1e3)) + " ms";
  return frNum(a * 1e6, tickDec(st * 1e6)) + " µs";
}
function fmtBytes(b) {
  const [g, m, k] = I18N.lang === "en" ? [" GB", " MB", " kB"] : [" Go", " Mo", " ko"];
  return b > 1e9 ? frNum(b / 1e9, 2) + g : b > 1e6 ? frNum(b / 1e6, 1) + m : frNum(b / 1e3, 0) + k;
}
function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

// Palette « turbo » (approximation polynomiale)
const LUT = (() => {
  const l = new Uint8ClampedArray(256 * 3);
  for (let i = 0; i < 256; i++) {
    const x = i / 255;
    const r = 0.13572138 + x * (4.6153926 + x * (-42.66032258 + x * (132.13108234 + x * (-152.94239396 + x * 59.28637943))));
    const g = 0.09140261 + x * (2.19418839 + x * (4.84296658 + x * (-14.18503333 + x * (4.27729857 + x * 2.82956604))));
    const b = 0.1066733 + x * (12.64194608 + x * (-60.58204836 + x * (110.36276771 + x * (-89.90310912 + x * 27.34824973))));
    const k = i < 8 ? i / 8 : 1; // fond très sombre pour le bruit
    l[i * 3] = r * 255 * k; l[i * 3 + 1] = g * 255 * k; l[i * 3 + 2] = b * 255 * k;
  }
  return l;
})();

// décimales utiles pour un pas de graduation (0,1 → 1 ; 0,002 → 3 ; 5 → 0)
function tickDec(step) { return step > 0 ? Math.max(0, Math.ceil(-Math.log10(step) - 1e-9)) : 0; }
function niceTicks(min, max, n = 6) {
  const span = max - min;
  if (!(span > 0)) return [min];
  let step = Math.pow(10, Math.floor(Math.log10(span / n)));
  const e = span / n / step;
  step *= e >= 5 ? 5 : e >= 2 ? 2 : 1;
  const out = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-9; v += step) out.push(v);
  out.step = step;
  return out;
}
function freqTickFmt(ticks) {
  const st = ticks.step || 1;
  if (Math.abs(ticks[0] ?? 0) >= 1e6 || st >= 1e5) {
    const dec = Math.max(0, Math.ceil(-Math.log10(st / 1e6)));
    return (v) => frNum(v / 1e6, dec);
  }
  const dec = Math.max(0, Math.ceil(-Math.log10(st / 1e3)));
  return (v) => frNum(v / 1e3, dec) + "k";
}

// ------------------------------------------------------------------ graphique générique
class Plot {
  constructor(el, opt = {}) {
    this.el = typeof el === "string" ? $(el) : el;
    this.cv = $("canvas", this.el);
    this.ctx = this.cv.getContext("2d");
    this.readout = $(".readout", this.el);
    this.pad = { l: 52, r: 10, t: 26, b: 22, ...(opt.pad || {}) };
    this.x0 = 0; this.x1 = 1; this.y0 = 0; this.y1 = 1;
    this.xfmt = opt.xfmt || "freq";
    this.yfmt = opt.yfmt || ((v, step) => frNum(v, tickDec(step)));
    this.range = opt.range || null;   // fixe x0/x1/y0/y1 avant les graduations (sinon le 1er rendu les trace sur 0–1)
    this.yticks = opt.yticks !== false;
    this.yInvert = opt.yInvert || false;
    this.drawFn = null;
    this.hoverFmt = opt.hoverFmt || null;
    this.mouse = null;
    new ResizeObserver(() => this.render()).observe(this.el);
    this.cv.addEventListener("mousemove", (e) => { this.mouse = this._pos(e); this.requestRender(); });
    this.cv.addEventListener("mouseleave", () => { this.mouse = null; this.render(); if (this.readout) this.readout.textContent = ""; });
  }
  _pos(e) {
    const r = this.cv.getBoundingClientRect();
    return { px: e.clientX - r.left, py: e.clientY - r.top };
  }
  // zone de tracé : mesurée une fois par rendu (lire clientWidth/clientHeight à chaque point coûtait 13 % du Live)
  measureArea() {
    const w = this.cv.clientWidth, h = this.cv.clientHeight, p = this.pad;
    return (this._a = { x: p.l, y: p.t, w: Math.max(10, w - p.l - p.r), h: Math.max(10, h - p.t - p.b) });
  }
  get area() { return this._a || this.measureArea(); }
  // un seul rendu par image d'écran, quel que soit le nombre de messages reçus entre-temps (et aucun si l'onglet est caché)
  requestRender() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => { this._raf = 0; this.render(); });
  }
  xPx(v) { const a = this.area; return a.x + ((v - this.x0) / (this.x1 - this.x0)) * a.w; }
  pxX(px) { const a = this.area; return this.x0 + ((px - a.x) / a.w) * (this.x1 - this.x0); }
  yPx(v) {
    const a = this.area, f = (v - this.y0) / (this.y1 - this.y0);
    return this.yInvert ? a.y + f * a.h : a.y + a.h - f * a.h;
  }
  pxY(py) {
    const a = this.area, f = (py - a.y) / a.h;
    return this.yInvert ? this.y0 + f * (this.y1 - this.y0) : this.y1 - f * (this.y1 - this.y0);
  }
  inArea(m) { const a = this.area; return m && m.px >= a.x && m.px <= a.x + a.w && m.py >= a.y && m.py <= a.y + a.h; }
  render() {
    const dpr = window.devicePixelRatio || 1;
    const w = this.cv.clientWidth, h = this.cv.clientHeight;
    if (!w || !h) return;
    if (this.cv.width !== Math.round(w * dpr) || this.cv.height !== Math.round(h * dpr)) {
      this.cv.width = Math.round(w * dpr); this.cv.height = Math.round(h * dpr);
    }
    const c = this.ctx;
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, w, h);
    const a = this.measureArea();
    if (this.range) this.range(this);
    // grille
    c.font = "11px ui-monospace, monospace";
    c.strokeStyle = "#1f2833"; c.fillStyle = "#7d8a9b"; c.lineWidth = 1;
    // pas encore de données (plage par défaut 0–1) : grille sans graduations, qui n'auraient pas de sens
    const blank = this.x0 === 0 && this.x1 === 1 && this.y0 === 0 && this.y1 === 1;
    // graduations : moins nombreuses si leurs libellés ne tiennent pas (unité écrite sur chaque libellé)
    let nx = Math.max(2, Math.floor(a.w / 90)), xt, xf;
    for (;;) {
      xt = niceTicks(this.x0, this.x1, nx);
      xf = this.xfmt === "freq" ? freqTickFmt(xt) : this.xfmt;
      const wmax = Math.max(...xt.map((v) => c.measureText(xf(v, xt.step)).width));
      if (nx <= 2 || (wmax + 12) * xt.length <= a.w) break;
      nx--;
    }
    c.textAlign = "center"; c.textBaseline = "top";
    for (const v of xt) {
      const x = Math.round(this.xPx(v)) + 0.5;
      c.beginPath(); c.moveTo(x, a.y); c.lineTo(x, a.y + a.h); c.stroke();
      if (blank) continue;
      // libellé gardé dans le cadre : le dernier (ou le premier) s'aligne sur le bord au lieu d'être coupé
      const t = xf(v, xt.step), hw = c.measureText(t).width / 2, W = w;
      c.fillText(t, Math.min(Math.max(x, hw + 1), W - hw - 1), a.y + a.h + 4);
    }
    if (this.yticks) {
      const yt = niceTicks(Math.min(this.y0, this.y1), Math.max(this.y0, this.y1), Math.max(2, Math.floor(a.h / 40)));
      c.textAlign = "right"; c.textBaseline = "middle";
      for (const v of yt) {
        const y = Math.round(this.yPx(v)) + 0.5;
        c.beginPath(); c.moveTo(a.x, y); c.lineTo(a.x + a.w, y); c.stroke();
        if (!blank) c.fillText(this.yfmt(v, yt.step), a.x - 5, y);
      }
    }
    c.save();
    c.beginPath(); c.rect(a.x, a.y, a.w, a.h); c.clip();
    if (this.drawFn) this.drawFn(c, a);
    // curseur
    if (this.inArea(this.mouse)) {
      const m = this.mouse;
      c.strokeStyle = "#ffffff55"; c.setLineDash([3, 3]);
      c.beginPath(); c.moveTo(m.px + 0.5, a.y); c.lineTo(m.px + 0.5, a.y + a.h); c.stroke();
      c.beginPath(); c.moveTo(a.x, m.py + 0.5); c.lineTo(a.x + a.w, m.py + 0.5); c.stroke();
      c.setLineDash([]);
      if (this.readout) {
        const x = this.pxX(m.px), y = this.pxY(m.py);
        this.readout.textContent = this.hoverFmt ? this.hoverFmt(x, y) : `${fmtHz(x)}  ${frNum(y, 1)} dB`;
      }
    }
    c.restore();
  }
  line(c, xs, ys, color, width = 1.2) {
    // xs : fonction(i) ou tableau ; ys : tableau
    c.strokeStyle = color; c.lineWidth = width; c.beginPath();
    let started = false;
    for (let i = 0; i < ys.length; i++) {
      const v = ys[i];
      if (v === null || !isFinite(v)) { started = false; continue; }
      const x = this.xPx(typeof xs === "function" ? xs(i) : xs[i]), y = this.yPx(v);
      if (!started) { c.moveTo(x, y); started = true; } else c.lineTo(x, y);
    }
    c.stroke();
  }
}

// ------------------------------------------------------------------ cascade (waterfall)
class Waterfall {
  constructor(plot, rows = 400) {
    this.plot = plot;
    this.rows = rows;
    this.off = document.createElement("canvas");
    this.octx = this.off.getContext("2d");
    this.n = 0;
    this.head = 0;   // tampon circulaire : la ligne la plus récente est à l'indice head (rien n'est recopié à chaque ligne)
    plot.drawFn = (c, a) => {
      if (!this.n) return;
      c.imageSmoothingEnabled = true;
      // sx..sw : portion des colonnes correspondant à la plage x affichée
      const sx = ((plot.x0 - this.f0) / (this.f1 - this.f0)) * this.n;
      const sw = ((plot.x1 - plot.x0) / (this.f1 - this.f0)) * this.n;
      // lignes head…fin (les plus récentes) en haut, puis 0…head-1 dessous
      const top = this.rows - this.head, hTop = (top / this.rows) * a.h;
      c.drawImage(this.off, sx, this.head, sw, top, a.x, a.y, a.w, hTop);
      if (this.head) c.drawImage(this.off, sx, 0, sw, this.head, a.x, a.y + hTop, a.w, a.h - hTop);
    };
  }
  reset() { this.n = 0; }
  add(db, f0, f1, lo, hi) {
    const n = db.length;
    if (n !== this.n || f0 !== this.f0 || f1 !== this.f1) {
      if (n !== this.n) { this.off.width = n; this.off.height = this.rows; this.octx.fillStyle = "#000"; this.octx.fillRect(0, 0, n, this.rows); }
      this.n = n; this.f0 = f0; this.f1 = f1;
      this.row = this.octx.createImageData(n, 1);
    }
    this.head = (this.head + this.rows - 1) % this.rows;
    const d = this.row.data, k = 255 / (hi - lo);
    for (let i = 0; i < n; i++) {
      const v = Math.max(0, Math.min(255, (db[i] - lo) * k)) | 0;
      d[i * 4] = LUT[v * 3]; d[i * 4 + 1] = LUT[v * 3 + 1]; d[i * 4 + 2] = LUT[v * 3 + 2]; d[i * 4 + 3] = 255;
    }
    this.octx.putImageData(this.row, 0, this.head);
  }
}

// ------------------------------------------------------------------ audio
const AudioOut = {
  ctx: null, gain: null, next: 0,
  ensure() {
    if (!this.ctx) {
      this.ctx = new (window.AudioContext || window.webkitAudioContext)();
      this.gain = this.ctx.createGain();
      this.gain.gain.value = +$("#lv-vol").value;
      this.gain.connect(this.ctx.destination);
    }
    if (this.ctx.state === "suspended") this.ctx.resume();
  },
  push(rate, pcm) {
    if (!this.ctx || this.ctx.state !== "running") return;
    const n = pcm.length;
    if (!n) return;
    const buf = this.ctx.createBuffer(1, n, rate);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < n; i++) ch[i] = pcm[i] / 32768;
    const src = this.ctx.createBufferSource();
    src.buffer = buf; src.connect(this.gain);
    const now = this.ctx.currentTime;
    if (this.next < now + 0.05 || this.next > now + 0.8) this.next = now + 0.15; // tampon de 150 ms
    src.start(this.next);
    this.next += buf.duration;
  },
};

// ------------------------------------------------------------------ WebSocket
const WS = {
  handlers: {},
  on(type, fn) { (this.handlers[type] ||= []).push(fn); },
  emit(type, d) { (this.handlers[type] || []).forEach((f) => f(d)); },
  connect() {
    const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
    s.binaryType = "arraybuffer";
    s.onmessage = (e) => {
      if (typeof e.data === "string") {
        const m = JSON.parse(e.data);
        this.emit(m.type, m);
        return;
      }
      const b = e.data, dv = new DataView(b), t = dv.getUint8(0);
      if (t === 1 || t === 3) {
        const f0 = dv.getFloat64(1, true), f1 = dv.getFloat64(9, true);
        const db = new Float32Array(b.slice(17));
        this.emit(t === 1 ? "spectrum" : "sweep", t === 1 ? { fc: f0, sr: f1, db } : { f0, f1, db });
      } else if (t === 2) {
        AudioOut.push(dv.getFloat32(1, true), new Int16Array(b.slice(5)));
      }
    };
    s.onclose = () => setTimeout(() => this.connect(), 1500);
  },
};

// ------------------------------------------------------------------ onglets
const Tabs = {
  show(name) {
    $$("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
    WS.emit("tab", name);
  },
};
$$("nav button").forEach((b) => b.addEventListener("click", () => Tabs.show(b.dataset.tab)));

// ------------------------------------------------------------------ radio choisie (HackRF ou bladeRF)
const Radio = {
  kind: "hackrf", profile: null, profiles: {},
  get label() { return (this.profile && this.profile.label) || "HackRF"; },
  async init() {
    $("#radio-sel").onchange = async (e) => {
      try { this.apply(await api("/api/radio", { method: "POST", body: { kind: e.target.value } })); }
      catch (er) { $("#radio-sel").value = this.kind; }
    };
    WS.on("radio", (m) => this.apply(m));
    try { this.apply(await api("/api/radio")); } catch (e) {}
  },
  apply(m) {
    this.kind = m.kind; this.profile = m.profile; this.profiles = m.profiles || this.profiles;
    const sel = $("#radio-sel");
    sel.innerHTML = "";
    for (const [k, p] of Object.entries(this.profiles)) {
      // nom court dans l'en-tête (« HackRF », « bladeRF ») ; le nom complet en infobulle
      const o = new Option(`📻 ${p.label.split(" ")[0]}${m.present && !m.present[k] ? " (non branché)" : ""}`, k);
      o.title = p.label;
      sel.add(o);
    }
    sel.value = m.kind;
    document.body.classList.toggle("radio-bladerf", m.kind === "bladerf");
    document.body.classList.toggle("radio-hackrf", m.kind !== "bladerf");
    setPill(this.mode);
    WS.emit("radio-changed", m);
  },
  // octets par échantillon complexe d'une capture (format .cs8 : 2, .cs16 : 4)
  bps(fmt) { return fmt === "cs16" ? 4 : fmt === "cf32" ? 8 : 2; },
};

function setPill(mode) {
  Radio.mode = mode;
  const p = $("#devpill");
  p.classList.toggle("on", !!mode);
  p.textContent = mode === "rx" ? "● Réception en cours" : mode === "sweep" ? "● Balayage en cours"
    : mode === "cells" ? "● Recherche d'antennes relais"
    : typeof Garde !== "undefined" && Garde.st && Garde.st.running && !Garde.st.paused ? "● Garde 2G en cours"
    : `${Radio.label} inactif`;
  if (!mode && p.textContent.startsWith("●")) p.classList.add("on");
}

// ------------------------------------------------------------------ colonne de gauche redimensionnable
const Sidebar = {
  MIN: 220, MAX: 720, DEF: 320,
  init() {
    let w = this.DEF, collapsed = false;
    try { w = +localStorage.getItem("side-w") || this.DEF; collapsed = localStorage.getItem("side-collapsed") === "1"; } catch (e) {}
    this.set(w);
    this.collapse(collapsed, false);
    $$(".splitter").forEach((sp) => {
      sp.addEventListener("pointerdown", (e) => {
        if (e.target.closest(".side-toggle") || document.body.classList.contains("side-collapsed")) return;
        e.preventDefault();
        sp.setPointerCapture(e.pointerId);
        document.body.classList.add("resizing");
        const left = sp.getBoundingClientRect().left - this.width;  // bord gauche de la colonne
        const move = (ev) => this.set(ev.clientX - left);
        const up = () => {
          document.body.classList.remove("resizing");
          sp.removeEventListener("pointermove", move);
          try { localStorage.setItem("side-w", this.width); } catch (er) {}
        };
        sp.addEventListener("pointermove", move);
        sp.addEventListener("pointerup", up, { once: true });
        sp.addEventListener("pointercancel", up, { once: true });
      });
      sp.addEventListener("dblclick", (e) => {
        if (e.target.closest(".side-toggle")) return;
        this.set(this.DEF);
        try { localStorage.setItem("side-w", this.DEF); } catch (er) {}
      });
      $(".side-toggle", sp).addEventListener("click", () => this.collapse(!document.body.classList.contains("side-collapsed")));
    });
  },
  set(w) {
    this.width = Math.round(Math.max(this.MIN, Math.min(this.MAX, w || this.DEF)));
    document.documentElement.style.setProperty("--side-w", this.width + "px");
  },
  collapse(on, save = true) {
    document.body.classList.toggle("side-collapsed", on);
    $$(".side-toggle").forEach((b) => { b.textContent = on ? "›" : "‹"; b.title = on ? "Déplier le menu" : "Replier le menu"; });
    if (save) try { localStorage.setItem("side-collapsed", on ? "1" : "0"); } catch (e) {}
  },
};
Sidebar.init();
