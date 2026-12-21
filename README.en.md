# HackRF Lab

🇫🇷 [Version française](README.md)

HackRF Lab is a local web laboratory for learning and radio analysis, built first for the **HackRF One** (and, optionally, its PortaPack). The **bladeRF 2.0 micro** is also supported, and a standard **RTL-SDR** will be soon (see [Supported radios](#supported-radios-hackrf-one-or-bladerf-20-micro)). It offers real-time display and listening, recording, signal analysis, identification of 2G, 3G, 4G and 5G cell towers and of connected-device carriers (NB-IoT, LTE-M), measurement of their activity (4G load, uplink) and detection of fake cell towers, with their likely profile: **IMSI catcher** or **SMS blaster**. In recordings, the lab decodes remote controls (OOK/FSK), Zigbee, ADS-B, LoRa, 4G and **TETRA** professional radio base stations, among others. A periodic watch re-runs the search at regular intervals, and a 2G guard continuously watches for passing GSM beacons. Interface in French or English.

<!-- sommaire -->
**Contents**

- [Prerequisites](#prerequisites)
- [Supported radios: HackRF One or bladeRF 2.0 micro](#supported-radios-hackrf-one-or-bladerf-20-micro)
- [Starting the server](#starting-the-server)
- [Getting started](#getting-started)
- [Interface guide](#interface-guide)
  - [Live: real-time display and listening](#live-real-time-display-and-listening)
  - [Sweep: locating transmissions](#sweep-locating-transmissions)
  - [Cell towers: identifying nearby 2G to 5G towers](#cell-towers-identifying-nearby-2g-to-5g-towers)
  - [Captures & analysis: analysing a recording](#captures--analysis-analysing-a-recording)
  - [Learn](#learn)
- [Fake cell towers (IMSI catcher, SMS blaster): what is detected, what is not](#fake-cell-towers-imsi-catcher-sms-blaster-what-is-detected-what-is-not)
  - [Likely profile: IMSI catcher or SMS blaster](#likely-profile-imsi-catcher-or-sms-blaster)
  - [Detected scenarios](#detected-scenarios)
  - [Scenarios not detected or poorly detected](#scenarios-not-detected-or-poorly-detected)
  - [Measurement methods](#measurement-methods)
  - [Known false alarms that are filtered out](#known-false-alarms-that-are-filtered-out)
- [Optional settings](#optional-settings)
  - [Enabling the Claude assistant](#enabling-the-claude-assistant)
  - [Decrypting a Zigbee network](#decrypting-a-zigbee-network)
- [Data privacy](#data-privacy)
- [For developers](#for-developers)
  - [Tests](#tests)
  - [Architecture and API](#architecture-and-api)
<!-- /sommaire -->

## Prerequisites

**Hardware**
- A **HackRF One** or a **bladeRF 2.0 micro** connected over USB (see [Supported radios](#supported-radios-hackrf-one-or-bladerf-20-micro)). With a PortaPack (Mayhem firmware), the **HackRF** application must be running on the PortaPack so that the computer can control the radio.
- An **antenna** suited to the band under study.
- Optional: a PortaPack, to record in the field and import the files into the lab afterwards.

**Software**
- **Linux**. Tested on Ubuntu 24.04; other systems are untested.
- For the HackRF, the **HackRF tools** (`hackrf_info`, `hackrf_transfer`, `hackrf_sweep`): the `hackrf` package (`sudo apt install hackrf`, which also installs the udev rules needed to use the radio without root privileges) or a build from source. Tested with libhackrf 0.9.2. Run `hackrf_info` to check that the radio is detected.
- For the bladeRF, **libbladeRF** and `bladeRF-cli` (see [Supported radios](#supported-radios-hackrf-one-or-bladerf-20-micro)). The HackRF tools are then not needed.
- **Python 3.10 or later** with `venv` (`sudo apt install python3-venv`). Tested with Python 3.12. On first launch, `run.sh` creates the `.venv` environment and installs the dependencies listed in `requirements.txt` (FastAPI, NumPy, SciPy, cryptography, Anthropic SDK…).
- **pycrate** (pure-Python ASN.1 decoder): `.venv/bin/pip install pycrate`, then restart the server. 4G cell towers broadcast their parameters in SIB messages encoded in compact ASN.1 (UPER). The lab decodes the MIB and SIB1 itself, but SIB2 and later do not delimit their fields: reading them requires the complete RRC grammar of the standard (3GPP TS 36.331), which pycrate provides. Without pycrate, the Cell towers tab still works but only lists the SIBs and their raw bytes: no 5G NSA, no 3G/2G, no other operator carriers, and no targeted search. pycrate is listed in `requirements.txt`, but `run.sh` only installs dependencies when it creates `.venv`: an existing installation must add it with the command above. pycrate is also used for 5G (without it, the 5G SIB1 is received but not interpreted: the operator is then inferred from the frequency) and for 2G (some neighbour lists).
- A recent **web browser** (Chrome, Firefox).
- Optional: an Anthropic API key for the Claude assistant (see [Optional settings](#optional-settings)).

## Supported radios: HackRF One or bladeRF 2.0 micro

The lab was designed for the **HackRF One**: it is the reference radio, on which every feature was developed. The **bladeRF 2.0 micro** (xA4 or xA9) is supported for everything except reference captures. Support for a standard **RTL-SDR** (about 24 MHz – 1.7 GHz) is planned. One radio is used at a time. Choose the radio in the header (📻); the choice is saved in `captures/radio.json`. Without a saved choice, the HackRF is used if it is plugged in, otherwise the bladeRF. The radio cannot be switched during Live, a sweep, a search, the watch or the 2G guard.

| | HackRF One | bladeRF 2.0 micro |
|---|---|---|
| Frequencies | 1 MHz – 6 GHz | 70 MHz – 6 GHz (libbladeRF limit) |
| Sample rate (Live) | 2 – 20 MHz | 1 – 40 MHz (30 and 40 MHz added) |
| Samples | 8 bits, `.cs8` captures | 12 bits, `.cs16` captures (shifted to 16-bit full scale): about 24 dB more dynamic range, files twice as large |
| Gain | LNA, VGA, +11 dB amp | a single gain, −15 to 60 dB (split by the AD9361 chip) |
| Sweep | `hackrf_sweep` (6 GHz in under a second) | software sweep: 20 MHz steps tuned by the FPGA (≈ 6 ms), about 2.5 GHz per second |
| Cell tower search | `hackrf_transfer` for each capture | radio kept open for the whole search (no program restart per capture) |
| Clock | ±10 ppm at 25 °C (measured: −2.3 to −3 ppm) | compensated oscillator, ±1 ppm (measured: +0.15 ppm) |

**Connecting the bladeRF**: the antenna goes on **RX1**, the only port used (Live, sweep, search, LoRa watch; antenna power is also sent on RX1). RX2, TX1 and TX2 are not used: the lab never transmits, and leaving them without an antenna is harmless.

**What changes with the bladeRF**
- **Clock calibration per radio**: `captures/calibration.json` (HackRF) and `captures/calibration-bladerf.json` (bladeRF). Each capture records the radio that made it; the analysis corrects the clock with that radio's calibration.
- **Converter noise**: with the chip's default receive filter (DEC1), noise is lowest in the centre but rises by about 12 dB towards the edges (±0.43 × sample rate). Live and recordings keep this setting. The sweep and the cell tower search use the DEC2 filter: flat noise across the whole width, 2 to 3 dB higher in the centre. Without it, the survey saw "signal" at the edge of every 20 MHz step.
- **Auto gain** (Live, cell tower search): it acts on the single gain, in 6 dB steps (clipping) or up to aim for a peak around −9 dBFS (weak signal).
- **LoRa watch** (command line): `--radio bladerf --gain 45`. Without `--radio`, the radio chosen in the interface.
- Reference captures (`reference.py`) stay on the HackRF.
- Real test (bands B20 and B8, same antenna): same confirmed 4G cells as with the HackRF, with their SIB1; the SNR varies by ±3 dB from one capture to the next (received signal), and raising the gain above 40 dB only causes clipping.

**Which radio to choose** (from cross tests: both radios plugged in, one 4G LTE antenna each, alternating searches on five 4G bands)
- **bladeRF** for cell towers, the vigil and the watch: its clock is accurate (+0.2 ppm, versus −2.3 to −3 ppm for the HackRF) and drifts little as it warms up, which helps the vigil judge the cells' clocks (a base station's tolerance: 0.05 ppm). Also for a weak signal next to a strong one (12 bits: about 24 dB more dynamic range, in theory), to see 40 MHz at once in Live, and for clean surveys (no artefacts, versus 17 spurious transmitters with the HackRF over 1–6000 MHz).
- **HackRF** below 70 MHz (shortwave, low VHF), to sweep fast (1–6000 MHz survey in 8 s, versus 26 s), in the field with the PortaPack, for reference captures, and for files half the size (.cs8).
- **No measured difference** in sensitivity or search time: same cells found (11 to 13 confirmed, 8 to 11 with SIB1), about 84 s each, mean SNR within 1 dB. Cell-by-cell differences (up to ±6 dB, both ways, repeatable on each radio) follow the antenna positions, not the radio.

**Software**: libbladeRF and `bladeRF-cli` (`bladerf` package, or a build from source, with the udev rules). Tested with libbladeRF 2.6.1, firmware 2.6.0, FPGA 0.16.0. `bladeRF-cli -p` checks that the radio is detected.

## Starting the server

```bash
./run.sh            # interface at http://localhost:8000
PORT=9000 ./run.sh  # another port
```

## Getting started

The recommended first exercise is decoding a 433 MHz remote control (described in detail in the **Learn** tab):

1. **Live** tab: select the *ISM 433 MHz* preset, then **▶ Start**. Pressing the remote makes short traces appear in the waterfall.
2. Adjust the gain so that the signal is clearly visible **without** saturation.
3. Set the duration to 3 s, then **⏺ Record** while pressing the remote.
4. **Captures** tab: open the capture and draw a rectangle around a burst.
5. Select the **OOK** mode, then **⚙ Analyse**. Packets marked **×N** are identical: this is the remote's code. If the envelope is flat while the frequency alternates between two values, use the **FSK** mode.

## Interface guide

> Screenshots taken on 11 Dec 2026:
> - **real reception**: Live and Sweep tabs (2.4 GHz Wi-Fi band) and the survey (without the transmitter list, which would reveal the location);
> - **anonymised data**: Cell towers tab, taken from real searches whose identifiers (PCI, TAC, ECI, NCI) are replaced, with synthetic 2G beacons and a test station added to illustrate the watch; the watch rounds are replayed from these searches; real identifiers would reveal the reception site;
> - **synthetic data** (18 Dec 2026): 3G, 5G below 3 GHz, connected devices and synchronisation sections of the Cell towers tab;
> - **synthetic signals**: Captures tab, with the demos shipped with the project plus LoRaWAN, ADS-B (reference messages), Delta Dore X3D and 4G (test network 001-01) frames generated by the test modulators.

**Language.** The **FR / EN** menu at the top right switches the whole interface to English: labels, server messages (watch, frame details, analyses), the Learn guide and the assistant's answers. On first launch the language follows the browser's; the choice is then kept in the browser. Names and notes you type (captures, markers, surveys) are not translated.

**Layout.** At the top: the five tabs and, on the right, the radio selector (📻) and its status ("HackRF idle" or "bladeRF idle", "Receiving", "Sweep running", "Cell tower search", "2G guard running"). On the left: the tab's settings panel, which can be widened by dragging its edge or collapsed with **‹**. On the right: charts and results. Hovering over a chart displays the value under the pointer.

### Live: real-time display and listening

![Live tab: spectrum and waterfall of the 2.4 GHz band (Wi-Fi and Bluetooth)](docs/img/live.webp)

1. **Frequency.** A **preset** (FM, aviation, ISM 433, ISM 868, LoRa, ADS-B, Zigbee…) sets the frequency, bandwidth and demodulation, and displays a recommendation. The frequency can also be typed in MHz (confirm with **Enter**), adjusted with the ±100 kHz / ±1 MHz buttons, or with the mouse wheel over the spectrum (Shift+wheel: ±1 MHz).
2. **Sample rate**: the visible bandwidth (2 to 20 MHz; up to 40 MHz with the bladeRF). The wider it is, the larger the recordings.
3. **Gains**: with the HackRF, recommended starting values are LNA 16 and VGA 20, with the amplifier off; with the bladeRF, a single gain (start at 30 dB). **🎚️ Auto gain (10 s)** adjusts the gain while the signal is transmitted: it decreases on saturation (or when the peak exceeds −3 dBFS) and increases at the end if the signal remains weak.
4. **▶ Start**. The **spectrum** (top) shows power per frequency, with the smoothed spectrum in green. The **waterfall** (below) keeps the history, with time flowing downwards. An FM station appears as a wide continuous band, a remote control as a short trace.
5. **Indicators**: **ADC clipping** must stay at 0 % (otherwise reduce the gain); **Lost blocks** must stay at 0 (otherwise the computer cannot keep up: reduce the sample rate). **Channel level** and **Peak** give the power of the signal being listened to.
6. **Listening**: **WFM** (FM radio), **NFM** (walkie-talkies, amateur radio) or **AM** (aviation) demodulation. A **click** on the spectrum selects the signal (the blue area shows the demodulated channel); a **double-click** re-centres the radio on it. The **squelch** mutes the audio below a threshold.
7. **Recording** (bottom of the panel): name, antenna and filter used, duration, then **⏺ Record**. During recording, **📍 Marker** timestamps an action ("up button"…). The recording (raw IQ: .cs8 with the HackRF, .cs16 with the bladeRF) then appears in the Captures tab; a **red alert** reports a saturated recording.

### Sweep: locating transmissions

![Sweep from 2.38 to 2.5 GHz: Wi-Fi channels (max-hold in yellow) and history](docs/img/balayage.webp)

- **Sweep**: choose a range (up to 1–6000 MHz) and a resolution, then **▶ Sweep**. The swept spectrum keeps the maximum in yellow (max-hold); the waterfall and the peak list fill up. Clicking a frequency sends it to the Live tab.
- **Survey**: choose a range, a number of passes and a note ("night", "ANT500"), then **📋 Run survey**. The result is a per-band table showing the **peak** (dBFS), the **margin** above noise, the **occupied** share of the band and its **activity** (share of passes in which it transmits). Surveys are saved; the **Compare with** list compares two of them (day / night, antenna A / B), and **🗑 Delete this survey** removes the one shown (after confirmation). Sweep artifacts (a peak at the edge of a 20 MHz step, at a recurring position) are discarded.

![Survey from 1 to 6000 MHz compared with another (difference column)](docs/img/inventaire.webp)

- **Exploring a band**: in the survey table, clicking a band (or **🔍 Explore**) sweeps it alone, finely (2.5 to 100 kHz bins) and for longer (15 s to 2 min), to narrow things down to one transmitter:
  1. a **band waterfall** (time flows downwards) shows who transmits when;
  2. the **transmitter** table gives, for each one, the frequency, the width, the margin above noise, an **activity over time** strip, the **pattern** (permanent, regular bursts every N s, irregular bursts, a single emission) and a **likely type** inferred from frequency and width (PMR446 channel, FM station, aviation channel, 868 MHz sensor, LoRa, X3D, Wi-Fi…). The two frequencies of an FSK signal, which transmit at the same moments, count as one transmitter;
  3. **🎧 Listen** opens Live tuned to the transmitter (suitable width, WFM, NFM or AM demodulation depending on the type, radio's centre spike kept away);
  4. **⏺ Capture and analyse** records the transmitter (2 s if permanent, otherwise long enough to see at least two bursts, 20 s at most), locates its bursts in the capture and opens it in the Captures tab with the strongest one selected and the automatic analysis running. For a known profile (X3D), **frame comparison** separates devices sharing the frequency: that is the single-device level.

  Pattern and activity come from the sweep, in 0.1 s slots: a shorter emission counts as one slot. A weak transmitter (less than 14 dB above noise) has an uncertain pattern, flagged as such. Several devices on the same frequency show only once in the table: they are separated at analysis time, by their frames.

### Cell towers: identifying nearby 2G to 5G towers

**Search.** Tick the bands (700, 800, 900, 1800, 2100, 2600 MHz, and 3.5 GHz for 5G), set the antenna setup in use (📡, top right), then start **▶ Search**. The tool captures each band in 20 MHz slices (12 MHz for 5G) to detect cells, then takes a capture centred on each carrier to read its messages. The gain adjusts automatically (HackRF VGA, bladeRF single gain). A full search takes 2 min 05 s to 2 min 20 s (25 to 40 s of it for 5G at 3.5 GHz): captures are decoded on several CPU cores, at low priority, while the radio records the next ones; it takes longer when the processor is busy with other work. Searches are saved. In the left panel, the bands, the note and the **Search** button come first; gains, capture duration and decoding options are under **Advanced settings**; two of these options, ticked by default, add reading the 3G carriers and measuring the 4G uplink.

**Overview.** At the top of the results, the 🪪 **Overview** card gathers all cells, 2G, 3G, 4G, 5G (including below 3 GHz) and NB-IoT, in one table: operator, radio identifier (BSIC or PCI), area (LAC or TAC), cell identity, SNR, clock offset, load (4G) and watch verdict. The following sections give the details, by generation: 2G beacons, 3G, 4G table, 5G, then connected devices and synchronisation. The sections added after 4G (3G, 5G below 3 GHz, connected devices, synchronisation) and the 4G table are collapsed by default; their state is kept from one refresh to the next. The operator cards also count its 3G, its 5G below 3 GHz and its NB-IoT.

**Base stations.** The 🗼 **4G base stations** card groups 4G cells by station (eNB, taken from the cell identity: ECI = station × 256 + sector) and by operator: bands carried, cells received (frequency, sector, PCI, SNR, load), best SNR, and the number of earlier searches (among the previous 300, those that explored one of its bands) in which the station was already seen. A station often carries several bands and three sectors. Idea taken from NetMonster; station numbers stay in the interface and are never sent to the assistant. Grouping is done in 4G only, where the standard splits the cell identity in a fixed way: in 5G, the part of the identity (NCI) reserved for the station (22 to 32 bits) is chosen by each operator and not broadcast; in 3G, the identity gives the controller (RNC), which drives many sites; in 2G, it has no standard structure.

![Watch, operator cards and overview of a search (anonymised data: a 001-01 test station is flagged)](docs/img/cells-overview.webp)

**Operators and announced carriers.** The cards at the top of the results summarise each operator (cells, carriers, PLMN); clicking a card, or using the **Operator** menu, filters the whole page. The "📣 What the network announces" section lists the 4G carriers declared by each operator (✓ received, ✗ not found) and whether it announces 5G, 3G or 2G. With the "Chercher ensuite les porteuses annoncées" option (enabled by default), each carrier announced but not found is captured again for one second with more sensitive detection. A carrier that is still missing is usually not transmitted locally: operators often announce the same list across a whole region.

![What the network announces: carriers declared per operator (✓ received, ✗ not found)](docs/img/cells-annonce.webp)

**2G details.** In the 900 and 1800 MHz bands, **GSM beacons** (2G) are detected then read from a 2 s capture: synchronisation (BSIC, frame number), system information SI1 to SI4 (**operator**, **LAC** area, cell identity, neighbours, reselection parameters, access restrictions), **SI2quater** (4G and 3G carriers the beacon sends phones back to, with their priorities: "Back to 4G" column), SI3 GPRS indicators, and paging (counted). The **CBCH** (cell broadcast) announced in SI4 is read when it sits on the beacon carrier: area name, public warnings.

![2G beacons: operator, LAC, cell, BSIC, reselection and paging (synthetic beacons)](docs/img/cells-2g.webp)

**4G details.** The 4G table is sorted by frequency; the 🔍 button displays a cell's details (decoded messages, transmitter clock, centre subcarrier, software signature, load, paging). The clock is also tracked **across searches**: a small chart shows the offset measured for the same cell (same frequency, same PCI group) in every saved search, with the ±0.05 ppm tolerance band, and says whether the offset is stable or changes from one search to the next (a sign of an unreliable measurement). A cell whose SIB1 was never read also gets its 🔍 once it has been measured twice. Information read for each cell (broadcast by the tower to every phone):
- **synchronisation** (PSS/SSS): physical identifier **PCI**;
- **MIB**: carrier bandwidth (1.4 to 20 MHz), number of antennas (1, 2 or 4);
- **SIB1**: **operator** (**PLMN** = **MCC**, country code, + **MNC**, network number, for example 208-15; a shared tower announces several), tracking area **TAC**, cell identity (**ECI** = base station number × 256 + sector number), band;
- **other SIBs** ("Lire aussi les autres SIB" option, enabled by default), with pycrate: SIB2 (transmit power, **5G NSA**, access restrictions), SIB3 and SIB5 (priorities, the operator's **other carriers**), SIB4 (number of neighbouring cells, without their identifiers), SIB6 and SIB7 (**3G** and **2G** still announced), SIB24 (**standalone 5G**), SIB10 to 12 (FR-Alert / ETWS **warnings**), SIB16 (**network time**, compared with the PC's). Without pycrate: SIB list and raw bytes;
- **paging**: counted, never identified;
- **LTE-M**: announced in the MIB (a SIB1 dedicated to connected devices);
- **uplink** (phones → station): energy only, over 0.4 s, in 180 kHz × 1 ms blocks: share of data blocks in use, control at the edges (PUCCH), access bursts (PRACH). Seen from here, a phone near the antenna dominates;
- **load**: share of the data channel's resource blocks (RBs) that carry signal, over 200 ms, with the peak and the average size of the control region (CFI). Measured from energy only, without decoding anything or telling any phone apart, when a capture holds the whole carrier. Neighbouring cells of the same operator on the same frequency add their energy: the value is an upper bound, marked "≤" when the signal is weak (SNR < 6 dB).

![Detailed 4G table: PCI, antennas, operator, TAC, station, signal, load, SIBs read (anonymised data)](docs/img/cells-4g.webp)

**5G details** (3.5 GHz, n78; the whole band is captured in 12 MHz slices):
- **synchronisation blocks** (SSB): physical identity **PCI**, transmitted beams, period, and the station's **clock**;
- **MIB**: frame number, cell barred or not;
- **SIB1**: **operator** (PLMN), **TAC** area, cell identity (**NCI**), carrier extent, TDD frame, SSB power, access threshold, announced SIBs. Its repetitions are added up, which makes it readable even below the noise;
- **SIB2 to 5**: reselection priorities, other 5G carriers, announced 4G carriers;
- **activity**: **load** (partial view: only the captured width, about 17 MHz, is seen) and **paging** (counted, never identified; in 5G NSA, phones are paged through 4G, only those in 5G standalone are paged here).

How they are read is described in [Measurement methods](#measurement-methods).

If the SIB1 remains unreadable, the operator is inferred from the frequency block Arcep assigned to it (SFR 3490–3570, Bouygues Telecom 3570–3640, Free 3640–3710, Orange 3710–3800 MHz). When several synchronised cells overlap with none dominating, only the presence of the signal is reported. The power sweep ("occupied blocks") is shown for information only: at night a lightly loaded cell may not show up there while its SSBs remain readable.

![5G section: SIB1, SIB2 to 5, activity and clock of each cell (anonymised data)](docs/img/cells-5g.webp)

**5G below 3 GHz.** In the 4G band captures (700 to 2600 MHz), 15 kHz SSBs (case A, at most 4 beams) are searched on each band's synchronisation raster (GSCN): 5G sharing a 4G carrier (**DSS**) or a standalone 5G carrier. PCI, beams, MIB and clock; the SIB1 of these cells is not read. The operator is, from most to least reliable: the one whose 3.5 GHz 5G cells list this carrier (SIB4); the one owning the 4G carrier that contains it (DSS); the one announcing a 4G carrier there (SIB5) that is not received, probably switched to 5G.

**3G (UMTS).** Each 3G carrier announced by 4G (SIB6) is captured for 0.8 s: synchronisation (P-SCH), scrambling code (all 512 tried on the CPICH pilot), then broadcast channel (BCH, convolutional code, CRC): MIB (operator), SIB3 (cell identity: RNC controller number and cell number; access), SIB19 (priorities towards 4G). An announced but silent carrier has usually been handed back to 4G.

**Connected devices.** **NB-IoT** carriers (180 kHz) are searched in the 700, 800 and 900 MHz bands (NPSS synchronisation, cell identity from the NSSS) and placed relative to 4G: inside a carrier, in its guard band, or standalone.

**Synchronisation between stations.** The ⏱️ card follows, search after search, the share of aligned cell pairs: frame timing in 4G (per operator), SSB half-frame start in 5G TDD. A GPS-locked network stays aligned within a few tens of µs.

![3G, 5G below 3 GHz, connected devices and synchronisation between stations (synthetic data)](docs/img/cells-3g-iot.webp)

**Radio clock.** Base stations are GPS-synchronised: their apparent frequency offset measures the **radio clock error** (in ppm) and its drift during the search (indicator at the top of the results). This value is saved as a **calibration**, one per radio (`captures/calibration.json` for the HackRF, `captures/calibration-bladerf.json` for the bladeRF); the Live tab uses it to correct the tuning ("Correct the radio clock" option) and LTE capture analysis takes it into account. The same 4G decoder is used in capture analysis (**LTE / 4G** mode, or **Auto** in a 4G band).

**Comparing two searches.** The **Comparer avec** (compare with) list in the left panel compares the search shown with another one, band by band: mean SNR difference, cells seen on one side only, SIB1s read on each side, and per-cell details. It is used to compare two antennas or two locations.

![Comparison of two searches, band by band](docs/img/cells-compare.webp)

**Vigie (watch).** The **vigie** (🛡️, at the top of the results) examines each search for indicators of a fake cell tower; each indicator is explained and graded strong, medium, weak or informational (two medium indicators count as a strong one). When indicators are medium or strong, it gives a **likely profile**: **IMSI catcher** (collects phone identities), **SMS blaster** (sends an SMS to every nearby phone), both, or unknown type. In the table, 🛡️ marks the cells concerned, 👯 a duplicate PCI and 👻 a receiver ghost (radio artifact, discarded). A recent 2G guard alert (medium or strong, within the last 24 h) is repeated there in red; a click opens its events. Some checks rely on previous searches, others do not; details are given in [Fake cell towers (IMSI catcher, SMS blaster): what is detected, what is not](#fake-cell-towers-imsi-catcher-sms-blaster-what-is-detected-what-is-not).

**Veille (periodic watch).** The **veille** (🛡️ Veille card in the left panel) re-runs the search every 5 minutes to 1 hour. It never uses the radio during a Live session or a sweep: the round is postponed, or interrupted if a Live session starts. Each round is saved in `captures/cells/` (about 0.2 MB); the watch runs as long as the server is running. The log and the 📋 **What changed** card sit below the search results, in a collapsed section whose title summarises the watch (rounds, alerts).

**2G guard.** The **2G guard** (📡 2G guard card in the left panel) monitors GSM beacons continuously, every 10 seconds to 1 minute: 0.25 s of capture per 20 MHz slice of the 900 and 1800 bands, and a beacon search (light computation). It targets **passing** fake stations, such as an SMS blaster in a vehicle, that the periodic watch may miss between two rounds. A **new** beacon (absent from saved searches and from what the guard has already seen for a long time), strong enough (12 dB) and seen twice in a row, is **read in detail**: a few seconds on the beacon (system information, control blocks), then 2 s on its uplink and on a known beacon's uplink, to count phone bursts. The vigie judges it and derives a profile. When the beacon disappears, the guard summarises its **passage** (duration, level rising then falling). An alert is raised as soon as a sign is medium or strong. The guard hands over the radio as soon as the user starts Live, a sweep, a search or an exploration, and during each watch round; it resumes on its own when the radio is free. So that a fake station already present at start-up is not learned as "known", run a search beforehand. Log: `captures/garde/`. The table of beacons seen and the events sit below the results, in the collapsed 📡 **2G guard** section.

**Watch log.** It opens with two charts: the number of cells at each round (with the rounds where the watch found indicators), then each operator's average 4G load (per-cell detail on hover). It records, for each round, the verdict, the indicators and the number of cells that appeared or disappeared (list on hover; a click opens the corresponding search); an alert, together with a browser notification if permitted, is raised on any medium or strong indicator. A row's 🗑 button removes that round from the log, and **Clear the log** removes them all. When “also delete the searches made by these rounds” is ticked, the searches made by the watch are deleted too; never the ones started by hand. The “What changed” summary is computed from those searches.

![Watch log: cells and watch verdicts at each round, 4G load per operator (anonymised data)](docs/img/veille-journal.webp)

**What changed.** The 📋 **What changed** card summarises a period (1 h, 6 h, 24 h or 7 days) against the previous one, from all saved searches: new and regular, disappeared, or intermittent 2G, 4G and 5G cells (for each, in how many of the searches that explored its band it was seen: a distant cell seen once in three is not "new"), watch signs (persistent or isolated), new or gone **4G base stations** (same rule: regular over the period and never seen before, although their bands were explored) and each operator's average 4G load.

![What changed: intermittent cells, watch signs and load (anonymised data)](docs/img/veille.webp)

> ⚠️ The TAC and ECI (in 2G: the LAC and cell identity; in 3G: the RNC and C-ID; in 5G: the TAC and NCI) make it possible to locate the towers precisely on public maps, and therefore approximately the reception site: these results must not be published. For the same reason, the Claude assistant never receives the PCI, TAC or ECI.

### Captures & analysis: analysing a recording

**1. Opening a capture.** The list on the left shows all captures, with search by name, note or frequency; the checkboxes allow bulk deletion. The **Import** button accepts PortaPack (.C16/.C8 + .TXT), RTL-SDR (.cu8), GNU Radio (.cf32) and 16-bit (.cs16, such as the bladeRF's) files.

![An open capture: list, header, settings and spectrogram](docs/img/captures.webp)

![Spectrogram of a capture with a selection around a burst](docs/img/captures-selection.webp)

**2. Spectrogram.** Frequency is on the horizontal axis and time flows downwards. The header shows the name (editable), the capture details and indicators (level, noise, peak, saturation), the Antenna and Filter fields, and the notes. A **rectangle drawn** with the mouse around a signal defines the selection (dotted frame), which allows **🔍 Zoom to selection**, returning to the **full view** or **✂ Keep this portion** (creates a new cropped capture without modifying the original). **FFT size**, **Mean / Peak** and **Contrast** control the display. The lower spectrum shows the mean (blue) and the maximum (yellow), with the selected band highlighted.

**3. Analysis.** In the **Selection** card, the **Auto** mode followed by **⚙ Analyse** successively tries ADS-B, Zigbee, LoRa, TETRA and LTE when the band allows it, then chooses OOK or FSK from the instantaneous frequency. A long analysis can be interrupted with **⏹ Stop**, and starting a new analysis stops the previous one. On a very choppy signal (noise, Wi-Fi), the pulse search stops after the first 300,000 transitions and says so. A mode can also be forced, the threshold adjusted, and the demodulated selection **played** (🔊) or **exported** (.cs8, in 8 bits even for a bladeRF capture, or PortaPack).

![OOK analysis of a remote-control burst: summary, envelope, instantaneous frequency](docs/img/analyse-ook.webp)

![FSK analysis of the same code: the frequency alternates between two values](docs/img/analyse-fsk.webp)

The results include:
- a **summary**: modulation, bit rate, pulse durations and an explanation (here PWM, common on 433 MHz remote controls);
- the **envelope** (amplitude) and **instantaneous frequency**: in OOK the envelope switches on and off; in FSK the frequency alternates between two values;
- the **I/Q constellation** and the **spectrum of the extracted channel**;
- the **decoded packets**, in PWM and NRZ, in hexadecimal and in bits. **×5** means 5 identical repetitions, i.e. the remote's code.

In **LTE / 4G** mode, a cell-tower capture is read up to SIB1 (operator, area, identity), with the same decoder as the Cell towers tab and the clock correction of the radio that recorded it.

![LTE / 4G mode on a capture: test cell 001-01 read up to SIB1](docs/img/analyse-lte.webp)

In **TETRA** mode, digital professional radio base stations (usually between 380 and 470 MHz) are read from what they broadcast in the clear to all terminals:
- **identity**, in the synchronisation block: country code, network code, colour code (which tells neighbouring base stations of the same network apart);
- **use of each timeslot** (control, traffic, idle), from the AACH of every burst (Reed-Muller (30,14) code), with its changes during the capture: you see whether the base station is idle, carries a communication or only signalling;
- the control channel's **SYSINFO broadcast messages** (like the SIBs in 4G): **whether air-interface encryption is offered**, **advertised services** (voice, data), location area and main carrier;
- **what is never read**: communications, and PDUs addressed to a terminal (point-to-point signalling, short messages), which are only counted by type and by encryption mode (two header bits located before the address), without opening their content or recipient; this shows the encrypted share, broadcast messages always being in clear.

The decoder demodulates the π/4-DQPSK at 18,000 symbols/s, then descrambles, deinterleaves and runs the convolutional code (Viterbi) before checking the CRC. The assistant receives the country, timeslot use, services and security, but not the network code, colour code or location area: for a local network (city, public transport), they would reveal where the reception takes place.

**4. Field-by-field detail.** For LoRa / LoRaWAN, Zigbee, ADS-B and Delta Dore frames, the 🔍 button displays the detailed decoding: a byte strip coloured by certainty level (**standard**, **inferred**, **hypothesis**, **unknown**, **encrypted**), followed by a table (position, raw bytes, field, value, explanation). Hovering over the strip highlights the corresponding row. For Delta Dore X3D, the remote's command is read (**up**, **stop**, **down**); the bytes that follow it change at every press and sign the frame: it can be read, not rebuilt. The command sent by the Tydom box remains unreadable.

![LoRaWAN frame (synthetic) detailed field by field](docs/img/lora-detail.webp)

![Zigbee demo: decoded 802.15.4 frames, one frame detailed](docs/img/zigbee.webp)

For Zigbee, the table shows the channel, the FCS (✓ = intact frame), the type, the PAN and the addresses; 🔒 marks an encrypted payload. If the network key is set in `.env` (see [Decrypting a Zigbee network](#decrypting-a-zigbee-network)), the frame is decrypted (🔓). The capture must be made at 8 MHz or more; with no selection, every channel of the band is analysed.

For ADS-B, each aircraft takes one row: ICAO address, callsign, squawk, altitude, speed, track, vertical rate, position, message count and signal; a map plots the positions of aircraft that sent at least two.

![ADS-B: aircraft identified (reference messages), callsign, altitude, speed, position](docs/img/adsb.webp)

**5. Markers: correlating actions with frames.**

![Markers as blue bands on the spectrogram and in the Markers card (synthetic X3D frames)](docs/img/reperes.webp)

A selection drawn over the duration of an action fills in the marker's **start** and **end** in the **Markers** card; the action is then described ("Tydom app: up") and confirmed with **Add** or **Enter**. A marker without an end corresponds to a single instant. Markers appear as blue bands on the spectrogram; clicking one in the list re-selects its range. Markers can also be placed during recording (📍 in the Live tab) and edited afterwards; they are passed to the assistant.

**6. Packet comparison.**

![Comparison of Delta Dore X3D frames (synthetic): transmitters, counter, CRC, variable bytes and markers](docs/img/comparaison-paquets.webp)

Choose a **protocol** (the predefined **Delta Dore X3D** profile, or **Custom**: frequency, bit rate, sync word, length), then **🧩 Compare**. Frames are aligned and grouped by transmitter and type (coloured badges); bytes that change are highlighted, the **CRC** is checked (✓ / ✗) and the **counter** is decoded. Reception errors are corrected by voting between repetitions ("×5"). Frames falling within a marker carry the action's name. A timeline shows one line per burst; in custom mode, the CRC is located automatically.

**7. Claude assistant** (bottom of the page, if an API key is configured): it answers questions about the open capture, in the interface language. It has access to the spectrogram, the selection and the latest analysis, and can run analyses itself; "Show in the tool" reproduces its analysis in the interface.

### Learn

![Learn tab](docs/img/apprendre.webp)

A guide in 15 sections, in French or English depending on the interface language: I/Q samples, gains, reading a spectrum and a waterfall, modulations, hands-on exercises (433 MHz remote control, Delta Dore X3D protocol, ADS-B aircraft, 2G to 5G cell towers and connected devices), fake cell towers (table of indicators and what they betray), using the PortaPack in the field, measurement pitfalls, surveys, legal framework, glossary. A table of contents leads to each section; sections fold (their state is kept in the browser), and the most technical explanations are folded under “In detail”. Two diagrams show the receive chain and the grid of a 4G carrier. On hover, an abbreviation underlined with dots shows its definition; a click opens the glossary.

## Fake cell towers (IMSI catcher, SMS blaster): what is detected, what is not

A fake cell tower presents itself as an operator tower, more powerful than the real ones, so that phones connect to it. Two uses are known:

- **IMSI catcher**: collect the permanent identity (IMSI) of nearby phones, track them, sometimes push them to weakly encrypted 2G to listen in. In 4G, 5G or 2G; it may stay in one place for a long time and tries to go unnoticed.
- **SMS blaster**: a 2G station (in 2G the phone does not check the network) that draws in every phone in a neighbourhood, sends them an SMS, often phishing, then releases them. Often in a vehicle, so only a few minutes in one place; it often jams 4G to push phones to 2G.

The vigie (watch) in the Cell towers tab works in **receive-only** mode: it analyses what towers broadcast to everyone. Most indicators apply to both. The tables below give, for each scenario, the check that reveals it, the indicator level and the required conditions. Two medium indicators count as a strong one. **No indicator is proof**: a new legitimate tower, maintenance work or a distant cell can also produce them.

"Reference": earlier searches (up to 60); "same search": the other cells received at the same time. Reference-free checks are active from the very first search.

Several checks are taken from phone-side tools, restricted to what towers broadcast: [Rayhunter](https://github.com/EFForg/rayhunter) (EFF) for priority-based downgrade and incomplete SIB1, [SnoopSnitch](https://github.com/srlabs/snoopsnitch) (SRLabs) for GSM beacons (codes A1, A2, A4, K1, K2, T1, R1, R2 of its score). Hovering an indicator marked ⓘ shows the rule, its version, its origin and its known false alarms.

### Likely profile: IMSI catcher or SMS blaster

As soon as the vigie finds medium or strong indicators, it gives a likely profile, based only on the indicators that tell the two uses apart:

| Profile | Indicators leading to it |
|---|---|
| **SMS blaster** | 2G beacon whose control blocks assign a channel to a phone back to back (registrations, then SMS), especially with no paging; 4G jamming, if a suspicious 2G beacon goes with it; area (LAC) that keeps changing on the same station; passing beacon whose level rises then falls (moving transmitter) |
| **IMSI catcher** | medium or strong indicator on a 4G or 5G cell (known SMS blasters only transmit in 2G); hardware-only indicators (clock, centre spike, example settings, desynchronisation) count for half: one alone is not enough; paging by IMSI; very frequent periodic re-registration (T3212), to see phones again often; desynchronised 4G or 5G cell |
| Both | indicators from both rows |
| Unknown type | only shared indicators (new 2G beacon, isolated area, clock, PLMN…) |

The profile is a lead, not a verdict: only a few indicators tell the two uses apart, and the back-to-back registration thresholds could not be calibrated on a real SMS blaster. It also appears in the watch log and its alerts. The vigie only reads the **type** of control messages: no identity, no SMS content (sent on a dedicated channel, never decoded).

### Detected scenarios

| Scenario | Indicator | Level | Conditions |
|---|---|---|---|
| Software base station (srsRAN, OpenAirInterface) **left at defaults** | test PLMN 001-01; SIB2/SIB3 settings identical to the software's example file; announced reference power ≤ 5 dBm | strong; strong from 70 % of settings, medium from 50 %; medium | no reference; SIB2 read |
| Software station **without GPS** (ordinary oscillator), even with a real PLMN | clock offset from all other cells (beyond 0.1 ppm, against ±0.05 ppm for a base station), confirmed by a second, shifted capture (both measurements within 0.03 ppm, or 10 % of the offset) | strong (medium without re-check or if the two measurements disagree); weak if the signal is below 3 dB (measurement too imprecise); one level lower if the same cell gave very different offsets (over 0.3 ppm apart) in earlier searches | no reference; MIB read; several cells in the search to measure the radio drift |
| Software radio **leaking its oscillator** | spur on the centre subcarrier, which the standard leaves empty (> +8 dB above noise) | strong if seen in 2 captures, otherwise medium | no reference; carrier entirely inside a capture and away from its centre |
| **Single transmit antenna** hardware | 1 antenna port when all the operator's cells have 2 or 4; narrower bandwidth than its own | medium; weak | at least 3 cells of the operator (reference or same search) |
| Fake tower **not connected to the operator's network** (general case) | no paging in ≈ 1 s while the operator's other cells (failing that, all cells) broadcast enough for this silence to be unlikely by chance: at least 3 pages expected (under 5 % chance of seeing none), 4.6 for a medium indicator (under 1 %). Each operator sets its own paging occasions: a lightly paged cell is not compared with a heavily paged operator | medium (≥ 4.6 expected) or weak (≥ 3); one level lower if the same cell was broadcasting paging in at least 2 previous searches | no reference; SIB2 read; cell received at ≥ 5 dB; at least 2 other cells with paging |
| Paging **by IMSI** | pages by permanent identity, rare on a real network | weak (medium from 3) | no reference; paging read |
| **New tracking area** to force re-registration (almost always needed to get the IMSI) | TAC never seen for the operator; TAC shared by no other cell of the operator in the same search | medium if the cell is strong (≥ 10 dB), otherwise weak | at least 3 cells of the operator |
| **Clone of a real cell** (same PCI, same frequency) | second transmitter with the same PCI at another frame timing (👯) | strong (within 6 dB), medium down to −20 dB; weak if the cell was seen in several captures and the second transmitter in only one | no reference; the original cell must be received; frames more than 62 µs apart |
| Clone of the **cell identity** (ECI) with another PCI | same ECI already seen with another PCI on the carrier; ECI changed for a known frequency and PCI | medium | reference or same search |
| Fake tower **giving itself priority** | reselection priority different from what the other cells announce for this carrier; much lower access threshold; minimal configuration (few SIB types); SIB2 signature unlike the operator's | medium; weak; weak; weak | at least 3 cells of the operator |
| Transmitting on **another operator's frequency** or an unknown carrier | operator on a carrier so far used by another; carrier never seen nor announced (SIB5) | strong; medium if strong, otherwise weak | reference (band searched at least twice) |
| **New, strong** cell | never seen in previous searches; signal much stronger than the operator's best cell in the band | weak | reference (at least 2 searches) |
| **Invented base station** | new cell whose station (eNB) was never seen for the operator (a new band on a known station is not flagged) | medium if received strongly, otherwise weak | reference; at least 3 stations of the operator already known |
| **Announced downgrade** to 2G or 3G | 2G (SIB7) or 3G (SIB6) neighbours at a higher reselection priority than the cell's best 4G priority (SIB3, SIB5); 4G priority unreadable; announced below 4G | strong; medium; info | no reference; SIB3 or SIB5 read to compare |
| Station set up **in a hurry** | SIB1 scheduling only one SI message (no reselection SIB3/SIB5) | weak | no reference; SIB1 read |
| **Unknown** or **foreign** PLMN | unknown French network; foreign country (normal only near a border) | medium | no reference; SIB1 read |
| **Fake 2G station** (GSM) | new GSM beacon; beacon clock offset (> 0.5 ppm) | medium (strong beacon) or weak; medium, strong above 1 ppm if the decoding capture (another centre) finds the same offset, weak otherwise | beacon: reference of at least 2 searches with the 900/1800 bands; clock: no reference |
| **Software 5G station without GPS** | cell clock offset from the radio drift measured on 4G (or, without 4G, from the median of the 5G cells): beyond 0.2 ppm, a wider threshold that reflects the precision of a measurement on the SSBs alone | strong if found again on a 2nd capture, otherwise medium | no reference; MIB read; 4G cells in the search, or at least 3 5G cells |
| **Fake 5G station** compared with the reference | cell (frequency and PCI) never seen; area (TAC) never seen for the operator; identity (NCI) changed for a known frequency and PCI; SIB2 changed (priority, access threshold); SIB1 without other SIBs, or SIB5 without 4G carriers, when the operator's other 5G cells announce some | medium if received strongly, otherwise weak; same; medium; weak; weak | reference of at least 2 searches including 5G (new cell); SIB1 or SIB2 to 5 read |
| **Fake 2G station** (GSM beacon contents) | test PLMN (MCC 001 or 999, the OpenBTS / Osmocom defaults); unknown or foreign PLMN; LAC area shared by no other beacon of the operator; empty neighbour list declared complete; reselection offset above 40 dB, or 20 to 40 dB while the other beacons stay at 10 dB or less (40 dB is common on real networks); paging by IMSI; no paging while another beacon broadcasts some | strong; medium; medium (strong beacon) or weak; medium; medium (weak with a single beacon to compare); weak (medium from 3); medium | no reference; system information read; LAC: at least 2 other beacons of the operator |
| **Fake 2G station** (settings and neighbourhood) | periodic re-registration (T3212) under 30 min, or under 1 h; none of the beacons it announces as neighbours announces it back; more than 80 paging groups while the operator's other beacons have 80 at most; same cell identity (area and number) as a stronger beacon on another channel (info if 15 dB lower: receiver image), or as the one seen on another channel in earlier searches | medium, weak; medium (strong beacon) or weak; weak; medium; medium | no reference (SI3 read); neighbours: at least 2 announced beacons read; groups: 2 other beacons of the operator; identity: same search, or reference with the 900/1800 bands |
| **Fake 5G station** (SIB1 and frequency) | test PLMN (MCC 001 or 999, the srsRAN / OpenAirInterface defaults); announced operator different from the holder of the frequency block; unknown or foreign PLMN; carrier extending beyond the operator's block; SSB outside the assigned blocks | strong; strong; medium; medium; medium (MIB read) or weak | no reference; SIB1 read, except for "SSB outside the blocks"; the frequency checks rely on the Arcep plan and only apply in France (PLMN 208, or PLMN not read) |
| **SMS blaster**: back-to-back registrations | share of control blocks (CCCH) assigning a channel to a phone (Immediate Assignment) above 25 %: with no paging and at least 3 times more than on the other beacons; more than the other beacons only; no paging only | strong (medium with no other beacon read); medium; weak | no reference; at least 20 control blocks read |
| **4G jamming** (to push phones to 2G) | in a band already searched at least twice with the same radio and antenna: at least half of the usual cells missing, or received level up by 10 dB or more | strong if both with a suspicious 2G beacon; medium if both, or missing cells with a suspicious 2G beacon; weak otherwise | reference; "usual" cell: seen in two thirds of the previous searches, at 6 dB or more |
| **Passing** fake tower (a few minutes; an SMS blaster in a car) | cells appearing then disappearing from one round to the next in the 🛡️ watch log (plus all checks above, every round); in 2G, a new beacon spotted by the 📡 guard within 10 to 60 s, read in detail, and its passage summarised: level up then down by at least 8 dB (and twice the variation of known beacons) within 30 min | — (log); passage: medium if the level rises and falls, weak otherwise | watch or guard running while it transmits; guard: beacon at 12 dB or more, seen twice in a row |
| Fake 2G station **drawing in phones** | access bursts (≈ 325 µs, counted without decoding anything) on the beacon's uplink, at least 1 per second and 3 times more than on a known beacon's uplink (strong at 5 times and 10 bursts) | medium or strong; weak with no comparison | 2G guard, uplink ticked |
| **Bare-minimum** fake 2G station | no mobile data announced (SI13, GPRS/EDGE) while every other read beacon of the operator broadcasts it | medium (2 comparison beacons), weak (1) | at least 3 types of system information read |
| 2G station **changing area** to force re-registrations | area (LAC) different from previous reads of the same station (same channel, same BSIC); changed several times | medium; strong | reference or guard reads |
| Beacon on **another operator's channels** | channel so far used only by another operator; channel in the middle of another operator's range, far from its own | strong; medium (weak if the other operator has fewer than 4 known channels) | reference (2 reads of the channel); ranges: at least 3 channels of the other operator and 2 of its own |
| 4G station **without a common time clock** | frame timing more than 100 µs away from every other cell of the same operator in the same capture, when the operator synchronises its cells (≥ 3 pairs aligned within 40 µs, ≥ 90 %) | strong if seen in 2 captures, medium otherwise | at least one other cell of the operator in the same capture; operator synchronised according to the reference and the search |
| **Desynchronised** 5G station (at 3.5 GHz, TDD, all stations transmit in step) | SSBs more than 100 µs from the half-frame start of the other cells in the same capture, which are aligned with each other; with only one other cell, both are flagged | strong (MIB read) or medium; weak with only one other cell | at least 2 other 5G cells in the capture |
| 2G station that **keeps phones** on 2G | beacon announcing no 4G carrier (no SI2quater, or SI2quater without 4G) while the operator has 4G here; 2G priority above 4G; announced 4G carriers all missing from the search | medium; medium; weak | no reference; SI3 and SI2quater read; the operator's 4G received in the same search |
| **Fake 3G station** (UMTS) | test PLMN; unknown PLMN; cell of another operator than the one announcing the frequency; 2G or 3G priority above 4G (SIB19); clock more than 0.3 ppm from the radio drift | strong; medium; weak; medium; weak | no reference; carrier announced by 4G (SIB6); 3G MIB read |
| Station **taking the time from its PC** | broadcast time (SIB16 in 4G, SIB9 in 5G) more than 5 min off while other cells are on time; 5 s to 5 min off; wrong GPS−UTC offset | medium (weak without another cell on time); weak; weak | no reference; PC clock set by NTP (if all cells are off together, the PC is flagged) |
| Phones **turning up in numbers** at a 4G cell | access bursts (PRACH) on the uplink far more numerous than usual (3 times the median, and at least 5 more per second) | weak | reference of at least 3 searches of the same uplink |
| **5G station below 3 GHz** without GPS | clock more than 0.3 ppm from the radio drift | weak | no reference; SSBs read in the 4G captures |

### Scenarios not detected or poorly detected

| Scenario | Reason |
|---|---|
| What the fake tower does **to a single phone**: IMSI request, "4G not allowed" reject, redirection to 2G or 3G, no ciphering | messages addressed to that phone only, invisible to radio listening; only a phone-side tool sees them (the EFF's Rayhunter, SnoopSnitch on rooted Android) |
| **Passive** IMSI catcher (listens without transmitting) | no transmission to receive |
| **High-end** fake tower: real base-station hardware (2 or 4 antennas, no spur), GPS clock, settings and neighbours copied from a real cell, same tracking area (TAC) as the neighbouring cells | all physical and configuration checks pass; what remains is the lack of paging and, if it clones an audible cell, the duplicate PCI |
| Fake tower that **forges paging** messages | it can broadcast any paging; the "no paging" check only sees absence |
| **Clone** of a cell that is **not audible here**, or received more than 20 dB below the clone | the second transmitter with the same PCI is not visible |
| Clone **synchronised** within 62 µs of the real cell | mixed up with echoes and correlation sidelobes |
| Well-configured **standalone 5G** (NR SA) or **3G** (UMTS) fake tower | in 5G: a station with a GPS clock, placed in the imitated operator's block, with its PLMN, area and SIBs copied, is not told apart; a clock offset below 0.2 ppm is not flagged; 5G paging is not read; 3G is only read on the carriers announced by 4G (SIB6): a fake 3G on another frequency is missed |
| **Bands not searched**: 1500 MHz (B32), 2600 MHz TDD (B38), 2G 850/1900, 5G at 26 GHz (beyond the radios' range), or unticked bands | no capture; below 3 GHz, 5G is only seen through its SSBs and MIB (SIB1 not read, its content not checked) |
| Fake 2G station on the **channel of an already known beacon**, with a GPS clock and copied settings (same LAC, neighbours, reselection) | the beacon is not "new", the clock is right and its contents look like the real beacons' (an identity copied onto **another** channel is flagged) |
| 4G **jamming** with no reference, or weak jamming | needs 2 previous searches of the band with the same radio and antenna; jamming that lets most cells through and raises the level by less than 10 dB is not seen; 5G bands are not examined |
| **SMS blaster** drawing in **few phones** during the capture, or weak beacon | the search's GSM capture lasts only 2 s and reads only 40 control blocks (the guard's detailed read: 6 s, all blocks); the uplink only sees phones close enough to the receive antenna; the shared indicators of a fake 2G station remain |
| **Content** of the SMS sent | never read, on principle (dedicated channel addressed to one phone): the vigie only sees the number of channel assignments |
| Fake tower active **between two watch rounds**, or while the watch and server are stopped | no search while it transmits; in 2G, the guard shrinks this gap to 10–60 s, except during Live, a sweep or a search (it hands over the radio) |
| Fake 2G station **already present** when the guard starts, with no saved search before | the guard learns beacons seen for a long time (10 passes over more than 30 min) as "known"; a saved search made earlier serves as reference |
| First searches (no **reference** yet) | the "area never seen", "unknown carrier", "new cell", "new GSM beacon" checks need at least 2 searches; reference-free checks still apply |
| **Weak** or **distant** fake tower (SNR below 5 dB) | paging and area checks weighted down; the MIB must be readable for any check |
| Receive antenna unsuited to the band | the cell is not received |

### Measurement methods

- **Transmitter clock**: each cell's frequency measured on its reference signal (CRS, specific to its PCI) to within a hertz; all real cells follow the radio's drift (HackRF warming up: about 0.2 ppm in 3 minutes), fitted robustly; a cell more than 0.1 ppm off is re-checked with a capture shifted by 3 MHz (if it disappears: ghost). Precision depends on the signal: at 12 dB two measurements agree within 0.01 ppm; around 1 dB they differ by 0.1 to 0.2 ppm, hence the 3 dB threshold for a clock indicator.
- **Centre subcarrier**: power of the centre bin compared with the expected noise, only when the carrier fits entirely in the capture and away from its centre.
- **Software signature**: about twenty SIB2/SIB3 settings compared with the example files published with srsRAN 4G and OpenAirInterface.
- **Paging**: read for ≈ 1 s at the occasions announced in SIB2; only counts are kept.
- **4G load**: power of each RB (excluding the CRS, after the control region), subframe by subframe. Each RB is judged against itself, because the channel and the radio's filter make the level vary by a factor of 10 from one end of the carrier to the other. Its floor is the 10th percentile of its power (capped at 3 times the noise estimated on the CRS). It is occupied if it exceeds that floor by a quarter of the local CRS power. RBs that are too weak and the central RBs of the synchronisation subframes are excluded.
- **Duplicate PCI**: synchronisation-signal correlation accumulated over 5 ms, search for a second peak outside ±62 µs, confirmed by the SSS.
- **5G**: the transmitter resets the phase at the start of each OFDM symbol (TS 38.211 § 5.4); seen from the receiver, the phase rotates from one symbol to the next (up to 180°), which is compensated before any measurement. The SIB1 is read again using the SSB timing (frame, half-frame, beam) and the radio clock error. The SIB1 is read from a 0.36 s capture centred on the CORESET#0 (given by the MIB); its repetitions, about every 20 ms, are added up until a valid message is obtained. SIB2 to 5 are searched for in the window the SIB1 assigns to them (period and length), in the SI search space, including when it lies in a CORESET of its own rather than the CORESET#0; a second capture (1.4 s at most) is taken if that window falls after the first one; their reference signals are counted from the carrier's point A, not from the CORESET#0 as for the SIB1 (TS 38.211 § 7.4.1.1.2). 5G load counts the occupied resource blocks in the downlink slots, with a noise floor taken from the uplink slots. 5G paging is only read in the CORESET#0, at the occasions announced in SIB1; the full TDD frame (first and second pattern, period up to 20 ms) classifies the slots, and an occasion that touches an uplink symbol is skipped (TS 38.304). The clock of a 5G cell is the median of the frequencies measured on its SSBs; from one capture to another it varies by ±0.03 to 0.06 ppm on real cells, hence a 0.2 ppm threshold. Above 2.74 GHz the HackRF adds narrow spurs (up to +35 dB) on a 625 kHz grid; falling inside the SSB, they biased this measurement by 0.17 ppm for some capture centres: they are removed before analysis (pure tones, subtracted without touching the rest of the signal). The radio drift is measured again on a 4G cell after the 5G pass, so that 5G measurements are bracketed instead of extrapolated. A measurement on fewer than 3 SSBs stays indicative (≈ in the overview) and is not a watch finding.
- **GSM beacons**: FCCH tone at +67.7 kHz at the exact multiframe rhythm; their clock is measured burst by burst (precision ±0.02 to 0.07 ppm); GMSK demodulation with an equaliser (MLSE), block decoding (convolutional code, interleaving, Fire code), neighbour frequency lists.
- **2G uplink** (guard): 2 s on the beacon's uplink channel (45 MHz lower in 900, 95 MHz in 1800), smoothed energy, threshold 8 dB above the median level; a 230–420 µs burst is an access burst (≈ 325 µs), a 450–650 µs one a normal burst. Nothing is demodulated; the known comparison beacon is measured with the same gain.
- **3G (UMTS)**: P-SCH by correlation, then all 512 scrambling codes tried on the pilot (CPICH) at the 15 slot positions; P-CCPCH extracted with OVSF code 256 no. 1; BCH: de-interleaving, Viterbi (K=9 convolutional code), 16-bit CRC; frame timing is tracked frame by frame (±1 sample), since the HackRF clock slides the signal by several chips in one second. MIB and SIBs decoded with pycrate (3G RRC grammar), SIBs reassembled from their segments.
- **NB-IoT**: NPSS searched every 100 kHz (two offsets, ±5 kHz), per-symbol correlation normalised by energy then differential (insensitive to a few kHz of offset), repeated every 10 ms; cell identity from the NSSS (504 × 4 sequences), kept if it reads consistently over two even frames; a carrier seen exactly 20 MHz from another with the same identity is a radio alias and is discarded.
- **5G below 3 GHz**: same chain as at 3.5 GHz, with 15 kHz subcarriers (case A: at most 4 beams) and the low-band synchronisation raster (1.2 MHz steps, three 50 kHz offsets).
- **4G uplink**: power of each 180 kHz × 1 ms block compared with its own floor (20th percentile); data blocks in use, control at the carrier edges (PUCCH), access bursts (PRACH, 6 blocks). Nothing is demodulated.
- **4G and 5G synchronisation**: each search records the frame timing of every 4G cell (to 1/1.92 µs, modulo 10 ms); only cells in the same capture are compared, which removes the radio's drift. In 5G (TDD), SSBs are brought back to the start of their half-frame (case C: symbols 2 and 8, 1/28 ms per symbol).

### Known false alarms that are filtered out

Receiver ghosts (a "cell" that only exists with one capture centre: wrong clock, SIB1 never read): re-checked with a shifted capture and discarded. The radio's own spur at the capture centre and the aliasing of a carrier that overflows the capture: excluded from the centre-spur measurement. Distant new cells or cells of a neighbouring area: weak indicators only. Distant GSM beacons seen intermittently: weak. A very weak 4G cell (SNR around 1 dB) whose clock seemed 0.2 ppm off: on a targeted capture its measurements ranged from 0.01 to 0.24 ppm; the clock is no longer an indicator below 3 dB, and a cell whose offset changes a lot from one search to the next is downgraded. NB-IoT carrier seen 20 MHz below the real one, with the same identity (HackRF alias): discarded. A well-received 4G cell with no paging at all in 1 s, at night: its operator broadcasts few (2 to 4 per second, against 15 to 40 for another one), and the same cell had some in the previous searches; the comparison is now made per operator, and the silence must be unlikely by chance. Control measurements on real searches: clocks within ±0.015 ppm, centre spur from −17 to −3 dB, 10 to 30 % of settings in common with the srsRAN/OAI examples, 2 to 60 pages per second with no IMSI, no duplicate PCI.

## Optional settings

### Enabling the Claude assistant

1. Create an API key at [console.anthropic.com](https://console.anthropic.com).
2. Copy `.env.example` to `.env` and set the key: `ANTHROPIC_API_KEY=sk-ant-...`
3. Restart `./run.sh`.

The default model is `claude-opus-5-5` with `medium` effort; these settings can be changed in `.env` (`HACKRF_LAB_MODEL`, `HACKRF_LAB_EFFORT`, from `low` to `max`). Each question is billed to the API account; a question that triggers several analyses costs more. Sent to Anthropic: the question, the capture's metadata and analyses, and the images if the option is ticked. The IQ file is never transmitted.

### Decrypting a Zigbee network

The Zigbee mode can decrypt the network layer (AES-128-CCM*) **of a network whose key you hold**:

1. In the Zigbee2MQTT configuration, `advanced.network_key` contains 16 numbers. Convert them to hexadecimal, in the same order, and write the result in `.env`: `ZIGBEE_NETWORK_KEY=…` (32 characters).
2. Optional: list the device names in `zigbee_devices.json` (`"0xieee_address": "name"`, taken from the `devices` section of Zigbee2MQTT); they then replace the addresses in the table.
3. Restart `./run.sh`. Each decrypted frame shows 🔓 and its content: commands, sensor reports, attribute reads.

The key stays on the local machine: it is neither sent to the Claude assistant nor written to captures or documentation. Without the key, only the headers can be read. Each frame's 4-byte integrity code (MIC) serves as a check: it is only valid with the correct key.

## Data privacy

- **Fully local processing**: IQ captures, surveys, markers, notes and analyses are stored in the project's `captures/` folder and are not sent anywhere. The git repository ignores them (except for three synthetic demos).
- The server only listens on the local machine (`127.0.0.1`): the interface is not reachable from the network. `HOST=0.0.0.0` should only be used to open it deliberately to the local network.
- The interface loads no resources from the Internet: no external fonts, scripts or analytics.
- The Zigbee network key (`.env`) and the device list (`zigbee_devices.json`) remain in these local files, which git does not track.
- **Sole exception: the Claude assistant**, and only when enabled with an API key. Each question sends the question, the metadata and the analysis results of the open capture (and the spectrogram image if the option is ticked) to the Anthropic API. For Zigbee, these results may include the decrypted frame content and device names. Never sent: the IQ file, the Zigbee key and aircraft positions (ADS-B). Without an API key, no data leaves the machine.

## For developers

### Tests

```bash
.venv/bin/pip install -r requirements-dev.txt   # once
.venv/bin/python -m pytest                      # 299 tests, about 3 min, no radio needed
.venv/bin/python -m hackrf_lab.reference enregistrer   # optional: real reference captures (HackRF required)
```

The tests (`tests/` folder) use synthetic signals and a test Zigbee key, with no radio plugged in. Several reproduce fixed defects to prevent regressions. They cover:
- reception and captures: automatic gain, cropping and capture size, markers, signal processing (FFT, NFM/AM demodulation, fast Live decimation at 20 Msps with no aliasing and no dependence on block boundaries), spectrogram and statistics;
- radios: selection and detection, 8- and 16-bit samples, single-gain auto gain, per-radio calibration, bladeRF unplugged or stalled, dropped samples;
- sweep: surveys (hackrf_sweep format, artifacts, bladeRF software sweep), band exploration (transmitters, merged FSK, rhythm, likely type, bursts);
- decoders: OOK/FSK, packet comparison and voting between repetitions (synthetic X3D frames), Zigbee (channels, frequency offset, inverted spectrum, Thread) and its decryption, ADS-B, LoRa (identification, full decoding, weak bursts);
- LTE: convolutional and turbo codes, rate matching, cell search, MIB and SIB1 with 1, 2 or 4 antennas, DCI 1A and 1C, 1.4 to 20 MHz carriers, aliases, sub-band extraction identical to direct indexing, SIB content, targeted search, load (occupied RBs, synthetic cell with known load);
- watch (vigie) and periodic watch (veille): synthetic fake cell, offset clock, ghosts, centre spur, srsRAN signature, paging, cloned cell (confirmed on two captures), isolated area, GSM beacons (detection, clock, full decoding of a synthetic beacon, rules, including those taken from SnoopSnitch), priority-based downgrade and incomplete SIB1 (Rayhunter), watch log (including a round whose search was deleted), period summary (new, disappeared, intermittent cells; persistent signs), GSM clock confirmed by the second capture, 5G NSA indicator compared per band, cell loads kept at each round, back-to-back registrations on a 2G beacon, 4G jamming (missing cells, rising level, other antenna excluded), IMSI catcher or SMS blaster profile, beacon without SI13, changing area, another operator's channel, desynchronised 4G and 5G cells (frame timing measured on two synthetic cells);
- TETRA: synthetic base stations (identity of two base stations, narrow selection on one carrier), Viterbi and CRC, AACH (Reed-Muller), timeslot use and its changes, SYSINFO, PDU type without opening them, assistant without network code or location area;
- 2G guard (simulated radio): new beacon spotted then read in detail, uplink access bursts, judgement (SMS blaster), passage summarised, known beacon never read again;
- 5G: polar (PBCH, DCI) and LDPC codes, reading synthetic SSBs (PCI, beams, MIB, inter-symbol phase rotation, noise at −3 dB), synthetic SIB1 (24 or 48 RB CORESET#0, 1 or 2 symbols, combined repetitions), synthetic SIB2 and SIB5 read in their window, LDPC with several code blocks, 5G pass of the search up to the operator read, 5G clock (4G drift, median of the 5G cells, cross-check, single-SSB measurement ignored), removal of a receiver spur without touching the SSB, 5G watch rules (contents, clock, reference), synthetic 5G paging (P-RNTI, PCCH message, short messages) and 5G load, TDD frame (patterns 1 and 2, 20 ms period, 15 kHz reference spacing), SIB2 and SIB5 in a CORESET of their own (interleaved, DMRS counted from point A, widened grid);
- English translation: every French text in the interface and server has a translation (`python tests/i18n_extract.py` lists missing ones), variable parts are kept, the English guide has the same structure as the French one;
- web API and WebSocket, saved searches read on demand (bounded memory).

**Real reference captures.** Synthetic signals reproduce neither real noise, nor the channel, nor the radio's filter, nor neighbouring cells. `python -m hackrf_lab.reference enregistrer` takes, from the latest search, a capture centred on each cell (4G, 2G beacons, 5G) and keeps what the decoders read from it; the test `tests/test_reference.py` then re-reads these captures at every run and reports any difference (identities and messages identical, measurements within a tolerance; a read that improves is not an error). After an intended and verified change to the decoders, `python -m hackrf_lab.reference relire` updates the reference and shows the differences. These captures stay in `captures/reference/`, out of the repository: they would reveal the reception site. Without them, the test is skipped.

### Architecture and API

**Code layout**

```
hackrf_lab/
  server.py       FastAPI web server: REST API, WebSocket /ws (spectrum, audio, sweep, status), interface
  engines.py      live reception (libhackrf or libbladeRF): spectrum, audio demodulation, recording, markers,
                  auto gain; sweep (hackrf_sweep or bladeRF software sweep)
  hackrf_dev.py   direct access to libhackrf (ctypes): live settings changes without restarting
  bladerf_dev.py  direct access to libbladeRF (ctypes): synchronous stream, gain, receive filter, FPGA tuning
  bladerf_sweep.py bladeRF software sweep (20 MHz steps, rows in hackrf_sweep format)
  radio.py        selected radio (HackRF or bladeRF): profiles, saved choice, 8/16-bit samples, auto gain,
                  shared hackrf_transfer command (search, 2G guard, LoRa watch)
  dsp.py          stateful signal-processing blocks (frequency shift, filters, decimation, demodulators)
  captures.py     capture storage (IQ file + .json), cs8/cu8/cs16/cf32 formats, cropping
  analysis.py     spectrogram, statistics, activity detection, Auto/OOK/FSK/Zigbee/ADS-B/LoRa/LTE/TETRA analysis, WAV, export
  dissect.py      field-by-field frame detail (LoRaWAN, Zigbee, ADS-B, Delta Dore X3D) with certainty level
  packets.py      packet comparison: fixed-rate NRZ, sync, voting between repetitions, CRC, groups
  zigbee.py       IEEE 802.15.4 decoder (O-QPSK 2.4 GHz), MAC / network headers, Thread
  adsb.py         ADS-B / Mode S decoder (1090 MHz): preambles, PPM, CRC-24 and single-bit correction,
                  fields (callsign, altitude, velocity, squawk), CPR positions, grouping by aircraft
  lora.py         LoRa decoder: identification (BW × SF × IQ), symbols, Gray, deinterleaving, Hamming,
                  header, whitening, CRC; encoder for the tests
  lorawan.py      LoRaWAN MAC header (cleartext part), no decryption
  lora_watch.py   long-running LoRa watcher (command line): saves only the LoRa bursts
  zigbee_sec.py   Zigbee network-layer decryption (AES-128-CCM*), APS / ZDO / ZCL decoding
  inventory.py    survey (multi-pass sweep, bands, transmitters, artifacts, comparison)
  explore.py      band exploration (fine, long sweep, separate transmitters, pattern, likely type, bursts)
  lte.py          LTE receiver: cell search (PSS/SSS), MIB (PBCH), PCFICH, PDCCH (DCI 1A/1C), PDSCH,
                  convolutional code + Viterbi, turbo code (max-log-MAP), rate matching, SFBC diversity, load (occupied RBs)
  lte_rrc.py      bands, operators, MIB and SIB1 message parsing (ASN.1 UPER), other SIB content (pycrate)
  lte_tx.py       synthetic LTE transmitter, for tests only (nothing is transmitted)
  cells.py        cell-tower search: 4G band by band (captures, gain, SIB1 and other SIBs, announced carriers and targeted search, aliases),
                  2G beacons, 5G pass (SSB, SIB1 to 5); cell clocks
  vigie/          indicators of a fake cell tower (reference = older searches): commun.py (levels, rules,
                  reference), lte.py, nr.py, gsm.py, umts.py (signs per generation), heure.py (network time), montante.py
                  (4G uplink), synchro.py (synchronisation over the searches), profil.py (IMSI catcher /
                  SMS blaster), analyse.py (a whole search)
  tetra.py        TETRA: π/4-DQPSK, synchronisation bursts (identity), AACH (timeslot use), SYSINFO,
                  control channel PDU types (never opened); synthetic transmitter for tests
  gsm.py          GSM (2G) beacons: FCCH detection
  gsm_rx.py       GSM beacons: GMSK, SCH (BSIC, frame), system information SI1–4 and SI2quater, CBCH (cell broadcast),
                  paging, frequency lists; uplink bursts
  gsm_tx.py       synthetic GSM transmitter, for tests only
  nr.py           5G NR (n78, and below 3 GHz at 15 kHz): SSB, PSS/SSS (PCI), beams (DMRS), PBCH and DCI (polar code), MIB
  umts.py         3G UMTS: P-SCH, scrambling code (CPICH), P-CCPCH, BCH (Viterbi, CRC), MIB and SIBs (pycrate)
  umts_tx.py      synthetic 3G transmitter, for tests only
  nbiot.py        NB-IoT: NPSS, NSSS (cell identity), placement relative to 4G
  lte_ul.py       4G uplink: energy per 180 kHz × 1 ms block (data, control, access)
  nr_tables.py    polar and LDPC code tables (TS 38.212)
  nr_sib1.py      5G NR: SIB1 then SIB2 to 5 (CORESET#0, SI windows, PDCCH and SI-RNTI DCI, PDSCH, repetitions, RRC),
                  paging (P-RNTI, PCCH, counts only), load (partial view)
  nr_ldpc.py      5G LDPC code (base graphs, segmentation, rate matching, min-sum decoding)
  nr_tx.py        synthetic SSB, SIB1, SI and paging transmitter, for tests only
  reference.py    real reference captures: recording, re-reading, comparison (kept out of the repo)
  veille.py       searches re-run at regular intervals, log and alerts of the watch
  garde.py        2G guard: GSM beacons continuously, detailed read of new ones, passage
  calib.py        clock calibration of each radio from cell towers (tuning correction)
  assistant.py    Claude assistant (tools: activity, analysis, packet comparison)
  static/         interface (HTML, CSS, JS with no external dependency); js/i18n.js translates the display
                  from the js/i18n-en.js catalogue (key = French text); Learn guide: learn.js, learn-en.js
tests/            pytest tests (no hardware needed)
captures/         captures (not versioned except the demos); captures/inventories/: surveys;
                  captures/cells/: cell-tower searches; captures/garde/: 2G guard log
```

**REST API** (all responses are JSON unless stated otherwise)

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/status` | state of reception, sweep, cell-tower search, periodic watch and 2G guard |
| GET | `/api/device` | output of `hackrf_info` or `bladeRF-cli -e info` (if the radio is free) |
| GET, POST | `/api/radio` | selected radio, plugged-in radios, profiles / switch radio (`kind`: `hackrf` or `bladerf`) |
| POST | `/api/rx/start`, `/api/rx/set`, `/api/rx/stop` | start, adjust (frequency, sample rate, gains, demodulation), stop reception |
| POST | `/api/rx/record`, `/api/rx/record/stop` | record (name, duration, antenna, filter) / stop |
| POST | `/api/rx/marker` | place a marker in the current recording |
| POST | `/api/rx/autogain` | start automatic gain (3 to 30 s) |
| POST | `/api/sweep/start`, `/api/sweep/stop` | continuous sweep |
| POST / GET / DELETE | `/api/inventory`, `/api/inventory/{id}` | run, list, read (`?compare_to=`), delete a survey |
| POST | `/api/explore`, `/api/explore/stop`, `/api/explore/capture` | explore a band (transmitters, pattern, type), stop it, capture a transmitter (bursts located) |
| POST | `/api/cells/start`, `/api/cells/stop` | start (`bands`, gains, duration, `keep`, `note`) / stop a cell-tower search (progress over WebSocket) |
| GET / DELETE | `/api/cells`, `/api/cells/{id}` | list, read (with per-operator summary, `?compare_to=` to compare two searches), delete a search |
| GET / POST | `/api/calibration` | radio clock error measured on cell towers; enable / disable the correction (`apply`) |
| GET | `/api/captures` | list of captures (with size) |
| PATCH / DELETE | `/api/captures/{id}` | edit (name, notes, antenna, filter, markers…) / delete |
| POST | `/api/captures/{id}/crop` | new capture limited to `[t0, t1]` |
| GET | `/api/captures/{id}/overview` | spectrogram (`nfft`, `rows`, `agg=mean\|max`, `t0`, `t1`) and statistics |
| POST | `/api/captures/{id}/analyze` | analysis of a selection (`mode` = auto, ook, fsk, zigbee, adsb, lora, lte or tetra) |
| POST | `/api/analyze/cancel` | stop the running capture analysis |
| POST / GET | `/api/garde/start`, `/api/garde/stop`, `/api/garde`, `/api/garde/journal/clear` | 2G guard: start (`interval_s`, `bands` 900/1800, `uplink`, `deep_s`), stop, status (beacons seen) and log, clear the log |
| POST | `/api/veille/journal/delete` | remove rounds from the watch log (`times`: round times, `null`: all; `searches`: also delete their searches) |
| POST | `/api/captures/{id}/packets` | packet comparison (`profile` or custom parameters) |
| GET | `/api/packets/profiles` | available protocol profiles |
| GET | `/api/captures/{id}/demod.wav` | demodulated audio (WAV) |
| GET | `/api/captures/{id}/export`, `/raw` | export as .cs8 or PortaPack (.zip), raw IQ file |
| POST | `/api/import` | import an IQ file (+ PortaPack .TXT) |
| GET / POST | `/api/assistant/status`, `/api/assistant`, `/api/assistant/reset` | Claude assistant (streamed SSE response) |
| WebSocket | `/ws` | real-time stream (binary: 1 = spectrum, 2 = audio, 3 = sweep; JSON: status, markers, auto gain, cell-tower search, watch, 2G guard and alerts) |

**Local configuration files** (never versioned): `.env` (`ANTHROPIC_API_KEY`, `ZIGBEE_NETWORK_KEY`, `HACKRF_LAB_MODEL`, `HACKRF_LAB_EFFORT`) and `zigbee_devices.json` (Zigbee device names). Templates provided: `.env.example`, `zigbee_devices.example.json`.
