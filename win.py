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
ASPECT_RATIO_TOLERANCE = 0.01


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
        expect_size: list[int] | tuple[int, int] | None = None,
        scale_to_window: bool = False,
        unscaled_sizes: list[list[int]] | None = None,
    ):
        self.title = title or ""
        self.class_name = class_name or ""
        self.process = process or ""
        self.min_size = (int(min_size[0]), int(min_size[1]))
        self.hwnd_pin = int(hwnd) if hwnd else None
        self.offset = (int(offset[0]), int(offset[1]))
        self.expect_size = None
        if expect_size:
            width, height = (int(value) for value in expect_size)
            if min(width, height) <= 0:
                raise ValueError("expect_size 的寬高必須大於 0")
            self.expect_size = (width, height)
        if scale_to_window and self.expect_size is None:
            raise ValueError("啟用 scale_to_window 時必須設定 expect_size")
        self.scale_to_window = scale_to_window
        self.unscaled_sizes = {
            (int(width), int(height)) for width, height in unscaled_sizes or ()
        }
        if any(min(size) <= 0 for size in self.unscaled_sizes):
            raise ValueError("unscaled_sizes 的寬高必須大於 0")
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

    @property
    def _scale_coordinates(self) -> bool:
        return self.scale_to_window and self.viewport not in self.unscaled_sizes

    @property
    def coordinate_scale(self) -> float:
        if not self._scale_coordinates or self.expect_size is None:
            return 1.0
        width, height = self.viewport
        ref_width, ref_height = self.expect_size
        return min(width / ref_width, height / ref_height)

    def viewport_error(self) -> str | None:
        if self.size[0] <= self.offset[0] or self.size[1] <= self.offset[1]:
            return "遊戲可視區沒有有效尺寸，請還原視窗並檢查 origin_offset"
        if self.expect_size is None or self.viewport == self.expect_size:
            return None
        if not self.scale_to_window:
            return f"可視區尺寸不符：目前 {self.viewport}，預期 {self.expect_size}"
        width, height = self.viewport
        ref_width, ref_height = self.expect_size
        aspect_error = abs((width / ref_width) / (height / ref_height) - 1)
        if aspect_error > ASPECT_RATIO_TOLERANCE:
            return (
                f"目前可視區 {self.viewport} 與校準尺寸 {self.expect_size} 的長寬比"
                f"相差 {aspect_error:.2%}，超過 {ASPECT_RATIO_TOLERANCE:.0%}"
            )
        return None

    def _coordinate_inset(self, scale: float) -> tuple[float, float]:
        if not self._scale_coordinates or self.expect_size is None:
            return 0.0, 0.0
        width, height = self.viewport
        ref_width, ref_height = self.expect_size
        return (width - ref_width * scale) / 2, (height - ref_height * scale) / 2

    def is_foreground(self) -> bool:
        return self._hwnd is not None and win32gui.GetForegroundWindow() == self._hwnd

    def activate(self) -> bool:
        if self._hwnd is None and not self.locate():
            return False
        return activate(self._hwnd)

    def to_absolute(self, x: float, y: float) -> tuple[int, int]:
        if not self._scale_coordinates:
            return self._origin[0] + int(x), self._origin[1] + int(y)
        scale = self.coordinate_scale
        inset_x, inset_y = self._coordinate_inset(scale)
        return (
            self._origin[0] + round(x * scale + inset_x),
            self._origin[1] + round(y * scale + inset_y),
        )

    def to_relative(self, x: float, y: float) -> tuple[int, int]:
        if not self._scale_coordinates:
            return int(x) - self._origin[0], int(y) - self._origin[1]
        scale = self.coordinate_scale
        inset_x, inset_y = self._coordinate_inset(scale)
        return (
            round((x - self._origin[0] - inset_x) / scale),
            round((y - self._origin[1] - inset_y) / scale),
        )
