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
<div class="diagram" data-svg="chain"></div>
<p class="figcap">La chaîne de réception : l'antenne capte, les amplis remontent le signal, le mélangeur le ramène autour de zéro en deux voies (I et Q), les filtres ne gardent que la bande voulue, et le convertisseur (ADC) le numérise.</p>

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

<h3>Dans l'onglet</h3>
<ol>
  <li>Coche les bandes, indique le montage d'antenne (📡, en haut à droite) et lance <b>▶ Chercher</b> : environ 2 minutes pour toutes les bandes.</li>
  <li>La <b>🪪 vue d'ensemble</b> donne une ligne par cellule, toutes générations confondues : opérateur, identifiant radio, zone, signal, horloge. Un clic sur la carte d'un opérateur filtre toute la page.</li>
  <li>Les sections suivantes, rangées par génération, donnent le détail ; dans le tableau 4G, 🔍 ouvre les messages décodés d'une cellule.</li>
  <li>La <b>🛡️ vigie</b>, en tête des résultats, résume les indices de fausse antenne (section 12).</li>
</ol>
<div class="callout"><b>Antenne</b> (mesuré le 02/12, ANT500 contre antenne 4G LTE, filtre FM branché) : sous 1 GHz, les deux se valent (±1 dB) ; à 1800–2100 MHz, l'antenne 4G LTE gagne 2 à 4 dB ; à 2600 MHz, l'ANT500 perd 9,5 dB et 2 cellules sur 3. Pour une recherche complète : antenne 4G LTE, avec ou sans le filtre FM. Indique le montage branché : l'outil te prévient s'il ne convient pas, et « Comparer avec » départage deux montages. Si deux secteurs du même site arrivent à niveau égal, leurs SIB1 se superposent : déplace l'antenne de quelques mètres.<br>
⚠️ Le TAC et l'ECI situent précisément les antennes sur les cartes publiques : ne les publie pas.</div>

<h3>4G : ce que diffuse chaque cellule</h3>
<p>Une porteuse 4G découpe le temps en trames de 10 ms (10 sous-trames de 1 ms) et la fréquence en sous-porteuses de 15 kHz. Chaque information a sa place fixe dans cette grille :</p>
<div class="diagram" data-svg="grid"></div>
<ol>
  <li><b>Synchronisation</b> (PSS et SSS, toutes les 5 ms, au centre de la porteuse) : le rythme, la trame et l'identifiant physique <b>PCI</b> (0 à 503).</li>
  <li><b>MIB</b> (toutes les 10 ms, au centre) : largeur de la porteuse (1,4 à 20 MHz), nombre d'antennes (1, 2 ou 4), numéro de trame.</li>
  <li><b>SIB1</b> (sous-trame 5 des trames paires) : l'<b>opérateur</b> (MCC-MNC : 208-01 Orange, 208-10 SFR, 208-15 Free, 208-20 Bouygues), le code de zone <b>TAC</b> et l'identité unique de la cellule (<b>ECI</b> = n° de station × 256 + n° de secteur).</li>
  <li><b>Autres SIB</b> : comment se comporter en veille. SIB2 : puissance des signaux de référence, porteuse montante, et un drapeau qui autorise l'icône <b>5G</b> (5G NSA, accrochée à la 4G) ; SIB3 et SIB5 : les <b>priorités</b> de chaque porteuse (0–7 : en veille, le téléphone se cale sur la plus haute assez forte, souvent 2600 MHz, et se replie sur 700–800 MHz qui portent plus loin) et la liste des <b>autres porteuses</b> de l'opérateur ; SIB6 et SIB7 : la 3G et la 2G encore utilisables ; SIB12 : les alertes FR-Alert ; SIB16 : l'heure. Une porteuse annoncée mais introuvable n'est en général pas émise par les sites que tu reçois.</li>
