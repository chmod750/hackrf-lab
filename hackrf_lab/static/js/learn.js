"use strict";
const LEARN_FR = `
<h1>Apprendre la radio logicielle avec le HackRF</h1>
<p>Ce labo te permet de <b>voir</b> les ondes radio, de les <b>écouter</b>, de les <b>enregistrer</b> et de les <b>décortiquer</b>.
Voici l'essentiel pour bien démarrer.</p>

<div class="callout"><b>Avant de brancher :</b> sur le PortaPack (firmware Mayhem), choisis l'application <code>HackRF</code> (mode « HackRF »)
pour que le PC puisse piloter la radio. Visse toujours une antenne avant de recevoir.
L'antenne télescopique fournie convient de 75 MHz à 1 GHz environ : déplie-la à peu près au quart de la longueur d'onde (λ/4 = 75 / f en MHz, en mètres).</div>

<h2>1. Ce que mesure le HackRF : les échantillons I/Q</h2>
<p>Le HackRF se règle sur une <b>fréquence centrale</b> (par exemple 433,92 MHz) et numérise toute une bande autour d'elle.
Pour chaque instant, il fournit deux nombres sur 8 bits : <b>I</b> (en phase) et <b>Q</b> (en quadrature). Ensemble, ils forment un nombre complexe
qui donne à la fois l'<b>amplitude</b> et la <b>phase</b> du signal. C'est grâce à cela qu'on distingue ce qui est au-dessus et en dessous de la fréquence centrale.</p>
<ul>
  <li><b>Échantillonnage</b> (2 à 20 MHz) = largeur de bande observée. À 10 MHz, tu vois de f−5 à f+5 MHz.</li>
  <li><b>Volume des données</b> : 2 octets par échantillon, donc 20 Mo/s à 10 MHz. Enregistre des durées courtes !</li>
  <li><b>Pic DC</b> : un trait permanent au centre exact du spectre. C'est un défaut du matériel, pas un signal.
      Astuce : règle-toi un peu à côté du signal qui t'intéresse (le labo le fait automatiquement avec les préréglages).</li>
</ul>

<h2>2. Les gains : le réglage le plus important</h2>
<table>
<tr><th>Étage</th><th>Plage</th><th>Rôle</th></tr>
<tr><td>Ampli RF</td><td>0 ou +11 dB</td><td>Juste après l'antenne. Utile pour les signaux très faibles, mais sature vite près d'émetteurs puissants (radio FM, antennes-relais).</td></tr>
<tr><td>LNA (IF)</td><td>0–40 dB par pas de 8</td><td>Gain principal. Commence vers 16–24 dB.</td></tr>
<tr><td>VGA (bande de base)</td><td>0–62 dB par pas de 2</td><td>Ajustement fin avant le convertisseur. Commence vers 20 dB.</td></tr>
</table>
<p><b>Méthode :</b> monte le gain jusqu'à ce que le signal ressorte bien du bruit, mais surveille l'indicateur <b>Saturation ADC</b>.
Au-delà de quelques dixièmes de %, le convertisseur écrête et crée de <b>faux signaux</b> (copies, harmoniques, bruit partout). Trop de gain est aussi mauvais que pas assez.</p>
<div class="callout">⚠ N'active jamais l'<b>alimentation antenne (bias-tee)</b> avec une antenne ordinaire branchée directement sur un appareil fragile : elle envoie 3,3 V dans le câble. Elle sert uniquement aux préamplis et aux antennes actives.</div>

<p><b>Gain auto :</b> dans l'onglet Live, « 🎚️ Gain auto (10 s) » fait ce réglage pour toi. Déclenche ton signal pendant ces 10 s (appuie sur la télécommande…). Le gain baisse dès que ça sature ou que la crête dépasse −3 dBFS, puis remonte à la fin si le signal le plus fort reste faible. Fais-le avant d'enregistrer : il est désactivé pendant un enregistrement, pour que le fichier garde un seul réglage. Pendant un enregistrement, une <b>alerte rouge</b> signale la saturation.</p>
<div class="callout"><b>Vécu :</b> en changeant d'antenne, la télécommande Delta Dore est passée de 62 % à plus de 100 % de la pleine échelle : 88 % des échantillons écrêtés pendant les salves, sans que ça se voie à l'œil. Le décodage FSK résistait, mais le spectre se couvrait de faux traits sur toute la largeur. Après chaque changement d'antenne ou de position, refais le réglage.</div>

<h2>3. Lire un spectre et une cascade</h2>
<ul>
  <li><b>Spectre</b> : axe horizontal = fréquence, vertical = puissance en dB. Le « tapis » du bas est le bruit de fond.</li>
  <li><b>Cascade</b> (waterfall) : chaque ligne est un spectre ; le temps défile vers le bas, la couleur indique la puissance. Les signaux brefs y sont bien plus faciles à repérer.</li>
  <li><b>dBFS</b> : décibels par rapport à la pleine échelle du convertisseur. 0 dBFS = maximum ; −60 dBFS est 1 000 fois plus faible en amplitude.</li>
  <li><b>Taille FFT</b> : plus elle est grande, plus la résolution en fréquence est fine (échantillonnage / taille FFT), mais plus la réaction dans le temps est lente.</li>
</ul>
<h3>Reconnaître les signaux à l'œil</h3>
<table>
<tr><th>Allure dans la cascade</th><th>Probablement…</th></tr>
<tr><td>Bande continue de ~200 kHz qui « respire »</td><td>Radio FM (WFM)</td></tr>
<tr><td>Trait fin qui apparaît quand quelqu'un parle</td><td>Talkie-walkie, radioamateur (NFM), aviation (AM)</td></tr>
<tr><td>Courts traits horizontaux répétés 3 à 10 fois</td><td>Télécommande, sonnette, capteur 433/868 MHz (OOK ou FSK)</td></tr>
<tr><td>Deux traits parallèles qui alternent</td><td>FSK (deux fréquences = 0 et 1)</td></tr>
<tr><td>Lignes obliques (« gazouillis »)</td><td>LoRa (modulation chirp)</td></tr>
<tr><td>Blocs larges et plats de 20 MHz</td><td>Wi-Fi (OFDM)</td></tr>
<tr><td>Petits points qui sautent partout sur 80 MHz</td><td>Bluetooth (saut de fréquence)</td></tr>
</table>

<h2>4. Les modulations</h2>
<ul>
  <li><b>AM</b> : l'information est dans l'amplitude. L'aviation l'utilise encore (118–137 MHz).</li>
  <li><b>FM</b> : l'information est dans la fréquence. Large (WFM, ±75 kHz) pour la radio, étroite (NFM, ±2,5 à 5 kHz) pour les talkies.</li>
  <li><b>OOK / ASK</b> : version numérique de l'AM, la porteuse s'allume (1) et s'éteint (0). C'est le cas de la plupart des télécommandes bon marché.</li>
  <li><b>FSK</b> : version numérique de la FM, une fréquence pour 0 et une autre pour 1. Courant dans les capteurs et les alarmes.</li>
</ul>

<h2>5. Atelier : décoder une télécommande 433 MHz</h2>
<ol>
  <li>Onglet <b>Live</b> → préréglage <i>ISM 433 MHz</i> → ▶ Démarrer. Appuie sur la télécommande : des traits apparaissent dans la cascade.</li>
  <li>Ajuste le gain : le signal doit être bien visible <i>sans</i> saturation.</li>
  <li>Durée 3 s → ⏺ Enregistrer, et appuie sur la télécommande pendant l'enregistrement.</li>
  <li>Onglet <b>Captures</b> → ouvre la capture. Trace un rectangle autour d'une salve dans le spectrogramme (pas trop large en fréquence : environ 50 à 200 kHz).</li>
  <li>Mode <b>OOK</b> (ou <b>Auto</b>, qui le choisit tout seul si la fréquence reste fixe) → ⚙ Analyser. Regarde l'enveloppe : des impulsions courtes et longues ? Le résumé propose un type de codage.</li>
  <li>Dans le tableau, les paquets marqués <b>×N</b> sont identiques : c'est le code de ta télécommande, répété plusieurs fois.</li>
</ol>
<p>Si l'enveloppe est plate mais que la fréquence instantanée saute entre deux valeurs, c'est du <b>FSK</b> : change de mode et relance l'analyse.</p>

<h2>6. Utiliser le PortaPack sur le terrain</h2>
<ul>
  <li>Application <b>Capture</b> (Mayhem) : enregistre un fichier <code>.C16</code> (ou <code>.C8</code>) et un <code>.TXT</code> (fréquence et échantillonnage) sur la carte SD.
      Importe les deux dans l'onglet <b>Captures</b> pour les analyser ici.</li>
  <li>L'export « PortaPack » d'une sélection produit un <code>.C16</code> et son <code>.TXT</code> utilisables dans l'application Replay.</li>
  <li>Autres applications à essayer en réception : <i>ADS-B RX</i> (avions), <i>POCSAG</i>, <i>Weather Station</i>, <i>Looking Glass</i> (cascade sur une large bande), <i>Audio</i>.</li>
</ul>

<h2>7. Pièges de mesure à connaître</h2>
<ul>
  <li><b>Artefacts du balayage :</b> le HackRF balaie par pas de 20 MHz. Des pics parasites reviennent à la même position dans chaque pas (par exemple …9,86 MHz), et, à résolution fine, sur une grille de 2,5 MHz. Une position isolée ne prouve rien : une vraie station peut être pile à 100,0 MHz, et les canaux TNT reviennent tous les 40 MHz. L'artefact se trahit par plusieurs indices réunis : bord de pas, position répétée, pic très étroit. L'inventaire les écarte automatiquement.</li>
  <li><b>Sous 30 MHz</b>, le HackRF est peu sensible et produit des parasites : ne te fie pas aux pics de cette zone.</li>
  <li><b>Pic DC :</b> le trait au centre exact du spectre. Règle-toi toujours un peu à côté du signal (les préréglages le font).</li>
  <li><b>Saturation :</b> des traits horizontaux sur toute la largeur du spectrogramme ne sont pas un signal large, mais un gain trop fort.</li>
  <li><b>Antennes :</b> une antenne est accordée sur une plage de fréquences (environ un quart de la longueur d'onde : 75 cm à 100 MHz, 3 cm à 2,4 GHz). Mesuré ici : l'antenne 4G LTE perd environ 15 dB par rapport à l'ANT500 sur la FM et l'aviation, mais gagne 6 à 10 dB à 2,4 GHz et au moins 4 dB à 868 MHz. Compare tes antennes avec l'inventaire, mêmes gains, même endroit.</li>
</ul>

<h2>8. Atelier : décortiquer un protocole (exemple Delta Dore X3D)</h2>
<ol>
  <li><b>Repère la fréquence et la modulation :</b> préréglage Live « Delta Dore X3D », puis appuie sur la télécommande. Le mode FSK de l'analyse donne la déviation (±82 kHz) et la durée d'un bit (25 µs, donc 40 kbit/s).</li>
  <li><b>Enregistre en posant des repères :</b> pendant l'enregistrement, écris ton geste (« monter », « stop », « appli Tydom : descendre ») puis clique sur 📍 Repère. Ce sont ces repères qui permettront d'interpréter les octets. Après coup, tu peux aussi tracer un rectangle autour des salves d'un geste sur le spectrogramme, le début et la fin du repère se remplissent dans la carte Repères ; écris le geste et valide : le repère couvre toute la plage, et chaque trame qui y tombe porte son nom dans la comparaison de paquets.</li>
  <li><b>Compare les paquets :</b> onglet Captures, carte « 🧩 Comparer les paquets », profil X3D. Les trames sont alignées et regroupées par émetteur. Les octets qui changent sont surlignés, et tes repères s'intercalent dans la chronologie.</li>
  <li><b>Raisonne :</b> un octet qui augmente à chaque appui est un compteur. Un octet qui change seulement quand tu changes de bouton porte la commande. Deux octets imprévisibles en fin de trame forment souvent un CRC : l'outil le vérifie, ou trouve sa position en comparant les répétitions. <b>Vécu :</b> appuyer 5 fois sur le même bouton, puis 5 fois sur un autre, à 10 s d'écart, a suffi à trouver la commande de la télécommande (octet 16 : 1f monter, 15 stop, 19 descendre) ; avec un seul appui par bouton, un octet qui change par hasard passe pour la commande. Les octets voisins changent à chaque appui, même identique : la trame est signée, on peut la lire mais pas la refaire.</li>
</ol>
<p><b>Détail champ par champ (🔍)</b> : dans chaque tableau de trames (comparaison de paquets, LoRa, Zigbee, ADS-B), le bouton 🔍 découpe la trame en champs.
La bande d'octets est colorée selon ce qu'on sait : <b>norme</b> (spécification publiée), <b>déduit</b> (nos observations répétées), <b>hypothèse</b> (à vérifier),
<b>inconnu</b>, <b>chiffré</b> (illisible sans la clé). Survole un morceau de la bande pour retrouver son champ dans le tableau. Le pourcentage de chaque couleur dit
d'un coup d'œil quelle part de la trame est comprise : 100 % « norme » pour un message ADS-B, environ 50 % « déduit » pour une commande Delta Dore.</p>
<p>Ce qu'on a trouvé ainsi : trois appareils qui se parlent. La télécommande et la Tydom envoient des commandes de 37 octets, au même format. Le volet répond à la Tydom en 0,1 à 0,4 s. Pendant que le volet bouge, la Tydom l'interroge toutes les 11 s. CRC-16 (polynôme 0x1021) et compteur d'appuis sur 7 bits. Le champ de commande est probablement aux octets 32–33.</p>

<h2>9. Inventaire : qu'est-ce que je capte ?</h2>
<p>Onglet Balayage, carte « 📋 Inventaire ». En quelques secondes, il donne pour chaque bande la marge au-dessus du bruit, la part occupée et l'activité, ainsi que la liste des émetteurs permanents. Ajoute une note (« nuit », « ANT500 ») puis compare deux inventaires pour voir ce qui change. Clique sur un émetteur pour l'ouvrir dans l'onglet Live.</p>

<h2>10. Atelier : suivre les avions (ADS-B, 1090 MHz)</h2>
<p>Les avions de ligne émettent en permanence, sans qu'on les interroge, des messages <b>ADS-B</b> : leur adresse (6 chiffres hexadécimaux, unique au monde), leur indicatif (vol), leur altitude, leur vitesse et leur position GPS. Ces messages sont publics et destinés à tous.</p>
<ol>
  <li><b>Enregistre :</b> onglet Live, préréglage « ADS-B (avions) » (1090 MHz, 4 MHz). Gain élevé (LNA 32, VGA 30, ampli si besoin), antenne verticale dehors ou à une fenêtre. Enregistre 30 s à quelques minutes.</li>
  <li><b>Décode :</b> onglet Captures, mode <b>ADS-B / Mode S</b>, Analyser sans sélection. Tu obtiens la liste des avions, leurs trajectoires et chaque message.</li>
  <li><b>Comprends le signal :</b> un message = un préambule de 4 impulsions sur 8 µs, puis 56 ou 112 bits à 1 Mbit/s. Chaque bit occupe 1 µs : impulsion dans la 1re moitié = 1, dans la 2de = 0 (<b>modulation par position d'impulsion</b>, PPM). Les 24 derniers bits sont un CRC : un seul bit faux et le CRC le voit (l'outil sait même corriger un bit).</li>
  <li><b>La position est codée en CPR</b> (Compact Position Reporting) : pour tenir sur 17 bits, chaque trame ne donne que la position dans une « case ». Deux trames successives, l'une paire et l'autre impaire, aux grilles décalées, lèvent l'ambiguïté. Ensuite, chaque trame suffit, par rapport à la position précédente.</li>
  <li><b>Les autres messages</b> (DF4, 5, 20, 21) sont les <b>réponses aux radars</b> au sol (altitude, code transpondeur « squawk »). Leur CRC est mélangé à l'adresse de l'avion : on ne les accepte que pour un avion déjà vu. Squawks particuliers : 7500 (intervention illicite), 7600 (panne radio), 7700 (urgence).</li>
</ol>
<p>Le PortaPack sait aussi le faire seul : application <i>ADS-B RX</i>.</p>

<h2>11. Atelier : les antennes relais (2G à 5G)</h2>
<p>Chaque antenne relais diffuse en permanence, pour que les téléphones la trouvent, des informations destinées à tous. L'onglet <b>📶 Antennes relais</b> les lit, bande par bande, sans rien émettre.</p>
<ol>
  <li><b>Synchronisation</b> : toutes les 5 ms, deux symboles au centre de la porteuse. Le <b>PSS</b> (3 séquences de Zadoff-Chu possibles) donne le rythme ; le <b>SSS</b> (168 séquences) donne la trame et, avec le PSS, l'identifiant physique <b>PCI</b> = 3 × N<sub>ID1</sub> + N<sub>ID2</sub> (0 à 503).</li>
  <li><b>MIB</b> (canal PBCH, toutes les 10 ms) : 24 bits seulement, protégés par un code convolutif et un CRC dont le masque révèle le nombre d'antennes (1, 2 ou 4). On y lit la largeur de la porteuse (1,4 à 20 MHz) et le numéro de trame.</li>
  <li><b>SIB1</b> (sous-trame 5 des trames paires) : il faut d'abord trouver son annonce dans le canal de contrôle <b>PDCCH</b> (un DCI dont le CRC est brouillé par l'identifiant SI-RNTI), puis décoder les données (QPSK, <b>turbo-code</b>, quatre versions de redondance en 80 ms, cumulées si besoin). On y trouve l'<b>opérateur</b> (MCC-MNC : 208-01 Orange, 208-10 SFR, 208-15 Free, 208-20 Bouygues), le code de zone <b>TAC</b> et l'identité unique de la cellule (<b>ECI</b> = n° de station × 256 + n° de secteur).</li>
  <li><b>Autres SIB</b> (messages SI, aux fenêtres planifiées dans le SIB1) : le réseau y explique aux téléphones comment se comporter en veille. SIB2 : puissance des signaux de référence, porteuse montante, et un drapeau qui autorise l'icône <b>5G</b> (5G NSA, accrochée à la 4G) ; SIB3 et SIB5 : les <b>priorités</b> de chaque porteuse (0–7 : en veille, le téléphone se cale sur la plus haute assez forte, souvent 2600 MHz, et se replie sur 700–800 MHz qui portent plus loin) et la liste des <b>autres porteuses</b> de l'opérateur ; SIB6 et SIB7 : la 3G et la 2G encore utilisables ; SIB12 : les alertes FR-Alert. Une porteuse annoncée mais introuvable n'est en général pas émise par les sites que tu reçois.</li>
  <li><b>Fausses antennes (IMSI catchers, SMS blasters)</b> : un émetteur se fait passer pour une antenne de l'opérateur, plus forte que les vraies, pour que les téléphones s'y accrochent. Un <b>IMSI catcher</b> relève leur identité (IMSI), voire les fait passer en 2G, mal chiffrée ; un <b>SMS blaster</b>, station 2G souvent dans un véhicule, envoie un SMS d'hameçonnage à tous les téléphones proches puis les relâche, en brouillant souvent la 4G pour les pousser vers la 2G. Il se trahit souvent dans ce qu'il diffuse : zone (TAC) nouvelle pour forcer le réenregistrement, priorité maximale, une seule antenne (station logicielle sur SDR), configuration minimale, PLMN de test. La <b>🛡️ Vigie</b> compare chaque recherche à tes recherches précédentes et relève ces signes, ainsi que les balises GSM (2G) nouvelles. Ce ne sont que des indices : une nouvelle vraie antenne en produit aussi. Indice qui ne dépend ni de l'historique ni de l'identité annoncée : l'<b>horloge</b>. Les vraies stations sont calées sur le GPS (±0,05 ppm) et dérivent toutes ensemble avec ton HackRF ; une station logicielle s'en écarte souvent d'un ppm ou plus. Une cellule qui s'écarte est revérifiée avec une capture décalée : si elle disparaît, c'est un « fantôme » créé par le HackRF lui-même. Autres indices de ce genre : une raie au centre de la porteuse (la norme y laisse un trou), des réglages identiques aux exemples fournis avec les logiciels de station de base, et l'absence d'appels de recherche (paging) — une vraie cellule en diffuse des dizaines par seconde, une fausse n'a pas de réseau derrière elle. Une fausse antenne soignée qui copie une vraie cellule se voit encore : deux émetteurs de même identité (PCI) sur la même fréquence, ou une zone que personne d'autre ne partage. Comme il ne tourne souvent que quelques minutes, la <b>Veille</b> relance la recherche à intervalle régulier et note les cellules qui apparaissent puis disparaissent. Quelques signes orientent vers l'un ou l'autre usage — des téléphones qui s'inscrivent à la chaîne sur une balise 2G, ou la 4G brouillée, pour le SMS blaster ; une fausse cellule 4G/5G ou des appels par IMSI pour l'IMSI catcher — et la vigie en tire un <b>profil probable</b>. Pour les fausses stations 2G de passage, la <b>📡 Garde 2G</b> surveille les balises GSM toutes les 10 à 60 s : une balise nouvelle est lue en détail (y compris le nombre de téléphones qui s'y présentent, compté sur la voie montante sans rien décoder), puis son passage est résumé : un niveau qui monte puis redescend trahit un émetteur qui se déplace. Autres indices : une balise sans données mobiles (GPRS), une zone qui change sans cesse, un canal pris à un autre opérateur, et en 4G/5G une station qui n'est pas synchronisée avec les autres (les vraies sont calées sur le GPS).</li>
  <li><b>2G (GSM)</b> : chaque balise émet, sur son canal de 200 kHz, un ton pur (FCCH) puis une salve de synchronisation (SCH : code de la station BSIC et numéro de trame) ; ses messages système (SI1 à SI4) donnent l'opérateur, la zone (LAC), les voisines et les règles de resélection ; le SI2quater dit vers quelles porteuses 4G et 3G renvoyer les téléphones, et le SI4 où trouver le <b>CBCH</b>, canal de diffusion cellulaire (nom de zone, alertes publiques). Modulation GMSK : 1 bit par symbole, démodulée avec un égaliseur qui défait les échos.</li>
  <li><b>5G (3,5 GHz)</b> : la station n'émet pas de signal de synchronisation permanent mais des <b>blocs SSB</b> (PSS, SSS, PBCH sur 4 symboles et 240 sous-porteuses), brefs, toutes les 20 ms, un par <b>faisceau</b> orienté dans une direction. On y lit le PCI (1008 valeurs), le numéro du faisceau (caché dans ses signaux de référence) et le MIB, protégé par un <b>code polaire</b>. Le MIB indique où chercher le <b>SIB1</b> : une annonce dans le PDCCH (encore un code polaire, dont le contrôle est masqué par l'identifiant SI-RNTI), puis le message lui-même dans le PDSCH, protégé par un <b>code LDPC</b> (l'autre code correcteur de la 5G). Le SIB1 est répété toutes les 20 ms environ, sous des formes différentes : en additionnant ces répétitions, on le lit même quand chacune est trop faible. Le SIB1 indique ensuite quand sont diffusés les <b>SIB2 à 5</b> (fenêtre revenant toutes les 320 ou 640 ms, par exemple) : priorités de resélection, autres porteuses 5G, porteuses 4G vers lesquelles basculer. Enfin, la fréquence exacte des SSB révèle l'<b>horloge</b> de la station : une vraie est calée sur le GPS, une station logicielle bon marché dérive. Les cellules d'un même opérateur émettent leurs SSB au même instant : si aucune ne domine, leurs identités se brouillent.</li>
  <li><b>5G sous 3 GHz</b> : en 700, 800, 1800 ou 2100 MHz, la 5G utilise des SSB plus lents (sous-porteuses de 15 kHz au lieu de 30) et 4 faisceaux au plus. Soit elle <b>partage une porteuse 4G</b> (DSS : la station répartit, milliseconde par milliseconde, les ressources entre 4G et 5G), soit elle a sa propre porteuse. Les SSB ne peuvent tomber que sur une grille de fréquences (GSCN) : l'outil les y cherche dans les captures des bandes 4G.</li>
  <li><b>3G (UMTS)</b> : pas de sous-porteuses, mais un seul signal de 5 MHz où toutes les cellules parlent en même temps, chacune « peinte » par son <b>code d'embrouillage</b> (512 possibles). On trouve d'abord le rythme (P-SCH, 256 chips au début de chaque intervalle de 667 µs), puis le code en essayant les 512 sur le pilote (CPICH). Le canal de diffusion (BCH) est ensuite extrait avec un code d'étalement (OVSF) et décodé (code convolutif, CRC) : MIB (opérateur), SIB3 (accès), SIB19 (priorités vers la 4G). Rapport Ec/Io : part de l'énergie reçue portée par le pilote de la cellule. En France, la 3G s'éteint peu à peu : une porteuse encore annoncée par la 4G est souvent déjà rendue à la 4G.</li>
  <li><b>Objets connectés</b> : le <b>NB-IoT</b> tient dans 180 kHz (un seul bloc de ressources 4G), placé dans une porteuse 4G, dans sa bande de garde, ou seul. Synchronisation NPSS (la même pour toutes les cellules, toutes les 10 ms) puis NSSS (identifiant de cellule, toutes les 20 ms). Le <b>LTE-M</b> utilise, lui, une porteuse 4G ordinaire : la cellule l'annonce dans son MIB.</li>
  <li><b>Heure, voie montante, synchronisation</b> : le SIB16 (4G) ou le SIB9 (5G) peut donner l'heure UTC aux téléphones (beaucoup de réseaux ne le diffusent pas). La <b>voie montante</b> (téléphones → station) est mesurée en énergie seulement : quels blocs de 180 kHz × 1 ms portent du signal, sans rien décoder. Les stations d'un opérateur calées sur le GPS commencent leurs trames au même instant, à quelques µs près : la carte ⏱️ suit cet alignement d'une recherche à l'autre.</li>
  <li><b>Diversité d'émission</b> : avec 2 ou 4 antennes, la station envoie chaque paire de symboles deux fois, sous deux formes (code d'Alamouti en fréquence, SFBC). Le récepteur recombine les deux d'après le canal de chaque antenne, estimé sur ses signaux de référence (CRS).</li>
  <li><b>Bonus</b> : les stations sont calées à 0,05 ppm sur un raster de 100 kHz. L'écart mesuré donne donc l'<b>erreur d'horloge de ton HackRF</b>.</li>
</ol>
<p><b>Antenne</b> (mesuré le 02/12, ANT500 contre antenne 4G LTE, filtre FM branché) : sous 1 GHz, les deux se valent (±1 dB) ; à 1800–2100 MHz, l'antenne 4G LTE gagne 2 à 4 dB ; à 2600 MHz, l'ANT500 perd 9,5 dB et 2 cellules sur 3. Pour une recherche complète : antenne 4G LTE, avec ou sans le filtre FM. Indique le montage branché en haut à droite : l'outil te prévient s'il ne convient pas, et « Comparer avec » départage deux montages. Si deux secteurs du même site arrivent à niveau égal, leurs SIB1 se superposent : déplace l'antenne de quelques mètres. ⚠️ Le TAC et l'ECI situent précisément les antennes sur les cartes publiques : ne les publie pas.</p>

<h2>12. Le cadre légal (France)</h2>
<div class="callout">
<b>Recevoir</b> est généralement libre, mais le contenu des communications privées est protégé par le secret des correspondances : tu n'as pas le droit de divulguer ni d'exploiter ce que tu as entendu (Code des postes et communications électroniques, Code pénal art. 226-15).<br>
<b>Émettre</b> exige une autorisation : licence de radioamateur, ou bandes libres (ISM) en respectant les puissances. Rejouer le signal d'une télécommande, d'une voiture, d'un portail qui ne t'appartient pas, ou perturber une fréquence, est interdit. Ce labo est volontairement <b>réception uniquement</b>. Pour la téléphonie mobile, il ne lit que les canaux de diffusion destinés à tous (synchronisation, MIB, SIB), jamais le trafic des abonnés (chiffré de toute façon).
Pour émettre, fais-le seulement sur ton propre matériel, à très faible puissance, idéalement avec un atténuateur ou une charge fictive.</div>

<h2>13. Pour aller plus loin</h2>
<ul>
  <li>Les fichiers <code>.cs8</code> se lisent dans GNU Radio, Inspectrum, URH (Universal Radio Hacker) et SDR++.</li>
  <li><a href="https://hackrf.readthedocs.io" target="_blank" rel="noopener">Documentation HackRF</a> · <a href="https://github.com/portapack-mayhem/mayhem-firmware/wiki" target="_blank" rel="noopener">Wiki Mayhem</a></li>
</ul>
`;
// en anglais : guide de learn-en.js, laissé tel quel par la traduction automatique de la page
$("#learn").innerHTML = I18N.lang === "en" && window.LEARN_EN ? LEARN_EN : LEARN_FR;
if (I18N.lang === "en") $("#learn").setAttribute("data-i18n-skip", "");

// ------------------------------------------------------------------ démarrage
Antennas.init();
Radio.init();
Live.init();
WS.on("antenna", () => Live.showFreq());
$("#lv-ppm").onchange = (e) => Live.setCalib(e.target.checked);
WS.on("calibration", (c) => Live.showCalib(c));
Sweep.init();
Cells.init();
Caps.init();
WS.connect();
api("/api/status").then((s) => {
  Live.onStatus(s.rx);
  if (s.sweep.mode) { Sweep.running = true; $("#sw-start").disabled = true; $("#sw-stop").disabled = false; setPill("sweep"); }
  if (s.cells && s.cells.mode) Cells.markRunning();
  Live.showCalib(s.calibration);
}).catch(() => {});
