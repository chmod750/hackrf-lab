"""Veille LoRa : écoute longue (hackrf_transfer, ou flux direct du bladeRF), déclenchement sur l'énergie,
identification des salves (lora.identify) et enregistrement des seules salves LoRa dans captures/.

    .venv/bin/python -m hackrf_lab.lora_watch --minutes 120
    .venv/bin/python -m hackrf_lab.lora_watch --radio bladerf --gain 45

Journal (une ligne JSON par salve, LoRa ou non) : captures/lora_watch/<date>.jsonl
"""
import argparse
import json
import queue
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

from . import lora, lorawan, radio as radio_mod
from .captures import CaptureStore

ROOT = Path(__file__).resolve().parent.parent / "captures"
NFFT = 1024
AVG = 16                    # FFT moyennées par trame (≈ 4 ms à 4 MHz)
SMOOTH = 16                 # bins lissés pour la détection (≈ 62,5 kHz)
THR_DB = 3.0
PRE_S, POST_S, QUIET_S, MAX_S = 0.3, 0.3, 0.4, 6.0
MIN_EVENT_S = 0.02


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Watch:
    def __init__(self, fc, sr, lna, vga, amp, minutes, max_gb, radio="hackrf", gain=45):
        self.fc, self.sr, self.lna, self.vga, self.amp = fc, sr, lna, vga, amp
        self.radio, self.gain = radio, gain
        self.fmt = radio_mod.PROFILES[radio]["fmt"]
        self.dtype = radio_mod.dtype_of(self.fmt)
        self.end = time.time() + minutes * 60
        self.max_bytes = max_gb * 1e9
        self.saved_bytes = 0
        self.store = CaptureStore(ROOT)
        (ROOT / "lora_watch").mkdir(exist_ok=True)
        self.logf = open(ROOT / "lora_watch" / (time.strftime("%Y%m%d-%H%M%S") + ".jsonl"), "a")
        self.q = queue.Queue(maxsize=20)
        self.stats = dict(events=0, lora=0, lora_non_confirmee=0, dropped=0, saved=0, clip_max=0.0)
        self.win = np.hanning(NFFT).astype(np.float32)
        self.freqs = (np.arange(NFFT) - NFFT // 2) * sr / NFFT

    # ---- acquisition ---------------------------------------------------------
    def _hackrf_chunks(self, nbytes):
        cmd = ["hackrf_transfer", "-r", "-", "-f", str(int(self.fc)), "-s", str(int(self.sr)),
               "-l", str(self.lna), "-g", str(self.vga), "-a", "1" if self.amp else "0"]
        log("lancement :", " ".join(cmd))
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        buf = b""
        try:
            while True:
                while len(buf) < nbytes:
                    d = proc.stdout.read(nbytes - len(buf))
                    if not d:
                        raise RuntimeError("hackrf_transfer s'est arrêté")
                    buf += d
                raw, buf = buf[:nbytes], buf[nbytes:]
                yield raw
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _bladerf_chunks(self, n):
        from .bladerf_dev import BladeRF
        log(f"lancement : bladeRF {self.fc / 1e6:.3f} MHz, {self.sr / 1e6:g} Méch/s, gain {self.gain} dB")
        with BladeRF() as dev:
            dev.set_sample_rate(self.sr)
            dev.set_bb_filter(self.sr * 0.75)
            dev.set_freq(self.fc)
            dev.set_gain(self.gain)
            gen = dev.chunks(n)
            try:
                for a in gen:
                    yield a.tobytes()
            finally:
                gen.close()

    def run(self):
        worker = threading.Thread(target=self.work, daemon=True)
        worker.start()
        chunk = int(self.sr * 0.1)
        nbytes = chunk * radio_mod.bytes_per_sample(self.fmt)
        source = self._bladerf_chunks(chunk) if self.radio == "bladerf" else self._hackrf_chunks(nbytes)
        frame_s = NFFT * AVG / self.sr
        ring = deque(maxlen=int(PRE_S / 0.1) + 1)
        hist = deque(maxlen=int(3.0 / frame_s))     # puissances lissées des trames récentes (bruit)
        noise = None
        ev = None                                   # événement en cours
        t_stream = 0.0
        last_report = time.time()
        nchunk = 0
        try:
            while time.time() < self.end:
                raw = next(source)
                a = np.frombuffer(raw, self.dtype)
                clip = radio_mod.peak_clip(a)[1] / 100
                self.stats["clip_max"] = max(self.stats["clip_max"], clip)
                x = radio_mod.iq(a)
                nf = len(x) // (NFFT * AVG)
                P = np.abs(np.fft.fft(x[: nf * NFFT * AVG].reshape(nf * AVG, NFFT) * self.win, axis=1)) ** 2
                P = np.fft.fftshift(P.reshape(nf, AVG, NFFT).mean(axis=1), axes=1)
                k = np.ones(SMOOTH) / SMOOTH
                Ps = np.apply_along_axis(lambda r: np.convolve(r, k, "same"), 1, P)
                for r in Ps:
                    hist.append(r)
                nchunk += 1
                if noise is None or nchunk % 5 == 0:
                    noise = np.percentile(np.array(hist), 25, axis=0)
                act = Ps > noise * 10 ** (THR_DB / 10)
                act[:, : SMOOTH] = act[:, -SMOOTH:] = False          # bords du filtre
                act[:, NFFT // 2 - 2: NFFT // 2 + 3] = False          # raie DC
                t_chunk = t_stream
                t_stream += 0.1
                any_act = act.any(axis=1)
                if ev is None and any_act.any():
                    i0 = int(np.argmax(any_act))
                    ev = dict(t0=t_chunk + i0 * frame_s, last=t_chunk, raw=list(ring), pmax=np.zeros(NFFT),
                              mask=np.zeros(NFFT, bool), nframes=0, wall=time.time(),
                              t_raw0=t_chunk - len(ring) * 0.1, act_t=[], act_rows=[])
                ring.append(raw)
                if ev is not None:
                    ev["raw"].append(raw)
                    if any_act.any():
                        ev["last"] = t_chunk + (len(any_act) - 1 - int(np.argmax(any_act[::-1]))) * frame_s
                        ev["mask"] |= act[any_act].any(axis=0)
                        ev["pmax"] = np.maximum(ev["pmax"], (P[any_act] / noise).max(axis=0))
                        ev["nframes"] += int(any_act.sum())
                        idx = np.nonzero(any_act)[0]
                        ev["act_t"].extend(t_chunk + idx * frame_s)
                        ev["act_rows"].append(act[idx])
                    dur = t_stream - ev["t0"]
                    if t_stream - ev["last"] > QUIET_S + POST_S or dur > MAX_S:
                        self.close_event(ev, t_stream)
                        ev = None
                if time.time() - last_report > 300:
                    last_report = time.time()
                    log("état :", self.stats, "file :", self.q.qsize())
        finally:
            source.close()
            self.q.put(None)
            worker.join(timeout=120)
            log("fin :", self.stats)

    def close_event(self, ev, t_end):
        self.stats["events"] += 1
        if ev["last"] - ev["t0"] + 0.004 < MIN_EVENT_S:
            return
        # amas de fréquences actives
        m = ev["mask"]
        rows = np.concatenate(ev["act_rows"])
        act_t = np.array(ev["act_t"])
        clusters = []
        i = 0
        while i < NFFT:
            if m[i]:
                j = i
                while j < NFFT and m[j]:
                    j += 1
                lo, hi = self.freqs[i], self.freqs[j - 1]
                # la détection est lissée sur SMOOTH bins : on retire la moitié de chaque côté
                pad = SMOOTH / 2 * self.sr / NFFT
                lo, hi = lo + pad, hi - pad
                if hi < lo:
                    lo = hi = (lo + hi) / 2
                peak = 10 * np.log10(ev["pmax"][i:j].max())
                on = rows[:, i:j].any(axis=1)
                tt = act_t[on]
                clusters.append(dict(f=(lo + hi) / 2, width=hi - lo, peak_db=round(float(peak), 1),
                                     t_first=float(tt.min()), t_last=float(tt.max()) + NFFT * AVG / self.sr))
                i = j
            else:
                i += 1
        item = dict(t0=ev["t0"], dur=ev["last"] - ev["t0"], wall=ev["wall"], clusters=clusters,
                    raw=b"".join(ev["raw"]), t_raw0=ev["t_raw0"])
        try:
            self.q.put_nowait(item)
        except queue.Full:
            self.stats["dropped"] += 1

    # ---- identification ------------------------------------------------------
    def work(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            try:
                self.identify(item)
            except Exception as e:  # noqa: BLE001
                log("erreur d'identification :", repr(e))

    def identify(self, item):
        t_start = time.time()
        x = radio_mod.iq(np.frombuffer(item["raw"], self.dtype))
        results = []
        for c in item["clusters"]:
            span = c["t_last"] - c["t_first"]
            # LoRa : au moins ≈ 20 ms, ni trop large, ni porteuse étroite et forte
            if (c["width"] > 700e3 or c["peak_db"] < THR_DB or span < 0.015
                    or (c["width"] < 30e3 and c["peak_db"] >= 10)):
                results.append(dict(**c, lora=None))
                continue
            # portion active de l'amas (± 0,15 s), bande de 1 MHz autour
            s0 = max(0, int((c["t_first"] - 0.15 - item["t_raw0"]) * self.sr))
            s1 = min(len(x), int((c["t_last"] + 0.15 - item["t_raw0"]) * self.sr))
            n = np.arange(s0, s1)
            y = x[s0:s1] * np.exp(-2j * np.pi * c["f"] / self.sr * n).astype(np.complex64)
            y = resample_poly(y, 1, int(self.sr // 1e6)).astype(np.complex64)
            bws = [b for b in lora.BWS if b <= c["width"] + 100e3] or [62.5e3]
            r = lora.identify(y, 1e6, 0.0, bws=bws)
            if r and "sync" in r:
                r.pop("symbols", None)
                r["f_hz"] = self.fc + c["f"] + r["f_hz"]
                r["t_s"] = round(item["t_raw0"] + s0 / self.sr + r["t_start_s"], 4)
                pk = r.get("packet") or {}
                if pk.get("payload") and r["sync"] == 0x34:
                    r["lorawan_text"] = lorawan.summary(lorawan.parse(bytes.fromhex(pk["payload"])))
                results.append(dict(**c, lora=r))
            else:
                results.append(dict(**c, lora=None))
        # une salve faible coupée en plusieurs amas n'est comptée qu'une fois (la mieux décodée)
        kept = lora.dedup([r["lora"] for r in results if r["lora"]])
        for r in results:
            if r["lora"] and not any(r["lora"] is k for k in kept):
                r["lora"] = dict(doublon=True, f_hz=r["lora"]["f_hz"], t_s=r["lora"]["t_s"])
        rec = dict(time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(item["wall"])),
                   t=round(item["t0"], 3), dur=round(item["dur"], 3), backlog=self.q.qsize(),
                   clusters=[dict(f_mhz=round((self.fc + r["f"]) / 1e6, 4), width_khz=round(r["width"] / 1e3, 1),
                                  peak_db=r["peak_db"], span_s=round(r["t_last"] - r["t_first"], 3), lora=r["lora"]) for r in results])
        found = [r["lora"] for r in results if r["lora"] and not r["lora"].get("doublon")]
        # confirmées d'abord : le nom de la capture vient de la première
        found.sort(key=lambda l: not l["frame_valid"])
        if found:
            if found[0]["frame_valid"]:
                self.stats["lora"] += 1
            else:
                self.stats["lora_non_confirmee"] += 1

            def label(l):
                if not l["frame_valid"]:
                    return (f"{l['f_hz']/1e6:.4f} MHz salve non confirmée "
                            f"(préambule incomplet, même pente : {', '.join(l.get('same_slope', []))})")
                return (f"{l['f_hz']/1e6:.4f} MHz SF{l['sf']} {l['bw']/1e3:g} kHz "
                        f"{'IQ inv ' if l['iq_inverted'] else ''}sync 0x{l['sync']:02X} ({l['sync_name']})")
            log("LoRa :" if found[0]["frame_valid"] else "LoRa ? :", ", ".join(label(l) for l in found),
                f"durée {item['dur']:.2f} s", " | ".join(l.get("lorawan_text", "") for l in found if l.get("lorawan_text")))
            if self.saved_bytes + len(item["raw"]) < self.max_bytes:
                l0 = found[0]
                meta = self.store.new(
                    f"LoRa {l0['sync_name']} {l0['f_hz']/1e6:.3f} MHz SF{l0['sf']} {l0['bw']/1e3:g} kHz" if l0["frame_valid"]
                    else f"LoRa non confirmé {l0['f_hz']/1e6:.3f} MHz (pente {' = '.join(l0.get('same_slope', []))})",
                    self.fc, self.sr, self.fmt, source="lora_watch",
                    **(dict(radio="bladerf", gain=self.gain) if self.radio == "bladerf"
                       else dict(lna=self.lna, vga=self.vga, amp=self.amp)))
                meta["notes"] = f"Veille LoRa du {rec['time']}. " + "; ".join(
                    f"{l['f_hz']/1e6:.4f} MHz : salve non confirmée (morceau de salve, préambule incomplet ; "
                    f"même pente : {', '.join(l.get('same_slope', []))})" if not l["frame_valid"] else
                    f"{l['f_hz']/1e6:.4f} MHz, SF{l['sf']}, {l['bw']/1e3:g} kHz, "
                    f"{'IQ inversée, ' if l['iq_inverted'] else ''}synchro 0x{l['sync']:02X} ({l['sync_name']}), "
                    f"préambule {l['n_preamble']}, {l['airtime_s']:.3f} s"
                    + (f", {l['packet']['length']} octets, CR 4/{4 + l['packet']['cr']}"
                       + (f", CRC {'OK' if l['packet']['crc_ok'] else 'faux'}" if l['packet']['has_crc'] else ", sans CRC")
                       + (f" : {l['lorawan_text']}" if l.get('lorawan_text') else "")
                       + f" [{l['packet']['payload']}]"
                       if (l.get('packet') or {}).get('header_ok') else ", en-tête non décodé")
                    for l in found)
                self.store.save(meta)
                self.store.data_path(meta).write_bytes(item["raw"])
                self.store.finalize(meta)
                self.saved_bytes += len(item["raw"])
                self.stats["saved"] += 1
                rec["capture"] = meta["id"]
        rec["calc_s"] = round(time.time() - t_start, 2)
        self.logf.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.logf.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fc", type=float, default=868.6e6)
    ap.add_argument("--sr", type=float, default=4e6)
    ap.add_argument("--lna", type=int, default=32)
    ap.add_argument("--vga", type=int, default=16)
    ap.add_argument("--amp", type=int, default=1)
    ap.add_argument("--radio", choices=radio_mod.KINDS, default=None,
                    help="radio (par défaut : celle choisie dans l'interface, sinon le HackRF s'il est branché, sinon le bladeRF)")
    ap.add_argument("--gain", type=int, default=45, help="gain du bladeRF (dB)")
    ap.add_argument("--minutes", type=float, default=120)
    ap.add_argument("--max-gb", type=float, default=3.0)
    a = ap.parse_args()
    kind = a.radio or radio_mod.Selector(ROOT / "radio.json").get()
    Watch(a.fc, a.sr, a.lna, a.vga, bool(a.amp), a.minutes, a.max_gb, kind, a.gain).run()


if __name__ == "__main__":
    main()
