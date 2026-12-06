from __future__ import annotations

import sys
import threading
import time
from datetime import datetime
from pathlib import Path


class Logger:
    def __init__(self, log_dir: str | Path, echo: bool = True):
        self._lock = threading.Lock()
        self._echo = echo
        self._dir = Path(log_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._path = self._dir / f"run_{stamp}.log"
        self._handle = self._path.open("a", encoding="utf-8")

    @property
    def path(self) -> Path:
        return self._path

    @property
    def dir(self) -> Path:
        return self._dir

    def log(self, message: str) -> None:
        self._write(f"[{time.strftime('%H:%M:%S')}] {message}")

    def detail(self, message: str) -> None:
        self._write(f"           {message}")

    def _write(self, line: str) -> None:
        with self._lock:
            self._handle.write(line + "\n")
            self._handle.flush()
            if self._echo:
                print(line, flush=True)

    def banner(self, message: str) -> None:
        self._write("=" * 60)
        self._write(message)
        self._write("=" * 60)

    def close(self) -> None:
        with self._lock:
            try:
                self._handle.close()
            except Exception:
                pass

    def __enter__(self) -> "Logger":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def error(message: str) -> None:
    print(message, file=sys.stderr, flush=True)
