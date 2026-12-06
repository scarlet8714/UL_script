from __future__ import annotations

from pathlib import Path

import dpi

dpi.enable()

import mss
import numpy as np
from PIL import Image


class ScreenGrabber:
    def __init__(self):
        self._sct = mss.MSS()
        self._full = dict(self._sct.monitors[0])

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:
            pass

    def grab(self, x: float, y: float, w: float, h: float) -> np.ndarray:
        width = max(1, int(w))
        height = max(1, int(h))
        shot = self._sct.grab(
            {"left": int(x), "top": int(y), "width": width, "height": height}
        )
        return np.asarray(shot)[:, :, :3]

    def probe(self, x: float, y: float, w: float, h: float) -> tuple[int, int, int]:
        block = self.grab(x, y, w, h)
        mean = block.reshape(-1, 3).mean(axis=0)
        return int(round(mean[0])), int(round(mean[1])), int(round(mean[2]))

    def save(self, path: str | Path, region: dict | None = None) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shot = self._sct.grab(region or self._full)
        Image.fromarray(np.asarray(shot)[:, :, :3]).save(target)
        return target