</ol>
<details class="more"><summary>En détail : séquences, codes correcteurs, diversité, horloge</summary>
<ul>
  <li><b>PSS</b> : 3 séquences de Zadoff-Chu possibles ; <b>SSS</b> : 168 séquences. PCI = 3 × N<sub>ID1</sub> + N<sub>ID2</sub>.</li>
  <li><b>MIB</b> (canal PBCH) : 24 bits seulement, protégés par un code convolutif et un CRC dont le masque révèle le nombre d'antennes.</li>
  <li><b>SIB1</b> : il faut d'abord trouver son annonce dans le canal de contrôle <b>PDCCH</b> (un DCI dont le CRC est brouillé par l'identifiant SI-RNTI), puis décoder les données (QPSK, <b>turbo-code</b>, quatre versions de redondance en 80 ms, cumulées si besoin). Les autres SIB arrivent dans des messages SI, aux fenêtres planifiées dans le SIB1.</li>
  <li><b>Diversité d'émission</b> : avec 2 ou 4 antennes, la station envoie chaque paire de symboles deux fois, sous deux formes (code d'Alamouti en fréquence, SFBC). Le récepteur recombine les deux d'après le canal de chaque antenne, estimé sur ses signaux de référence (CRS).</li>
  <li><b>Bonus</b> : les stations sont calées à 0,05 ppm sur un raster de 100 kHz. L'écart mesuré donne donc l'<b>erreur d'horloge de ton HackRF</b>, enregistrée comme calibration.</li>
</ul></details>

<h3>2G (GSM)</h3>
<p>Chaque <b>balise</b> occupe un canal de 200 kHz. Ses messages système (SI1 à SI4) donnent l'opérateur, la zone (LAC), les voisines et les règles de resélection ; le SI2quater dit vers quelles porteuses 4G et 3G renvoyer les téléphones (colonne « Retour 4G ») ; le SI4 indique où trouver le <b>CBCH</b>, canal de diffusion cellulaire (nom de zone, alertes publiques).</p>
<details class="more"><summary>En détail : FCCH, SCH, GMSK</summary>
<p>La balise émet un ton pur (FCCH, à +67,7 kHz) puis une salve de synchronisation (SCH : code de la station BSIC et numéro de trame). Modulation GMSK : 1 bit par symbole, démodulée avec un égaliseur qui défait les échos ; blocs protégés par un code convolutif, entrelacés, et contrôlés par un code de Fire.</p></details>

<h3>3G (UMTS)</h3>
<p>Pas de sous-porteuses : un seul signal de 5 MHz où toutes les cellules parlent en même temps, chacune « peinte » par son <b>code d'embrouillage</b> (512 possibles). L'outil lit les porteuses 3G que la 4G annonce : opérateur, accès, priorités vers la 4G, et le rapport <b>Ec/Io</b>. En France, la 3G s'éteint peu à peu : une porteuse encore annoncée par la 4G est souvent déjà rendue à la 4G.</p>
<details class="more"><summary>En détail : P-SCH, CPICH, BCH</summary>
<p>On trouve d'abord le rythme (P-SCH, 256 chips au début de chaque intervalle de 667 µs), puis le code en essayant les 512 sur le pilote (CPICH). Le canal de diffusion (BCH) est ensuite extrait avec un code d'étalement (OVSF) et décodé (code convolutif, CRC) : MIB (opérateur), SIB3 (identité de cellule, accès), SIB19 (priorités vers la 4G). Ec/Io : part de l'énergie reçue portée par le pilote de la cellule.</p></details>

<h3>5G à 3,5 GHz</h3>
<p>La station n'émet pas de signal de synchronisation permanent mais des <b>blocs SSB</b> brefs, toutes les 20 ms, un par <b>faisceau</b> orienté dans une direction. On y lit le PCI (1008 valeurs), le numéro du faisceau et le MIB ; le <b>SIB1</b> donne ensuite l'opérateur, la zone et l'identité de la cellule (NCI), et les <b>SIB2 à 5</b> les priorités et les porteuses 4G vers lesquelles basculer. La fréquence exacte des SSB révèle l'<b>horloge</b> de la station : une vraie est calée sur le GPS, une station logicielle bon marché dérive.</p>
<details class="more"><summary>En détail : codes polaires, LDPC, répétitions</summary>
<p>Un SSB : PSS, SSS et PBCH sur 4 symboles et 240 sous-porteuses ; le numéro du faisceau est caché dans ses signaux de référence, et le MIB protégé par un <b>code polaire</b>. Le MIB indique où chercher le SIB1 : une annonce dans le PDCCH (encore un code polaire, dont le contrôle est masqué par l'identifiant SI-RNTI), puis le message lui-même dans le PDSCH, protégé par un <b>code LDPC</b> (l'autre code correcteur de la 5G). Le SIB1 est répété toutes les 20 ms environ, sous des formes différentes : en additionnant ces répétitions, on le lit même quand chacune est trop faible. Les SIB2 à 5 arrivent dans une fenêtre revenant toutes les 320 ou 640 ms, par exemple. Les cellules d'un même opérateur émettent leurs SSB au même instant : si aucune ne domine, leurs identités se brouillent.</p></details>

