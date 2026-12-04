"use strict";
// Quel montage pour quelle fréquence. Deux antennes (ANT500, antenne 2,4 GHz) et un module filtre
// coupe-bande FM 88–108 MHz, en option : 4 montages. Réglage global (en-tête), conseils et alertes.
// Les écarts viennent des mesures faites avec ce HackRF (21/11 et 02/12) ; sinon, de la notice.
const Antennas = {
  LIST: [
    { id: "ant500", name: "ANT500 (télescopique)", short: "ANT500", re: /ant\s*-?\s*500/i },
    // appelée « antenne cellulaire 4G/5G » dans les mesures du 21/11 (et « 2,4–5 GHz »)
    { id: "ant24", name: "Antenne 2,4 GHz", short: "2,4 GHz", re: /2[.,]4|5\s*ghz|wi-?fi|cellul|4g|5g/i },
  ],
  SETUPS: [["ant500", true], ["ant500", false], ["ant24", true], ["ant24", false]],
  // [début MHz, fin MHz, antennes conseillées (équivalentes), filtre FM (off : à retirer, help : utile,
  //  any : indifférent), explication, source]
  GUIDE: [
    [0, 88, ["ant500"], "help", "L'ANT500 est faite pour 75 MHz – 1 GHz (déplie-la : λ/4 = 75 / f en MHz, en mètres) ; l'antenne 2,4 GHz est bien trop courte ici.", "notice"],
    [88, 108, ["ant500"], "off", "Radio FM : l'antenne 2,4 GHz perd 11 à 17 dB face à l'ANT500 (mesuré le 21/11), et le filtre efface justement cette bande.", "mesuré"],
    [108, 300, ["ant500"], "help", "VHF (aviation 118–137 MHz, satellites 137 MHz, 2 m, DAB+) : l'antenne 2,4 GHz perd 11 à 17 dB face à l'ANT500 (mesuré le 21/11) ; le filtre évite que les émetteurs FM voisins, très puissants, saturent le HackRF.", "mesuré"],
    [300, 700, ["ant500"], "any", "UHF (TETRA, 433 MHz, PMR446, bipeurs, TNT) : plage de l'ANT500 ; l'antenne 2,4 GHz est trop courte (433 MHz pas encore mesuré).", "notice"],
    [863, 870, ["ant24", "ant500"], "any", "ISM 868 (Delta Dore, LoRa) : l'antenne 2,4 GHz gagne 4 dB face à l'ANT500 (même télécommande, 21/11). Baisse le VGA vers 10 dB pour une télécommande proche.", "mesuré"],
    [700, 960, ["ant500", "ant24"], "any", "Relais 4G 700 / 800 / 900 MHz : ANT500 et antenne 2,4 GHz à ±1 dB (02/12, 10 cellules) ; d'autres signaux de cette plage étaient jusqu'à 9 dB meilleurs avec l'ANT500 (21/11).", "mesuré"],
    [960, 1700, ["ant500"], "any", "ADS-B (1090 MHz), GNSS : au-delà de la plage de l'ANT500 (peu dépliée, elle reste la moins mauvaise) ; l'idéal est une antenne dédiée, dehors.", "notice"],
    [1700, 2200, ["ant24"], "any", "Relais 4G 1800 / 2100 MHz : l'antenne 2,4 GHz gagne 3 à 5 dB sur 4 cellules sur 5 face à l'ANT500 (02/12).", "mesuré"],
    [2200, 2400, ["ant24"], "any", "Au-delà de la plage de l'ANT500.", "notice"],
    [2400, 2700, ["ant24"], "any", "2,4 GHz (Wi-Fi, Bluetooth, Zigbee) : +6 à +10 dB face à l'ANT500 (21/11) ; relais 4G 2600 MHz : avec l'ANT500, 2 des 3 cellules disparaissent et la 3e perd 9,5 dB (02/12).", "mesuré"],
    [2700, 7250, ["ant24"], "any", "5G 3,5 GHz, Wi-Fi 5 GHz : plage de l'antenne 2,4 GHz.", "notice"],
  ],
  ant: "",
  fm: false,

  init() {
    try {
      const old = localStorage.getItem("ant-cur") || "";
      this.ant = ["wifi", "cell"].includes(old) ? "ant24" : old;
      this.fm = localStorage.getItem("ant-fm") === "1";
    } catch (e) {}
    const sel = $("#ant-setup");
    sel.innerHTML = '<option value="">non précisé</option>' + this.SETUPS.map(([a, f]) =>
      `<option value="${a}${f ? "+fm" : ""}">${this.setupLabel(a, f)}</option>`).join("");
    sel.value = this.ant ? this.ant + (this.fm ? "+fm" : "") : "";
    sel.onchange = () => {
      const [a, f] = sel.value.split("+");
      this.ant = a || ""; this.fm = f === "fm";
      try { localStorage.setItem("ant-cur", this.ant); localStorage.setItem("ant-fm", this.fm ? "1" : "0"); } catch (e) {}
      this.fillRecord(true);
      WS.emit("antenna", this.ant);
    };
    this.fillRecord(false);
  },
  set(ant, fm) { $("#ant-setup").value = ant ? ant + (fm ? "+fm" : "") : ""; $("#ant-setup").onchange(); },
  cur() { return this.ant; },
  fmFilter() { return this.fm; },
  byId(id) { return this.LIST.find((a) => a.id === id); },
  label(id) { const a = this.byId(id); return a ? a.short : ""; },
  setupLabel(id, fm) { return `${this.label(id)}${fm ? " + filtre FM" : ""}`; },
  fromText(t) { const a = this.LIST.find((x) => x.re.test(t || "")); return a ? a.id : ""; },
  // Remplit les champs Antenne / Filtre de l'enregistrement (sans écraser une saisie de l'utilisateur)
  fillRecord(force) {
    const ant = $("#rec-ant"), filt = $("#rec-filt");
    if (!ant) return;
    if (force || !ant.value || ant.dataset.auto === "1") { ant.value = this.ant ? this.byId(this.ant).name : ""; ant.dataset.auto = "1"; }
    if (force || !filt.value || filt.dataset.auto === "1") { filt.value = this.ant ? (this.fm ? "coupe-bande FM 88–108 MHz" : "aucun") : ""; filt.dataset.auto = "1"; }
    ant.oninput = () => (ant.dataset.auto = "0");
    filt.oninput = () => (filt.dataset.auto = "0");
  },
  entry(fHz) {
    const f = fHz / 1e6;
    return this.GUIDE.find(([a, b]) => f >= a && f < b) || this.GUIDE[this.GUIDE.length - 1];
  },
  // Montage(s) conseillé(s) pour une fréquence, en texte
  bestSetups(fHz) {
    const [, , best, fm] = this.entry(fHz);
    return best.map((a) => `<b>${this.label(a)}</b>${fm === "off" ? " sans filtre" : fm === "help" ? " + filtre FM" : ""}`).join(" ou ")
      + (fm === "any" ? " (filtre FM indifférent)" : "");
  },
  // Conseil pour une fréquence et un montage (celui de l'en-tête par défaut) → { ok, best, html }
  advise(fHz, antId = this.ant, opts = {}) {
    const [, , best, fmAdv, why, src] = this.entry(fHz);
    const fmOn = opts.fm ?? this.fm;
    const antOk = !antId || best.includes(antId);
    const fmBad = fmOn && fmAdv === "off";
    const ok = antOk && !fmBad;
    let html;
    if (!antId) html = `📡 Montage conseillé : ${this.bestSetups(fHz)}.`;
    else if (ok) html = `📡 <span class="ok">${this.setupLabel(antId, fmOn)} : bon choix ici.</span>`;
    else html = `⚠️ <b>${this.setupLabel(antId, fmOn)}</b> n'est pas le bon montage ici : préfère ${this.bestSetups(fHz)}.`;
    if (fmBad) html += `<br>⚠️ Le <b>filtre coupe-bande FM</b> efface 88–108 MHz : retire-le.`;
    else if (antId && antOk && !fmOn && fmAdv === "help" && !opts.capture)
      html += `<br><span class="hint">💡 Ajoute le filtre coupe-bande FM : il évite que les émetteurs FM saturent le HackRF.</span>`;
    if (!opts.short) html += ` <span class="hint">${why} <i>(${src})</i></span>`;
    return { ok, best, html };
  },
};
