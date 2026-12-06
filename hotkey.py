from __future__ import annotations

import threading
import time

import win32api

VK_CODES = {
    "F1": 0x70,
    "F2": 0x71,
    "F3": 0x72,
    "F4": 0x73,
    "F5": 0x74,
    "F6": 0x75,
    "F7": 0x76,
    "F8": 0x77,
    "F9": 0x78,
    "F10": 0x79,
    "F11": 0x7A,
    "F12": 0x7B,
}


def parse_vk(text: str) -> int:
    key = text.strip().upper()
    if key in VK_CODES:
        return VK_CODES[key]
    if key.startswith("VK_") and key[3:].isdigit():
        return int(key[3:])
    if len(key) == 1 and key.isalpha():
        return ord(key)
    raise ValueError(f"無法解析按鍵: {text!r} (可用 F1-F12 或單一英文字母)")


class KeyWatcher(threading.Thread):
    def __init__(self, vk: int, callback, interval: float = 0.03):
        super().__init__(daemon=True)
        self._vk = vk
        self._callback = callback
        self._interval = interval
        self._stop_event = threading.Event()
        self._ready = threading.Event()
        self._fired = threading.Event()

    def run(self) -> None:
        pressed = bool(win32api.GetAsyncKeyState(self._vk) & 0x8000)
        self._ready.set()
        while not self._stop_event.is_set():
            current = bool(win32api.GetAsyncKeyState(self._vk) & 0x8000)
            if current and not pressed:
                self._callback()
                self._fired.set()
                return
            pressed = current
            time.sleep(self._interval)

    def wait_ready(self, timeout: float = 2.0) -> bool:
        return self._ready.wait(timeout)

    def stop(self) -> None:
        self._stop_event.set()