<h3>5G sous 3 GHz</h3>
<p>En 700, 800, 1800 ou 2100 MHz, la 5G utilise des SSB plus lents (sous-porteuses de 15 kHz au lieu de 30) et 4 faisceaux au plus. Soit elle <b>partage une porteuse 4G</b> (DSS : la station répartit, milliseconde par milliseconde, les ressources entre 4G et 5G), soit elle a sa propre porteuse. Les SSB ne peuvent tomber que sur une grille de fréquences (GSCN) : l'outil les y cherche dans les captures des bandes 4G.</p>

<h3>Objets connectés : NB-IoT et LTE-M</h3>
<p>Le <b>NB-IoT</b> tient dans 180 kHz (un seul bloc de ressources 4G), placé dans une porteuse 4G, dans sa bande de garde, ou seul. Synchronisation NPSS (la même pour toutes les cellules, toutes les 10 ms) puis NSSS (identifiant de cellule, toutes les 20 ms). Le <b>LTE-M</b> utilise, lui, une porteuse 4G ordinaire : la cellule l'annonce dans son MIB.</p>

<h3>Heure, voie montante, synchronisation</h3>
<p>Le SIB16 (4G) ou le SIB9 (5G) peut donner l'heure UTC aux téléphones (beaucoup de réseaux ne le diffusent pas). La <b>voie montante</b> (téléphones → station) est mesurée en énergie seulement : quels blocs de 180 kHz × 1 ms portent du signal, sans rien décoder. Les stations d'un opérateur calées sur le GPS commencent leurs trames au même instant, à quelques µs près : la carte ⏱️ suit cet alignement d'une recherche à l'autre.</p>

<h2>12. Fausses antennes relais : IMSI catcher et SMS blaster</h2>
<p>Une fausse antenne se fait passer pour une antenne de l'opérateur, plus forte que les vraies, pour que les téléphones s'y accrochent. Deux usages :</p>
<ul>
  <li><b>IMSI catcher</b> : relever l'identité permanente des téléphones (IMSI), voire les faire passer en 2G, mal chiffrée. En 2G, 4G ou 5G ; il peut rester longtemps au même endroit.</li>
  <li><b>SMS blaster</b> : station 2G, souvent dans un véhicule, qui envoie un SMS d'hameçonnage à tous les téléphones proches puis les relâche, en brouillant souvent la 4G pour les pousser vers la 2G.</li>
</ul>
<p>Elle se trahit souvent dans ce qu'elle diffuse à tous. Les principaux indices que relève la <b>🛡️ vigie</b> :</p>
<table>
<tr><th>Indice</th><th>Ce qu'il trahit</th><th>Oriente vers</th></tr>
<tr><td>Horloge décalée des autres cellules (plus de 0,1 ppm), heure diffusée fausse, cellule désynchronisée</td><td>station sans GPS (logicielle, oscillateur ordinaire)</td><td>les deux ; en 4G/5G : IMSI catcher</td></tr>
<tr><td>Raie au centre de la porteuse, que la norme laisse vide</td><td>radio logicielle qui laisse fuir son oscillateur</td><td>les deux</td></tr>
<tr><td>PLMN de test (001-01), réglages identiques aux exemples de srsRAN ou OpenAirInterface</td><td>logiciel de station laissé par défaut</td><td>les deux</td></tr>
<tr><td>Une seule antenne d'émission quand les cellules de l'opérateur en ont 2 ou 4</td><td>matériel bon marché</td><td>les deux</td></tr>
<tr><td>Aucun appel de recherche (paging), alors qu'une vraie cellule en diffuse des dizaines par seconde</td><td>pas de vrai réseau derrière</td><td>les deux</td></tr>
<tr><td>Zone (TAC ou LAC) nouvelle, ou que personne d'autre ne partage</td><td>forcer les téléphones à se réinscrire, et donc à donner leur identité</td><td>les deux</td></tr>
<tr><td>Même PCI deux fois sur la même fréquence</td><td>copie d'une vraie cellule</td><td>IMSI catcher</td></tr>
<tr><td>Priorité maximale, ou 2G/3G placée au-dessus de la 4G</td><td>attirer les téléphones, ou les retenir en 2G</td><td>les deux</td></tr>
<tr><td>Appels par IMSI, réinscription périodique très fréquente</td><td>collecte des identités</td><td>IMSI catcher</td></tr>
<tr><td>Balise 2G nouvelle, sur le canal d'un autre opérateur, ou sans données mobiles (GPRS)</td><td>fausse station 2G réduite au minimum</td><td>les deux</td></tr>
<tr><td>Canaux attribués à la chaîne sur une balise 2G, salves d'accès nombreuses sur sa voie montante</td><td>téléphones qui s'inscrivent en masse</td><td>SMS blaster</td></tr>
<tr><td>4G brouillée : cellules habituelles absentes, niveau reçu monté</td><td>pousser les téléphones vers la 2G</td><td>SMS blaster</td></tr>
<tr><td>Balise dont le niveau monte puis redescend, zone qui change sans cesse</td><td>émetteur qui se déplace</td><td>SMS blaster</td></tr>
</table>
<p>Trois outils de l'onglet travaillent ensemble :</p>
<ul>
  <li>la <b>🛡️ vigie</b> juge chaque recherche, la compare aux précédentes et en tire un <b>profil probable</b> ; les indices du seul matériel (horloge, raie, réglages d'exemple) ne suffisent pas à eux seuls ;</li>
  <li>la <b>🛡️ veille</b> relance la recherche à intervalle régulier et note les cellules qui apparaissent puis disparaissent : une fausse antenne ne tourne souvent que quelques minutes ;</li>
  <li>la <b>📡 garde 2G</b> surveille les balises GSM toutes les 10 à 60 s ; une balise nouvelle est lue en détail, puis son passage est résumé.</li>
</ul>
<div class="callout">Ce ne sont que des <b>indices</b> : une nouvelle vraie antenne, des travaux ou une cellule lointaine en produisent aussi. Une cellule dont l'horloge s'écarte est revérifiée avec une capture décalée : si elle disparaît, c'est un « fantôme » créé par le HackRF lui-même. Et ce que la fausse antenne fait à <b>un seul</b> téléphone (demande d'identité, renvoi vers la 2G) reste invisible à l'écoute : seul un outil côté téléphone le voit.</div>

