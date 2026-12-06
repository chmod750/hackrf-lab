"""Stockage des captures IQ : un fichier de données + un fichier .json de métadonnées."""
import json
import re
import time
import uuid
from pathlib import Path

import numpy as np

# format -> (dtype, échelle, octets par échantillon complexe)
FORMATS = {
    "cs8": (np.int8, 128.0, 2),
    "cu8": (np.uint8, 127.5, 2),
    "cs16": (np.int16, 32768.0, 4),
    "cf32": (np.float32, 1.0, 8),
}
EXT_FORMAT = {
    ".cs8": "cs8", ".c8": "cs8", ".s8": "cs8", ".iq": "cs8",
    ".cu8": "cu8", ".u8": "cu8",
    ".c16": "cs16", ".cs16": "cs16", ".s16": "cs16",
    ".cf32": "cf32", ".fc32": "cf32", ".cfile": "cf32", ".raw": "cf32",
}


def parse_mayhem_txt(text):
    """Le PortaPack (Mayhem) écrit un .TXT à côté de chaque .C16/.C8."""
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            k, v = k.strip().lower(), v.strip()
            try:
                if k == "center_frequency":
                    out["fc"] = float(v)
                elif k == "sample_rate":
                    out["sr"] = float(v)
            except ValueError:
                pass
    return out


class CaptureStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ---- métadonnées -------------------------------------------------
    def _meta_path(self, cid):
        if not re.fullmatch(r"[0-9a-zA-Z_-]+", cid):
            raise KeyError(cid)
        return self.root / f"{cid}.json"

    def get(self, cid):
        p = self._meta_path(cid)
        if not p.exists():
            raise KeyError(cid)
        return json.loads(p.read_text())

    def save(self, meta):
        self._meta_path(meta["id"]).write_text(json.dumps(meta, indent=2, ensure_ascii=False))

    def data_path(self, meta):
        return self.root / meta["file"]

    def list(self):
        out = []
        for p in sorted(self.root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                m = json.loads(p.read_text())
                if m.get("complete", True):
                    try:
                        m["size"] = self.data_path(m).stat().st_size
                    except OSError:
                        m["size"] = 0
                    out.append(m)
            except Exception:
                pass
        return out

    def new(self, name, fc, sr, fmt="cs8", **extra):
        cid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        meta = dict(
            id=cid, name=name or f"{fc/1e6:.3f} MHz", fc=float(fc), sr=float(sr),
            format=fmt, file=f"{cid}.{fmt}", created=time.time(), samples=0,
            complete=False, notes="", **extra,
        )
        self.save(meta)
        return meta

    def finalize(self, meta):
        bps = FORMATS[meta["format"]][2]
        meta["samples"] = self.data_path(meta).stat().st_size // bps
        meta["duration"] = meta["samples"] / meta["sr"]
        meta["complete"] = True
        self.save(meta)
        return meta

    def crop(self, meta, t0, t1, name=None):
        """Nouvelle capture limitée à [t0, t1] (copie des octets, sans recalcul). Les repères suivent."""
        sr = meta["sr"]
        bps = FORMATS[meta["format"]][2]
        s0 = max(0, int(t0 * sr))
        s1 = min(meta["samples"], int(t1 * sr))
        if s1 - s0 < 1000:
            raise ValueError("Portion trop courte")
        extra = {k: meta[k] for k in ("lna", "vga", "amp", "gain", "radio", "antenna", "rf_filter", "source") if k in meta}
        new = self.new(name or f"{meta['name']} ({t0:.2f}–{t1:.2f} s)", meta["fc"], sr, meta["format"], **extra)
        new["notes"] = (meta.get("notes", "") + f"\n[Découpé de « {meta['name']} », {t0:.3f}–{t1:.3f} s]").strip()
        new["markers"] = [dict(t=round(m["t"] - s0 / sr, 3), label=m["label"],
                               **({"t1": round(min(m["t1"], s1 / sr) - s0 / sr, 3)} if m.get("t1") is not None else {}))
                          for m in meta.get("markers", []) if s0 / sr <= m["t"] <= s1 / sr]
        self.save(new)
        with open(self.data_path(meta), "rb") as src, open(self.data_path(new), "wb") as dst:
            src.seek(s0 * bps)
            left = (s1 - s0) * bps
            while left > 0:
                chunk = src.read(min(left, 8 << 20))
                if not chunk:
                    break
                dst.write(chunk)
                left -= len(chunk)
        return self.finalize(new)

    def delete(self, cid):
        meta = self.get(cid)
        self.data_path(meta).unlink(missing_ok=True)
        self._meta_path(cid).unlink(missing_ok=True)

    # ---- lecture -------------------------------------------------------
    def read(self, meta, start, count) -> np.ndarray:
        dtype, scale, bps = FORMATS[meta["format"]]
        start = max(0, int(start))
        count = max(0, min(int(count), meta["samples"] - start))
        if count == 0:
            return np.zeros(0, np.complex64)
        mm = np.memmap(self.data_path(meta), dtype=dtype, mode="r",
                       offset=start * bps, shape=(count * 2,))
        a = np.asarray(mm, dtype=np.float32)
        if meta["format"] == "cu8":
            a -= 127.5
        if scale != 1.0:
            a *= 1 / scale
        return a.view(np.complex64)
