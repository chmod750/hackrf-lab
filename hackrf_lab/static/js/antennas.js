"use strict";
// Quel montage pour quelle fréquence. Trois antennes (ANT500, antenne 4G LTE, dipôle à brins télescopiques)
// et un module filtre coupe-bande FM 88–108 MHz, en option : 6 montages. Réglage global (en-tête), conseils
// et alertes. Les écarts viennent des mesures faites avec ce HackRF (21/11, 02/12, et le 06/12 : les 6 montages,
// ANT500 dépliée, dipôle à 16,5 cm par brin, une mesure chacun : seuls les écarts de plus de 6 dB comptent) ;
// sinon, de la notice. Filtre FM : off = efface la bande, à retirer ; avoid = a coûté des cellules, à retirer ;
// help = utile contre la saturation par la FM ; any = indifférent.
const Antennas = {
  LIST: [
    { id: "ant500", name: "ANT500 (télescopique)", short: "ANT500", re: /ant\s*-?\s*500/i },
    // antenne 4G LTE (vérifié le 11/12) ; appelée d'abord « antenne 2,4 GHz », « antenne cellulaire 4G/5G »
    // (mesures du 21/11) et « 2,4–5 GHz » : l'identifiant ant24 est gardé pour les recherches et réglages déjà notés
    { id: "ant24", name: "Antenne 4G LTE", short: "4G LTE", re: /lte|2[.,]4|5\s*ghz|wi-?fi|cellul|4g|5g/i },
    // brins de 16,5 à 97 cm : rentrés (16,5 cm), accordé vers 430–450 MHz ; dépliés (97 cm), vers 75 MHz
    { id: "dipole", name: "Dipôle (brins télescopiques)", short: "dipôle", re: /dip[oô]le/i },
  ],
  SETUPS: [["ant500", true], ["ant500", false], ["ant24", true], ["ant24", false], ["dipole", true], ["dipole", false]],
  // [début MHz, fin MHz, antennes conseillées (équivalentes), filtre FM (off : à retirer, help : utile,
  //  any : indifférent), explication, source]
  GUIDE: [
    [0, 88, ["ant500"], "help", "L'ANT500 est faite pour 75 MHz – 1 GHz (déplie-la : λ/4 = 75 / f en MHz, en mètres) ; l'antenne 4G LTE est bien trop courte ici. Le dipôle, brins dépliés à 97 cm, vise aussi 75 MHz (pas encore mesuré).", "notice"],
    [88, 108, ["ant500"], "off", "Radio FM : l'ANT500 dépliée reçoit 5 à 6 dB de plus que le dipôle (16,5 cm) et l'antenne 4G LTE (06/12 ; 11 à 17 dB face à la 4G LTE le 21/11). Le filtre efface justement cette bande (−21 dB avec l'ANT500).", "mesuré"],
    [108, 300, ["ant500"], "help", "VHF (aviation 118–137 MHz, satellites 137 MHz, 2 m, DAB+) : l'ANT500 dépliée gagne 2 à 10 dB sur le dipôle et l'antenne 4G LTE (06/12 ; 11 à 17 dB face à la 4G LTE le 21/11). Avec elle, le filtre FM ajoute 3 à 4 dB en aviation et en DAB+ : moins de FM pour saturer le HackRF.", "mesuré"],
    [300, 700, ["ant500", "dipole"], "any", "UHF (TETRA, 433 MHz, PMR446, bipeurs, TNT) : plage de l'ANT500 et du dipôle (brins rentrés à 16,5 cm : accordé vers 430–450 MHz) ; sur les émetteurs ambiants, les trois antennes à ±2 dB (06/12).", "mesuré"],
    [863, 870, ["ant500", "ant24"], "any", "ISM 868 (Delta Dore, LoRa) : sur les émetteurs ambiants, l'ANT500 dépliée gagne environ 20 dB sur l'antenne 4G LTE et le dipôle (06/12) ; mais sur une télécommande proche, la 4G LTE gagnait 4 dB (21/11) : à revérifier sur un émetteur précis. Baisse le VGA vers 10 dB pour une télécommande proche.", "mesuré"],
    [700, 960, ["ant24", "ant500"], "avoid", "Relais 4G 700 / 800 / 900 MHz : ANT500 et antenne 4G LTE à ±1 dB (02/12, 10 cellules) ; 06/12 : meilleur RSB sur les cellules 800 avec la 4G LTE, 9 dB de plus en 4G 700 avec l'ANT500 ; dipôle (16,5 cm) en retrait sur 700 MHz. Le filtre FM a coûté des cellules à chaque antenne (06/12).", "mesuré"],
    [960, 1700, ["ant24", "ant500"], "any", "ADS-B (1090 MHz), DME : antenne 4G LTE et ANT500 à égalité, dipôle 7 dB en dessous (06/12) ; l'idéal est une antenne dédiée, dehors.", "mesuré"],
    [1700, 2200, ["ant24", "dipole"], "avoid", "Relais 4G 1800 / 2100 MHz : l'antenne 4G LTE trouve le plus de cellules (8, contre 6 avec le dipôle et l'ANT500, 06/12) et gagne 3 à 5 dB sur l'ANT500 (02/12) ; le dipôle (16,5 cm) a le meilleur RSB sur certaines cellules 1800 (jusqu'à +7 dB). Le filtre FM a coûté des cellules, surtout avec l'ANT500 (06/12).", "mesuré"],
    [2200, 2400, ["ant24"], "any", "Au-delà de la plage de l'ANT500.", "notice"],
    [2400, 2700, ["ant24"], "any", "2,4 GHz (Wi-Fi, Bluetooth, Zigbee) : +6 à +10 dB face à l'ANT500 (21/11) ; relais 4G 2600 MHz : 5 cellules avec l'antenne 4G LTE, 4 avec le dipôle et l'ANT500, 1 seule avec l'ANT500 et le filtre FM (06/12).", "mesuré"],
    [2700, 7250, ["ant24"], "any", "5G 3,5 GHz, Wi-Fi 5 GHz : au-delà de la plage habituelle d'une antenne 4G LTE (jusqu'à 2,7 GHz) ; c'est pourtant la seule qui a capté des SSB de 5G (faibles, sans cellule décodée, 06/12).", "mesuré"],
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
    return best.map((a) => `<b>${this.label(a)}</b>${fm === "off" || fm === "avoid" ? " sans filtre" : fm === "help" ? " + filtre FM" : ""}`).join(" ou ")
      + (fm === "any" ? " (filtre FM indifférent)" : "");
  },
  // Conseil pour une fréquence et un montage (celui de l'en-tête par défaut) → { ok, best, html }
  advise(fHz, antId = this.ant, opts = {}) {
    const [, , best, fmAdv, why, src] = this.entry(fHz);
    const fmOn = opts.fm ?? this.fm;
    const antOk = !antId || best.includes(antId);
    const fmBad = fmOn && (fmAdv === "off" || fmAdv === "avoid");
    const ok = antOk && !fmBad;
    let html;
    if (!antId) html = `📡 Montage conseillé : ${this.bestSetups(fHz)}.`;
    else if (ok) html = `📡 <span class="ok">${this.setupLabel(antId, fmOn)} : bon choix ici.</span>`;
    else html = `⚠️ <b>${this.setupLabel(antId, fmOn)}</b> n'est pas le bon montage ici : préfère ${this.bestSetups(fHz)}.`;
    if (fmBad) html += fmAdv === "off" ? `<br>⚠️ Le <b>filtre coupe-bande FM</b> efface 88–108 MHz : retire-le.`
      : `<br>⚠️ Le <b>filtre coupe-bande FM</b> a coûté des cellules ici, avec chaque antenne (mesuré le 06/12) : retire-le.`;
    else if (antId && antOk && !fmOn && fmAdv === "help" && !opts.capture)
      html += `<br><span class="hint">💡 Ajoute le filtre coupe-bande FM : il évite que les émetteurs FM saturent le HackRF.</span>`;
    if (!opts.short) html += ` <span class="hint">${why} <i>(${src})</i></span>`;
    return { ok, best, html };
  },
};
