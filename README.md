# HackRF Lab

🇬🇧 [English version](README.en.md)

HackRF Lab est un laboratoire web local destiné à l'apprentissage et à l'analyse radio, conçu d'abord pour le **HackRF One** (et, en option, son PortaPack). Le **bladeRF 2.0 micro** est aussi pris en charge, et un **RTL-SDR** classique le sera bientôt (voir [Radios prises en charge](#radios-prises-en-charge--hackrf-one-ou-bladerf-20-micro)). Au programme : visualisation et écoute en temps réel, enregistrement, analyse de signaux, identification des antennes relais 2G, 3G, 4G et 5G et des porteuses d'objets connectés (NB-IoT, LTE-M), mesure de leur activité (charge 4G, voie montante) et détection de fausses antennes relais, avec leur profil probable : **IMSI catcher** ou **SMS blaster**. Dans les enregistrements, le laboratoire décode notamment télécommandes (OOK/FSK), Zigbee, ADS-B, LoRa, 4G et relais de radio professionnelle **TETRA**. Une veille relance la recherche à intervalle régulier, et une garde 2G surveille en continu les balises GSM de passage. Interface en français ou en anglais.

<!-- sommaire -->
**Sommaire**

- [Prérequis](#prérequis)
- [Radios prises en charge : HackRF One ou bladeRF 2.0 micro](#radios-prises-en-charge--hackrf-one-ou-bladerf-20-micro)
- [Démarrage](#démarrage)
- [Premiers pas](#premiers-pas)
- [Guide de l'interface](#guide-de-linterface)
  - [Live : visualisation et écoute en temps réel](#live--visualisation-et-écoute-en-temps-réel)
  - [Balayage : repérage des émissions](#balayage--repérage-des-émissions)
  - [Antennes relais : identification des antennes 2G à 5G environnantes](#antennes-relais--identification-des-antennes-2g-à-5g-environnantes)
  - [Captures et analyse : étude d'un enregistrement](#captures-et-analyse--étude-dun-enregistrement)
  - [Apprendre](#apprendre)
- [Fausses antennes (IMSI catcher, SMS blaster) : ce qui est détecté, ce qui ne l'est pas](#fausses-antennes-imsi-catcher-sms-blaster--ce-qui-est-détecté-ce-qui-ne-lest-pas)
  - [Profil probable : IMSI catcher ou SMS blaster](#profil-probable--imsi-catcher-ou-sms-blaster)
  - [Scénarios détectés](#scénarios-détectés)
  - [Scénarios non détectés ou mal détectés](#scénarios-non-détectés-ou-mal-détectés)
  - [Méthodes de mesure](#méthodes-de-mesure)
  - [Fausses alertes connues et écartées](#fausses-alertes-connues-et-écartées)
- [Réglages facultatifs](#réglages-facultatifs)
  - [Activation de l'assistant Claude](#activation-de-lassistant-claude)
  - [Déchiffrement d'un réseau Zigbee](#déchiffrement-dun-réseau-zigbee)
- [Confidentialité des données](#confidentialité-des-données)
- [Pour les développeurs](#pour-les-développeurs)
  - [Tests](#tests)
  - [Architecture et API](#architecture-et-api)
<!-- /sommaire -->

## Prérequis

**Matériel**
- Un **HackRF One** ou un **bladeRF 2.0 micro** connecté en USB (voir [Radios prises en charge](#radios-prises-en-charge--hackrf-one-ou-bladerf-20-micro)). Avec un PortaPack (micrologiciel Mayhem), l'application **HackRF** doit être lancée sur le PortaPack pour que l'ordinateur puisse piloter la radio.
- Une **antenne** adaptée à la bande étudiée.
- En option : un PortaPack, pour enregistrer sur le terrain puis importer les fichiers dans le laboratoire.

**Logiciel**
- **Linux**. Testé sous Ubuntu 24.04 ; les autres systèmes ne sont pas testés.
- Pour le HackRF, les **outils HackRF** (`hackrf_info`, `hackrf_transfer`, `hackrf_sweep`) : paquet `hackrf` (`sudo apt install hackrf`, qui installe également les règles udev permettant d'utiliser la radio sans droits root) ou compilation depuis les sources. Testé avec libhackrf 0.9.2. La commande `hackrf_info` permet de vérifier que la radio est détectée.
- Pour le bladeRF, **libbladeRF** et `bladeRF-cli` (voir [Radios prises en charge](#radios-prises-en-charge--hackrf-one-ou-bladerf-20-micro)). Les outils HackRF ne sont alors pas nécessaires.
- **Python 3.10 ou supérieur** avec `venv` (`sudo apt install python3-venv`). Testé avec Python 3.12. Au premier lancement, `run.sh` crée l'environnement `.venv` et installe les dépendances de `requirements.txt` (FastAPI, NumPy, SciPy, cryptography, SDK Anthropic…).
- **pycrate** (décodeur ASN.1 en Python pur) : `.venv/bin/pip install pycrate`, puis redémarrage du serveur. Les antennes relais 4G diffusent leurs paramètres dans des messages SIB codés en ASN.1 compact (UPER). Le laboratoire décode lui-même le MIB et le SIB1, mais les SIB 2 et suivants ne délimitent pas leurs champs : leur lecture exige la grammaire RRC complète de la norme (3GPP TS 36.331), que fournit pycrate. Sans pycrate, l'onglet Antennes relais reste fonctionnel mais n'affiche que la liste des SIB et leurs octets bruts : ni 5G NSA, ni 3G/2G, ni autres porteuses de l'opérateur, et pas de recherche ciblée. pycrate figure dans `requirements.txt`, mais `run.sh` n'installe les dépendances qu'à la création de `.venv` : une installation existante doit l'ajouter avec la commande ci-dessus. pycrate sert aussi en 5G (sans lui, le SIB1 5G est reçu mais pas interprété : l'opérateur est alors déduit de la fréquence) et en 2G (certaines listes de voisines).
- Un **navigateur** récent (Chrome, Firefox).
- En option : une clé API Anthropic pour l'assistant Claude (voir [Réglages facultatifs](#réglages-facultatifs)).

## Radios prises en charge : HackRF One ou bladeRF 2.0 micro

Le laboratoire a été conçu pour le **HackRF One** : c'est la radio de référence, avec laquelle toutes les fonctions ont été mises au point. Le **bladeRF 2.0 micro** (xA4 ou xA9) est pris en charge pour tout, sauf les captures de référence. La prise en charge d'un **RTL-SDR** classique (environ 24 MHz – 1,7 GHz) est prévue. Une seule radio sert à la fois. La radio se choisit dans l'en-tête (📻) ; le choix est enregistré dans `captures/radio.json`. Sans choix enregistré, le HackRF est pris s'il est branché, sinon le bladeRF. On ne peut pas changer de radio pendant le Live, un balayage, une recherche, la veille ou la garde 2G.

| | HackRF One | bladeRF 2.0 micro |
|---|---|---|
| Fréquences | 1 MHz – 6 GHz | 70 MHz – 6 GHz (limite de libbladeRF) |
| Échantillonnage (Live) | 2 – 20 MHz | 1 – 40 MHz (30 et 40 MHz en plus) |
| Échantillons | 8 bits, captures `.cs8` | 12 bits, captures `.cs16` (décalés en pleine échelle 16 bits) : environ 24 dB de dynamique en plus, fichiers deux fois plus gros |
| Gain | LNA, VGA, ampli +11 dB | un seul gain, −15 à 60 dB (réparti par la puce AD9361) |
| Balayage | `hackrf_sweep` (6 GHz en moins d'une seconde) | balayage logiciel : pas de 20 MHz accordés par le FPGA (≈ 6 ms), environ 2,5 GHz par seconde |
| Recherche d'antennes relais | `hackrf_transfer` à chaque capture | radio ouverte pendant toute la recherche (captures sans relance d'un programme) |
| Horloge | ±10 ppm à 25 °C (mesurée : −2,3 à −3 ppm) | oscillateur compensé, ±1 ppm (mesuré : +0,15 ppm) |

**Branchement du bladeRF** : l'antenne va sur **RX1**, le seul port utilisé (Live, balayage, recherche, veille LoRa ; l'alimentation d'antenne part aussi sur RX1). RX2, TX1 et TX2 ne servent pas : le labo n'émet jamais, et les laisser sans antenne ne pose aucun problème.

**Ce qui change avec le bladeRF**
- **Calibration d'horloge propre à chaque radio** : `captures/calibration.json` (HackRF) et `captures/calibration-bladerf.json` (bladeRF). Chaque capture note la radio qui l'a enregistrée ; l'analyse corrige l'horloge avec la calibration de cette radio.
- **Bruit du convertisseur** : avec le filtre de réception par défaut de la puce (DEC1), le bruit est le plus bas au centre mais remonte d'environ 12 dB vers les bords (±0,43 × l'échantillonnage). Le Live et les enregistrements gardent ce réglage. Le balayage et la recherche d'antennes relais utilisent le filtre DEC2 : bruit plat sur toute la largeur, 2 à 3 dB plus haut au centre. Sans cela, l'inventaire voyait du « signal » au bord de chaque pas de 20 MHz.
- **Gain automatique** (Live, recherche d'antennes relais) : il agit sur le gain unique, par pas de 6 dB (saturation) ou jusqu'à viser une crête vers −9 dBFS (signal faible).
- **Veille LoRa** (ligne de commande) : `--radio bladerf --gain 45`. Sans `--radio`, la radio choisie dans l'interface.
- Les captures de référence (`reference.py`) restent au HackRF.
- Essai réel (bandes B20 et B8, même antenne) : mêmes cellules 4G confirmées qu'au HackRF, avec leur SIB1 ; le RSB varie de ±3 dB d'une capture à l'autre (signal reçu), et monter le gain au-delà de 40 dB ne fait que saturer.

**Quelle radio choisir** (d'après des essais croisés : les deux radios branchées, une antenne 4G LTE chacune, recherches alternées sur cinq bandes 4G)
- **bladeRF** pour les antennes relais, la vigie et la veille : son horloge est juste (+0,2 ppm, contre −2,3 à −3 ppm pour le HackRF) et dérive peu en chauffant, ce qui aide la vigie à juger l'horloge des cellules (tolérance d'une station : 0,05 ppm). Aussi pour un signal faible à côté d'un fort (12 bits : environ 24 dB de dynamique en plus, en théorie), pour voir 40 MHz d'un coup en Live, et pour des inventaires propres (aucun artefact, contre 17 émetteurs parasites au HackRF sur 1–6000 MHz).
- **HackRF** sous 70 MHz (ondes courtes, VHF basse), pour balayer vite (inventaire 1–6000 MHz en 8 s, contre 26 s), sur le terrain avec le PortaPack, pour les captures de référence, et pour des fichiers deux fois plus petits (.cs8).
- **Pas de différence mesurée** en sensibilité ni en durée de recherche : mêmes cellules trouvées (11 à 13 confirmées, 8 à 11 avec SIB1), environ 84 s chacune, RSB moyen à 1 dB près. Les écarts cellule par cellule (jusqu'à ±6 dB, dans les deux sens, reproductibles sur chaque radio) suivent la position des antennes, pas la radio.

**Logiciel** : libbladeRF et `bladeRF-cli` (paquet `bladerf`, ou compilation depuis les sources, avec les règles udev). Testé avec libbladeRF 2.6.1, micrologiciel 2.6.0, FPGA 0.16.0. `bladeRF-cli -p` vérifie que la radio est détectée.

## Démarrage

```bash
./run.sh            # interface sur http://localhost:8000
PORT=9000 ./run.sh  # autre port
```

## Premiers pas

L'exercice recommandé pour une première prise en main est le décodage d'une télécommande 433 MHz (détaillé dans l'onglet **Apprendre**) :

1. Onglet **Live** : préréglage *ISM 433 MHz*, puis **▶ Démarrer**. Un appui sur la télécommande fait apparaître des traits dans la cascade.
2. Ajuster le gain pour que le signal soit nettement visible, **sans** saturation.
3. Régler la durée sur 3 s, puis **⏺ Enregistrer** en appuyant sur la télécommande pendant l'enregistrement.
4. Onglet **Captures** : ouvrir la capture et tracer un rectangle autour d'une salve.
5. Mode **OOK**, puis **⚙ Analyser**. Les paquets marqués **×N** sont identiques : il s'agit du code de la télécommande. Si l'enveloppe est plate et que la fréquence alterne entre deux valeurs, utiliser le mode **FSK**.

## Guide de l'interface

> Captures d'écran du 11/12/2026 :
> - **réception réelle** : onglets Live et Balayage (bande Wi-Fi de 2,4 GHz) et inventaire (sans la liste des émetteurs, qui situerait le lieu) ;
> - **données anonymisées** : onglet Antennes relais, tiré de vraies recherches dont les identifiants (PCI, TAC, ECI, NCI) sont remplacés, avec des balises 2G synthétiques et une station de test ajoutée pour illustrer la vigie ; les tours de veille sont rejoués à partir de ces recherches ; de vrais identifiants localiseraient le lieu de réception ;
> - **données synthétiques** (18/12/2026) : sections 3G, 5G sous 3 GHz, objets connectés et synchronisation de l'onglet Antennes relais ;
> - **signaux synthétiques** : onglet Captures, avec les démonstrations fournies avec le projet et des trames LoRaWAN, ADS-B (messages de référence), Delta Dore X3D et 4G (réseau de test 001-01) générées par les modulateurs des tests.

**Langue.** Le menu **FR / EN** en haut à droite passe toute l'interface en anglais : libellés, messages du serveur (vigie, détail des trames, analyses), guide Apprendre et réponses de l'assistant. Au premier lancement, la langue suit celle du navigateur ; le choix est ensuite gardé dans le navigateur. Les noms et notes saisis (captures, repères, inventaires) ne sont pas traduits.

**Disposition.** En haut : les cinq onglets et, à droite, le choix de la radio (📻) et son état (« HackRF inactif » ou « bladeRF inactif », « Réception en cours », « Balayage en cours », « Recherche d'antennes relais », « Garde 2G en cours »). À gauche : le panneau de réglages de l'onglet, que l'on peut élargir en faisant glisser son bord ou replier avec **‹**. À droite : les graphiques et les résultats. Le survol d'un graphique affiche la valeur pointée.

### Live : visualisation et écoute en temps réel

![Onglet Live : spectre et cascade de la bande 2,4 GHz (Wi-Fi et Bluetooth)](docs/img/live.webp)

1. **Fréquence.** Un **préréglage** (FM, aviation, ISM 433, ISM 868, LoRa, ADS-B, Zigbee…) règle la fréquence, la largeur et la démodulation, et affiche une recommandation. La fréquence peut aussi être saisie en MHz (validation par **Entrée**), ajustée avec les boutons ±100 kHz / ±1 MHz ou avec la molette sur le spectre (Maj+molette : ±1 MHz).
2. **Échantillonnage** : largeur de bande visible (2 à 20 MHz ; jusqu'à 40 MHz avec le bladeRF). Plus elle est grande, plus les enregistrements sont volumineux.
3. **Gains** : avec le HackRF, valeurs de départ recommandées LNA 16 et VGA 20, sans amplificateur ; avec le bladeRF, un seul gain (départ 30 dB). **Gain auto (10 s)** ajuste le gain pendant l'émission du signal : il diminue en cas de saturation (ou si la crête dépasse −3 dBFS) et remonte en fin de mesure si le signal reste faible.
4. **▶ Démarrer.** Le **spectre** (en haut) indique la puissance par fréquence, le spectre lissé en vert. La **cascade** (en dessous) conserve l'historique, le temps défilant vers le bas. Une station FM apparaît comme une bande large et continue, une télécommande comme un trait bref.
5. **Indicateurs** : **Saturation ADC** doit rester à 0 % (sinon, réduire le gain) ; **Blocs perdus** doit rester à 0 (sinon, l'ordinateur ne suit pas : réduire l'échantillonnage). **Niveau du canal** et **Crête** donnent la puissance du signal écouté.
6. **Écoute** : démodulation **WFM** (radio FM), **NFM** (talkies-walkies, radioamateurs) ou **AM** (aviation). Un **clic** sur le spectre sélectionne le signal (la zone bleue matérialise le canal démodulé) ; un **double-clic** y recentre la radio. Le **squelch** coupe le son sous un seuil.
7. **Enregistrement** (bas du panneau) : nom, antenne et filtre utilisés, durée, puis **⏺ Enregistrer**. Pendant l'enregistrement, **📍 Repère** horodate une action (« bouton monter »…). L'enregistrement (IQ brut : .cs8 avec le HackRF, .cs16 avec le bladeRF) apparaît ensuite dans l'onglet Captures ; une **alerte rouge** signale un enregistrement saturé.

### Balayage : repérage des émissions

![Balayage de 2,38 à 2,5 GHz : canaux Wi-Fi (max-hold en jaune) et historique](docs/img/balayage.webp)

- **Balayage** : choisir une plage (jusqu'à 1–6000 MHz) et une résolution, puis **▶ Balayer**. Le spectre balayé conserve le maximum en jaune (max-hold) ; la cascade et la liste des pics se remplissent. Un clic sur une fréquence la transmet à l'onglet Live.
- **Inventaire** : choisir une plage, un nombre de passes et une note (« nuit », « ANT500 »), puis **📋 Lancer l'inventaire**. Le résultat est un tableau par bande indiquant la **crête** (dBFS), la **marge** au-dessus du bruit, la part **occupée** de la bande et son **activité** (part des passes où elle émet). Les inventaires sont conservés ; la liste **Comparer avec** permet d'en comparer deux (jour / nuit, antenne A / B), et **🗑 Supprimer cet inventaire** efface celui qui est affiché (après confirmation). Les artefacts du balayage (pic au bord d'un pas de 20 MHz, à une position récurrente) sont écartés.

![Inventaire de 1 à 6000 MHz comparé à un autre (colonne Écart)](docs/img/inventaire.webp)

- **Exploration d'une bande** : dans le tableau de l'inventaire, un clic sur une bande (ou **🔍 Explorer**) la balaie seule, finement (points de 2,5 à 100 kHz) et longtemps (15 s à 2 min), pour descendre jusqu'à un émetteur :
  1. une **cascade de la bande** (le temps s'écoule vers le bas) montre qui émet quand ;
  2. le tableau des **émetteurs** donne pour chacun la fréquence, la largeur, la marge au-dessus du bruit, une bande d'**activité dans le temps**, le **rythme** (permanent, salves régulières toutes les N s, salves irrégulières, une seule émission) et un **type probable** déduit de la fréquence et de la largeur (canal PMR446, station FM, voie aviation, capteur 868 MHz, LoRa, X3D, Wi-Fi…). Les deux fréquences d'une FSK, qui émettent aux mêmes instants, ne comptent que pour un émetteur ;
  3. **🎧 Écouter** ouvre le Live réglé sur l'émetteur (largeur adaptée, démodulation WFM, NFM ou AM selon le type, pic central de la radio écarté) ;
  4. **⏺ Capturer et analyser** enregistre l'émetteur (2 s s'il est permanent, sinon le temps de voir au moins deux salves, 20 s au plus), repère ses salves dans la capture et l'ouvre dans l'onglet Captures, la plus forte sélectionnée, avec l'analyse automatique. Pour un profil connu (X3D), la **comparaison des trames** sépare les appareils qui partagent la fréquence : c'est le niveau d'un seul appareil.

  Rythme et activité viennent du balayage, par tranches de 0,1 s : une émission plus courte compte pour une tranche. Un émetteur faible (moins de 14 dB au-dessus du bruit) a un rythme incertain, signalé comme tel. Plusieurs appareils sur la même fréquence n'apparaissent qu'une fois dans le tableau : ils se séparent à l'analyse, par leurs trames.

### Antennes relais : identification des antennes 2G à 5G environnantes

**Recherche.** Cocher les bandes (700, 800, 900, 1800, 2100, 2600 MHz, et 3,5 GHz pour la 5G), indiquer le montage d'antenne utilisé (📡, en haut à droite), puis lancer **▶ Chercher**. L'outil capture chaque bande par tranches de 20 MHz (12 MHz en 5G) pour y détecter les cellules, puis effectue une capture centrée sur chaque porteuse afin de lire ses messages. Le gain s'ajuste automatiquement (VGA du HackRF, gain unique du bladeRF). Une recherche complète dure 2 min 05 à 2 min 20 (dont 25 à 40 s pour la 5G à 3,5 GHz) : les captures sont décodées sur plusieurs cœurs, en priorité basse, pendant que la radio capture les suivantes ; elle est plus longue si le processeur est occupé par d'autres calculs. Les recherches sont enregistrées. Dans le panneau de gauche, les bandes, la note et le bouton **Chercher** viennent en premier ; gains, durée des captures et options de lecture sont rangés sous **Réglages avancés** ; deux de ces options, cochées par défaut, ajoutent la lecture des porteuses 3G et la mesure de la voie montante 4G.

**Vue d'ensemble.** En tête des résultats, la carte 🪪 **Vue d'ensemble** réunit toutes les cellules, 2G, 3G, 4G, 5G (y compris sous 3 GHz) et NB-IoT, dans un même tableau : opérateur, identifiant radio (BSIC ou PCI), zone (LAC ou TAC), identité de la cellule, RSB, écart d'horloge, charge (4G) et verdict de la vigie. Les sections suivantes en donnent le détail, par génération : balises 2G, 3G, tableau 4G, 5G, puis objets connectés et synchronisation. Les sections ajoutées après la 4G (3G, 5G sous 3 GHz, objets connectés, synchronisation) et le tableau 4G sont repliés par défaut ; leur état est gardé d'un rafraîchissement à l'autre. Les cartes par opérateur comptent aussi sa 3G, sa 5G sous 3 GHz et son NB-IoT.

**Stations de base.** La carte 🗼 **Stations de base 4G** regroupe les cellules 4G par station (eNB, tiré de l'identité de cellule : ECI = station × 256 + secteur) et par opérateur : bandes portées, cellules reçues (fréquence, secteur, PCI, RSB, charge), meilleur RSB, et nombre de recherches plus anciennes (parmi les 300 précédentes, celles qui ont exploré une de ses bandes) où la station a déjà été vue. Une station porte souvent plusieurs bandes et trois secteurs. Idée reprise de NetMonster ; les numéros de station restent dans l'interface et ne sont jamais transmis à l'assistant. Le regroupement ne se fait qu'en 4G, où la norme découpe l'identité de cellule de façon fixe : en 5G, la part de l'identité (NCI) réservée à la station (22 à 32 bits) est choisie par chaque opérateur et n'est pas diffusée ; en 3G, l'identité donne le contrôleur (RNC), qui pilote de nombreux sites ; en 2G, elle n'a pas de structure normalisée.

![Vigie, cartes par opérateur et vue d'ensemble d'une recherche (données anonymisées : une station de test 001-01 y est signalée)](docs/img/cells-overview.webp)

**Opérateurs et porteuses annoncées.** Les cartes en tête des résultats résument chaque opérateur (cellules, porteuses, PLMN) ; un clic sur une carte, ou le menu **Opérateur**, filtre l'ensemble de la page. La section « 📣 Ce que le réseau annonce » liste les porteuses 4G déclarées par chaque opérateur (✓ reçue, ✗ non trouvée) et indique s'il annonce la 5G, la 3G ou la 2G. Avec l'option « Chercher ensuite les porteuses annoncées » (activée par défaut), chaque porteuse annoncée mais non trouvée fait l'objet d'une nouvelle capture d'une seconde, avec une détection plus sensible. Une porteuse toujours absente n'est généralement pas émise localement : un opérateur annonce souvent la même liste sur toute une région.

![Ce que le réseau annonce : porteuses déclarées par opérateur (✓ reçue, ✗ non trouvée)](docs/img/cells-annonce.webp)

**Détail 2G.** Dans les bandes 900 et 1800 MHz, les **balises GSM** (2G) sont repérées puis lues sur une capture de 2 s : synchronisation (BSIC, numéro de trame), messages système SI1 à SI4 (**opérateur**, zone **LAC**, identité de cellule, voisines, paramètres de resélection, restrictions d'accès), **SI2quater** (porteuses 4G et 3G vers lesquelles la balise renvoie les téléphones, avec leurs priorités : colonne « Retour 4G »), indicateurs GPRS du SI3, et appels de recherche (comptés). Le **CBCH** (diffusion cellulaire) annoncé dans le SI4 est lu quand il est sur la porteuse de balise : nom de zone, alertes publiques.

![Balises 2G : opérateur, LAC, cellule, BSIC, resélection et paging (balises synthétiques)](docs/img/cells-2g.webp)

**Détail 4G.** Le tableau 4G est trié par fréquence ; le bouton 🔍 affiche le détail d'une cellule (messages décodés, horloge de l'émetteur, sous-porteuse centrale, signature logicielle, charge, paging). L'horloge y est aussi suivie **au fil des recherches** : un petit graphique reprend l'écart mesuré pour la même cellule (même fréquence, même groupe de PCI) à chaque recherche enregistrée, avec la bande de tolérance de ±0,05 ppm, et dit si l'écart est stable ou s'il change d'une fois à l'autre (signe d'une mesure peu fiable). Une cellule dont le SIB1 n'a jamais été lu a aussi son 🔍 dès qu'elle a été mesurée deux fois. Informations lues pour chaque cellule (diffusées par l'antenne à tous les téléphones) :
- **synchronisation** (PSS/SSS) : identifiant physique **PCI** ;
- **MIB** : largeur de la porteuse (1,4 à 20 MHz), nombre d'antennes (1, 2 ou 4) ;
- **SIB1** : **opérateur** (**PLMN** = **MCC**, indicatif du pays, + **MNC**, numéro du réseau, par exemple 208-15 ; une antenne partagée en annonce plusieurs), zone **TAC**, identité de la cellule (**ECI** = numéro de station × 256 + numéro de secteur), bande ;
- **autres SIB** (option « Lire aussi les autres SIB », activée par défaut), avec pycrate : SIB2 (puissance d'émission, **5G NSA**, restrictions d'accès), SIB3 et SIB5 (priorités, **autres porteuses** de l'opérateur), SIB4 (nombre de cellules voisines, sans leurs identifiants), SIB6 et SIB7 (**3G** et **2G** encore annoncées), SIB24 (**5G autonome**), SIB10 à 12 (**alertes** FR-Alert / ETWS), SIB16 (**heure du réseau**, comparée à celle du PC). Sans pycrate : liste des SIB et octets bruts ;
- **appels de recherche** (paging) : comptés, jamais identifiés ;
- **LTE-M** : annoncé dans le MIB (SIB1 dédié aux objets connectés) ;
- **voie montante** (téléphones → station) : énergie seulement, sur 0,4 s, par blocs de 180 kHz × 1 ms : part des blocs de données occupés, contrôle aux bords (PUCCH), salves d'accès (PRACH). Vue d'ici, un téléphone proche de l'antenne domine ;
- **charge** : part des blocs de ressources (RB) du canal de données qui portent du signal, sur 200 ms, avec la pointe et la taille moyenne de la zone de contrôle (CFI). Mesurée sur l'énergie seulement, sans rien décoder ni distinguer aucun téléphone, quand une capture contient toute la porteuse. Les cellules voisines du même opérateur, sur la même fréquence, ajoutent leur énergie : la valeur est un majorant, marqué « ≤ » quand le signal est faible (RSB < 6 dB).

![Tableau 4G détaillé : PCI, antennes, opérateur, TAC, station, signal, charge, SIB lus (données anonymisées)](docs/img/cells-4g.webp)

**Détail 5G** (3,5 GHz, n78 ; toute la bande est capturée par tranches de 12 MHz) :
- **blocs de synchronisation** (SSB) : identifiant physique **PCI**, faisceaux émis, période, et **horloge** de la station ;
- **MIB** : numéro de trame, cellule interdite ou non ;
- **SIB1** : **opérateur** (PLMN), zone **TAC**, identité de la cellule (**NCI**), étendue de la porteuse, trame TDD, puissance des SSB, seuil d'accès, SIB annoncés. Ses répétitions sont additionnées, ce qui le rend lisible même sous le bruit ;
- **SIB2 à 5** : priorités de resélection, autres porteuses 5G, porteuses 4G annoncées ;
- **activité** : **charge** (en vue partielle : seule la largeur captée, environ 17 MHz, est vue) et **appels de recherche** (comptés, jamais identifiés ; en 5G NSA, les téléphones sont appelés par la 4G, seuls ceux en 5G autonome le sont ici).

La lecture est détaillée dans [Méthodes de mesure](#méthodes-de-mesure).

Si le SIB1 reste illisible, l'opérateur est déduit du bloc de fréquences que l'Arcep lui a attribué (SFR 3490–3570, Bouygues Telecom 3570–3640, Free 3640–3710, Orange 3710–3800 MHz). Quand plusieurs cellules synchronisées se superposent sans qu'aucune ne domine, seule la présence du signal est indiquée. Le balayage de puissance (« blocs occupés ») est affiché à titre indicatif : la nuit, une cellule peu chargée n'y apparaît pas forcément alors que ses SSB restent lisibles.

![Section 5G : SIB1, SIB2 à 5, activité et horloge de chaque cellule (données anonymisées)](docs/img/cells-5g.webp)

**5G sous 3 GHz.** Dans les captures des bandes 4G (700 à 2600 MHz), les SSB à 15 kHz (cas A, 4 faisceaux au plus) sont cherchés sur la grille de synchronisation (GSCN) de chaque bande : 5G partagée avec une porteuse 4G (**DSS**) ou porteuse 5G à part entière. PCI, faisceaux, MIB et horloge ; le SIB1 de ces cellules n'est pas lu. L'opérateur est, par ordre de fiabilité : celui dont les cellules 5G à 3,5 GHz listent cette porteuse (SIB4) ; celui de la porteuse 4G qui la contient (DSS) ; celui qui annonce à cet endroit une porteuse 4G (SIB5) qu'on ne reçoit pas, sans doute passée en 5G.

**3G (UMTS).** Chaque porteuse 3G annoncée par la 4G (SIB6) est captée 0,8 s : synchronisation (P-SCH), code d'embrouillage (les 512 essayés sur le pilote CPICH), puis canal de diffusion (BCH, code convolutif, CRC) : MIB (opérateur), SIB3 (identité de cellule : n° du contrôleur RNC et n° de cellule ; accès), SIB19 (priorités vers la 4G). Une porteuse annoncée mais muette a en général été rendue à la 4G.

**Objets connectés.** Les porteuses **NB-IoT** (180 kHz) sont cherchées dans les bandes 700, 800 et 900 MHz (synchronisation NPSS, identifiant de cellule par le NSSS) et situées par rapport à la 4G : dans une porteuse, dans sa bande de garde, ou seules.

**Synchronisation entre stations.** La carte ⏱️ suit, recherche après recherche, la part des paires de cellules alignées : instant de trame en 4G (par opérateur), début de demi-trame des SSB en 5G TDD. Un réseau calé sur le GPS reste aligné à quelques dizaines de µs.

![3G, 5G sous 3 GHz, objets connectés et synchronisation entre stations (données synthétiques)](docs/img/cells-3g-iot.webp)

**Horloge de la radio.** Les stations de base sont synchronisées par GPS : leur écart de fréquence apparent mesure l'**erreur d'horloge de la radio** (en ppm) et sa dérive au cours de la recherche (indicateur en tête des résultats). Cette valeur est enregistrée comme **calibration**, une par radio (`captures/calibration.json` pour le HackRF, `captures/calibration-bladerf.json` pour le bladeRF) ; l'onglet Live l'utilise pour corriger l'accord (option « Corriger l'horloge de la radio ») et l'analyse LTE des captures en tient compte. Le même décodeur 4G est utilisé dans l'analyse des captures (mode **LTE / 4G**, ou **Auto** dans une bande 4G).

**Comparaison de deux recherches.** La liste **Comparer avec** (panneau de gauche) compare la recherche affichée à une autre, bande par bande : écart moyen de RSB, cellules vues d'un seul côté, SIB1 lus de part et d'autre, et détail par cellule. Elle sert à comparer deux antennes ou deux emplacements.

![Comparaison de deux recherches, bande par bande](docs/img/cells-compare.webp)

**Vigie.** La **vigie** (🛡️, en tête des résultats) examine chaque recherche afin de relever les indices de fausse antenne relais ; chaque indice est expliqué et classé fort, moyen, faible ou informatif (deux indices moyens équivalent à un indice fort). Quand les indices sont moyens ou forts, elle indique un **profil probable** : **IMSI catcher** (relève l'identité des téléphones), **SMS blaster** (envoie un SMS à tous les téléphones proches), les deux, ou type indéterminé. Dans le tableau, 🛡️ signale les cellules concernées, 👯 un PCI en double et 👻 un fantôme du récepteur (artefact de la radio, écarté). Une alerte récente de la garde 2G (moyenne ou forte, dans les dernières 24 h) y est rappelée en rouge ; un clic ouvre ses événements. Certains contrôles s'appuient sur les recherches précédentes, d'autres non ; le détail figure dans la section [Fausses antennes (IMSI catcher, SMS blaster) : ce qui est détecté, ce qui ne l'est pas](#fausses-antennes-imsi-catcher-sms-blaster--ce-qui-est-détecté-ce-qui-ne-lest-pas).

**Veille.** La **veille** (carte 🛡️ Veille du panneau de gauche) relance la recherche toutes les 5 minutes à 1 heure. Elle n'utilise jamais la radio pendant une session Live ou un balayage : le tour est reporté, ou interrompu si une session Live démarre. Chaque tour est enregistré dans `captures/cells/` (environ 0,2 Mo) ; la veille fonctionne tant que le serveur est actif. Le journal et la carte 📋 **Ce qui a changé** sont regroupés sous les résultats de la recherche, dans une section repliée dont le titre résume la veille (nombre de tours, alertes).

**Garde 2G.** La **garde 2G** (carte 📡 Garde 2G du panneau de gauche) surveille les balises GSM en continu, toutes les 10 secondes à 1 minute : 0,25 s de capture par tranche de 20 MHz des bandes 900 et 1800, et recherche des balises (calcul léger). Elle vise les fausses stations **de passage**, comme un SMS blaster dans un véhicule, que la veille peut manquer entre deux tours. Une balise **nouvelle** (absente des recherches enregistrées et de ce que la garde a déjà vu longtemps) et assez forte (12 dB), vue deux fois de suite, est **lue en détail** : quelques secondes sur la balise (messages système, blocs de contrôle), puis 2 s sur sa voie montante et sur celle d'une balise connue, pour compter les salves des téléphones. La vigie la juge et en tire un profil. Quand la balise disparaît, la garde résume son **passage** (durée, niveau qui monte puis redescend). Une alerte part dès un signe moyen ou fort. La garde cède la radio dès que l'utilisateur lance le Live, un balayage, une recherche ou une exploration, et pendant chaque tour de veille ; elle reprend seule quand la radio est libre. Pour qu'une fausse station déjà présente au démarrage ne soit pas apprise comme « connue », mieux vaut avoir fait une recherche avant. Journal : `captures/garde/`. Le tableau des balises vues et les événements sont regroupés sous les résultats, dans la section repliée 📡 **Garde 2G**.

**Journal de la veille.** Il s'ouvre sur deux graphiques : nombre de cellules à chaque tour (avec les tours où la vigie a relevé des indices), puis charge 4G moyenne de chaque opérateur (détail par cellule au survol). Il consigne à chaque tour le verdict, les indices et le nombre de cellules apparues ou disparues (liste au survol ; un clic ouvre la recherche correspondante) ; une alerte, accompagnée d'une notification du navigateur si celle-ci est autorisée, est émise dès un indice moyen ou fort. Le bouton 🗑 d'une ligne retire ce tour du journal, et **Vider le journal** les retire tous. Si la case « supprimer aussi les recherches de ces tours » est cochée, les recherches faites par la veille sont aussi supprimées ; jamais celles lancées à la main. Le résumé « Ce qui a changé » est calculé sur ces recherches.

![Journal de la veille : cellules et verdicts de la vigie à chaque tour, charge 4G par opérateur (données anonymisées)](docs/img/veille-journal.webp)

**Ce qui a changé.** La carte 📋 **Ce qui a changé** résume une période (1 h, 6 h, 24 h ou 7 jours) par rapport à la précédente, à partir de toutes les recherches enregistrées : cellules 2G, 4G et 5G nouvelles et régulières, disparues, ou intermittentes (pour chacune, le nombre de recherches où elle a été vue sur celles qui exploraient sa bande : une cellule lointaine vue une fois sur trois n'est pas « nouvelle »), signes de la vigie (persistants ou isolés), **stations de base 4G** nouvelles ou disparues (même règle : régulières sur la période et jamais vues avant, alors que leurs bandes étaient explorées) et charge 4G moyenne par opérateur.

![Ce qui a changé : cellules intermittentes, signes de la vigie et charge (données anonymisées)](docs/img/veille.webp)

> ⚠️ Le TAC et l'ECI (en 2G : le LAC et l'identité de cellule ; en 3G : le RNC et le C-ID ; en 5G : le TAC et le NCI) permettent de localiser précisément les antennes sur les cartes publiques, et donc approximativement le lieu de réception : ces résultats ne doivent pas être publiés. Pour la même raison, l'assistant Claude ne reçoit ni le PCI, ni le TAC, ni l'ECI.

### Captures et analyse : étude d'un enregistrement

**1. Ouverture d'une capture.** La liste de gauche présente toutes les captures, avec une recherche par nom, note ou fréquence ; les cases à cocher permettent des suppressions groupées. Le bouton **Importer** accepte les fichiers du PortaPack (.C16/.C8 + .TXT), de RTL-SDR (.cu8), de GNU Radio (.cf32) et les fichiers 16 bits (.cs16, comme ceux du bladeRF).

![Capture ouverte : liste, en-tête, réglages et spectrogramme](docs/img/captures.webp)

![Spectrogramme d'une capture avec une sélection sur une salve](docs/img/captures-selection.webp)

**2. Spectrogramme.** La fréquence est en abscisse et le temps s'écoule vers le bas. L'en-tête présente le nom (modifiable), les caractéristiques et des indicateurs (niveau, bruit, pic, saturation), les champs Antenne et Filtre, ainsi que les notes. Un **rectangle tracé** à la souris autour d'un signal définit la sélection (cadre pointillé), qui permet de **🔍 Zoomer sur la sélection**, de revenir à la **Vue complète** ou de **✂ Garder cette portion** (création d'une nouvelle capture découpée, sans modification de l'original). **Taille FFT**, **Moyenne / Crête** et **Contraste** règlent l'affichage. Le spectre inférieur présente la moyenne (bleu) et le maximum (jaune), la bande sélectionnée étant surlignée.

**3. Analyse.** Dans la carte **Sélection**, le mode **Auto** suivi de **⚙ Analyser** essaie successivement ADS-B, Zigbee, LoRa, TETRA et LTE lorsque la bande s'y prête, puis choisit OOK ou FSK d'après la fréquence instantanée. Une analyse longue s'interrompt avec **⏹ Arrêter**, et lancer une nouvelle analyse arrête la précédente. Sur un signal très haché (bruit, Wi-Fi), la recherche d'impulsions s'arrête aux 300 000 premières transitions et l'indique. Il est également possible d'imposer un mode, de régler le seuil, d'**écouter** la sélection démodulée (🔊) ou de l'**exporter** (.cs8, en 8 bits même pour une capture du bladeRF, ou PortaPack).

![Analyse OOK d'une salve de télécommande : résumé, enveloppe, fréquence instantanée](docs/img/analyse-ook.webp)

![Analyse FSK du même code : la fréquence alterne entre deux valeurs](docs/img/analyse-fsk.webp)

Les résultats comprennent :
- un **résumé** : modulation retenue, débit, durées d'impulsion et explication (ici PWM, courante sur les télécommandes 433 MHz) ;
- l'**enveloppe** (amplitude) et la **fréquence instantanée** : en OOK, l'enveloppe alterne entre présence et absence de signal ; en FSK, la fréquence alterne entre deux valeurs ;
- la **constellation I/Q** et le **spectre du canal extrait** ;
- les **paquets décodés**, en PWM et en NRZ, en hexadécimal et en bits. **×5** indique 5 répétitions identiques, soit le code de la télécommande.

En mode **LTE / 4G**, une capture d'antenne relais est lue jusqu'au SIB1 (opérateur, zone, identité), avec le même décodeur que l'onglet Antennes relais et la correction d'horloge de la radio qui l'a enregistrée.

![Mode LTE / 4G sur une capture : cellule de test 001-01 lue jusqu'au SIB1](docs/img/analyse-lte.webp)

En mode **TETRA**, les relais de radio professionnelle numérique (en général entre 380 et 470 MHz) sont lus dans ce qu'ils diffusent en clair à tous les terminaux :
- **identité**, dans le bloc de synchronisation : indicatif de pays, numéro de réseau, code de couleur (qui distingue les relais voisins d'un même réseau) ;
- **usage de chaque créneau** (contrôle, trafic, libre), dans l'AACH de chaque salve (code de Reed-Muller (30,14)), avec ses changements au cours de la capture : on voit si le relais est au repos, porte une communication ou ne fait que de la signalisation ;
- **messages de diffusion SYSINFO** du canal de contrôle (comme les SIB en 4G) : **chiffrement de l'interface radio proposé ou non**, **services annoncés** (voix, données), zone de localisation et porteuse principale ;
- **ce qui n'est jamais lu** : les communications, et les PDU adressées à un terminal (signalisation point à point, messages courts), seulement comptées par type et selon leur mode de chiffrement (deux bits de l'en-tête, situés avant l'adresse), sans en ouvrir le contenu ni le destinataire ; la part chiffrée s'affiche ainsi, les messages de diffusion restant toujours en clair.

Le décodeur démodule la π/4-DQPSK à 18 000 symboles/s, puis désembrouille, désentrelace et passe le code convolutif (Viterbi) avant de vérifier le CRC. L'assistant reçoit le pays, l'usage des créneaux, les services et la sécurité, mais ni le numéro de réseau, ni le code de couleur, ni la zone de localisation : pour un réseau local (ville, transports), ils situeraient le lieu de réception.

**4. Détail champ par champ.** Pour les trames LoRa / LoRaWAN, Zigbee, ADS-B et Delta Dore, le bouton 🔍 affiche le décodage détaillé : une bande d'octets colorée selon le niveau de certitude (**norme**, **déduit**, **hypothèse**, **inconnu**, **chiffré**), suivie d'un tableau (position, octets bruts, champ, valeur, explication). Le survol de la bande surligne la ligne correspondante. En Delta Dore X3D, la commande de la télécommande est lue (**monter**, **stop**, **descendre**) ; les octets qui la suivent changent à chaque appui et signent la trame : on peut la lire, pas la refaire. La commande envoyée par la box Tydom reste illisible.

![Trame LoRaWAN (synthétique) détaillée champ par champ](docs/img/lora-detail.webp)

![Démo Zigbee : trames 802.15.4 décodées, une trame détaillée](docs/img/zigbee.webp)

En Zigbee, le tableau indique le canal, le FCS (✓ = trame intacte), le type, le PAN et les adresses ; 🔒 signale une charge chiffrée. Si la clé du réseau est renseignée dans `.env` (voir [Déchiffrement d'un réseau Zigbee](#déchiffrement-dun-réseau-zigbee)), la trame est déchiffrée (🔓). La capture doit être réalisée à 8 MHz ou plus ; sans sélection, tous les canaux de la bande sont analysés.

En ADS-B, chaque avion occupe une ligne : adresse OACI, indicatif, squawk, altitude, vitesse, route, vitesse verticale, position, nombre de messages et signal ; une carte trace les positions des avions qui en ont émis au moins deux.

![ADS-B : avions identifiés (messages de référence), indicatif, altitude, vitesse, position](docs/img/adsb.webp)

**5. Repères : corrélation entre actions et trames.**

![Repères en bandes bleues sur le spectrogramme et dans la carte Repères (trames X3D synthétiques)](docs/img/reperes.webp)

Une sélection tracée sur la durée d'une action renseigne le **début** et la **fin** du repère dans la carte **Repères** ; il reste à décrire l'action (« appli Tydom : monter ») et à valider par **Ajouter** ou **Entrée**. Un repère sans fin correspond à un instant précis. Les repères apparaissent en bandes bleues sur le spectrogramme ; un clic dans la liste resélectionne la plage. Ils peuvent aussi être posés pendant l'enregistrement (📍 dans l'onglet Live) et modifiés a posteriori ; ils sont transmis à l'assistant.

**6. Comparaison de paquets.**

![Comparaison de trames Delta Dore X3D (synthétiques) : émetteurs, compteur, CRC, octets variables et repères](docs/img/comparaison-paquets.webp)

Choisir un **protocole** (profil **Delta Dore X3D** prédéfini, ou **Personnalisé** : fréquence, débit, mot de synchronisation, longueur), puis **🧩 Comparer**. Les trames sont alignées et regroupées par émetteur et par type (pastilles de couleur) ; les octets variables sont surlignés, le **CRC** est vérifié (✓ / ✗) et le **compteur** décodé. Les erreurs de réception sont corrigées par vote entre répétitions (« ×5 »). Les trames comprises dans un repère portent le nom de l'action. Une chronologie présente une ligne par salve ; en mode personnalisé, le CRC est localisé automatiquement.

**7. Assistant Claude** (bas de page, si une clé API est configurée) : il répond, dans la langue de l'interface, aux questions portant sur la capture ouverte. Il dispose du spectrogramme, de la sélection et de la dernière analyse, et peut lancer lui-même des analyses ; « Afficher dans l'outil » reproduit son analyse dans l'interface.

### Apprendre

![Onglet Apprendre](docs/img/apprendre.webp)

Guide pédagogique en français ou en anglais selon la langue de l'interface, en 15 sections : échantillons I/Q, gains, lecture d'un spectre et d'une cascade, modulations, travaux pratiques (télécommande 433 MHz, protocole Delta Dore X3D, avions ADS-B, antennes relais de la 2G à la 5G et objets connectés), fausses antennes relais (tableau des indices et de ce qu'ils trahissent), utilisation du PortaPack sur le terrain, pièges de mesure, inventaire, cadre légal, glossaire. Un sommaire mène à chaque section ; les sections se replient (leur état est gardé dans le navigateur), et les explications les plus techniques sont repliées sous « En détail ». Deux schémas illustrent la chaîne de réception et la grille d'une porteuse 4G. Au survol, un sigle souligné en pointillés affiche sa définition ; un clic ouvre le glossaire.

## Fausses antennes (IMSI catcher, SMS blaster) : ce qui est détecté, ce qui ne l'est pas

Une fausse antenne relais se présente comme une antenne d'opérateur, plus puissante que les antennes réelles, afin que les téléphones s'y connectent. Deux usages sont connus :

- **IMSI catcher** : relever l'identité permanente des téléphones proches (IMSI), les suivre, parfois les faire basculer en 2G, faiblement chiffrée, pour les écouter. En 4G, 5G ou 2G ; il peut rester longtemps au même endroit et cherche à passer inaperçu.
- **SMS blaster** : station 2G (en 2G, le téléphone ne vérifie pas le réseau) qui attire tous les téléphones d'un quartier, leur envoie un SMS, souvent d'hameçonnage, puis les relâche. Souvent dans un véhicule, donc quelques minutes au même endroit ; il brouille souvent la 4G pour pousser les téléphones vers la 2G.

La vigie de l'onglet Antennes relais fonctionne uniquement en **réception** : elle analyse ce que les antennes diffusent à tous. La plupart des indices valent pour les deux. Les tableaux ci-dessous indiquent, pour chaque scénario, le contrôle qui le révèle, le niveau de l'indice et les conditions requises. Deux indices moyens équivalent à un indice fort. **Aucun indice ne constitue une preuve** : une nouvelle antenne légitime, des travaux ou une cellule éloignée peuvent en produire.

« Référence » : les recherches antérieures (60 au maximum) ; « même recherche » : les autres cellules reçues simultanément. Les contrôles sans référence sont actifs dès la première recherche.

Plusieurs contrôles reprennent ceux d'outils côté téléphone, limités à ce que les antennes diffusent : [Rayhunter](https://github.com/EFForg/rayhunter) (EFF) pour la rétrogradation par priorité et le SIB1 incomplet, [SnoopSnitch](https://github.com/srlabs/snoopsnitch) (SRLabs) pour les balises GSM (codes A1, A2, A4, K1, K2, T1, R1, R2 de son score). Au survol d'un indice marqué ⓘ : la règle, sa version, son origine et ses fausses alertes connues.

### Profil probable : IMSI catcher ou SMS blaster

Dès que la vigie relève des indices moyens ou forts, elle donne un profil probable, d'après les seuls indices qui distinguent les deux usages :

| Profil | Indices qui y conduisent |
|---|---|
| **SMS blaster** | balise 2G dont les blocs de contrôle attribuent un canal à un téléphone à la chaîne (inscriptions, puis SMS), surtout sans appel de recherche ; brouillage de la 4G, s'il s'accompagne d'une balise 2G suspecte ; zone (LAC) qui change sans cesse sur la même station ; balise de passage dont le niveau monte puis redescend (émetteur qui se déplace) |
| **IMSI catcher** | indice moyen ou fort sur une cellule 4G ou 5G (les SMS blasters connus n'émettent qu'en 2G) ; les indices du seul matériel (horloge, raie centrale, réglages d'exemple, désynchronisation) comptent à moitié : un seul ne suffit pas ; appels de recherche par IMSI ; réenregistrement périodique très fréquent (T3212), pour revoir souvent les téléphones ; cellule 4G ou 5G désynchronisée |
| Les deux | indices des deux colonnes |
| Type indéterminé | seulement des indices communs (balise 2G nouvelle, zone isolée, horloge, PLMN…) |

Le profil est une piste, pas un verdict : seuls quelques indices distinguent les deux usages, et les seuils des inscriptions à la chaîne n'ont pas pu être calibrés sur un vrai SMS blaster. Il apparaît aussi dans le journal de la veille et dans ses alertes. La vigie ne lit que le **type** des messages de contrôle : ni identité, ni contenu des SMS (envoyés sur un canal dédié, jamais décodé).

### Scénarios détectés

| Scénario | Indice | Niveau | Conditions |
|---|---|---|---|
| Station logicielle (srsRAN, OpenAirInterface) **laissée par défaut** | PLMN de test 001-01 ; réglages SIB2/SIB3 identiques à l'exemple fourni avec le logiciel ; puissance de référence annoncée ≤ 5 dBm | fort ; fort à partir de 70 % des réglages, moyen dès 50 % ; moyen | sans référence ; SIB2 lu |
| Station logicielle **sans GPS** (oscillateur ordinaire), même avec un vrai PLMN | horloge décalée par rapport à toutes les autres cellules (au-delà de 0,1 ppm, contre ±0,05 ppm pour une station de base), confirmée par une 2e capture décalée (les deux mesures à 0,03 ppm près, ou 10 % de l'écart) | fort (moyen sans contre-vérification ou si les deux mesures s'écartent) ; faible si le signal est sous 3 dB (mesure trop imprécise) ; un niveau de moins si la même cellule a donné des écarts très différents (plus de 0,3 ppm) dans les recherches précédentes | sans référence ; MIB lu ; plusieurs cellules dans la recherche pour mesurer la dérive de la radio |
| Radio logicielle qui laisse **fuir son oscillateur** | raie sur la sous-porteuse centrale, que la norme laisse vide (> +8 dB au-dessus du bruit) | fort si vue dans 2 captures, sinon moyen | sans référence ; porteuse entière dans une capture et loin de son centre |
| Matériel à **une seule antenne** d'émission | 1 port d'antenne quand toutes les cellules de l'opérateur en ont 2 ou 4 ; largeur plus étroite que les siennes | moyen ; faible | au moins 3 cellules de l'opérateur (référence ou même recherche) |
| Fausse antenne **non reliée au réseau de l'opérateur** (cas général) | aucun appel de recherche (paging) en ≈ 1 s, alors que les autres cellules du même opérateur (à défaut, toutes) en diffusent assez pour que ce silence soit improbable par hasard : au moins 3 appels attendus (moins de 5 % de chances de n'en voir aucun), 4,6 pour un indice moyen (moins de 1 %). Chaque opérateur règle ses occasions d'appel : une cellule peu appelée n'est pas comparée à un opérateur très appelé | moyen (≥ 4,6 attendus) ou faible (≥ 3) ; un niveau de moins si la même cellule diffusait des appels dans au moins 2 recherches précédentes | sans référence ; SIB2 lu ; cellule reçue à ≥ 5 dB ; au moins 2 autres cellules avec paging |
| Appels de recherche **par IMSI** | appels par identité permanente, rares sur un vrai réseau | faible (moyen à partir de 3) | sans référence ; paging lu |
| **Nouvelle zone** pour forcer le réenregistrement (presque toujours nécessaire pour obtenir l'IMSI) | TAC jamais vu pour l'opérateur ; TAC qu'aucune autre cellule de l'opérateur de la même recherche ne partage | moyen si la cellule est reçue fort (≥ 10 dB), sinon faible | au moins 3 cellules de l'opérateur |
| **Copie d'une vraie cellule** (même PCI, même fréquence) | second émetteur de même PCI à un autre instant de trame (👯) | fort (écart ≤ 6 dB), moyen jusqu'à −20 dB ; faible si la cellule a été vue dans plusieurs captures et le second émetteur dans une seule | sans référence ; la cellule d'origine doit être reçue ; trames décalées de plus de 62 µs |
| Copie de l'**identité de cellule** (ECI) avec un autre PCI | même ECI déjà vu avec un autre PCI sur la porteuse ; ECI changé pour une fréquence et un PCI connus | moyen | référence ou même recherche |
| Fausse antenne qui **s'impose en priorité** | priorité de resélection différente de celle que les autres cellules annoncent pour cette porteuse ; seuil d'accès bien plus bas ; configuration minimale (peu de types de SIB) ; signature SIB2 différente de l'opérateur | moyen ; faible ; faible ; faible | au moins 3 cellules de l'opérateur |
| Émission sur la **fréquence d'un autre opérateur** ou sur une porteuse inconnue | opérateur sur une porteuse jusqu'ici à un autre ; porteuse jamais vue ni annoncée (SIB5) | fort ; moyen si reçue fort, sinon faible | référence (bande explorée au moins 2 fois) |
| Cellule **nouvelle et forte** | jamais vue dans les recherches précédentes ; signal bien plus fort que la meilleure cellule de l'opérateur dans la bande | faible | référence (au moins 2 recherches) |
| **Station de base inventée** | cellule nouvelle dont la station (eNB) n'a jamais été vue pour l'opérateur (une nouvelle bande sur une station connue n'est pas signalée) | moyen si reçue fort, sinon faible | référence ; au moins 3 stations de l'opérateur déjà connues |
| **Rétrogradation annoncée** vers la 2G ou la 3G | voisines 2G (SIB7) ou 3G (SIB6) en priorité de resélection plus haute que la meilleure priorité 4G de la cellule (SIB3, SIB5) ; priorité 4G illisible ; annoncées en dessous de la 4G | fort ; moyen ; info | sans référence ; SIB3 ou SIB5 lus pour comparer |
| Station montée **à la hâte** | SIB1 qui ne programme qu'un message SI (pas de SIB3/SIB5 de resélection) | faible | sans référence ; SIB1 lu |
| PLMN **inconnu** ou **étranger** | réseau français inconnu ; pays étranger (normal seulement près d'une frontière) | moyen | sans référence ; SIB1 lu |
| **Fausse station 2G** (GSM) | balise GSM nouvelle ; horloge de la balise décalée (> 0,5 ppm) | moyen (forte) ou faible ; moyen, fort au-delà de 1 ppm si la capture de décodage (autre centre) retrouve l'écart, faible sinon | balise : référence d'au moins 2 recherches avec les bandes 900/1800 ; horloge : sans référence |
| **Station 5G logicielle sans GPS** | horloge de la cellule décalée par rapport à la dérive de la radio mesurée en 4G (ou, sans 4G, à la médiane des cellules 5G) : au-delà de 0,2 ppm, seuil élargi pour tenir compte de la précision de la mesure sur les seuls SSB | fort si retrouvée sur une 2e capture, sinon moyen | sans référence ; MIB lu ; cellules 4G dans la recherche, ou au moins 3 cellules 5G |
| **Fausse station 5G** comparée à la référence | cellule (fréquence et PCI) jamais vue ; zone (TAC) jamais vue pour l'opérateur ; identité (NCI) changée pour une fréquence et un PCI connus ; SIB2 changé (priorité, seuil d'accès) ; SIB1 sans autre SIB, ou SIB5 sans porteuse 4G, quand les autres cellules 5G de l'opérateur en annoncent | moyen si reçue fort, sinon faible ; idem ; moyen ; faible ; faible | référence d'au moins 2 recherches avec la 5G (cellule nouvelle) ; SIB1 ou SIB2 à 5 lus |
| **Fausse station 2G** (contenu des balises GSM) | PLMN de test (MCC 001 ou 999, réglages par défaut d'OpenBTS / Osmocom) ; PLMN inconnu ou étranger ; zone LAC qu'aucune autre balise de l'opérateur ne partage ; liste de voisines vide et déclarée complète ; décalage de resélection au-delà de 40 dB, ou de 20 à 40 dB quand les autres balises restent à 10 dB ou moins (40 dB est courant sur les vrais réseaux) ; appels par IMSI ; aucun appel de recherche alors qu'une autre balise en diffuse | fort ; moyen ; moyen (forte) ou faible ; moyen ; moyen (faible avec une seule balise de comparaison) ; faible (moyen à partir de 3) ; moyen | sans référence ; messages système lus ; LAC : au moins 2 autres balises de l'opérateur |
| **Fausse station 2G** (réglages et voisinage) | réenregistrement périodique (T3212) sous 30 min, ou sous 1 h ; aucune des balises qu'elle annonce comme voisines ne l'annonce en retour ; plus de 80 groupes d'appel quand les autres balises de l'opérateur en ont 80 au plus ; même identité de cellule (zone et numéro) qu'une balise plus forte sur un autre canal (info si 15 dB plus bas : image du récepteur), ou que celle vue sur un autre canal dans les recherches précédentes | moyen, faible ; moyen (forte) ou faible ; faible ; moyen ; moyen | sans référence (SI3 lu) ; voisines : au moins 2 balises annoncées et lues ; groupes : 2 autres balises de l'opérateur ; identité : même recherche, ou référence avec les bandes 900/1800 |
| **Fausse station 5G** (SIB1 et fréquence) | PLMN de test (MCC 001 ou 999, réglages par défaut de srsRAN / OpenAirInterface) ; opérateur annoncé différent du titulaire du bloc de fréquences ; PLMN inconnu ou étranger ; porteuse qui déborde du bloc de l'opérateur ; SSB hors des blocs attribués | fort ; fort ; moyen ; moyen ; moyen (MIB lu) ou faible | sans référence ; SIB1 lu, sauf pour « SSB hors des blocs » ; les contrôles de fréquence s'appuient sur le plan de l'Arcep et ne s'appliquent qu'en France (PLMN 208, ou PLMN non lu) |
| **SMS blaster** : inscriptions à la chaîne | part des blocs de contrôle (CCCH) qui attribuent un canal à un téléphone (Immediate Assignment) au-delà de 25 % : sans appel de recherche et au moins 3 fois plus que sur les autres balises ; plus que les autres balises seulement ; sans appel de recherche seulement | fort (moyen sans autre balise lue) ; moyen ; faible | sans référence ; au moins 20 blocs de contrôle lus |
| **Brouillage de la 4G** (pousser les téléphones vers la 2G) | dans une bande déjà explorée au moins 2 fois avec la même radio et la même antenne : la moitié au moins des cellules habituelles absentes, ou niveau reçu monté de 10 dB ou plus | fort si les deux avec une balise 2G suspecte ; moyen si les deux, ou cellules absentes avec une balise 2G suspecte ; faible sinon | référence ; cellule « habituelle » : vue dans les deux tiers des recherches précédentes, à 6 dB au moins |
| Fausse antenne **de passage** (quelques minutes ; un SMS blaster en voiture) | cellules apparues puis disparues d'un tour à l'autre dans le journal de la 🛡️ veille (et tous les contrôles ci-dessus à chaque tour) ; en 2G, balise nouvelle repérée par la 📡 garde en 10 à 60 s, lue en détail, et son passage résumé : niveau monté puis redescendu d'au moins 8 dB (et du double de la variation des balises connues) en moins de 30 min | — (journal) ; passage : moyen si le niveau monte et redescend, sinon faible | veille ou garde active pendant son émission ; garde : balise à 12 dB au moins, vue deux fois de suite |
| Fausse station 2G qui **attire les téléphones** | salves d'accès (≈ 325 µs, comptées sans rien décoder) sur la voie montante de la balise, au moins 1 par seconde et 3 fois plus que sur celle d'une balise connue (fort à 5 fois et 10 salves) | moyen ou fort ; faible sans comparaison | garde 2G, voie montante cochée |
| Fausse station 2G **réduite au minimum** | aucune annonce de données mobiles (SI13, GPRS/EDGE) alors que toutes les autres balises lues de l'opérateur en diffusent | moyen (2 balises de comparaison), faible (1) | au moins 3 types de messages système lus |
| Station 2G qui **change de zone** pour forcer les réinscriptions | zone (LAC) différente des lectures précédentes de la même station (même canal, même BSIC) ; changée plusieurs fois | moyen ; fort | référence ou lectures de la garde |
| Balise sur les **canaux d'un autre opérateur** | canal jusqu'ici utilisé par un autre opérateur seulement ; canal au milieu de la plage d'un autre opérateur, loin de la sienne | fort ; moyen (faible si l'autre opérateur a moins de 4 canaux connus) | référence (2 lectures du canal) ; plages : au moins 3 canaux de l'autre opérateur et 2 du sien |
| Station 4G **sans horloge de temps commune** | instant de trame décalé de plus de 100 µs de toutes les autres cellules du même opérateur dans la même capture, quand l'opérateur synchronise les siennes (≥ 3 paires alignées à 40 µs près, ≥ 90 %) | fort si vu dans 2 captures, sinon moyen | au moins une autre cellule de l'opérateur dans la même capture ; opérateur synchronisé d'après la référence et la recherche |
| Station 5G **désynchronisée** (en 3,5 GHz, TDD, toutes les stations émettent au même rythme) | SSB à plus de 100 µs du début de demi-trame des autres cellules de la même capture, elles-mêmes alignées ; avec une seule autre cellule, les deux sont signalées | fort (MIB lu) ou moyen ; faible avec une seule autre cellule | au moins 2 autres cellules 5G dans la capture |
| Station 2G qui **retient les téléphones** en 2G | balise qui n'annonce aucune porteuse 4G (pas de SI2quater, ou SI2quater sans 4G) alors que l'opérateur a de la 4G ici ; priorité de la 2G au-dessus de celle de la 4G ; porteuses 4G annoncées toutes absentes de la recherche | moyen ; moyen ; faible | sans référence ; SI3 et SI2quater lus ; 4G de l'opérateur reçue dans la même recherche |
| **Fausse station 3G** (UMTS) | PLMN de test ; PLMN inconnu ; cellule d'un autre opérateur que celui qui annonce la fréquence ; priorité de la 2G ou de la 3G au-dessus de la 4G (SIB19) ; horloge à plus de 0,3 ppm de la dérive de la radio | fort ; moyen ; faible ; moyen ; faible | sans référence ; porteuse annoncée par la 4G (SIB6) ; MIB 3G lu |
| Station qui **prend l'heure de son PC** | heure diffusée (SIB16 en 4G, SIB9 en 5G) décalée de plus de 5 min, alors que d'autres cellules sont à l'heure ; décalée de 5 s à 5 min ; écart GPS−UTC annoncé faux | moyen (faible sans autre cellule à l'heure) ; faible ; faible | sans référence ; horloge du PC réglée par NTP (si toutes les cellules sont décalées ensemble, c'est le PC qui est signalé) |
| Téléphones qui **se présentent en nombre** à une cellule 4G | salves d'accès (PRACH) sur la voie montante bien plus nombreuses que d'habitude (3 fois la médiane, et au moins 5 de plus par seconde) | faible | référence d'au moins 3 recherches de la même voie montante |
| **Station 5G sous 3 GHz** sans GPS | horloge à plus de 0,3 ppm de la dérive de la radio | faible | sans référence ; SSB lus dans les captures 4G |

### Scénarios non détectés ou mal détectés

| Scénario | Raison |
|---|---|
| Ce que la fausse antenne fait **à un seul téléphone** : demande d'IMSI, refus « 4G non autorisée », renvoi vers la 2G ou la 3G, absence de chiffrement | messages adressés à ce téléphone seulement, invisibles depuis l'écoute radio ; seul un outil côté téléphone les voit (Rayhunter de l'EFF, SnoopSnitch sur Android rooté) |
| IMSI catcher **passif** (il écoute sans émettre) | aucune émission à recevoir |
| Fausse antenne **haut de gamme** : matériel de vraie station (2 ou 4 antennes, pas de raie), horloge GPS, réglages et voisines recopiés d'une vraie cellule, même zone (TAC) que les cellules voisines | tous les contrôles physiques et de configuration passent ; restent l'absence de paging et, si elle copie une cellule audible, le PCI en double |
| Fausse antenne qui **fabrique des appels de recherche** factices | il peut diffuser n'importe quel paging ; le contrôle « aucun paging » ne voit que l'absence |
| **Copie** d'une cellule **inaudible ici**, ou reçue à plus de 20 dB sous la copie | le second émetteur de même PCI n'est pas visible |
| Copie **synchronisée** à moins de 62 µs de la vraie cellule | confondue avec les échos et lobes de corrélation |
| Fausse antenne **5G autonome** (NR SA) bien réglée, ou **3G** (UMTS) | en 5G : une station avec horloge GPS, placée dans le bloc de l'opérateur imité, avec son PLMN, sa zone et ses SIB recopiés, n'est pas distinguée ; un écart d'horloge sous 0,2 ppm n'est pas signalé ; le paging 5G n'est pas lu ; la 3G n'est lue que sur les porteuses annoncées par la 4G (SIB6) : une fausse 3G sur une autre fréquence échappe |
| Bandes **non explorées** : 1500 MHz (B32), 2600 MHz TDD (B38), 2G 850/1900, 5G à 26 GHz (hors de portée des radios), ou bandes décochées | pas de capture ; sous 3 GHz, la 5G n'est vue que par ses SSB et son MIB (SIB1 non lu, pas de contrôle de son contenu) |
| Fausse station 2G sur le **canal d'une balise déjà connue**, avec horloge GPS et réglages recopiés (même LAC, voisines, resélection) | la balise n'est pas « nouvelle », l'horloge est juste et son contenu ressemble à celui des vraies balises (une identité recopiée sur un **autre** canal, elle, est signalée) |
| **Brouillage** de la 4G sans référence, ou brouillage faible | il faut 2 recherches précédentes de la bande avec la même radio et la même antenne ; un brouillage qui laisse passer la plupart des cellules et monte le niveau de moins de 10 dB n'est pas vu ; les bandes 5G ne sont pas examinées |
| **SMS blaster** qui n'attire que **peu de téléphones** pendant la capture, ou balise faible | la capture GSM de la recherche ne dure que 2 s et ne lit que 40 blocs de contrôle (la lecture détaillée de la garde : 6 s, tous les blocs) ; la voie montante ne voit que les téléphones assez proches de l'antenne de réception ; restent les indices communs d'une fausse station 2G |
| **Contenu** des SMS envoyés | jamais lu, par principe (canal dédié adressé à un téléphone) : la vigie ne voit que le nombre d'attributions de canal |
| Fausse antenne active **entre deux tours** de veille, ou quand la veille et le serveur sont arrêtés | pas de recherche pendant qu'il émet ; en 2G, la garde réduit ce trou à 10–60 s, sauf pendant le Live, un balayage ou une recherche (elle cède la radio) |
| Fausse station 2G **déjà présente** au démarrage de la garde, sans recherche enregistrée avant | la garde apprend comme « connues » les balises vues longtemps (10 passages sur plus de 30 min) ; une recherche enregistrée avant sert de référence |
| Premières recherches (pas encore de **référence**) | les contrôles « zone jamais vue », « porteuse inconnue », « cellule nouvelle », « balise GSM nouvelle » attendent 2 recherches au moins ; restent les contrôles sans référence |
| Fausse antenne **faible** ou **lointaine** (RSB sous 5 dB) | paging et zone pondérés à la baisse ; le MIB doit être lisible pour tout contrôle |
| Antenne de réception inadaptée à la bande | la cellule n'est pas reçue |

### Méthodes de mesure

- **Horloge de l'émetteur** : fréquence de chaque cellule mesurée sur son signal de référence (CRS, propre à son PCI), au hertz près ; toutes les vraies cellules suivent la dérive de la radio (HackRF qui chauffe : environ 0,2 ppm en 3 minutes), ajustée de façon robuste ; une cellule à plus de 0,1 ppm est revérifiée par une capture décalée de 3 MHz (si elle disparaît : fantôme). La précision dépend du signal : à 12 dB, deux mesures concordent à 0,01 ppm près ; vers 1 dB, elles s'écartent de 0,1 à 0,2 ppm, d'où le seuil de 3 dB pour un indice d'horloge.
- **Sous-porteuse centrale** : puissance du bin central comparée au bruit attendu, seulement si la porteuse tient entière dans la capture et loin de son centre.
- **Signature logicielle** : une vingtaine de réglages du SIB2/SIB3 comparés aux fichiers d'exemple publiés avec srsRAN 4G et OpenAirInterface.
- **Paging** : lu pendant ≈ 1 s aux occasions annoncées dans le SIB2 ; seuls des comptes sont gardés.
- **Charge 4G** : puissance de chaque RB (hors CRS, après la zone de contrôle), sous-trame par sous-trame. Chaque RB est jugé par rapport à lui-même, car le canal et le filtre de la radio font varier le niveau d'un facteur 10 d'un bout à l'autre de la porteuse. Son plancher est le 10e centile de sa puissance (plafonné à 3 fois le bruit estimé sur le CRS). Il est occupé s'il dépasse ce plancher d'un quart de la puissance du CRS local. Les RB trop faibles et les RB centraux des sous-trames de synchronisation sont exclus.
- **PCI en double** : corrélation du signal de synchronisation cumulée sur 5 ms, recherche d'un second pic hors ±62 µs, confirmé par le SSS.
- **5G** : l'émetteur remet la phase à zéro au début de chaque symbole OFDM (TS 38.211 § 5.4) ; vue du récepteur, la phase tourne d'un symbole à l'autre (jusqu'à 180°), ce qui est compensé avant toute mesure. Le SIB1 est relu avec le repère de temps du SSB (trame, demi-trame, faisceau) et l'erreur d'horloge de la radio. Le SIB1 est lu sur une capture de 0,36 s centrée sur le CORESET#0 (indiqué par le MIB) ; ses répétitions, environ toutes les 20 ms, sont additionnées jusqu'à obtenir un message valide. Les SIB2 à 5 sont cherchés dans la fenêtre que le SIB1 leur attribue (période et longueur), dans l'espace de recherche des SI, y compris quand il est dans un CORESET propre plutôt que le CORESET#0 ; une seconde capture (1,4 s au plus) est faite si cette fenêtre tombe après la première ; leurs signaux de référence se repèrent depuis le point A de la porteuse, et non depuis le CORESET#0 comme pour le SIB1 (TS 38.211 § 7.4.1.1.2). La charge 5G compte les blocs de ressources occupés dans les créneaux descendants, avec un plancher de bruit pris dans les créneaux montants. Le paging 5G n'est lu que dans le CORESET#0, aux occasions annoncées dans le SIB1 ; la trame TDD complète (premier et second motif, période jusqu'à 20 ms) classe les créneaux, et une occasion qui touche un symbole montant est écartée (TS 38.304). L'horloge d'une cellule 5G est la médiane des fréquences mesurées sur ses SSB ; d'une capture à l'autre, elle varie de ±0,03 à 0,06 ppm sur de vraies cellules, d'où un seuil de 0,2 ppm. Au-dessus de 2,74 GHz, le HackRF ajoute des raies étroites (jusqu'à +35 dB) sur une grille de 625 kHz ; tombées dans le SSB, elles faussaient cette mesure de 0,17 ppm pour certains centres de capture : elles sont retirées avant l'analyse (porteuses pures, soustraites sans toucher au reste du signal). La dérive de la radio est remesurée sur une cellule 4G après la passe 5G, pour encadrer les mesures 5G au lieu de les extrapoler. Une mesure sur moins de 3 SSB reste indicative (≈ dans la vue d'ensemble) et n'est pas un indice pour la vigie.
- **Balises GSM** : ton FCCH à +67,7 kHz au rythme exact de la multitrame ; leur horloge est mesurée salve par salve (précision ±0,02 à 0,07 ppm) ; démodulation GMSK avec égaliseur (MLSE), décodage des blocs (code convolutif, entrelacement, code de Fire), listes de fréquences des voisines.
- **Voie montante 2G** (garde) : 2 s sur le canal montant de la balise (45 MHz plus bas en 900, 95 MHz en 1800), énergie lissée, seuil à 8 dB au-dessus du niveau médian ; une salve de 230 à 420 µs est une salve d'accès (≈ 325 µs), de 450 à 650 µs une salve normale. Rien n'est démodulé ; la balise connue de comparaison est mesurée avec le même gain.
- **3G (UMTS)** : P-SCH par corrélation, puis les 512 codes d'embrouillage essayés sur le pilote (CPICH) aux 15 positions d'intervalle ; P-CCPCH extrait par le code OVSF 256 n° 1 ; BCH : désentrelacement, Viterbi (code convolutif K=9), CRC 16 bits ; l'instant de trame est suivi trame par trame (±1 échantillon), car l'horloge du HackRF fait glisser le signal de plusieurs chips en une seconde. MIB et SIB décodés avec pycrate (grammaire RRC 3G), SIB réassemblés à partir de leurs segments.
- **NB-IoT** : NPSS cherché tous les 100 kHz (deux décalages, ±5 kHz), corrélation symbole par symbole normalisée par l'énergie puis différentielle (insensible à quelques kHz d'écart), répétée toutes les 10 ms ; identifiant de cellule par le NSSS (504 × 4 séquences), retenu s'il se lit de façon cohérente sur deux trames paires ; une porteuse vue à exactement 20 MHz d'une autre avec le même identifiant est un repliement de la radio, écarté.
- **5G sous 3 GHz** : même chaîne qu'à 3,5 GHz, avec des sous-porteuses de 15 kHz (cas A : 4 faisceaux au plus) et la grille de synchronisation des bandes basses (pas de 1,2 MHz, trois décalages de 50 kHz).
- **Voie montante 4G** : puissance de chaque bloc de 180 kHz × 1 ms comparée à son propre plancher (20e centile) ; blocs de données occupés, contrôle aux bords de la porteuse (PUCCH), salves d'accès (PRACH, 6 blocs). Rien n'est démodulé.
- **Synchronisation 4G et 5G** : chaque recherche note l'instant de trame de chaque cellule 4G (au 1/1,92 µs près, modulo 10 ms) ; seules les cellules d'une même capture sont comparées, ce qui élimine la dérive de la radio. En 5G (TDD), les SSB sont ramenés au début de leur demi-trame (cas C : symboles 2 et 8, 1/28 ms par symbole).

### Fausses alertes connues et écartées

Fantômes du récepteur (une « cellule » qui n'existe qu'avec un centre de capture donné : horloge fausse, SIB1 jamais lu) : revérifiés avec une capture décalée et écartés. Raie de la radio au centre de la capture et repliement d'une porteuse qui déborde : la mesure de raie centrale les exclut. Cellules lointaines nouvelles ou de zone voisine : classées comme indices faibles uniquement. Balises GSM lointaines vues par intermittence : faibles. Cellule 4G très faible (RSB vers 1 dB) dont l'horloge semblait décalée de 0,2 ppm : sur une capture ciblée, ses mesures allaient de 0,01 à 0,24 ppm ; l'horloge n'est plus un indice sous 3 dB, et une cellule dont l'écart change beaucoup d'une recherche à l'autre est rétrogradée. Porteuse NB-IoT vue 20 MHz plus bas que la vraie, avec le même identifiant (repliement du HackRF) : écartée. Cellule 4G bien reçue sans aucun appel de recherche en 1 s, la nuit : son opérateur en diffuse peu (2 à 4 par seconde, contre 15 à 40 pour un autre), et la même cellule en avait dans les recherches précédentes ; la comparaison se fait désormais par opérateur, et le silence doit être improbable par hasard. Mesures de contrôle sur de vraies recherches : horloges à ±0,015 ppm, raie centrale de −17 à −3 dB, 10 à 30 % de réglages communs avec les exemples srsRAN/OAI, 2 à 60 appels de recherche par seconde sans IMSI, aucun PCI en double.

## Réglages facultatifs

### Activation de l'assistant Claude

1. Créer une clé API sur [console.anthropic.com](https://console.anthropic.com).
2. Copier `.env.example` vers `.env` et y renseigner la clé : `ANTHROPIC_API_KEY=sk-ant-...`
3. Redémarrer `./run.sh`.

Le modèle par défaut est `claude-opus-5-5`, avec l'effort `medium` ; ces réglages se modifient dans `.env` (`HACKRF_LAB_MODEL`, `HACKRF_LAB_EFFORT`, de `low` à `max`). Chaque question est facturée sur le compte API ; une question qui déclenche plusieurs analyses coûte davantage. Sont envoyés à Anthropic : la question, les métadonnées et les analyses de la capture, ainsi que les images si l'option est cochée. Le fichier IQ n'est jamais transmis.

### Déchiffrement d'un réseau Zigbee

Le mode Zigbee peut déchiffrer la couche réseau (AES-128-CCM*) **d'un réseau dont vous détenez la clé** :

1. Dans la configuration de Zigbee2MQTT, `advanced.network_key` contient 16 nombres. Les convertir en hexadécimal, dans le même ordre, et inscrire le résultat dans `.env` : `ZIGBEE_NETWORK_KEY=…` (32 caractères).
2. En option : renseigner les noms des appareils dans `zigbee_devices.json` (`"0xadresse_ieee": "nom"`, d'après la section `devices` de Zigbee2MQTT) ; ils remplacent alors les adresses dans le tableau.
3. Redémarrer `./run.sh`. Chaque trame déchiffrée affiche 🔓 et son contenu : commandes, rapports de capteurs, lectures d'attributs.

La clé reste sur la machine locale : elle n'est ni transmise à l'assistant Claude, ni écrite dans les captures ou la documentation. Sans clé, seuls les en-têtes sont lisibles. Le code d'intégrité de 4 octets (MIC) de chaque trame sert de contrôle : il n'est valide qu'avec la bonne clé.

## Confidentialité des données

- **Traitement entièrement local** : captures IQ, inventaires, repères, notes et analyses sont enregistrés dans le dossier `captures/` du projet et ne sont transmis nulle part. Le dépôt git les ignore (à l'exception de trois démonstrations synthétiques).
- Le serveur n'écoute que sur la machine locale (`127.0.0.1`) : l'interface n'est pas accessible depuis le réseau. L'option `HOST=0.0.0.0` ne doit être utilisée que pour l'ouvrir volontairement au réseau local.
- L'interface ne charge aucune ressource depuis Internet : ni police, ni script, ni statistiques externes.
- La clé du réseau Zigbee (`.env`) et la liste des appareils (`zigbee_devices.json`) restent dans ces fichiers locaux, non suivis par git.
- **Seule exception : l'assistant Claude**, uniquement s'il est activé avec une clé API. Chaque question transmet à l'API d'Anthropic la question, les métadonnées et les résultats d'analyse de la capture ouverte (ainsi que l'image du spectrogramme si l'option est cochée). En Zigbee, ces résultats peuvent inclure le contenu déchiffré des trames et les noms des appareils. Ne sont jamais transmis : le fichier IQ, la clé Zigbee et les positions des avions (ADS-B). Sans clé API, aucune donnée ne quitte la machine.

## Pour les développeurs

### Tests

```bash
.venv/bin/pip install -r requirements-dev.txt   # une seule fois
.venv/bin/python -m pytest                      # 299 tests, environ 3 min, sans radio
.venv/bin/python -m hackrf_lab.reference enregistrer   # facultatif : captures réelles de référence (HackRF requis)
```

Les tests (dossier `tests/`) utilisent des signaux synthétiques et une clé Zigbee de test, sans radio branchée. Plusieurs reproduisent des anomalies corrigées afin d'éviter toute régression. Ils couvrent :
- réception et captures : gain automatique, découpage et taille des captures, repères, traitement du signal (FFT, démodulation NFM/AM, décimation rapide du Live à 20 Méch/s sans repliement ni dépendance au découpage en blocs), spectrogramme et statistiques ;
- radios : choix et détection, échantillons 8 et 16 bits, gain automatique à un seul gain, calibration propre à chaque radio, bladeRF débranché ou bloqué, échantillons perdus ;
- balayage : inventaire (format hackrf_sweep, artefacts, balayage logiciel du bladeRF), exploration d'une bande (émetteurs, FSK regroupée, rythme, type probable, salves) ;
- décodeurs : OOK/FSK, comparaison de paquets et vote entre répétitions (trames X3D synthétiques), Zigbee (canaux, écart de fréquence, spectre inversé, Thread) et son déchiffrement, ADS-B, LoRa (identification, décodage complet, salves faibles) ;
- LTE : codes convolutif et turbo, adaptation de débit, recherche de cellules, MIB et SIB1 avec 1, 2 ou 4 antennes, DCI 1A et 1C, porteuses de 1,4 à 20 MHz, repliements, extraction d'une sous-bande identique à l'indexation directe, contenu des SIB, recherche ciblée, charge (RB occupés, cellule synthétique à charge connue) ;
- vigie et veille : fausse cellule synthétique, horloge décalée, fantômes, raie centrale, signature srsRAN, paging, copie de cellule (confirmée sur deux captures), zone isolée, balises GSM (détection, horloge, décodage complet d'une balise synthétique, règles, dont celles reprises de SnoopSnitch), rétrogradation par priorité et SIB1 incomplet (Rayhunter), journal de la veille (y compris un tour dont la recherche a été supprimée), résumé d'une période (cellules nouvelles, disparues, intermittentes ; signes persistants), horloge GSM confirmée par la 2e capture, indicateur 5G NSA comparé par bande, charge des cellules gardée à chaque tour, inscriptions à la chaîne sur une balise 2G, brouillage de la 4G (cellules absentes, niveau en hausse, autre antenne écartée), profil IMSI catcher ou SMS blaster, balise sans SI13, zone qui change, canal d'un autre opérateur, cellules 4G et 5G désynchronisées (instant de trame mesuré sur deux cellules synthétiques) ;
- TETRA : relais synthétiques (identité de deux relais, sélection étroite sur une porteuse), Viterbi et CRC, AACH (Reed-Muller), usage des créneaux et ses changements, SYSINFO, type des PDU sans les ouvrir, assistant sans numéro de réseau ni zone de localisation ;
- garde 2G (radio simulée) : balise nouvelle repérée puis lue en détail, salves d'accès de la voie montante, jugement (SMS blaster), passage résumé, balise connue jamais relue ;
- 5G : codes polaire (PBCH, DCI) et LDPC, lecture des SSB synthétiques (PCI, faisceaux, MIB, rotation de phase entre symboles, bruit à −3 dB), SIB1 synthétique (CORESET#0 de 24 ou 48 RB, 1 ou 2 symboles, répétitions combinées), SIB2 et SIB5 synthétiques lus dans leur fenêtre, LDPC en plusieurs blocs de code, passe 5G de la recherche jusqu'à l'opérateur lu, horloge 5G (dérive 4G, médiane des cellules 5G, contre-vérification, mesure sur un seul SSB ignorée), retrait d'une raie du récepteur sans toucher au SSB, règles de vigie 5G (contenu, horloge, référence), paging 5G (P-RNTI, message PCCH, messages courts) et charge 5G synthétiques, trame TDD (motifs 1 et 2, période de 20 ms, espacement de référence 15 kHz), SIB2 et SIB5 dans un CORESET propre (entrelacé, DMRS repérés depuis le point A, grille élargie) ;
- traduction anglaise : chaque texte français de l'interface et du serveur a sa traduction (`python tests/i18n_extract.py` liste les manquants), parties variables conservées, guide anglais de même structure que le français ;
- API web et WebSocket, recherches enregistrées lues selon le besoin (mémoire bornée).

**Captures réelles de référence.** Les signaux synthétiques ne reproduisent ni le bruit réel, ni le canal, ni le filtre de la radio, ni les cellules voisines. `python -m hackrf_lab.reference enregistrer` refait, à partir de la dernière recherche, une capture centrée sur chaque cellule (4G, balises 2G, 5G) et garde ce que les décodeurs en lisent ; le test `tests/test_reference.py` relit ensuite ces captures à chaque lancement et signale toute différence (identités et messages à l'identique, mesures dans une tolérance ; une lecture qui s'améliore n'est pas une erreur). Après un changement voulu et vérifié des décodeurs, `python -m hackrf_lab.reference relire` met la référence à jour et affiche les différences. Ces captures restent dans `captures/reference/`, hors du dépôt : elles localiseraient le lieu de réception. Sans elles, le test est ignoré.

### Architecture et API

**Organisation du code**

```
hackrf_lab/
  server.py       serveur web FastAPI : API REST, WebSocket /ws (spectre, audio, balayage, statuts), interface
  engines.py      réception live (libhackrf ou libbladeRF) : spectre, démodulation audio, enregistrement, repères,
                  gain auto ; balayage (hackrf_sweep ou balayage logiciel du bladeRF)
  hackrf_dev.py   accès direct à libhackrf (ctypes) : réglages en direct sans redémarrer
  bladerf_dev.py  accès direct à libbladeRF (ctypes) : flux synchrone, gain, filtre de réception, accord FPGA
  bladerf_sweep.py balayage logiciel du bladeRF (pas de 20 MHz, lignes au format de hackrf_sweep)
  radio.py        radio choisie (HackRF ou bladeRF) : profils, choix enregistré, échantillons 8/16 bits, gain auto,
                  commande hackrf_transfer commune (recherche, garde 2G, veille LoRa)
  dsp.py          briques de traitement du signal avec état (translation, filtres, décimation, démodulateurs)
  captures.py     stockage des captures (fichier IQ + .json), formats cs8/cu8/cs16/cf32, découpage
  analysis.py     spectrogramme, statistiques, détection d'activité, analyse Auto/OOK/FSK/Zigbee/ADS-B/LoRa/LTE/TETRA, WAV, export
  dissect.py      détail champ par champ des trames (LoRaWAN, Zigbee, ADS-B, Delta Dore X3D) avec niveau de certitude
  packets.py      comparaison de paquets : NRZ à débit fixe, synchro, vote entre répétitions, CRC, groupes
  zigbee.py       décodeur IEEE 802.15.4 (O-QPSK 2,4 GHz), en-têtes MAC / réseau, Thread
  adsb.py         décodeur ADS-B / Mode S (1090 MHz) : préambules, PPM, CRC-24 et correction d'un bit,
                  champs (indicatif, altitude, vitesse, squawk), positions CPR, regroupement par avion
  lora.py         décodeur LoRa : identification (BW × SF × IQ), symboles, Gray, désentrelacement, Hamming,
                  en-tête, blanchiment, CRC ; encodeur pour les tests
  lorawan.py      en-tête MAC LoRaWAN (partie en clair), sans déchiffrement
  lora_watch.py   veilleur LoRa de longue durée (ligne de commande) : n'enregistre que les salves LoRa
  zigbee_sec.py   déchiffrement de la couche réseau Zigbee (AES-128-CCM*), décodage APS / ZDO / ZCL
  inventory.py    inventaire (balayage multi-passes, bandes, émetteurs, artefacts, comparaison)
  explore.py      exploration d'une bande (balayage fin et long, émetteurs séparés, rythme, type probable, salves)
  lte.py          LTE en réception : recherche de cellules (PSS/SSS), MIB (PBCH), PCFICH, PDCCH (DCI 1A/1C), PDSCH,
                  code convolutif + Viterbi, turbo-code (max-log-MAP), adaptation de débit, diversité SFBC, charge (RB occupés)
  lte_rrc.py      bandes, opérateurs, lecture des messages MIB et SIB1 (ASN.1 UPER), contenu des autres SIB (pycrate)
  lte_tx.py       émetteur LTE synthétique, pour les tests seulement (rien n'est émis)
  cells.py        recherche des antennes relais : 4G par bande (captures, gain, SIB1 et autres SIB, porteuses annoncées et recherche ciblée, repliements),
                  balises 2G, passe 5G (SSB, SIB1 à 5) ; horloge des cellules
  vigie/          indices de fausse antenne relais (référence = recherches plus anciennes) : commun.py (niveaux, règles,
                  référence), lte.py, nr.py, gsm.py, umts.py (signes par génération), heure.py (heure du réseau), montante.py
                  (voie montante 4G), synchro.py (synchronisation au fil des recherches), profil.py (IMSI catcher /
                  SMS blaster), analyse.py (une recherche entière)
  tetra.py        TETRA : π/4-DQPSK, salves de synchronisation (identité), AACH (usage des créneaux), SYSINFO,
                  type des PDU du canal de contrôle (jamais ouvertes) ; émetteur synthétique pour les tests
  gsm.py          balises GSM (2G) : détection du FCCH
  gsm_rx.py       balises GSM : GMSK, SCH (BSIC, trame), messages système SI1–4 et SI2quater, CBCH (diffusion cellulaire),
                  paging, listes de fréquences ; salves de la voie montante
  gsm_tx.py       émetteur GSM synthétique, pour les tests seulement
  nr.py           5G NR (n78, et sous 3 GHz à 15 kHz) : SSB, PSS/SSS (PCI), faisceaux (DMRS), PBCH et DCI (code polaire), MIB
  umts.py         3G UMTS : P-SCH, code d'embrouillage (CPICH), P-CCPCH, BCH (Viterbi, CRC), MIB et SIB (pycrate)
  umts_tx.py      émetteur 3G synthétique, pour les tests seulement
  nbiot.py        NB-IoT : NPSS, NSSS (identifiant de cellule), place par rapport à la 4G
  lte_ul.py       voie montante 4G : énergie par bloc de 180 kHz × 1 ms (données, contrôle, accès)
  nr_tables.py    tables des codes polaire et LDPC (TS 38.212)
  nr_sib1.py      5G NR : SIB1 puis SIB2 à 5 (CORESET#0, fenêtres SI, PDCCH et DCI SI-RNTI, PDSCH, répétitions, RRC),
                  paging (P-RNTI, PCCH, comptes seulement), charge (vue partielle)
  nr_ldpc.py      code LDPC de la 5G (graphes de base, segmentation, adaptation de débit, décodage min-sum)
  nr_tx.py        émetteur synthétique de SSB, SIB1, SI et paging, pour les tests seulement
  reference.py    captures réelles de référence : enregistrement, relecture, comparaison (hors dépôt)
  veille.py       recherches relancées à intervalle régulier, journal et alertes de la vigie
  garde.py        garde 2G : balises GSM en continu, lecture détaillée des nouvelles, passage
  calib.py        calibration de l'horloge de chaque radio d'après les antennes relais (correction de l'accord)
  assistant.py    assistant Claude (outils : activité, analyse, comparaison de paquets)
  static/         interface (HTML, CSS, JS sans dépendance externe) ; js/i18n.js traduit l'affichage d'après
                  le catalogue js/i18n-en.js (clé = texte français) ; guide Apprendre : learn.js, learn-en.js
tests/            tests pytest (sans matériel)
captures/         captures (non versionnées sauf les démos) ; captures/inventories/ : inventaires ;
                  captures/cells/ : recherches d'antennes relais ; captures/garde/ : journal de la garde 2G
```

**API REST** (toutes les réponses en JSON sauf mention contraire)

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/status` | état de la réception, du balayage, de la recherche d'antennes relais, de la veille et de la garde 2G |
| GET | `/api/device` | sortie de `hackrf_info` ou de `bladeRF-cli -e info` (si la radio est libre) |
| GET, POST | `/api/radio` | radio choisie, radios branchées, profils / changer de radio (`kind` : `hackrf` ou `bladerf`) |
| POST | `/api/rx/start`, `/api/rx/set`, `/api/rx/stop` | démarrer, régler (fréquence, échantillonnage, gains, démodulation), arrêter la réception |
| POST | `/api/rx/record`, `/api/rx/record/stop` | enregistrer (nom, durée, antenne, filtre) / arrêter |
| POST | `/api/rx/marker` | poser un repère dans l'enregistrement en cours |
| POST | `/api/rx/autogain` | lancer le gain automatique (3 à 30 s) |
| POST | `/api/sweep/start`, `/api/sweep/stop` | balayage en continu |
| POST / GET / DELETE | `/api/inventory`, `/api/inventory/{id}` | lancer, lister, lire (`?compare_to=`), supprimer un inventaire |
| POST | `/api/explore`, `/api/explore/stop`, `/api/explore/capture` | explorer une bande (émetteurs, rythme, type), l'arrêter, capturer un émetteur (salves repérées) |
| POST | `/api/cells/start`, `/api/cells/stop` | lancer (`bands`, gains, durée, `si`, `targeted`, `antenna`, `keep`, `note`) / arrêter une recherche d'antennes relais (progression par WebSocket) |
| GET / DELETE | `/api/cells`, `/api/cells/{id}` | lister, lire (avec résumé par opérateur, porteuses annoncées, analyse de la vigie, `?compare_to=` pour comparer deux recherches), supprimer une recherche |
| POST / GET | `/api/garde/start`, `/api/garde/stop`, `/api/garde`, `/api/garde/journal/clear` | garde 2G : démarrer (`interval_s`, `bands` 900/1800, `uplink`, `deep_s`), arrêter, état (balises vues) et journal, vider le journal |
| POST / GET | `/api/veille/start`, `/api/veille/stop`, `/api/veille/now`, `/api/veille` | veille : démarrer (`interval_min`, `bands`, `targeted`), arrêter, lancer un tour tout de suite, état et journal |
| POST | `/api/veille/journal/delete` | retirer des tours du journal (`times` : heures des tours, `null` : tout ; `searches` : supprimer aussi leurs recherches) |
| POST | `/api/analyze/cancel` | arrêter l'analyse de capture en cours |
| GET | `/api/veille/digest?hours=24` | ce qui a changé sur la période, par rapport à la précédente |
| GET / POST | `/api/calibration` | erreur d'horloge mesurée sur les antennes relais ; activer / désactiver la correction (`apply`) |
| GET | `/api/captures` | liste des captures (avec taille) |
| PATCH / DELETE | `/api/captures/{id}` | modifier (nom, notes, antenne, filtre, repères…) / supprimer |
| POST | `/api/captures/{id}/crop` | nouvelle capture limitée à `[t0, t1]` |
| GET | `/api/captures/{id}/overview` | spectrogramme (`nfft`, `rows`, `agg=mean\|max`, `t0`, `t1`) et statistiques |
| POST | `/api/captures/{id}/analyze` | analyse d'une sélection (`mode` = auto, ook, fsk, zigbee, adsb, lora, lte ou tetra) |
| POST | `/api/captures/{id}/packets` | comparaison de paquets (`profile` ou paramètres personnalisés) |
| GET | `/api/packets/profiles` | profils de protocoles disponibles |
| GET | `/api/captures/{id}/demod.wav` | audio démodulé (WAV) |
| GET | `/api/captures/{id}/export`, `/raw` | export .cs8 ou PortaPack (.zip), fichier IQ brut |
| POST | `/api/import` | import d'un fichier IQ (+ .TXT du PortaPack) |
| GET / POST | `/api/assistant/status`, `/api/assistant`, `/api/assistant/reset` | assistant Claude (réponse en flux SSE) |
| WebSocket | `/ws` | flux temps réel (binaire : 1 = spectre, 2 = audio, 3 = balayage ; JSON : statuts, repères, gain auto, recherche d'antennes relais, veille, garde 2G et alertes) |

**Fichiers de configuration locaux** (jamais versionnés) : `.env` (`ANTHROPIC_API_KEY`, `ZIGBEE_NETWORK_KEY`, `HACKRF_LAB_MODEL`, `HACKRF_LAB_EFFORT`) et `zigbee_devices.json` (noms des appareils Zigbee). Modèles fournis : `.env.example`, `zigbee_devices.example.json`.