<h2>13. Le cadre légal (France)</h2>
<div class="callout">
<b>Recevoir</b> est généralement libre, mais le contenu des communications privées est protégé par le secret des correspondances : tu n'as pas le droit de divulguer ni d'exploiter ce que tu as entendu (Code des postes et communications électroniques, Code pénal art. 226-15).<br>
<b>Émettre</b> exige une autorisation : licence de radioamateur, ou bandes libres (ISM) en respectant les puissances. Rejouer le signal d'une télécommande, d'une voiture, d'un portail qui ne t'appartient pas, ou perturber une fréquence, est interdit. Ce labo est volontairement <b>réception uniquement</b>. Pour la téléphonie mobile, il ne lit que les canaux de diffusion destinés à tous (synchronisation, MIB, SIB), jamais le trafic des abonnés (chiffré de toute façon).
Pour émettre, fais-le seulement sur ton propre matériel, à très faible puissance, idéalement avec un atténuateur ou une charge fictive.</div>

<h2>14. Pour aller plus loin</h2>
<ul>
  <li>Les fichiers <code>.cs8</code> se lisent dans GNU Radio, Inspectrum, URH (Universal Radio Hacker) et SDR++.</li>
  <li><a href="https://hackrf.readthedocs.io" target="_blank" rel="noopener">Documentation HackRF</a> · <a href="https://github.com/portapack-mayhem/mayhem-firmware/wiki" target="_blank" rel="noopener">Wiki Mayhem</a></li>
</ul>

