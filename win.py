from __future__ import annotations

import time
from dataclasses import dataclass

import dpi

dpi.enable()

import win32api
import win32con
import win32gui
import win32process


class WindowNotFound(Exception):
    pass


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    class_name: str
    process: str
    width: int
    height: int

    @property
    def area(self) -> int:
        return self.width * self.height


def _process_name(hwnd: int) -> str:
    try:
        _tid, pid = win32process.GetWindowThreadProcessId(hwnd)
        handle = win32api.OpenProcess(0x1000, False, pid)
        try:
            name = win32process.GetModuleFileNameEx(handle, 0)
        finally:
            win32api.CloseHandle(handle)
        return name.rsplit("\\", 1)[-1]
    except Exception:
        return ""


def list_windows(min_size: tuple[int, int] = (1, 1)) -> list[WindowInfo]:
    found: list[WindowInfo] = []

    def callback(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd)
        if not title.strip():
            return True
        width, height = client_size(hwnd)
        if width < min_size[0] or height < min_size[1]:
            return True
        found.append(
            WindowInfo(
                hwnd=hwnd,
                title=title,
                class_name=win32gui.GetClassName(hwnd),
                process=_process_name(hwnd),
                width=width,
                height=height,
            )
        )
        return True

    win32gui.EnumWindows(callback, None)
    return found


def client_size(hwnd: int) -> tuple[int, int]:
    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    return right - left, bottom - top


def screen_size() -> tuple[int, int]:
    return int(win32api.GetSystemMetrics(0)), int(win32api.GetSystemMetrics(1))


def foreground_hwnd() -> int:
    return win32gui.GetForegroundWindow()


VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002


def _unlock_foreground() -> None:
    try:
        win32api.keybd_event(VK_MENU, 0, 0, 0)
        win32api.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    except Exception:
        pass


def activate(hwnd: int, attempts: int = 4) -> bool:
    if not win32gui.IsWindow(hwnd):
        return False
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    except Exception:
        pass
    for attempt in range(attempts):
        try:
            if win32gui.GetForegroundWindow() == hwnd:
                return True
            current = win32gui.GetForegroundWindow()
            current_tid = win32process.GetWindowThreadProcessId(current)[0]
            this_tid = win32api.GetCurrentThreadId()
            attached = False
            if current_tid != this_tid:
                try:
                    win32api.AttachThreadInput(current_tid, this_tid, True)
                    attached = True
                except Exception:
                    attached = False
            try:
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
                win32gui.SetActiveWindow(hwnd)
            finally:
                if attached:
                    try:
                        win32api.AttachThreadInput(current_tid, this_tid, False)
                    except Exception:
                        pass
            deadline = time.monotonic() + 0.6
            while time.monotonic() < deadline:
                if win32gui.GetForegroundWindow() == hwnd:
                    return True
                time.sleep(0.02)
            _unlock_foreground()
            time.sleep(0.05)
        except Exception:
            time.sleep(0.05)
    return win32gui.GetForegroundWindow() == hwnd


class GameWindow:
    def __init__(
        self,
        title: str = "",
        offset: tuple[int, int] = (0, 0),
        class_name: str = "",
        process: str = "",
        min_size: tuple[int, int] = (1, 1),
        hwnd: int | None = None,
    ):
        self.title = title or ""
        self.class_name = class_name or ""
        self.process = process or ""
        self.min_size = (int(min_size[0]), int(min_size[1]))
        self.hwnd_pin = int(hwnd) if hwnd else None
        self.offset = (int(offset[0]), int(offset[1]))
        self._hwnd: int | None = None
        self._origin: tuple[int, int] = (0, 0)
        self._size: tuple[int, int] = (0, 0)

    @property
    def has_matcher(self) -> bool:
        return bool(self.title.strip() or self.class_name.strip() or self.process.strip())

    def _score(self, info: WindowInfo) -> tuple[int, int]:
        if self.title.strip() and self.title.strip().lower() not in info.title.lower():
            return -1, 0
        if self.class_name.strip() and self.class_name.lower() not in info.class_name.lower():
            return -1, 0
        if self.process.strip() and self.process.lower() not in info.process.lower():
            return -1, 0
        exact = 1 if info.title.strip().lower() == self.title.strip().lower() else 0
        return exact, info.area

    def _candidates(self) -> list[WindowInfo]:
        if not self.has_matcher:
            return []
        scored = []
        for info in list_windows(self.min_size):
            exact, area = self._score(info)
            if exact >= 0:
                scored.append((exact, area, info))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored]

    def _apply(self, hwnd: int) -> None:
        origin = win32gui.ClientToScreen(hwnd, (0, 0))
        width, height = client_size(hwnd)
        self._hwnd = hwnd
        self._origin = (int(origin[0]) + self.offset[0], int(origin[1]) + self.offset[1])
        self._size = (int(width), int(height))

    def locate(self) -> bool:
        if self.hwnd_pin and win32gui.IsWindow(self.hwnd_pin):
            try:
                self._apply(self.hwnd_pin)
                return True
            except Exception:
                pass
        for info in self._candidates():
            try:
                if info.width <= 0 or info.height <= 0:
                    continue
                self._apply(info.hwnd)
            except Exception:
                continue
            return True
        self._hwnd = None
        return False

    def refresh(self) -> bool:
        if self._hwnd is None:
            return self.locate()
        if not win32gui.IsWindow(self._hwnd):
            return self.locate()
        try:
            if not win32gui.IsWindowVisible(self._hwnd):
                return self.locate()
            self._apply(self._hwnd)
        except Exception:
            return self.locate()
        return True

    def require(self) -> None:
        if self._hwnd is None and not self.locate():
            described = ", ".join(
                part
                for part in (
                    f"標題含 {self.title!r}" if self.title else "",
                    f"類別含 {self.class_name!r}" if self.class_name else "",
                    f"程式 {self.process!r}" if self.process else "",
                )
                if part
            )
            raise WindowNotFound(f"找不到視窗: {described or '（未設定任何比對條件）'}")

    @property
    def hwnd(self) -> int | None:
        return self._hwnd

    @property
    def origin(self) -> tuple[int, int]:
        return self._origin

    @property
    def size(self) -> tuple[int, int]:
        return self._size

    @property
    def viewport(self) -> tuple[int, int]:
        width = self._size[0] - self.offset[0]
        height = self._size[1] - self.offset[1]
        return max(1, width), max(1, height)

    @property
    def region(self) -> dict:
        width, height = self.viewport
        return {
            "left": self._origin[0],
            "top": self._origin[1],
            "width": width,
            "height": height,
        }

    def is_foreground(self) -> bool:
        return self._hwnd is not None and win32gui.GetForegroundWindow() == self._hwnd

    def activate(self) -> bool:
        if self._hwnd is None and not self.locate():
            return False
        return activate(self._hwnd)

    def to_absolute(self, x: float, y: float) -> tuple[int, int]:
        return self._origin[0] + int(x), self._origin[1] + int(y)

    def to_relative(self, x: float, y: float) -> tuple[int, int]:
        return int(x) - self._origin[0], int(y) - self._origin[1]
