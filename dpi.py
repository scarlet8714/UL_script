from __future__ import annotations

import ctypes

PER_MONITOR_AWARE_V2 = -4
PER_MONITOR_AWARE = 2

_status = "unknown"


def status() -> str:
    return _status


def enable() -> str:
    global _status
    if _status != "unknown":
        return _status
    user32 = ctypes.windll.user32
    try:
        if user32.SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2):
            _status = "per-monitor-v2"
            return _status
    except Exception:
        pass
    try:
        result = ctypes.windll.shcore.SetProcessDpiAwareness(PER_MONITOR_AWARE)
        if result == 0:
            _status = "per-monitor"
            return _status
    except Exception:
        pass
    try:
        if user32.SetProcessDPIAware():
            _status = "system"
            return _status
    except Exception:
        pass
    _status = "unaware"
    return _status


def thread_context() -> int:
    try:
        return int(ctypes.windll.user32.GetThreadDpiAwarenessContext())
    except Exception:
        return 0