<h2>15. Glossaire</h2>
<p>Dans le guide, un sigle souligné en pointillés affiche sa définition au survol ; un clic mène ici.</p>
<dl class="gloss">
<dt>I/Q</dt><dd>Les deux nombres que la radio fournit à chaque instant (en phase et en quadrature) : ensemble, l'amplitude et la phase du signal.</dd>
<dt>dBFS</dt><dd>Décibels par rapport à la pleine échelle du convertisseur : 0 dBFS est le maximum.</dd>
<dt>FFT</dt><dd>Transformée de Fourier rapide : le calcul qui passe des échantillons au spectre.</dd>
<dt>ppm</dt><dd>Partie par million. Un écart d'horloge de 1 ppm décale de 1 kHz un signal à 1 GHz.</dd>
<dt>RSB</dt><dd>Rapport signal sur bruit, en dB : de combien le signal dépasse le bruit de fond.</dd>
<dt>OOK</dt><dd>Modulation tout ou rien : la porteuse s'allume (1) et s'éteint (0).</dd>
<dt>FSK</dt><dd>Modulation par saut de fréquence : une fréquence pour 0, une autre pour 1.</dd>
<dt>CRC</dt><dd>Somme de contrôle à la fin d'un message : un seul bit faux et le récepteur le voit.</dd>
<dt>Porteuse</dt><dd>Bande de fréquences qu'occupe une cellule (de 200 kHz en 2G à 100 MHz en 5G).</dd>
<dt>Cellule</dt><dd>Une zone servie par une antenne et une porteuse ; une station en a souvent trois (secteurs) par bande.</dd>
<dt>PCI</dt><dd>Identifiant physique d'une cellule 4G (0 à 503) ou 5G (0 à 1007), tiré de la synchronisation. Il se répète d'un quartier à l'autre.</dd>
<dt>PSS</dt><dd>Premier signal de synchronisation 4G/5G : il donne le rythme.</dd>
<dt>SSS</dt><dd>Second signal de synchronisation : avec le PSS, il donne la trame et le PCI.</dd>
<dt>MIB</dt><dd>Master Information Block : le tout premier message d'une cellule (largeur, antennes, numéro de trame).</dd>
<dt>SIB</dt><dd>System Information Block : messages diffusés à tous (SIB1 : identité ; SIB2 et suivants : réglages, voisines, priorités, alertes, heure).</dd>
<dt>PLMN</dt><dd>Identifiant d'un réseau mobile : MCC (pays, 208 pour la France) + MNC (opérateur).</dd>
<dt>MCC</dt><dd>Mobile Country Code : indicatif du pays dans le PLMN.</dd>
<dt>MNC</dt><dd>Mobile Network Code : numéro de l'opérateur dans le PLMN.</dd>
<dt>TAC</dt><dd>Code de zone en 4G et 5G. Un téléphone qui change de zone se réinscrit.</dd>
<dt>LAC</dt><dd>Code de zone en 2G et 3G.</dd>
<dt>ECI</dt><dd>Identité unique d'une cellule 4G : n° de station × 256 + n° de secteur.</dd>
<dt>NCI</dt><dd>Identité unique d'une cellule 5G.</dd>
<dt>BSIC</dt><dd>Code d'une station 2G, lu dans sa salve de synchronisation.</dd>
<dt>Balise</dt><dd>En 2G, la porteuse qui diffuse en continu la synchronisation et les messages système d'une cellule.</dd>
<dt>CBCH</dt><dd>Canal de diffusion cellulaire 2G : nom de zone, alertes publiques.</dd>
<dt>SSB</dt><dd>Bloc de synchronisation 5G (PSS, SSS et MIB), émis brièvement dans chaque faisceau.</dd>
<dt>GSCN</dt><dd>Grille de fréquences où peuvent tomber les SSB 5G.</dd>
<dt>DSS</dt><dd>Partage dynamique : 4G et 5G se répartissent la même porteuse, milliseconde par milliseconde.</dd>
<dt>NSA</dt><dd>5G non autonome : le téléphone reste accroché à la 4G et utilise la 5G en plus.</dd>
<dt>UMTS</dt><dd>La 3G.</dd>
<dt>CPICH</dt><dd>Pilote d'une cellule 3G, émis en continu avec son code d'embrouillage.</dd>
<dt>Ec/Io</dt><dd>En 3G, part de l'énergie reçue portée par le pilote d'une cellule.</dd>
<dt>NB-IoT</dt><dd>4G réduite à 180 kHz pour les objets connectés (compteurs, capteurs).</dd>
<dt>LTE-M</dt><dd>Mode « objets connectés » d'une porteuse 4G ordinaire.</dd>
<dt>Paging</dt><dd>Appel de recherche : le réseau appelle un téléphone en veille (appel, SMS). Le labo ne fait que les compter.</dd>
<dt>IMSI</dt><dd>Identité permanente de l'abonné, inscrite dans la carte SIM.</dd>
<dt>CRS</dt><dd>Signaux de référence 4G, répartis dans toute la porteuse : ils servent à estimer le canal et à mesurer l'horloge.</dd>
<dt>PDCCH</dt><dd>Canal de contrôle, au début de chaque sous-trame : il annonce où trouver les données.</dd>
<dt>Voie montante</dt><dd>Sens téléphone → station (la voie descendante : station → téléphones).</dd>
</dl>
`;
// en anglais : guide de learn-en.js, laissé tel quel par la traduction automatique de la page
$("#learn").innerHTML = I18N.lang === "en" && window.LEARN_EN ? LEARN_EN : LEARN_FR;
if (I18N.lang === "en") $("#learn").setAttribute("data-i18n-skip", "");

// Mise en forme du guide : schémas, sections repliables, sommaire, sigles expliqués au survol.
const LearnUI = {
  T: {
    fr: { toc: "Sommaire", open: "Tout déplier", close: "Tout replier", gloss: "voir le glossaire",
          chain: ["Antenne", "Amplis", "RF, LNA", "Mélangeur", "I/Q", "Oscillateur local", "à la fréquence centrale",
                  "Filtres", "+ VGA", "ADC", "8 bits", "USB → PC", "I + jQ"],
          grid: ["Fréquence", "Temps → (une trame de 10 ms, sous-trames 0 à 9)", "6 blocs centraux (1,08 MHz)",
                 "Contrôle (PDCCH)", "Synchronisation (PSS, SSS)", "MIB (PBCH)", "SIB1 (trames paires)",
                 "Données (PDSCH)", "Signaux de référence (CRS)", "schéma, pas à l'échelle"] },
    en: { toc: "Contents", open: "Expand all", close: "Collapse all", gloss: "see the glossary",
          chain: ["Antenna", "Amplifiers", "RF, LNA", "Mixer", "I/Q", "Local oscillator", "at the centre frequency",
                  "Filters", "+ VGA", "ADC", "8 bits", "USB → PC", "I + jQ"],
          grid: ["Frequency", "Time → (one 10 ms frame, subframes 0 to 9)", "6 central blocks (1.08 MHz)",
                 "Control (PDCCH)", "Synchronisation (PSS, SSS)", "MIB (PBCH)", "SIB1 (even frames)",
                 "Data (PDSCH)", "Reference signals (CRS)", "diagram, not to scale"] },
  },
  KEY: "learn-open",

  svgChain(L) {
    const box = (x, w, a, b, hl) => `<rect x="${x}" y="40" width="${w}" height="56" rx="6" style="fill:var(--panel2);stroke:${hl ? "var(--accent)" : "var(--line)"}"/>`
      + `<text x="${x + w / 2}" y="${b ? 64 : 72}" text-anchor="middle" style="fill:var(--text)" font-size="13" font-weight="600">${a}</text>`
      + (b ? `<text x="${x + w / 2}" y="82" text-anchor="middle" style="fill:var(--muted)" font-size="11">${b}</text>` : "");
    const ar = (x1, y1, x2, y2) => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" style="stroke:var(--muted)" stroke-width="1.5" marker-end="url(#lar)"/>`;
    return `<svg viewBox="0 0 760 175" role="img" aria-label="${L[0]} → ${L[1]} → ${L[3]} → ${L[7]} → ${L[9]} → ${L[11]}">
<defs><marker id="lar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" style="fill:var(--muted)"/></marker></defs>
<path d="M30,40 L30,96 M14,40 L30,64 L46,40" style="stroke:var(--accent);fill:none" stroke-width="2"/>
<text x="30" y="116" text-anchor="middle" style="fill:var(--text)" font-size="12">${L[0]}</text>
${ar(50, 68, 78, 68)}${box(80, 110, L[1], L[2])}${ar(190, 68, 218, 68)}${box(220, 110, L[3], L[4], true)}
<rect x="210" y="128" width="130" height="40" rx="6" style="fill:var(--panel);stroke:var(--line)"/>
<text x="275" y="144" text-anchor="middle" style="fill:var(--text)" font-size="11">${L[5]}</text>
<text x="275" y="159" text-anchor="middle" style="fill:var(--muted)" font-size="10">${L[6]}</text>
${ar(275, 128, 275, 98)}
${ar(330, 56, 388, 56)}${ar(330, 82, 388, 82)}
<text x="358" y="50" text-anchor="middle" style="fill:var(--accent2)" font-size="12" font-weight="600">I</text>
<text x="358" y="98" text-anchor="middle" style="fill:var(--accent2)" font-size="12" font-weight="600">Q</text>
${box(390, 100, L[7], L[8])}${ar(490, 68, 518, 68)}${box(520, 90, L[9], L[10])}${ar(610, 68, 638, 68)}${box(640, 112, L[11], L[12], true)}
</svg>`;
  },

  svgGrid(L) {
    const X0 = 50, W = 58, Y0 = 20, H = 200, sym = W / 14, c0 = 100, c1 = 140;
    let s = `<svg viewBox="0 0 760 330" role="img" aria-label="${L[1]}">`;
    s += `<rect x="${X0}" y="${Y0}" width="${W * 10}" height="${H}" style="fill:var(--panel2)"/>`;
    for (let sf = 0; sf < 10; sf++) {
      const x = X0 + sf * W;
      s += `<rect x="${x}" y="${Y0}" width="${3 * sym}" height="${H}" style="fill:var(--accent2)" opacity=".55"/>`;
      for (const k of [0, 4, 7, 11]) for (let y = Y0 + 8 + (k % 2) * 10; y < Y0 + H; y += 20)
        s += `<circle cx="${(x + (k + 0.5) * sym).toFixed(1)}" cy="${y}" r="1.4" style="fill:var(--muted)"/>`;
      s += `<text x="${x + W / 2}" y="${Y0 + H + 16}" text-anchor="middle" style="fill:var(--muted)" font-size="11">${sf}</text>`;
    }
    for (const sf of [0, 5]) {
      const x = X0 + sf * W;
      s += `<rect x="${(x + 5 * sym).toFixed(1)}" y="${c0}" width="${(2 * sym).toFixed(1)}" height="${c1 - c0}" style="fill:var(--warn)"/>`;
    }
    s += `<rect x="${(X0 + 7 * sym).toFixed(1)}" y="${c0}" width="${(4 * sym).toFixed(1)}" height="${c1 - c0}" style="fill:var(--accent)"/>`;
    s += `<rect x="${(X0 + 5 * W + 3 * sym).toFixed(1)}" y="${Y0 + 150}" width="${(11 * sym).toFixed(1)}" height="40" fill="#c58cff"/>`;
    for (let sf = 1; sf < 10; sf++) s += `<line x1="${X0 + sf * W}" y1="${Y0}" x2="${X0 + sf * W}" y2="${Y0 + H}" style="stroke:var(--bg)" stroke-width="1.5"/>`;
    s += `<line x1="${X0 - 4}" y1="${c0}" x2="${X0 + W * 10 + 4}" y2="${c0}" style="stroke:var(--text)" stroke-dasharray="3 3" opacity=".5"/>`;
    s += `<line x1="${X0 - 4}" y1="${c1}" x2="${X0 + W * 10 + 4}" y2="${c1}" style="stroke:var(--text)" stroke-dasharray="3 3" opacity=".5"/>`;
    s += `<text x="${X0 + W * 10 + 8}" y="${(c0 + c1) / 2 - 4}" style="fill:var(--muted)" font-size="10">${L[2].replace(/ \(/, "</text><text x=\"" + (X0 + W * 10 + 8) + "\" y=\"" + ((c0 + c1) / 2 + 10) + "\" style=\"fill:var(--muted)\" font-size=\"10\">(")}</text>`;
    s += `<text x="20" y="${Y0 + H / 2}" text-anchor="middle" transform="rotate(-90 20 ${Y0 + H / 2})" style="fill:var(--muted)" font-size="12">${L[0]} →</text>`;
    s += `<text x="${X0 + W * 5}" y="${Y0 + H + 34}" text-anchor="middle" style="fill:var(--muted)" font-size="12">${L[1]}</text>`;
    const leg = [["fill:var(--accent2);opacity:.55", L[3]], ["fill:var(--warn)", L[4]], ["fill:var(--accent)", L[5]],
                 ["fill:#c58cff", L[6]], ["fill:var(--panel2);stroke:var(--line)", L[7]], ["dot", L[8]]];
    leg.forEach(([st, t], i) => {
      const x = X0 + (i % 3) * 205, y = Y0 + H + 54 + Math.floor(i / 3) * 22;
      s += st === "dot" ? `<circle cx="${x + 6}" cy="${y - 4}" r="2.2" style="fill:var(--muted)"/>`
                        : `<rect x="${x}" y="${y - 10}" width="12" height="12" style="${st}"/>`;
      s += `<text x="${x + 18}" y="${y}" style="fill:var(--text)" font-size="12">${t}</text>`;
    });
    s += `<text x="${X0 + W * 10}" y="${Y0 + H + 98}" text-anchor="end" style="fill:var(--muted)" font-size="10" font-style="italic">${L[9]}</text>`;
    return s + "</svg>";
  },

  build(root) {
    const T = this.T[I18N.lang === "en" ? "en" : "fr"];
    root.querySelectorAll(".diagram[data-svg]").forEach((d) => {
      d.innerHTML = d.dataset.svg === "chain" ? this.svgChain(T.chain) : this.svgGrid(T.grid);
    });
    // sections : chaque h2 et ce qui le suit jusqu'au h2 suivant, dans un <details>
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(this.KEY)); } catch (e) { /* rien */ }
    const secs = [];
    for (const h of [...root.querySelectorAll(":scope > h2")]) {
      const id = "learn-" + (secs.length + 1);
      const det = document.createElement("details");
      det.className = "lsec"; det.id = id;
      det.open = saved ? saved.includes(id) : secs.length === 0;
      const sum = document.createElement("summary");
      const body = document.createElement("div");
      h.before(det);
      sum.appendChild(h);
      let n = det.nextSibling;
      while (n && !(n.nodeType === 1 && n.tagName === "H2")) { const nx = n.nextSibling; body.appendChild(n); n = nx; }
      det.append(sum, body);
      det.addEventListener("toggle", () => this.save(root));
      secs.push({ id, title: h.textContent });
    }
    // sommaire
    const toc = document.createElement("nav");
    toc.className = "toc";
    toc.innerHTML = `<div class="toc-head"><b>${T.toc}</b><span><button type="button" data-all="1">${T.open}</button>`
      + `<button type="button" data-all="0">${T.close}</button></span></div><ol>`
      + secs.map((s) => `<li><a href="#${s.id}">${cellsEsc(s.title.replace(/^\d+\.\s*/, ""))}</a></li>`).join("") + "</ol>";
    root.querySelector(".lsec").before(toc);
    toc.addEventListener("click", (e) => {
      const a = e.target.closest("a"), b = e.target.closest("button");
      if (b) { root.querySelectorAll("details.lsec").forEach((d) => { d.open = b.dataset.all === "1"; }); return; }
      if (a) { e.preventDefault(); this.go(root, a.getAttribute("href").slice(1)); }
    });
    this.abbr(root, T);
  },

  go(root, id, target) {
    const d = root.querySelector("#" + id);
    if (!d) return;
    d.open = true;
    (target || d).scrollIntoView({ behavior: "smooth", block: "start" });
  },

  save(root) {
    const ids = [...root.querySelectorAll("details.lsec")].filter((d) => d.open).map((d) => d.id);
    try { localStorage.setItem(this.KEY, JSON.stringify(ids)); } catch (e) { /* rien */ }
  },

  // sigles du glossaire : bulle au survol, à la 1re apparition de chaque section ; un clic mène au glossaire
  abbr(root, T) {
    const dl = root.querySelector("dl.gloss");
    if (!dl) return;
    const defs = new Map();
    dl.querySelectorAll("dt").forEach((dt, i) => {
      dt.id = "gloss-" + i;
      const dd = dt.nextElementSibling;
      if (/^[A-Z][A-Za-z/-]*[A-Z]$|^ppm$|^I\/Q$|^Ec\/Io$/.test(dt.textContent)) defs.set(dt.textContent, { id: dt.id, def: dd.textContent });
    });
    const keys = [...defs.keys()].sort((a, b) => b.length - a.length).map((k) => k.replace(/[/-]/g, "\\$&"));
    const re = new RegExp(`(?<![\\w/-])(${keys.join("|")})(?![\\w/-])`, "g");
    const gsec = dl.closest("details.lsec");
    root.querySelectorAll("details.lsec").forEach((sec) => {
      if (sec === gsec) return;
      const seen = new Set();
      const walker = document.createTreeWalker(sec.querySelector(":scope > div"), NodeFilter.SHOW_TEXT, {
        acceptNode: (t) => t.parentElement.closest("code, a, abbr, svg, h3, sub, summary") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
      });
      const nodes = [];
      while (walker.nextNode()) nodes.push(walker.currentNode);
      for (const t of nodes) {
        re.lastIndex = 0;
        const txt = t.nodeValue;
        let m, last = 0, frag = null;
        while ((m = re.exec(txt))) {
          if (seen.has(m[1])) continue;
          seen.add(m[1]);
          frag = frag || document.createDocumentFragment();
          frag.append(txt.slice(last, m.index));
          const ab = document.createElement("abbr");
          const d = defs.get(m[1]);
          ab.title = d.def + " (" + T.gloss + ")";
          ab.textContent = m[1];
          ab.dataset.gloss = d.id;
          frag.append(ab);
          last = m.index + m[1].length;
        }
        if (frag) { frag.append(txt.slice(last)); t.replaceWith(frag); }
      }
    });
    root.addEventListener("click", (e) => {
      const ab = e.target.closest("abbr[data-gloss]");
      if (!ab) return;
      const dt = root.querySelector("#" + ab.dataset.gloss);
      this.go(root, dt.closest("details.lsec").id, dt);
      dt.classList.add("flash");
      setTimeout(() => dt.classList.remove("flash"), 1600);
    });
  },
};
LearnUI.build($("#learn"));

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
