"""Moteurs temps réel : réception live (libhackrf ou libbladeRF) et balayage (hackrf_sweep ou balayage logiciel)."""
import asyncio
import collections
import json
import queue
import struct
import subprocess
import threading
import time

import numpy as np

from . import radio as radio_mod
from .dsp import Demodulator, psd_db


class Hub:
    """Diffuse des messages aux navigateurs connectés (depuis n'importe quel thread)."""

    def __init__(self):
        self.clients = set()
        self.loop = None

    def add(self, q):
        self.clients.add(q)

    def remove(self, q):
        self.clients.discard(q)

    def _put(self, msg):
        for q in list(self.clients):
            if q.qsize() < 60:
                q.put_nowait(msg)

    def send(self, msg):
        if self.loop and self.clients:
            self.loop.call_soon_threadsafe(self._put, msg)

    def json(self, **kw):
        self.send(json.dumps(kw))


def gain_step(lna, vga, amp, clip_pct, peak_dbfs, final=False):
    """Une étape du gain automatique. Renvoie (lna, vga, amp, raison) ; raison=None si rien à changer.

    - saturation (clip_pct > 0,2 %) ou crête au-dessus de −3 dBFS : on baisse d'abord le VGA (−6 ou −4 dB),
      puis le LNA (−8 dB), puis l'ampli RF ;
    - à la fin du réglage, si le signal le plus fort reste faible (crête < −15 dBFS), on remonte le VGA
      pour viser une crête vers −9 dBFS (marge de sécurité contre la saturation).
    """
    near = peak_dbfs is not None and peak_dbfs > -3  # crête à moins de 3 dB de la pleine échelle
    if clip_pct > 0.2 or near:
        step, why = (6, "saturation") if clip_pct > 0.2 else (4, "crête trop proche du maximum")
        if vga >= step:
            return lna, vga - step, amp, f"{why} : VGA −{step} dB"
        if lna >= 8:
            return lna - 8, vga, amp, f"{why} : LNA −8 dB"
        if amp:
            return lna, vga, False, f"{why} : ampli RF coupé"
        return lna, vga, amp, None
    if final and peak_dbfs is not None and peak_dbfs < -15:
        up = min(62 - vga, int((-9 - peak_dbfs) // 2 * 2))
        if up >= 2:
            return lna, vga + up, amp, f"signal faible : VGA +{up} dB"
    return lna, vga, amp, None


DEFAULTS = dict(freq=100.0e6, sr=2.4e6, lna=16, vga=20, amp=False, gain=30, bias=False,
                nfft=2048, fps=20, demod=None, demod_offset=0.0, squelch=None)


class RxEngine:
    def __init__(self, hub, store, calib=None, radio=None):
        self.hub, self.store = hub, store
        self.radio = radio or radio_mod.Selector()  # radio choisie (HackRF ou bladeRF)
        self.kind = None   # radio ouverte pendant la réception
        self.dtype = np.int8
        self.bps = 2       # octets par échantillon complexe
        self.calib = calib  # correction d'horloge (calib.Calibration) : appliquée à l'oscillateur seulement
        self.p = dict(DEFAULTS)
        self.dev = None
        self.q = queue.Queue(maxsize=64)
        self.running = False
        self.worker = None
        self.lock = threading.RLock()
        self.rec = None
        self.rec_lock = threading.Lock()
        self.drops = 0
        self.demod = None
        self.stats = dict(clip=0.0, power=None, rate=0.0)
        self.recent = collections.deque()  # (instant, crête 0..1, % saturé) des blocs récents
        self.recent_lock = threading.Lock()  # partagé entre le thread de traitement et le gain auto
        self.rec_clip_max = 0.0
        self.autogain_state = None
        self.error = None
        self.settle_until = 0.0  # données ignorées jusqu'à cet instant (après un réglage)

    SETTLE = 0.06  # s : vide les tampons USB remplis avant le changement de fréquence

    # ------------------------------------------------------------ cycle de vie
    def start(self, **params):
        with self.lock:
            self.p.update({k: v for k, v in params.items() if k in DEFAULTS})
            if self.running:
                return self.apply(**params)
            self.kind = self.radio.get()
            self.dev = radio_mod.open_device(self.kind)
            self.dtype = radio_mod.dtype_of(self.dev.fmt)
            self.bps = radio_mod.bytes_per_sample(self.dev.fmt)
            try:
                self._configure_all()
                self.dev.on_data = self._on_data
                self.dev.on_error = self._on_device_error
                self.dev.on_lost = self._on_device_lost
                self.error = None
                self.running = True
                self.drops = 0
                self.worker = threading.Thread(target=self._work, daemon=True)
                self.worker.start()
                self.dev.start_rx()
                self.settle_until = time.time() + self.SETTLE
            except Exception:
                self.running = False
                self.dev.close()
                self.dev = None
                raise
            self._rebuild_demod()

    def stop(self):
        with self.lock:
            self.stop_record()
            if not self.running:
                return
            self.running = False
            try:
                self.dev.stop_rx()
                self.dev.set_bias_tee(False)
            except Exception:
                pass
            self.dev.close()
            self.dev = None
            if self.worker:
                self.worker.join(timeout=2)
            with self.q.mutex:
                self.q.queue.clear()

    def _configure_all(self):
        d, p = self.dev, self.p
        d.set_sample_rate(p["sr"])
        d.set_bb_filter(p["sr"] * 0.75)
        d.set_freq(self._lo(p["freq"]))
        d.set_gains(p)
        d.set_bias_tee(p["bias"])

    def apply(self, **params):
        """Change des réglages pendant la réception."""
        with self.lock:
            old = dict(self.p)
            self.p.update({k: v for k, v in params.items() if k in DEFAULTS})
            p = self.p
            if not self.running:
                return
            hw_changed = any(old[k] != p[k] for k in ("freq", "sr"))
            if hw_changed and self.rec:
                self.stop_record(reason="réglage modifié pendant l'enregistrement")
            if old["sr"] != p["sr"]:
                self.dev.stop_rx()
                self.dev.set_sample_rate(p["sr"])
                self.dev.set_bb_filter(p["sr"] * 0.75)
                with self.q.mutex:
                    self.q.queue.clear()
                self.dev.start_rx()
                self.settle_until = time.time() + self.SETTLE
            if old["freq"] != p["freq"]:
                self.dev.set_freq(self._lo(p["freq"]))
                self.settle_until = time.time() + self.SETTLE
            if self.kind == "bladerf":
                if old["gain"] != p["gain"]:
                    self.dev.set_gain(p["gain"])
            else:
                if old["lna"] != p["lna"]:
                    self.dev.set_lna(p["lna"])
                if old["vga"] != p["vga"]:
                    self.dev.set_vga(p["vga"])
                if old["amp"] != p["amp"]:
                    self.dev.set_amp(p["amp"])
            if old["bias"] != p["bias"]:
                self.dev.set_bias_tee(p["bias"])
            if any(old[k] != p[k] for k in ("demod", "sr", "squelch")):
                self._rebuild_demod()
            elif old["demod_offset"] != p["demod_offset"] and self.demod:
                self.demod.set_offset(p["demod_offset"], p["sr"])

    def _lo(self, f):
        """Fréquence de l'oscillateur pour recevoir f au centre (correction d'horloge si activée)."""
        return self.calib.tune(f) if self.calib else f

    def retune(self):
        """La calibration a changé : réaccorder sans toucher à la fréquence affichée."""
        with self.lock:
            if self.running and self.dev:
                if self.rec:
                    self.stop_record(reason="correction d'horloge modifiée pendant l'enregistrement")
                self.dev.set_freq(self._lo(self.p["freq"]))
                self.settle_until = time.time() + self.SETTLE

    def _rebuild_demod(self):
        p = self.p
        sq = p["squelch"]
        self.demod = Demodulator(p["demod"], p["sr"], p["demod_offset"],
                                 None if sq in (None, "") else float(sq)) if p["demod"] else None

    # ------------------------------------------------------------ enregistrement
    def start_record(self, name="", seconds=None, antenna="", rf_filter=""):
        with self.lock:
            if not self.running:
                raise RuntimeError("La réception n'est pas démarrée")
            p = self.p
            gains = {k: p[k] for k in radio_mod.PROFILES[self.kind]["gains"]}
            meta = self.store.new(name, p["freq"], p["sr"], self.dev.fmt, radio=self.kind, **gains, source="live",
                                  ppm_corr=self.calib.applied_ppm() if self.calib else 0.0,
                                  antenna=(antenna or "").strip()[:60], rf_filter=(rf_filter or "").strip()[:60])
            self.rec_clip_max = 0.0
            f = open(self.store.data_path(meta), "wb")
            target = int(float(seconds) * p["sr"]) * self.bps if seconds else None
            with self.rec_lock:
                self.rec = dict(meta=meta, f=f, bytes=0, target=target, drops=0, t0=time.time(), markers=[])
            return meta

    def add_marker(self, label=""):
        """Repère horodaté (secondes depuis le début de l'enregistrement en cours)."""
        rec = self.rec
        if not rec:
            raise RuntimeError("Aucun enregistrement en cours")
        t = round(rec["bytes"] / self.bps / self.p["sr"], 3)
        mk = dict(t=t, label=(label or f"Repère {len(rec['markers']) + 1}").strip()[:80])
        rec["markers"].append(mk)
        self.hub.json(type="marker", marker=mk)
        return mk

    def stop_record(self, reason=None):
        with self.rec_lock:
            rec, self.rec = self.rec, None
        if not rec:
            return None
        rec["f"].close()
        meta = rec["meta"]
        meta["usb_drops"] = rec["drops"]
        meta["markers"] = rec.get("markers", [])
        meta["clip_max_pct"] = round(self.rec_clip_max, 2)
        if rec["bytes"] == 0:  # rien d'enregistré : on ne garde pas de fichier vide
            self.store.delete(meta["id"])
            self.hub.json(type="recorded", meta=None, reason=reason or "aucune donnée")
            return None
        meta = self.store.finalize(meta)
        self.hub.json(type="recorded", meta=meta, reason=reason)
        return meta

    # ------------------------------------------------------------ flux de données
    def _on_device_error(self, msg):
        """La radio s'est arrêtée d'elle-même (débranchée, bloquée) : on arrête la réception et on prévient."""
        self.error = msg
        self.hub.json(type="rx_error", error=msg)

        def stop():
            self.stop_record(reason=msg)
            self.stop()
            self.error = msg
            self.hub.json(type="status", **self.status())
        threading.Thread(target=stop, daemon=True).start()

    def _on_device_lost(self, blocks):
        """Échantillons jetés par le pilote de la radio (l'ordinateur n'a pas suivi) : comptés comme blocs perdus."""
        self.drops += blocks
        rec = self.rec
        if rec is not None:
            rec["drops"] += blocks

    def _on_data(self, data):
        # thread libusb : on écrit le fichier ici pour ne rien perdre
        if self.settle_until and time.time() < self.settle_until:
            return
        rec = self.rec
        if rec is not None:
            done = False
            with self.rec_lock:
                if self.rec is rec:
                    if rec["target"] is not None:
                        rest = rec["target"] - rec["bytes"]
                        if len(data) >= rest:
                            data_w, done = data[:rest], True
                        else:
                            data_w = data
                    else:
                        data_w = data
                    rec["f"].write(data_w)
                    rec["bytes"] += len(data_w)
                    if data_w:
                        _, cl = radio_mod.peak_clip(np.frombuffer(data_w, self.dtype))
                        self.rec_clip_max = max(self.rec_clip_max, cl)
            if done:
                threading.Thread(target=self.stop_record, daemon=True).start()
        try:
            self.q.put_nowait(data)
        except queue.Full:
            self.drops += 1
            if rec is not None:
                rec["drops"] += 1

    def _work(self):
        last_fft = last_status = 0.0
        bytes_count, t_rate = 0, time.time()
        while self.running:
            try:
                data = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            bytes_count += len(data)
            p = self.p
            now = time.time()
            # crête et saturation de chaque bloc (pour l'alerte et le gain automatique)
            raw = np.frombuffer(data, self.dtype)
            pk, cl = radio_mod.peak_clip(raw)
            with self.recent_lock:
                self.recent.append((now, pk, cl))
                while self.recent and now - self.recent[0][0] > 1.0:
                    self.recent.popleft()
            demod = self.demod
            if demod is not None:
                try:
                    x = radio_mod.iq(raw)
                    audio, power = demod.process(x)
                    self.stats["power"] = round(power, 1)
                    if len(audio):
                        pcm = (audio * 32767).astype("<i2").tobytes()
                        self.hub.send(b"\x02" + struct.pack("<f", demod.audio_rate) + pcm)
                except Exception as e:  # ex : changement de réglage en cours
                    self.error = str(e)
            else:
                self.stats["power"] = None

            if now - last_fft >= 1 / p["fps"]:
                last_fft = now
                nfft = int(p["nfft"])
                need = nfft * 8 * 2
                a = raw[-need:] if len(raw) >= need else raw
                self.stats["clip"] = radio_mod.peak_clip(a)[1]
                spec = psd_db(radio_mod.iq(a), nfft)
                self.hub.send(b"\x01" + struct.pack("<dd", p["freq"], p["sr"]) + spec.tobytes())

            if now - last_status >= 0.5:
                dt = now - t_rate
                self.stats["rate"] = bytes_count / self.bps / dt if dt > 0 else 0
                bytes_count, t_rate = 0, now
                last_status = now
                self.hub.json(type="status", **self.status())

    def status(self):
        rec = self.rec
        r = None
        if rec:
            r = dict(id=rec["meta"]["id"], name=rec["meta"]["name"],
                     seconds=rec["bytes"] / self.bps / self.p["sr"],
                     target=(rec["target"] / self.bps / self.p["sr"]) if rec["target"] else None,
                     mb=rec["bytes"] / 1e6, drops=rec["drops"], markers=rec.get("markers", []))
        pk, cl = self.recent_levels()
        return dict(mode="rx" if self.running else None, params=self.p, radio=self.kind if self.running else None,
                    clip=round(self.stats["clip"], 3), power=self.stats["power"],
                    peak_dbfs=round(20 * np.log10(pk + 1e-6), 1) if pk else None, clip_recent=round(cl, 2),
                    rate=round(self.stats["rate"]), drops=self.drops, rec=r, error=self.error,
                    autogain=self.autogain_state)

    def _discard_stale(self):
        """Après un changement de gain : vide la file d'attente et les mesures, et ignore les données qui arrivent
        encore avec l'ancien réglage (comme après un changement de fréquence)."""
        with self.q.mutex:
            self.q.queue.clear()
        self.settle_until = time.time() + self.SETTLE
        with self.recent_lock:
            self.recent.clear()

    def recent_levels(self):
        """(crête max, % saturé max) sur la dernière seconde."""
        with self.recent_lock:
            items = list(self.recent)
        if not items:
            return 0.0, 0.0
        return max(i[1] for i in items), max(i[2] for i in items)

    def autogain(self, seconds=10):
        """Réglage automatique : pendant `seconds`, l'utilisateur déclenche son signal ; on baisse le gain
        dès qu'il sature, puis on le remonte à la fin si le signal le plus fort reste faible."""
        if not self.running:
            raise RuntimeError("La réception n'est pas démarrée")
        if self.rec is not None:  # changer le gain au milieu d'un fichier fausserait ses niveaux et ses métadonnées
            raise RuntimeError("Arrête d'abord l'enregistrement : le gain auto ne s'utilise pas pendant un enregistrement")
        if self.autogain_state and self.autogain_state.get("running"):
            raise RuntimeError("Réglage déjà en cours")
        self.autogain_state = dict(running=True, steps=[], remaining=seconds)

        def run():
            t_end = time.time() + seconds
            best_peak = 0.0
            try:
                while time.time() < t_end and self.running:
                    time.sleep(0.5)
                    pk, cl = self.recent_levels()
                    best_peak = max(best_peak, pk)
                    change, why = radio_mod.gain_step(self.kind, self.p, cl, 20 * np.log10(pk + 1e-6) if pk else None)
                    if why:
                        self.apply(**change)
                        self._discard_stale()  # les blocs en attente datent de l'ancien gain
                        best_peak = 0.0
                        self.autogain_state["steps"].append(why)
                    self.autogain_state["remaining"] = round(max(0, t_end - time.time()), 1)
                    self.hub.json(type="autogain", **self.autogain_state, params=self.p)
                if not self.running:  # réception arrêtée pendant le réglage : on ne touche plus aux gains
                    raise RuntimeError("réception arrêtée pendant le réglage")
                peak_db = 20 * np.log10(best_peak + 1e-6) if best_peak else None
                change, why = radio_mod.gain_step(self.kind, self.p, 0, peak_db, final=True)
                if why:
                    self.apply(**change)
                    self.autogain_state["steps"].append(why)
                self.autogain_state.update(running=False, remaining=0,
                                           peak_dbfs=round(peak_db, 1) if peak_db else None)
            except Exception as e:  # ex. réception arrêtée pendant le réglage
                self.autogain_state.update(running=False, error=str(e))
            self.hub.json(type="autogain", **self.autogain_state, params=self.p, done=True)

        threading.Thread(target=run, daemon=True).start()
        return self.autogain_state


class SweepEngine:
    def __init__(self, hub, radio=None):
        self.hub = hub
        self.radio = radio or radio_mod.Selector()
        self.proc = None       # hackrf_sweep (HackRF)
        self.thread = None
        self._stop = threading.Event()   # balayage logiciel (bladeRF)
        self.p = dict(f0=80, f1=1100, bin=250000, lna=24, vga=20, amp=False, gain=30)
        self.error = None
        self.count = 0
        self._acc, self._last_emit = None, 0.0

    @property
    def running(self):
        if self.proc is not None:
            return self.proc.poll() is None
        return self.thread is not None and self.thread.is_alive() and not self._stop.is_set()

    def start(self, **params):
        self.stop()
        self.p.update(params)
        p = self.p
        f0, f1 = int(p["f0"]), int(p["f1"])
        if f1 <= f0:
            f1 = f0 + 20
        if self.radio.get() == "bladerf":
            return self._start_bladerf(f0, f1)
        cmd = ["hackrf_sweep", "-f", f"{f0}:{f1}", "-w", str(int(p["bin"])),
               "-l", str(int(p["lna"]) // 8 * 8), "-g", str(int(p["vga"]) // 2 * 2),
               "-a", "1" if p["amp"] else "0", "-n"]
        self.error = None
        self.count = 0
        self._acc, self._last_emit = None, 0.0
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, bufsize=1)
        self.thread = threading.Thread(target=self._read, args=(self.proc, f0 * 1e6, f1 * 1e6), daemon=True)
        self.thread.start()
        threading.Thread(target=self._stderr, args=(self.proc,), daemon=True).start()

    def _start_bladerf(self, f0, f1):
        from . import bladerf_sweep
        p = self.p
        self.error = None
        self.count = 0
        self._acc, self._last_emit = None, 0.0
        self._stop = threading.Event()
        stop = self._stop

        def run():
            try:
                bladerf_sweep.run(f0 * 1e6, f1 * 1e6, p["bin"], p["gain"], None, stop=stop,
                                  on_sweep=lambda rows: self._emit(rows, f0 * 1e6, f1 * 1e6))
            except Exception as e:  # ex. bladeRF débranché ou occupé
                self.error = str(e)
                self.hub.json(type="sweep_error", error=self.error)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def stop(self):
        if self.proc is None and self.thread is not None:
            self._stop.set()
            self.thread.join(timeout=5)
            self.thread = None
        if self.proc:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc = None
            self.thread = None

    def _stderr(self, proc):
        for line in proc.stderr:
            line = line.strip()
            if any(w in line.lower() for w in ("error", "failed", "not found", "unable")):
                self.error = line
                self.hub.json(type="sweep_error", error=line)

    EMIT_HZ = 25

    def _emit(self, rows, fmin, fmax):
        rows.sort(key=lambda r: r[0])
        freqs, vals = [], []
        for lo, bw, v in rows:
            freqs.append(lo + (np.arange(len(v)) + 0.5) * bw)
            vals.append(v)
        f = np.concatenate(freqs)
        v = np.concatenate(vals)
        m = (f >= fmin) & (f <= fmax)
        f, v = f[m], v[m]
        if len(v) == 0:
            return
        maxpts = 4096
        if len(v) > maxpts:
            b = int(np.ceil(len(v) / maxpts))
            n = len(v) // b * b
            v = v[:n].reshape(-1, b).max(axis=1)
            f = f[:n].reshape(-1, b).mean(axis=1)
        self.count += 1
        # au plus EMIT_HZ envois par seconde (un balayage étroit en fait > 80) : les balayages intermédiaires
        # sont fusionnés par maximum, pour qu'une salve brève reste visible dans la cascade
        acc = self._acc
        if acc is not None and len(acc[1]) == len(v) and acc[0] == (f[0], f[-1]):
            v = np.maximum(acc[1], v)
        now = time.time()
        if now - self._last_emit < 1 / self.EMIT_HZ:
            self._acc = ((f[0], f[-1]), v)
            return
        self._acc, self._last_emit = None, now
        self.hub.send(b"\x03" + struct.pack("<dd", f[0], f[-1]) + v.astype(np.float32).tobytes())

    def _read(self, proc, fmin, fmax):
        rows, stamp = [], None
        for line in proc.stdout:
            parts = line.split(",")
            if len(parts) < 7:
                continue
            ts = parts[0] + parts[1]
            if stamp is not None and ts != stamp and rows:
                self._emit(rows, fmin, fmax)
                rows = []
            stamp = ts
            try:
                lo, bw = float(parts[2]), float(parts[4])
                v = np.array(parts[6:], np.float32)   # numpy lit les textes : ≈ 40 % plus rapide que float() un à un
            except ValueError:
                continue
            rows.append((lo, bw, v))
        if proc.returncode not in (None, 0, -15):
            self.hub.json(type="sweep_error", error=self.error or f"hackrf_sweep terminé ({proc.returncode})")

    def status(self):
        return dict(mode="sweep" if self.running else None, params=self.p, error=self.error, count=self.count,
                    radio=self.radio.get())
