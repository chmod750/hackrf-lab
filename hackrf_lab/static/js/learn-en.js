"use strict";
// Guide « Apprendre » en anglais (affiché quand l'interface est en anglais ; voir learn.js).
// À tenir à jour avec LEARN_FR, section par section.
window.LEARN_EN = `
<h1>Learning software-defined radio with the HackRF</h1>
<p>This lab lets you <b>see</b> radio waves, <b>listen</b> to them, <b>record</b> them and <b>take them apart</b>.
Here are the essentials to get started.</p>

<div class="callout"><b>Before plugging in:</b> on the PortaPack (Mayhem firmware), choose the <code>HackRF</code> application (“HackRF” mode)
so the PC can drive the radio. Always screw on an antenna before receiving.
The supplied telescopic antenna suits roughly 75 MHz to 1 GHz: extend it to about a quarter of the wavelength (λ/4 = 75 / f in MHz, in metres).</div>

<h2>1. What the HackRF measures: I/Q samples</h2>
<p>The HackRF tunes to a <b>centre frequency</b> (for example 433.92 MHz) and digitises a whole band around it.
For each instant it delivers two 8-bit numbers: <b>I</b> (in phase) and <b>Q</b> (quadrature). Together they form a complex number
giving both the <b>amplitude</b> and the <b>phase</b> of the signal. This is what lets you tell apart what lies above and below the centre frequency.</p>
<ul>
  <li><b>Sample rate</b> (2 to 20 MHz) = observed bandwidth. At 10 MHz you see from f−5 to f+5 MHz.</li>
  <li><b>Data volume</b>: 2 bytes per sample, so 20 MB/s at 10 MHz. Record short durations!</li>
  <li><b>DC spike</b>: a permanent line at the exact centre of the spectrum. It is a hardware artefact, not a signal.
      Tip: tune slightly beside the signal you are interested in (the lab does this automatically with its presets).</li>
</ul>
<div class="diagram" data-svg="chain"></div>
<p class="figcap">The receive chain: the antenna picks up, the amplifiers raise the signal, the mixer brings it down around zero in two paths (I and Q), the filters keep only the wanted band, and the converter (ADC) digitises it.</p>

<h2>2. Gains: the most important setting</h2>
<table>
<tr><th>Stage</th><th>Range</th><th>Role</th></tr>
<tr><td>RF amp</td><td>0 or +11 dB</td><td>Right after the antenna. Useful for very weak signals, but saturates quickly near strong transmitters (FM radio, cell towers).</td></tr>
<tr><td>LNA (IF)</td><td>0–40 dB in steps of 8</td><td>Main gain. Start around 16–24 dB.</td></tr>
<tr><td>VGA (baseband)</td><td>0–62 dB in steps of 2</td><td>Fine adjustment before the converter. Start around 20 dB.</td></tr>
</table>
<p><b>Method:</b> raise the gain until the signal stands well clear of the noise, but watch the <b>ADC clipping</b> meter.
Beyond a few tenths of a %, the converter clips and creates <b>false signals</b> (copies, harmonics, noise everywhere). Too much gain is as bad as too little.</p>
<div class="callout">⚠ Never turn on <b>antenna power (bias-tee)</b> with an ordinary antenna connected directly to a fragile device: it sends 3.3 V down the cable. It is only for preamps and active antennas.</div>

<p><b>Auto gain:</b> in the Live tab, “🎚️ Auto gain (10 s)” does this for you. Trigger your signal during those 10 s (press the remote…). The gain drops as soon as it clips or the peak exceeds −3 dBFS, then rises at the end if the strongest signal stays weak. Do it before recording: it is disabled during a recording, so the file keeps a single setting. During a recording, a <b>red alert</b> reports clipping.</p>
<div class="callout"><b>Experience:</b> after changing antennas, the Delta Dore remote went from 62 % to over 100 % of full scale: 88 % of samples clipped during the bursts, without it being visible to the eye. FSK decoding held up, but the spectrum filled with false lines across its whole width. After every change of antenna or position, redo the setting.</div>

<h2>3. Reading a spectrum and a waterfall</h2>
<ul>
  <li><b>Spectrum</b>: horizontal axis = frequency, vertical = power in dB. The “carpet” at the bottom is the noise floor.</li>
  <li><b>Waterfall</b>: each line is a spectrum; time scrolls downwards, colour shows power. Short signals are much easier to spot here.</li>
  <li><b>dBFS</b>: decibels relative to the converter's full scale. 0 dBFS = maximum; −60 dBFS is 1,000 times weaker in amplitude.</li>
  <li><b>FFT size</b>: the larger it is, the finer the frequency resolution (sample rate / FFT size), but the slower the response in time.</li>
</ul>
<h3>Recognising signals by eye</h3>
<table>
<tr><th>Look in the waterfall</th><th>Probably…</th></tr>
<tr><td>Continuous ~200 kHz band that “breathes”</td><td>FM radio (WFM)</td></tr>
<tr><td>Thin line that appears when someone talks</td><td>Walkie-talkie, amateur radio (NFM), aviation (AM)</td></tr>
<tr><td>Short horizontal dashes repeated 3 to 10 times</td><td>Remote control, doorbell, 433/868 MHz sensor (OOK or FSK)</td></tr>
<tr><td>Two parallel lines that alternate</td><td>FSK (two frequencies = 0 and 1)</td></tr>
<tr><td>Slanted lines (“chirps”)</td><td>LoRa (chirp modulation)</td></tr>
<tr><td>Wide, flat 20 MHz blocks</td><td>Wi-Fi (OFDM)</td></tr>
<tr><td>Small dots hopping all over 80 MHz</td><td>Bluetooth (frequency hopping)</td></tr>
</table>

<h2>4. Modulations</h2>
<ul>
  <li><b>AM</b>: the information is in the amplitude. Aviation still uses it (118–137 MHz).</li>
  <li><b>FM</b>: the information is in the frequency. Wide (WFM, ±75 kHz) for broadcast radio, narrow (NFM, ±2.5 to 5 kHz) for walkie-talkies.</li>
  <li><b>OOK / ASK</b>: digital version of AM, the carrier switches on (1) and off (0). This is how most cheap remote controls work.</li>
  <li><b>FSK</b>: digital version of FM, one frequency for 0 and another for 1. Common in sensors and alarms.</li>
</ul>

<h2>5. Workshop: decoding a 433 MHz remote control</h2>
<ol>
  <li><b>Live</b> tab → preset <i>ISM 433 MHz</i> → ▶ Start. Press the remote: lines appear in the waterfall.</li>
  <li>Adjust the gain: the signal must be clearly visible <i>without</i> clipping.</li>
  <li>Duration 3 s → ⏺ Record, and press the remote during the recording.</li>
  <li><b>Captures</b> tab → open the capture. Draw a rectangle around a burst in the spectrogram (not too wide in frequency: about 50 to 200 kHz).</li>
  <li><b>OOK</b> mode (or <b>Auto</b>, which picks it by itself if the frequency stays fixed) → ⚙ Analyse. Look at the envelope: short and long pulses? The summary suggests a type of coding.</li>
  <li>In the table, packets marked <b>×N</b> are identical: that is your remote's code, repeated several times.</li>
</ol>
<p>If the envelope is flat but the instantaneous frequency jumps between two values, it is <b>FSK</b>: change mode and run the analysis again.</p>

<h2>6. Using the PortaPack in the field</h2>
<ul>
  <li><b>Capture</b> application (Mayhem): records a <code>.C16</code> (or <code>.C8</code>) file and a <code>.TXT</code> (frequency and sample rate) on the SD card.
      Import both in the <b>Captures</b> tab to analyse them here.</li>
  <li>The “PortaPack” export of a selection produces a <code>.C16</code> and its <code>.TXT</code> usable in the Replay application.</li>
  <li>Other receive applications to try: <i>ADS-B RX</i> (aircraft), <i>POCSAG</i>, <i>Weather Station</i>, <i>Looking Glass</i> (wideband waterfall), <i>Audio</i>.</li>
</ul>

<h2>7. Measurement pitfalls to know</h2>
<ul>
  <li><b>Sweep artefacts:</b> the HackRF sweeps in 20 MHz steps. Spurious peaks come back at the same position in every step (for example …9.86 MHz) and, at fine resolution, on a 2.5 MHz grid. An isolated position proves nothing: a real station can sit exactly on 100.0 MHz, and DTT channels repeat every 40 MHz. The artefact gives itself away through several clues together: step edge, repeated position, very narrow peak. The survey discards them automatically.</li>
  <li><b>Below 30 MHz</b>, the HackRF is not very sensitive and produces spurs: do not trust peaks in that range.</li>
  <li><b>DC spike:</b> the line at the exact centre of the spectrum. Always tune slightly beside the signal (the presets do it).</li>
  <li><b>Clipping:</b> horizontal lines across the whole width of the spectrogram are not a wide signal, but too much gain.</li>
  <li><b>Antennas:</b> an antenna is tuned to a range of frequencies (about a quarter of the wavelength: 75 cm at 100 MHz, 3 cm at 2.4 GHz). Measured here: the 4G LTE antenna loses about 15 dB compared with the ANT500 on FM and aviation, but gains 6 to 10 dB at 2.4 GHz and at least 4 dB at 868 MHz. Compare your antennas with the survey, same gains, same place.</li>
</ul>

<h2>8. Workshop: taking a protocol apart (example: Delta Dore X3D)</h2>
<ol>
  <li><b>Find the frequency and the modulation:</b> Live preset “Delta Dore X3D”, then press the remote. The analysis's FSK mode gives the deviation (±82 kHz) and the bit duration (25 µs, hence 40 kbit/s).</li>
  <li><b>Record while placing markers:</b> during the recording, type your action (“up”, “stop”, “Tydom app: down”) then click 📍 Marker. These markers are what will let you interpret the bytes. Afterwards, you can also draw a rectangle around the bursts of one action on the spectrogram; the marker's start and end fill in on the Markers card; type the action and confirm: the marker covers the whole range, and every frame falling in it carries its name in the packet comparison.</li>
  <li><b>Compare the packets:</b> Captures tab, “🧩 Compare packets” card, X3D profile. Frames are aligned and grouped by transmitter. Bytes that change are highlighted, and your markers slot into the timeline.</li>
  <li><b>Reason it out:</b> a byte that increases with every press is a counter. A byte that changes only when you change button carries the command. Two unpredictable bytes at the end of a frame often form a CRC: the tool checks it, or finds its position by comparing repetitions. <b>Experience:</b> pressing the same button 5 times, then another 5 times, 10 s apart, was enough to find the remote's command (byte 16: 1f up, 15 stop, 19 down); with a single press per button, a byte that changes by chance passes for the command. The neighbouring bytes change at every press, even an identical one: the frame is signed, it can be read but not rebuilt.</li>
</ol>
<p><b>Field-by-field detail (🔍)</b>: in every frame table (packet comparison, LoRa, Zigbee, ADS-B), the 🔍 button splits the frame into fields.
The byte strip is coloured according to what is known: <b>standard</b> (published specification), <b>inferred</b> (our repeated observations), <b>hypothesis</b> (to be checked),
<b>unknown</b>, <b>encrypted</b> (unreadable without the key). Hover over a piece of the strip to find its field in the table. The percentage of each colour tells
at a glance how much of the frame is understood: 100 % “standard” for an ADS-B message, about 50 % “inferred” for a Delta Dore command.</p>
<p>What was found this way: three devices talking to each other. The remote and the Tydom send 37-byte commands in the same format. The shutter answers the Tydom within 0.1 to 0.4 s. While the shutter moves, the Tydom polls it every 11 s. CRC-16 (polynomial 0x1021) and a 7-bit press counter. The command field is probably at bytes 32–33.</p>

<h2>9. Survey: what can I receive?</h2>
<p>Sweep tab, “📋 Survey” card. In a few seconds it gives, for each band, the margin above the noise, the occupied share and the activity, as well as the list of permanent transmitters. Add a note (“night”, “ANT500”) then compare two surveys to see what changes. Click a transmitter to open it in the Live tab.</p>

<h2>10. Workshop: tracking aircraft (ADS-B, 1090 MHz)</h2>
<p>Airliners constantly broadcast, without being asked, <b>ADS-B</b> messages: their address (6 hexadecimal digits, unique worldwide), their callsign (flight), their altitude, their speed and their GPS position. These messages are public and meant for everyone.</p>
<ol>
  <li><b>Record:</b> Live tab, preset “ADS-B (aircraft)” (1090 MHz, 4 MHz). High gain (LNA 32, VGA 30, amp if needed), vertical antenna outdoors or at a window. Record 30 s to a few minutes.</li>
  <li><b>Decode:</b> Captures tab, <b>ADS-B / Mode S</b> mode, Analyse with no selection. You get the list of aircraft, their tracks and every message.</li>
  <li><b>Understand the signal:</b> a message = a preamble of 4 pulses over 8 µs, then 56 or 112 bits at 1 Mbit/s. Each bit lasts 1 µs: pulse in the 1st half = 1, in the 2nd = 0 (<b>pulse position modulation</b>, PPM). The last 24 bits are a CRC: a single wrong bit and the CRC sees it (the tool can even correct one bit).</li>
  <li><b>The position is encoded in CPR</b> (Compact Position Reporting): to fit in 17 bits, each frame only gives the position within a “cell”. Two successive frames, one even and one odd, on offset grids, remove the ambiguity. After that, each frame is enough on its own, relative to the previous position.</li>
  <li><b>The other messages</b> (DF4, 5, 20, 21) are <b>replies to ground radars</b> (altitude, “squawk” transponder code). Their CRC is mixed with the aircraft address: they are only accepted for an aircraft already seen. Special squawks: 7500 (unlawful interference), 7600 (radio failure), 7700 (emergency).</li>
</ol>
<p>The PortaPack can also do it on its own: <i>ADS-B RX</i> application.</p>

<h2>11. Workshop: cell towers (2G to 5G)</h2>
<p>Every cell tower constantly broadcasts information meant for everyone, so that phones can find it. The <b>📶 Cell towers</b> tab reads it, band by band, without transmitting anything.</p>

<h3>In the tab</h3>
<ol>
  <li>Tick the bands, set the antenna setup (📡, top right) and start <b>▶ Search</b>: about 2 minutes for all bands.</li>
  <li>The <b>🪪 overview</b> gives one row per cell, all generations together: operator, radio identifier, area, signal, clock. Clicking an operator's card filters the whole page.</li>
  <li>The following sections, sorted by generation, give the details; in the 4G table, 🔍 opens a cell's decoded messages.</li>
  <li>The <b>🛡️ watch</b>, at the top of the results, sums up the fake tower indicators (section 12).</li>
</ol>
<div class="callout"><b>Antenna</b> (measured on 2 Dec, ANT500 versus 4G LTE antenna, FM filter fitted): below 1 GHz the two are equal (±1 dB); at 1800–2100 MHz the 4G LTE antenna gains 2 to 4 dB; at 2600 MHz the ANT500 loses 9.5 dB and 2 cells out of 3. For a full search: 4G LTE antenna, with or without the FM filter. Set the fitted setup: the tool warns you if it is not suitable, and “Compare with” settles between two setups. If two sectors of the same site arrive at equal level, their SIB1s overlap: move the antenna a few metres.<br>
⚠️ The TAC and ECI pinpoint the towers on public maps: do not publish them.</div>

<h3>4G: what each cell broadcasts</h3>
<p>A 4G carrier cuts time into 10 ms frames (10 subframes of 1 ms) and frequency into 15 kHz subcarriers. Each piece of information has a fixed place in this grid:</p>
<div class="diagram" data-svg="grid"></div>
<ol>
  <li><b>Synchronisation</b> (PSS and SSS, every 5 ms, at the centre of the carrier): the timing, the frame and the physical identifier <b>PCI</b> (0 to 503).</li>
  <li><b>MIB</b> (every 10 ms, at the centre): carrier width (1.4 to 20 MHz), number of antennas (1, 2 or 4), frame number.</li>
  <li><b>SIB1</b> (subframe 5 of even frames): the <b>operator</b> (MCC-MNC: 208-01 Orange, 208-10 SFR, 208-15 Free, 208-20 Bouygues), the <b>TAC</b> area code and the cell's unique identity (<b>ECI</b> = station no. × 256 + sector no.).</li>
  <li><b>Other SIBs</b>: how to behave in idle mode. SIB2: reference signal power, uplink carrier, and a flag that allows the <b>5G</b> icon (5G NSA, attached to 4G); SIB3 and SIB5: the <b>priorities</b> of each carrier (0–7: in idle mode, the phone settles on the highest one that is strong enough, often 2600 MHz, and falls back to 700–800 MHz, which reach further) and the list of the operator's <b>other carriers</b>; SIB6 and SIB7: the 3G and 2G still usable; SIB12: FR-Alert alerts; SIB16: the time. A carrier that is announced but cannot be found is usually not transmitted by the sites you receive.</li>
</ol>
<details class="more"><summary>In detail: sequences, error-correcting codes, diversity, clock</summary>
<ul>
  <li><b>PSS</b>: 3 possible Zadoff-Chu sequences; <b>SSS</b>: 168 sequences. PCI = 3 × N<sub>ID1</sub> + N<sub>ID2</sub>.</li>
  <li><b>MIB</b> (PBCH channel): only 24 bits, protected by a convolutional code and a CRC whose mask reveals the number of antennas.</li>
  <li><b>SIB1</b>: first find its announcement in the <b>PDCCH</b> control channel (a DCI whose CRC is scrambled with the SI-RNTI identifier), then decode the data (QPSK, <b>turbo code</b>, four redundancy versions over 80 ms, combined if needed). The other SIBs come in SI messages, in windows scheduled in SIB1.</li>
  <li><b>Transmit diversity</b>: with 2 or 4 antennas, the station sends each pair of symbols twice, in two forms (Alamouti code across frequency, SFBC). The receiver recombines them using each antenna's channel, estimated from its reference signals (CRS).</li>
  <li><b>Bonus</b>: stations are locked to 0.05 ppm on a 100 kHz raster. The measured offset therefore gives <b>your HackRF's clock error</b>, saved as its calibration.</li>
</ul></details>

<h3>2G (GSM)</h3>
<p>Each <b>beacon</b> occupies a 200 kHz channel. Its system messages (SI1 to SI4) give the operator, the area (LAC), the neighbours and the reselection rules; SI2quater tells which 4G and 3G carriers to send phones back to (“Back to 4G” column); SI4 says where to find the <b>CBCH</b>, the cell broadcast channel (area name, public warnings).</p>
<details class="more"><summary>In detail: FCCH, SCH, GMSK</summary>
<p>The beacon sends a pure tone (FCCH, at +67.7 kHz) then a synchronisation burst (SCH: station code BSIC and frame number). GMSK modulation: 1 bit per symbol, demodulated with an equaliser that undoes the echoes; blocks protected by a convolutional code, interleaved, and checked with a Fire code.</p></details>

<h3>3G (UMTS)</h3>
<p>No subcarriers: a single 5 MHz signal in which all cells talk at once, each one “painted” with its <b>scrambling code</b> (512 possible). The tool reads the 3G carriers announced by 4G: operator, access, priorities towards 4G, and the <b>Ec/Io</b> ratio. In France 3G is being switched off: a carrier still announced by 4G has often already been handed back to 4G.</p>
<details class="more"><summary>In detail: P-SCH, CPICH, BCH</summary>
<p>First the timing is found (P-SCH, 256 chips at the start of each 667 µs slot), then the code by trying all 512 on the pilot (CPICH). The broadcast channel (BCH) is then extracted with a spreading code (OVSF) and decoded (convolutional code, CRC): MIB (operator), SIB3 (cell identity, access), SIB19 (priorities towards 4G). Ec/Io: share of the received energy carried by the cell's pilot.</p></details>

<h3>5G at 3.5 GHz</h3>
<p>The station does not send a permanent synchronisation signal but short <b>SSB blocks</b> every 20 ms, one per <b>beam</b> pointed in a given direction. They give the PCI (1008 values), the beam number and the MIB; <b>SIB1</b> then gives the operator, the area and the cell identity (NCI), and <b>SIB2 to 5</b> the priorities and the 4G carriers to switch to. The exact frequency of the SSBs reveals the station's <b>clock</b>: a real one is locked to GPS, a cheap software station drifts.</p>
<details class="more"><summary>In detail: polar codes, LDPC, repetitions</summary>
<p>An SSB: PSS, SSS and PBCH over 4 symbols and 240 subcarriers; the beam number is hidden in its reference signals, and the MIB protected by a <b>polar code</b>. The MIB says where to look for SIB1: an announcement in the PDCCH (another polar code, whose check is masked with the SI-RNTI identifier), then the message itself in the PDSCH, protected by an <b>LDPC code</b> (5G's other error-correcting code). SIB1 is repeated roughly every 20 ms, in different forms: by adding these repetitions together, it can be read even when each one is too weak. SIB2 to 5 come in a window recurring every 320 or 640 ms, for example. Cells of the same operator send their SSBs at the same instant: if none dominates, their identities blur together.</p></details>

<h3>5G below 3 GHz</h3>
<p>At 700, 800, 1800 or 2100 MHz, 5G uses slower SSBs (15 kHz subcarriers instead of 30) and at most 4 beams. Either it <b>shares a 4G carrier</b> (DSS: the station splits the resources between 4G and 5G, millisecond by millisecond), or it has its own carrier. SSBs can only fall on a frequency raster (GSCN): the tool looks for them there in the 4G band captures.</p>

<h3>Connected devices: NB-IoT and LTE-M</h3>
<p><b>NB-IoT</b> fits in 180 kHz (a single 4G resource block), placed inside a 4G carrier, in its guard band, or standalone. NPSS synchronisation (the same for all cells, every 10 ms) then NSSS (cell identity, every 20 ms). <b>LTE-M</b> uses an ordinary 4G carrier instead: the cell announces it in its MIB.</p>

<h3>Time, uplink, synchronisation</h3>
<p>SIB16 (4G) or SIB9 (5G) can give phones the UTC time (many networks do not broadcast it). The <b>uplink</b> (phones → station) is measured from energy only: which 180 kHz × 1 ms blocks carry signal, without decoding anything. An operator's GPS-locked stations start their frames at the same instant, within a few µs: the ⏱️ card follows this alignment from one search to the next.</p>

<h2>12. Fake cell towers: IMSI catcher and SMS blaster</h2>
<p>A fake tower poses as one of the operator's towers, stronger than the real ones, so that phones attach to it. Two uses:</p>
<ul>
  <li><b>IMSI catcher</b>: collect the phones' permanent identity (IMSI), or even drop them to poorly encrypted 2G. In 2G, 4G or 5G; it can stay in the same place for a long time.</li>
  <li><b>SMS blaster</b>: a 2G station, often in a vehicle, that sends a phishing SMS to every nearby phone then releases them, often jamming 4G to push them to 2G.</li>
</ul>
<p>It often betrays itself in what it broadcasts to everyone. The main indicators the <b>🛡️ watch</b> flags:</p>
<table>
<tr><th>Indicator</th><th>What it betrays</th><th>Points to</th></tr>
<tr><td>Clock offset from the other cells (more than 0.1 ppm), wrong broadcast time, desynchronised cell</td><td>station without GPS (software, ordinary oscillator)</td><td>both; in 4G/5G: IMSI catcher</td></tr>
<tr><td>Spur at the centre of the carrier, which the standard leaves empty</td><td>software radio leaking its oscillator</td><td>both</td></tr>
<tr><td>Test PLMN (001-01), settings identical to the srsRAN or OpenAirInterface examples</td><td>station software left at its defaults</td><td>both</td></tr>
<tr><td>A single transmit antenna when the operator's cells have 2 or 4</td><td>cheap hardware</td><td>both</td></tr>
<tr><td>No paging at all, while a real cell broadcasts dozens per second</td><td>no real network behind it</td><td>both</td></tr>
<tr><td>New area (TAC or LAC), or one nobody else shares</td><td>force phones to re-register, and so to give their identity</td><td>both</td></tr>
<tr><td>Same PCI twice on the same frequency</td><td>copy of a real cell</td><td>IMSI catcher</td></tr>
<tr><td>Maximum priority, or 2G/3G placed above 4G</td><td>attract phones, or keep them on 2G</td><td>both</td></tr>
<tr><td>Paging by IMSI, very frequent periodic re-registration</td><td>collecting identities</td><td>IMSI catcher</td></tr>
<tr><td>New 2G beacon, on another operator's channel, or without mobile data (GPRS)</td><td>bare-minimum fake 2G station</td><td>both</td></tr>
<tr><td>Channels assigned back to back on a 2G beacon, many access bursts on its uplink</td><td>phones registering en masse</td><td>SMS blaster</td></tr>
<tr><td>Jammed 4G: usual cells missing, received level up</td><td>pushing phones to 2G</td><td>SMS blaster</td></tr>
<tr><td>Beacon whose level rises then falls, area that keeps changing</td><td>moving transmitter</td><td>SMS blaster</td></tr>
</table>
<p>Three tools of the tab work together:</p>
<ul>
  <li>the <b>🛡️ watch</b> judges each search, compares it with the previous ones and derives a <b>likely profile</b>; hardware-only indicators (clock, spur, example settings) are not enough on their own;</li>
  <li>the <b>🛡️ periodic watch</b> repeats the search at regular intervals and records cells that appear then disappear: a fake tower often runs for only a few minutes;</li>
  <li>the <b>📡 2G guard</b> monitors GSM beacons every 10 to 60 s; a new beacon is read in detail, then its passage is summarised.</li>
</ul>
<div class="callout">These are only <b>indicators</b>: a genuine new tower, works or a distant cell produce some too. A cell whose clock deviates is checked again with an offset capture: if it disappears, it is a “ghost” created by the HackRF itself. And what the fake tower does to <b>a single</b> phone (identity request, redirection to 2G) stays invisible to listening: only a phone-side tool sees it.</div>

<h2>13. The legal framework (France)</h2>
<div class="callout">
These are the rules in France, where this lab was written; check those of your own country.<br>
<b>Receiving</b> is generally allowed, but the content of private communications is protected by the secrecy of correspondence: you may not disclose or make use of what you heard (Code des postes et communications électroniques, Penal Code art. 226-15).<br>
<b>Transmitting</b> requires authorisation: an amateur radio licence, or licence-free (ISM) bands within the power limits. Replaying the signal of a remote control, a car or a gate that does not belong to you, or jamming a frequency, is forbidden. This lab is deliberately <b>receive-only</b>. For mobile telephony, it only reads the broadcast channels meant for everyone (synchronisation, MIB, SIB), never subscriber traffic (encrypted anyway).
If you transmit, do it only on your own equipment, at very low power, ideally with an attenuator or a dummy load.</div>

<h2>14. Going further</h2>
<ul>
  <li><code>.cs8</code> files can be read in GNU Radio, Inspectrum, URH (Universal Radio Hacker) and SDR++.</li>
  <li><a href="https://hackrf.readthedocs.io" target="_blank" rel="noopener">HackRF documentation</a> · <a href="https://github.com/portapack-mayhem/mayhem-firmware/wiki" target="_blank" rel="noopener">Mayhem wiki</a></li>
</ul>

<h2>15. Glossary</h2>
<p>In the guide, an abbreviation underlined with dots shows its definition on hover; clicking it leads here.</p>
<dl class="gloss">
<dt>I/Q</dt><dd>The two numbers the radio delivers at each instant (in phase and quadrature): together, the amplitude and phase of the signal.</dd>
<dt>dBFS</dt><dd>Decibels relative to the converter's full scale: 0 dBFS is the maximum.</dd>
<dt>FFT</dt><dd>Fast Fourier transform: the computation that turns samples into a spectrum.</dd>
<dt>ppm</dt><dd>Parts per million. A 1 ppm clock error shifts a 1 GHz signal by 1 kHz.</dd>
<dt>SNR</dt><dd>Signal-to-noise ratio, in dB: how far the signal rises above the noise floor.</dd>
<dt>OOK</dt><dd>On-off keying: the carrier switches on (1) and off (0).</dd>
<dt>FSK</dt><dd>Frequency-shift keying: one frequency for 0, another for 1.</dd>
<dt>CRC</dt><dd>Checksum at the end of a message: a single wrong bit and the receiver sees it.</dd>
<dt>Carrier</dt><dd>The frequency band a cell occupies (from 200 kHz in 2G to 100 MHz in 5G).</dd>
<dt>Cell</dt><dd>An area served by one antenna and one carrier; a station often has three (sectors) per band.</dd>
<dt>PCI</dt><dd>Physical identifier of a 4G cell (0 to 503) or 5G cell (0 to 1007), taken from the synchronisation. It repeats from one neighbourhood to the next.</dd>
<dt>PSS</dt><dd>First 4G/5G synchronisation signal: it gives the timing.</dd>
<dt>SSS</dt><dd>Second synchronisation signal: with the PSS, it gives the frame and the PCI.</dd>
<dt>MIB</dt><dd>Master Information Block: a cell's very first message (width, antennas, frame number).</dd>
<dt>SIB</dt><dd>System Information Block: messages broadcast to everyone (SIB1: identity; SIB2 onwards: settings, neighbours, priorities, alerts, time).</dd>
<dt>PLMN</dt><dd>Identifier of a mobile network: MCC (country, 208 for France) + MNC (operator).</dd>
<dt>MCC</dt><dd>Mobile Country Code: the country part of the PLMN.</dd>
<dt>MNC</dt><dd>Mobile Network Code: the operator part of the PLMN.</dd>
<dt>TAC</dt><dd>Area code in 4G and 5G. A phone that changes area re-registers.</dd>
<dt>LAC</dt><dd>Area code in 2G and 3G.</dd>
<dt>ECI</dt><dd>Unique identity of a 4G cell: station no. × 256 + sector no.</dd>
<dt>NCI</dt><dd>Unique identity of a 5G cell.</dd>
<dt>BSIC</dt><dd>Code of a 2G station, read in its synchronisation burst.</dd>
<dt>Beacon</dt><dd>In 2G, the carrier that continuously broadcasts a cell's synchronisation and system messages.</dd>
<dt>CBCH</dt><dd>2G cell broadcast channel: area name, public warnings.</dd>
<dt>SSB</dt><dd>5G synchronisation block (PSS, SSS and MIB), sent briefly in each beam.</dd>
<dt>GSCN</dt><dd>Frequency raster on which 5G SSBs can fall.</dd>
<dt>DSS</dt><dd>Dynamic spectrum sharing: 4G and 5G share the same carrier, millisecond by millisecond.</dd>
<dt>NSA</dt><dd>Non-standalone 5G: the phone stays attached to 4G and uses 5G on top.</dd>
<dt>UMTS</dt><dd>3G.</dd>
<dt>CPICH</dt><dd>A 3G cell's pilot, sent continuously with its scrambling code.</dd>
<dt>Ec/Io</dt><dd>In 3G, the share of received energy carried by a cell's pilot.</dd>
<dt>NB-IoT</dt><dd>4G cut down to 180 kHz for connected devices (meters, sensors).</dd>
<dt>LTE-M</dt><dd>“Connected devices” mode of an ordinary 4G carrier.</dd>
<dt>Paging</dt><dd>The network calling a phone in idle mode (call, SMS). The lab only counts them.</dd>
<dt>IMSI</dt><dd>The subscriber's permanent identity, stored in the SIM card.</dd>
<dt>CRS</dt><dd>4G reference signals, spread over the whole carrier: used to estimate the channel and measure the clock.</dd>
<dt>PDCCH</dt><dd>Control channel, at the start of each subframe: it announces where to find the data.</dd>
<dt>Uplink</dt><dd>Phone → station direction (the downlink: station → phones).</dd>
</dl>
`;
