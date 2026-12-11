"use strict";
const PRESETS = [
  { n: "Radio FM", f: 98.0e6, m: "wfm", sr: 2.4e6, h: "Stations FM 87,5–108 MHz. Clique sur une bosse large d'environ 200 kHz pour l'écouter." },
  { n: "Aviation (tour, approche)", f: 124.0e6, m: "am", sr: 2.4e6, h: "Bande aviation 118–137 MHz, modulation AM. Les échanges sont brefs : utilise le squelch." },
  { n: "Satellites météo NOAA", f: 137.5e6, m: "wfm", sr: 2.4e6, h: "NOAA 15/18/19 vers 137,1–137,9 MHz lors des passages (quelques par jour)." },
  { n: "Radioamateur 2 m", f: 145.5e6, m: "nfm", sr: 2.4e6, h: "Bande 144–146 MHz : relais et contacts en FM étroite." },
  { n: "TETRA (réseau radio pro, 428–430 MHz)", f: 429.0e6, m: "", sr: 2.4e6, h: "Stations de base TETRA d'un réseau professionnel privé : porteuses permanentes de 25 kHz. Modulation numérique π/4-DQPSK : rien à écouter, mais on voit bien les canaux occupés en continu dans la cascade. Le contenu est généralement chiffré, et il est protégé par la loi." },
  { n: "ISM 433 MHz (télécommandes, capteurs)", f: 433.92e6, m: "", sr: 2e6, h: "Télécommandes, stations météo, sonnettes… Appuie sur une télécommande et regarde la cascade, puis enregistre. Repérés ici : un capteur météo vers 434,02 MHz (OOK, impulsions de 500 µs, silences de 1000/2000 µs) et un code fixe vers 433,95 MHz (impulsions 275/765 µs, répété 6 fois)." },
  { n: "PMR446 (talkies-walkies)", f: 446.1e6, m: "nfm", sr: 2.4e6, h: "16 canaux entre 446,0 et 446,2 MHz, FM étroite." },
  { n: "Radiomessagerie POCSAG (466 MHz)", f: 465.8e6, m: "", sr: 2e6, h: "Bipeurs (pagers) en protocole POCSAG : FSK ±4,5 kHz à 1200 bauds, salves d'une à deux secondes. La radio est réglée 300 kHz en dessous pour éviter le pic DC. Observer et identifier le protocole est instructif ; lire le contenu des messages ne l'est pas : ce sont des correspondances privées." },
  { n: "ISM 868 MHz (LoRa, alarmes)", f: 868.6e6, m: "", sr: 4e6, h: "Capteurs, compteurs, alarmes, LoRa (« gazouillis » obliques dans la cascade). Vue 866,9–870,3 MHz. Chez toi la bande est chargée : Delta Dore vers 868,95 MHz, porteuses étroites à 867,57, 867,73, 868,00 et 868,27 MHz, et par moments un signal large d'environ 1 MHz centré sur 869,19 MHz. LoRaWAN : montants sur 868,1/868,3/868,5 MHz (et 867,1–867,9), descendants sur ces mêmes canaux et sur 869,525 MHz. Veille automatique : python -m hackrf_lab.lora_watch." },
  { n: "LoRa 869,4–869,65 MHz (Meshtastic, MeshCore, LoRaWAN RX2)", f: 869.2e6, m: "", sr: 2e6, h: "Sous-bande à 10 % de temps d'émission et 500 mW : Meshtastic EU (LongFast 869,525 MHz, 250 kHz, SF11, synchro 0x2B), MeshCore EU (869,618 MHz, 62,5 kHz, SF8, synchro 0x12 ; ancien réglage 869,525 MHz, 250 kHz, SF11) et la fenêtre RX2 des passerelles LoRaWAN (869,525 MHz, 125 kHz, SF12, IQ inversée, synchro 0x34). La radio est réglée à 869,2 MHz pour écarter la raie DC. Écoute du 2026-11-28 (2 h) : 22 descendants LoRaWAN sur 869,520 MHz (environ un toutes les 5 min), 1 montant, aucun Meshtastic ni MeshCore. Les salves SF12 durent 1 à 1,5 s." },
  { n: "Delta Dore X3D (868,95 MHz)", f: 868.6e6, m: "", sr: 4e6, h: "Domotique Delta Dore (protocole X3D) : FSK ±82 kHz à 40 kbauds autour de 868,95 MHz, préambule 1010… puis la synchro 02 D3 2C FD. Trois acteurs : ta télécommande (commandes de 37 octets, type BE F1 ou BE F0, 5 paquets par appui ; octet 16 en clair : 1f monter, 15 stop, 19 descendre), la Tydom (commandes B2 F1, 42 octets, et interrogations AE F0 / AE F1, 44 octets, par paires toutes les 11 s) et le récepteur du volet, qui répond 0,1 à 0,4 s après chaque trame de la Tydom (DF 78 ou D9 78 après une commande, D7 78 après une interrogation, plus faible). Avec l'antenne 4G LTE, baisse le VGA vers 10 dB pour ne pas saturer sur la télécommande. Analyse : sélection de 250 à 400 kHz centrée sur 868,95 MHz, mode FSK, colonne NRZ." },
  { n: "GSM 900 (descendant)", f: 945e6, m: "", sr: 20e6, h: "Les antennes-relais émettent en continu : bandes de 200 kHz bien visibles." },
  { n: "ADS-B (avions)", f: 1090e6, m: "", sr: 4e6, h: "Les avions émettent leur indicatif, leur altitude, leur vitesse et leur position à 1090 MHz, en salves d'impulsions de 0,5 µs (64 ou 120 µs par message, plusieurs fois par seconde). Dans la cascade, ce sont des points très brefs sur toute la largeur : coche Max-hold. Pour décoder : monte le gain (LNA 32, VGA 30 ; l'ampli si les avions sont loin), enregistre 30 s ou plus avec l'antenne dehors ou près d'une fenêtre, puis Captures → mode ADS-B → Analyser (sans sélection). Le pic DC au centre est retiré par le décodeur." },
  { n: "Bluetooth LE (canal d'annonce 38)", f: 2425e6, m: "", sr: 4e6, h: "Les objets Bluetooth Low Energy (téléphones, montres, balises) annoncent leur présence sur 3 canaux fixes : 2402, 2426 et 2480 MHz. Ici, le canal 38 (2426 MHz) apparaît 1 MHz à droite du centre : des traits de 1 MHz, très brefs (moins de 0,4 ms), répétés. Modulation GFSK à 1 Mbit/s, adresse d'accès 0x8E89BED6 commune à toutes les annonces." },
  { n: "Wi-Fi / Bluetooth", f: 2442e6, m: "", sr: 20e6, h: "Le Bluetooth saute de canal en canal ; le Wi-Fi occupe des blocs de 20 MHz." },
  { n: "Zigbee 2,4 GHz (canaux 14 à 17)", f: 2427.5e6, m: "", sr: 20e6, h: "Zigbee (domotique : ampoules, capteurs, prises) : 16 canaux de 2 MHz, canal N à 2405 + 5×(N−11) MHz. Cette vue couvre les canaux 14 à 17, dont le 15, très utilisé (ton réseau est sur le 26 : voir le préréglage dédié). Ton réseau est sur un autre canal (11, 20, 25…) ? Règle-toi 2,5 MHz à côté de sa fréquence pour éviter le pic DC. Les trames sont très brèves : coche Max-hold, ou repère d'abord le canal dans l'onglet Balayage. L'outil peut voir et enregistrer le Zigbee, mais pas le décoder (modulation O-QPSK à étalement de spectre)." },
  { n: "Zigbee canal 26 (ton réseau, 2480 MHz)", f: 2477.5e6, m: "", sr: 8e6, h: "Ton réseau Zigbee (PAN 0x9FB5) : coordinateur 0x0000 et appareil 0x4002, sur le canal 26 (2480 MHz). La radio est réglée 2,5 MHz en dessous pour éviter le pic DC ; le canal 25 (2475 MHz) est aussi visible. Attention : le Bluetooth LE annonce aussi sur 2480 MHz (traits de 1 MHz, plus brefs). Enregistre quelques secondes en actionnant un appareil, puis mode Zigbee → Analyser sans sélection." },
  { n: "Thread / Matter (canal 20, 2450 MHz)", f: 2447.5e6, m: "", sr: 8e6, h: "Un réseau Thread (protocole de Matter, PAN 0xDC9C) repéré sur le canal 20 (2450 MHz). Même radio que le Zigbee (IEEE 802.15.4), mais il transporte de l'IPv6 compressé (6LoWPAN). Le mode Zigbee de l'analyse décode ces trames et les signale comme « Thread / 6LoWPAN ». Les routeurs Thread envoient régulièrement des messages de maintenance (MLE)." },
];

const Live = {
  p: { freq: 100e6, sr: 2.4e6, lna: 16, vga: 20, amp: false, gain: 30, bias: false, nfft: 2048, demod: "", demod_offset: 0, squelch: null },
  running: false,
  smooth: null, hold: null, last: null,
  dbMin: -100, dbMax: -20,

  init() {
    this.spec = new Plot("#live-spec", { yfmt: (v) => frNum(v, 0), range: (pl) => { pl.y0 = this.dbMin; pl.y1 = this.dbMax; } });
    this.wfPlot = new Plot("#live-wf", { yticks: false, pad: { l: 52 }, hoverFmt: (x) => fmtHz(x) });
    this.wf = new Waterfall(this.wfPlot, 500);
    this.spec.drawFn = (c, a) => this.drawSpec(c, a);
    const wfDraw = this.wfPlot.drawFn;
    this.wfPlot.drawFn = (c, a) => { wfDraw(c, a); this.drawTuneMarker(c, a, this.wfPlot); };

    PRESETS.forEach((p, i) => $("#lv-preset").add(new Option(`${p.n} — ${frNum((p.f / 1e6), 3)}`, i)));
    $("#lv-preset").onchange = (e) => {
      const p = PRESETS[e.target.value];
      if (!p) return;
      $("#lv-preset-hint").textContent = p.h;
      $("#lv-sr").value = p.sr;
      this.p.sr = p.sr;
      this.setDemod(p.m, false);
      // on décale légèrement la radio pour que le signal écouté évite le pic DC central
      const off = p.m ? 200e3 : 0;
      this.p.demod_offset = off;
      this.setFreq(p.f - off);
    };
    $("#lv-freq").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { const v = parseFloat(e.target.value.replace(",", ".")); if (v) this.setFreq(v * 1e6); }
    });
    $("#lv-freq").addEventListener("blur", () => this.showFreq());
    $$(".steps button").forEach((b) => (b.onclick = () => this.setFreq(this.p.freq + +b.dataset.step)));
    $("#lv-sr").onchange = (e) => { this.p.sr = +e.target.value; this.push(); this.updRes(); };
    const gain = (id, k) => {
      $(id).oninput = (e) => { this.p[k] = +e.target.value; $(id + "-v").textContent = e.target.value + " dB"; this.pushSoon(); };
    };
    gain("#lv-lna", "lna"); gain("#lv-vga", "vga"); gain("#lv-gain", "gain");
    // radio changée : un échantillonnage que la nouvelle radio n'accepte pas est ramené à 20 MHz
    WS.on("radio-changed", (m) => {
      if (m.profile && this.p.sr > m.profile.sr_max) { this.p.sr = 20e6; $("#lv-sr").value = 20e6; this.updRes(); }
    });
    $("#lv-amp").onchange = (e) => { this.p.amp = e.target.checked; this.push(); };
    $("#lv-bias").onchange = (e) => { this.p.bias = e.target.checked; $("#lv-bias-warn").hidden = !e.target.checked; this.push(); };
    $("#lv-start").onclick = () => this.start();
    $("#lv-stop").onclick = () => this.stop();
    $$("#lv-demod button").forEach((b) => (b.onclick = () => this.setDemod(b.dataset.m, true)));
    $("#lv-vol").oninput = (e) => { if (AudioOut.gain) AudioOut.gain.gain.value = +e.target.value; };
    const sq = () => {
      $("#lv-sq-v").textContent = $("#lv-sq").value + " dBFS";
      this.p.squelch = $("#lv-sq-on").checked ? +$("#lv-sq").value : null;
      this.pushSoon();
    };
    $("#lv-sq").oninput = sq; $("#lv-sq-on").onchange = sq;
    $("#lv-nfft").onchange = (e) => { this.p.nfft = +e.target.value; this.hold = this.smooth = null; this.push(); this.updRes(); };
    const rng = () => {
      this.dbMin = +$("#lv-min").value; this.dbMax = Math.max(this.dbMin + 5, +$("#lv-max").value);
      $("#lv-range-v").textContent = `${this.dbMin} … ${this.dbMax}`;
      this.spec.requestRender();
    };
    $("#lv-min").oninput = rng; $("#lv-max").oninput = rng;
    $("#lv-auto").onclick = () => this.autoScale();
    $("#lv-hold").onchange = () => (this.hold = null);
    $("#lv-avg").oninput = (e) => ($("#lv-avg-v").textContent = frNum(e.target.value));
    $("#lv-avg-v").textContent = frNum($("#lv-avg").value);
    $("#rec-btn").onclick = () => this.toggleRec();
    $("#lv-autogain").onclick = () => this.autogain();
    WS.on("autogain", (m) => this.onAutogain(m));
    for (const id of ["rec-ant", "rec-filt"]) {  // mémorisés pour les prochains enregistrements (ce navigateur)
      try { $("#" + id).value = localStorage.getItem(id) || ""; } catch (e) {}
      $("#" + id).onchange = (e) => { try { localStorage.setItem(id, e.target.value); } catch (er) {} };
    }
    $("#mk-btn").onclick = () => this.addMarker();
    $("#mk-label").addEventListener("keydown", (e) => { if (e.key === "Enter") this.addMarker(); });
    WS.on("marker", (m) => toast(`📍 ${m.marker.label} à ${frNum(m.marker.t, 2)} s`));
    WS.on("rx_error", (m) => toast("⚠️ Réception arrêtée : " + m.error, true));

    // clic : choisir le signal à écouter ; double-clic : recentrer
    // écoute reprise du serveur sans geste dans la page : le navigateur ne joue le son qu'après un clic
    document.addEventListener("pointerdown", () => { if (this.p.demod && this.running) AudioOut.ensure(); });
    this.spec.cv.addEventListener("click", (e) => this.clickTune(this.spec, e));
    this.wfPlot.cv.addEventListener("click", (e) => this.clickTune(this.wfPlot, e));
    const dbl = (plot) => (e) => { const f = plot.pxX(plot._pos(e).px); this.p.demod_offset = 0; this.setFreq(Math.round(f / 1e3) * 1e3); };
    this.spec.cv.addEventListener("dblclick", dbl(this.spec));
    this.wfPlot.cv.addEventListener("dblclick", dbl(this.wfPlot));
    this.spec.cv.addEventListener("wheel", (e) => {
      e.preventDefault();
      this.setFreq(this.p.freq + Math.sign(e.deltaY) * (e.shiftKey ? 1e6 : 100e3));
    }, { passive: false });

    WS.on("spectrum", (m) => this.onSpectrum(m));
    WS.on("status", (m) => this.onStatus(m));
    WS.on("recorded", (m) => {
      if (!m.meta) { toast("Enregistrement annulé : " + m.reason, true); return; }
      toast(`Enregistré : ${m.meta.name} (${fmtDur(m.meta.duration)}, ${fmtBytes(m.meta.samples * Radio.bps(m.meta.format))})` + (m.reason ? ` — ${m.reason}` : ""));
      Caps.refresh();
    });
    this.showFreq(); this.updRes(); this.setX();
  },

  // Correction d'horloge mesurée sur les antennes relais (onglet 📶) : l'oscillateur est décalé, la fréquence affichée reste juste
  showCalib(c) {
    if (!c) return;
    this.calib = c;
    const has = c.ppm != null;
    $("#lv-ppm").disabled = !has;
    $("#lv-ppm").checked = has && c.apply;
    $("#lv-ppm-v").textContent = has ? `(${c.ppm > 0 ? "+" : ""}${frNum(c.ppm, 2)} ppm)` : "";
    const when = has ? new Date(c.measured_at * 1000).toLocaleString(I18N.locale, { dateStyle: "short", timeStyle: "short" }) : "";
    $("#lv-ppm-hint").innerHTML = has
      ? `Mesurée le ${when} sur ${c.n_cells} antennes relais (précises à 0,05 ppm). ${c.apply ? `À ${frNum(this.p.freq / 1e6, 1)} MHz, l'oscillateur est décalé de ${(this.p.freq * c.ppm * 1e-9).toFixed(2).replace(".", I18N.dec)} kHz pour que la fréquence affichée soit exacte.` : "Correction désactivée : les fréquences affichées sont décalées d'autant."}`
      : "Pas encore mesurée : lance une recherche dans l'onglet 📶 Antennes relais (elle mesure l'erreur d'horloge sur les stations).";
  },
  async setCalib(on) { this.showCalib(await api("/api/calibration", { method: "POST", body: { apply: on } })); },
  showFreq() {
    if (this.calib) this.showCalib(this.calib);
    $("#lv-freq").value = (this.p.freq / 1e6).toFixed(4); this.updTune();
    $("#lv-ant-hint").innerHTML = Antennas.advise(this.p.freq + (this.p.demod_offset || 0)).html;
  },
  updRes() { $("#lv-res").textContent = fmtHz(this.p.sr / this.p.nfft, 0) + " / point"; },
  setX() {
    const f0 = this.p.freq - this.p.sr / 2, f1 = this.p.freq + this.p.sr / 2;
    for (const pl of [this.spec, this.wfPlot]) { pl.x0 = f0; pl.x1 = f1; }
  },
  setFreq(f) {
    this.p.freq = Math.max(1e6, Math.min(6e9, f));
    this.showFreq(); this.setX(); this.hold = null;
    this.push();
  },
  setDemod(m, send) {
    if (m) AudioOut.ensure();
    this.p.demod = m;
    $$("#lv-demod button").forEach((b) => b.classList.toggle("on", b.dataset.m === m));
    this.updTune();
    if (send) this.push();
  },
  updTune() {
    $("#lv-tune").textContent = this.p.demod ? fmtHz(this.p.freq + this.p.demod_offset) : "—";
  },
  clickTune(plot, e) {
    if (!this.p.demod) { toast("Choisis d'abord un mode d'écoute (WFM, NFM ou AM)."); return; }
    const f = plot.pxX(plot._pos(e).px);
    const step = this.p.demod === "wfm" ? 50e3 : 2.5e3;
    this.p.demod_offset = Math.round((f - this.p.freq) / step) * step;
    this.updTune();
    this.push();
  },
  demodBw() { return { wfm: 200e3, nfm: 12.5e3, am: 10e3 }[this.p.demod] || 0; },
  drawTuneMarker(c, a, plot) {
    if (!this.p.demod) return;
    const f = this.p.freq + this.p.demod_offset, bw = this.demodBw();
    const x0 = plot.xPx(f - bw / 2), x1 = plot.xPx(f + bw / 2);
    c.fillStyle = "#4aa3ff22"; c.fillRect(x0, a.y, Math.max(1, x1 - x0), a.h);
    c.strokeStyle = "#4aa3ff"; c.beginPath(); c.moveTo(plot.xPx(f) + 0.5, a.y); c.lineTo(plot.xPx(f) + 0.5, a.y + a.h); c.stroke();
  },
  drawSpec(c, a) {
    const pl = this.spec;
    this.drawTuneMarker(c, a, pl);
    const s = this.smooth;
    if (!s) return;
    const n = s.length, f0 = this.lastFc - this.lastSr / 2, df = this.lastSr / n;
    const xs = (i) => f0 + (i + 0.5) * df;
    if (this.hold) pl.line(c, xs, this.hold, "#ffd166aa", 1);
    // remplissage sous la courbe
    c.beginPath();
    c.moveTo(pl.xPx(xs(0)), a.y + a.h);
    for (let i = 0; i < n; i++) c.lineTo(pl.xPx(xs(i)), pl.yPx(s[i]));
    c.lineTo(pl.xPx(xs(n - 1)), a.y + a.h);
    c.fillStyle = "#3ddc9722"; c.fill();
    pl.line(c, xs, s, "#3ddc97", 1.2);
  },
  onSpectrum(m) {
    const db = m.db, k = +$("#lv-avg").value;
    if (!this.smooth || this.smooth.length !== db.length || m.fc !== this.lastFc || m.sr !== this.lastSr) {
      this.smooth = Float32Array.from(db); this.hold = null;
    } else {
      for (let i = 0; i < db.length; i++) this.smooth[i] = k * this.smooth[i] + (1 - k) * db[i];
    }
    if ($("#lv-hold").checked) {
      if (!this.hold || this.hold.length !== db.length) this.hold = Float32Array.from(this.smooth);
      else for (let i = 0; i < db.length; i++) this.hold[i] = Math.max(this.hold[i], this.smooth[i]);
    }
    this.lastFc = m.fc; this.lastSr = m.sr;
    if (!this.autoDone) { this.autoDone = true; this.autoScale(); }
    this.wf.add(db, m.fc - m.sr / 2, m.fc + m.sr / 2, this.dbMin, this.dbMax);
    this.spec.requestRender(); this.wfPlot.requestRender();
  },
  autoScale() {
    if (!this.smooth) return;
    const s = [...this.smooth].sort((a, b) => a - b);
    const floor = s[Math.floor(s.length * 0.3)], top = s[s.length - 1];
    this.dbMin = Math.round(floor - 8); this.dbMax = Math.round(Math.max(top + 5, floor + 30));
    $("#lv-min").value = this.dbMin; $("#lv-max").value = this.dbMax;
    $("#lv-range-v").textContent = `${this.dbMin} … ${this.dbMax}`;
  },
  // Réglages de la réception en cours, donnés par le serveur : la page les reprend quand le Live a été lancé ou
  // modifié ailleurs (autre onglet, appel direct à l'API, exploration). Sans cela, l'axe des fréquences restait sur
  // l'ancien réglage (clic à côté) et chaque action renvoyait l'ancien réglage, réaccordant la radio ailleurs.
  adopt(sp) {
    if (Date.now() - (this.lastPush || 0) < 1500) return;   // l'utilisateur vient d'agir : son réglage est en route
    const keys = ["freq", "sr", "lna", "vga", "gain", "amp", "bias", "nfft", "demod", "demod_offset", "squelch"];
    const norm = (k, v) => (k === "demod" ? v || "" : v ?? null);
    const diff = keys.filter((k) => k in sp && norm(k, sp[k]) !== norm(k, this.p[k]));
    if (!diff.length) return;
    for (const k of diff) this.p[k] = norm(k, sp[k]);
    const sr = $("#lv-sr");
    if (![...sr.options].some((o) => +o.value === this.p.sr)) sr.add(new Option(fmtHz(this.p.sr), this.p.sr));
    sr.value = this.p.sr;
    for (const k of ["lna", "vga", "gain"]) { $("#lv-" + k).value = this.p[k]; $(`#lv-${k}-v`).textContent = this.p[k] + " dB"; }
    $("#lv-amp").checked = !!this.p.amp; $("#lv-bias").checked = !!this.p.bias; $("#lv-bias-warn").hidden = !this.p.bias;
    $("#lv-nfft").value = this.p.nfft;
    $("#lv-sq-on").checked = this.p.squelch != null;
    if (this.p.squelch != null) { $("#lv-sq").value = this.p.squelch; $("#lv-sq-v").textContent = this.p.squelch + " dBFS"; }
    if (this.p.demod) AudioOut.ensure();
    $$("#lv-demod button").forEach((b) => b.classList.toggle("on", b.dataset.m === this.p.demod));
    this.showFreq(); this.setX(); this.updRes(); this.hold = null;
    this.spec.requestRender(); this.wfPlot.requestRender();
  },
  onStatus(m) {
    if (m.mode !== undefined && m.params) {
      if (m.mode === "rx") this.adopt(m.params);
      this.running = m.mode === "rx";
      setPill(m.mode || (Sweep.running ? "sweep" : (typeof Cells !== "undefined" && Cells.running) ? "cells" : null));
      $("#lv-start").disabled = this.running; $("#lv-stop").disabled = !this.running;
      $("#rec-btn").disabled = !this.running;
    }
    if (!this.running) return;
    const clip = m.clip ?? 0;
    $("#m-clip").textContent = frNum(clip, 2) + " %";
    $("#m-clip").className = "v " + (clip > 1 ? "badc" : clip > 0.05 ? "warnc" : "ok");
    $("#m-clip-bar").style.width = Math.min(100, clip * 20) + "%";
    $("#m-clip-bar").style.background = clip > 1 ? "var(--bad)" : clip > 0.05 ? "var(--warn)" : "var(--accent)";
    $("#m-rate").textContent = frNum((m.rate / 1e6), 2) + " Méch/s";
    $("#m-drops").textContent = m.drops;
    $("#m-pow").textContent = m.power != null ? frNum(m.power, 1) + " dBFS" : "—";
    $("#lv-pow").textContent = m.power != null ? frNum(m.power, 1) + " dBFS" : "—";
    $("#m-pow-bar").style.width = m.power != null ? Math.max(0, Math.min(100, (m.power + 90) * 1.25)) + "%" : "0";
    let adv = "";
    if (clip > 1) adv = Radio.kind === "bladerf"
      ? "⚠ Le convertisseur sature : baisse le gain. Sinon tu verras de faux signaux (« images » et harmoniques)."
      : "⚠ Le convertisseur sature : baisse le gain LNA ou VGA, ou coupe l'ampli RF. Sinon tu verras de faux signaux (« images » et harmoniques).";
    else if (this.smooth) {
      const s = [...this.smooth].sort((a, b) => a - b), floor = s[Math.floor(s.length / 2)];
      if (floor < -95) adv = Radio.kind === "bladerf"
        ? "Le bruit de fond est très bas : tu peux monter le gain pour mieux voir les signaux faibles."
        : "Le bruit de fond est très bas : tu peux monter le gain VGA pour mieux voir les signaux faibles.";
    }
    $("#lv-advice").textContent = adv;
    $("#mk-btn").disabled = !m.rec;
    $("#lv-autogain").disabled = !this.running || !!m.rec || !!(m.autogain && m.autogain.running);
    $("#lv-autogain").title = m.rec ? "Indisponible pendant un enregistrement (le fichier mélangerait deux réglages)" : "Pendant 10 s, déclenche ton signal (télécommande…) : le gain baisse s'il sature, puis remonte s'il reste faible";
    if (m.peak_dbfs != null) {
      $("#m-peak").textContent = frNum(m.peak_dbfs, 1) + " dBFS";
      $("#m-peak").className = "v " + (m.clip_recent > 0.2 ? "badc" : m.peak_dbfs > -3 ? "warnc" : "ok");
      $("#m-peak-bar").style.width = Math.max(0, Math.min(100, (m.peak_dbfs + 40) * 2.5)) + "%";
      $("#m-peak-bar").style.background = m.clip_recent > 0.2 ? "var(--bad)" : m.peak_dbfs > -3 ? "var(--warn)" : "var(--accent)";
    }
    const alarm = m.rec && m.clip_recent > 0.2;
    $("#lv-alarm").hidden = !alarm;
    if (alarm) $("#lv-alarm").textContent = `⚠ Saturation pendant l'enregistrement (${frNum(m.clip_recent, 1)} % d'échantillons écrêtés). Arrête l'enregistrement, utilise « Gain auto » (ou baisse le ${Radio.kind === "bladerf" ? "gain" : "VGA"}), puis recommence.`;
    $("#mk-list").textContent = m.rec && m.rec.markers && m.rec.markers.length
      ? "Repères : " + m.rec.markers.map((x) => `${frNum(x.t, 1)} s ${x.label}`).join(" · ") : "";
    if (m.rec) {
      $("#m-rec").textContent = frNum(m.rec.seconds, 1) + " s" + (m.rec.target ? " / " + frNum(m.rec.target, 1) : "");
      $("#rec-btn").textContent = "■ Arrêter l'enregistrement";
      $("#rec-info").textContent = `${frNum(m.rec.mb, 1)} Mo écrits` + (m.rec.drops ? ` — ⚠ ${m.rec.drops} blocs perdus` : "");
      this.recording = true;
    } else {
      $("#m-rec").textContent = "—";
      $("#rec-btn").textContent = "⏺ Enregistrer";
      this.recording = false;
    }
  },
  payload() {
    const p = { ...this.p, demod: this.p.demod || null };
    if (!p.demod) { delete p.demod; p.clear_demod = true; }
    if (p.squelch == null) { delete p.squelch; p.clear_squelch = true; }
    return p;
  },
  async start() {
    this.lastPush = Date.now();
    await api("/api/rx/start", { method: "POST", body: this.payload() });
    this.autoDone = false; this.wf.reset();
    Sweep.markStopped();
  },
  async stop() { await api("/api/rx/stop", { method: "POST" }); this.onStatus({ mode: null, params: this.p }); },
  push() { this.lastPush = Date.now(); if (this.running) api("/api/rx/set", { method: "POST", body: this.payload() }).catch(() => {}); },
  pushSoon: null,
  async autogain() {
    await api("/api/rx/autogain", { method: "POST", body: { seconds: 10 } });
    $("#lv-ag-info").textContent = "Réglage en cours : déclenche ton signal maintenant (télécommande, appareil…).";
  },
  onAutogain(m) {
    if (m.params) {  // reflète les nouveaux gains dans les curseurs
      for (const k of ["lna", "vga", "gain"]) { this.p[k] = m.params[k]; $("#lv-" + k).value = m.params[k]; $(`#lv-${k}-v`).textContent = m.params[k] + " dB"; }
      this.p.amp = m.params.amp; $("#lv-amp").checked = m.params.amp;
    }
    const steps = (m.steps || []).join(", ");
    if (m.done) {
      $("#lv-ag-info").textContent = m.error ? "Réglage interrompu : " + m.error
        : (Radio.kind === "bladerf" ? `Réglage terminé : gain ${m.params.gain} dB`
          : `Réglage terminé : LNA ${m.params.lna} dB, VGA ${m.params.vga} dB${m.params.amp ? ", ampli" : ""}`) +
          (m.peak_dbfs != null ? `, crête ${frNum(m.peak_dbfs)} dBFS` : " (aucun signal fort vu)") + (steps ? ` — ${steps}` : "");
      toast("🎚️ " + $("#lv-ag-info").textContent);
    } else {
      $("#lv-ag-info").textContent = `Réglage en cours (${m.remaining} s) : déclenche ton signal…` + (steps ? ` ${steps}` : "");
    }
  },
  async addMarker() {
    if ($("#mk-btn").disabled) return;
    await api("/api/rx/marker", { method: "POST", body: { label: $("#mk-label").value } });
    $("#mk-label").value = "";
  },
  async toggleRec() {
    if (this.recording) { await api("/api/rx/record/stop", { method: "POST" }); return; }
    const sec = parseFloat($("#rec-sec").value);
    await api("/api/rx/record", { method: "POST", body: { name: $("#rec-name").value, seconds: sec > 0 ? sec : null,
      antenna: $("#rec-ant").value, rf_filter: $("#rec-filt").value } });
  },
  goto(freq) {
    Tabs.show("live");
    this.setFreq(freq);
  },
};
Live.pushSoon = ((f) => () => { Live.lastPush = Date.now(); f(); })(debounce(() => Live.push(), 120));
