from __future__ import annotations

import random
import time

import pyautogui

from detect import (
    WaitAborted,
    WaitTimeout,
    changed_since,
    condition_met,
    format_color,
    parse_color,
    region_color,
    wait_changed,
    wait_for,
    wait_stable,
    waits_of,
)
from screen import ScreenGrabber
from win import GameWindow, screen_size

MIN_CLICK_INTERVAL = 0.08


class Aborted(Exception):
    pass


class StepFailed(Exception):
    pass


class StepInterrupted(StepFailed):
    def __init__(self, interrupt: dict):
        super().__init__(interrupt["name"])
        self.interrupt = interrupt


def resolve_interrupt(config: dict, spec: dict) -> dict:
    interrupt = spec.get("interrupt") or {}
    if isinstance(interrupt, str):
        reference, overrides = interrupt, {}
    else:
        overrides = dict(interrupt)
        reference = overrides.pop("use", None)
        if reference is None:
            return interrupt
    try:
        original = config.get("interrupts", {})[reference]
    except KeyError as exc:
        raise StepFailed(f"找不到等待例外「{reference}」") from exc
    return original | overrides if overrides else original


def resolve_interrupts(config: dict, spec: dict) -> list[dict]:
    rules = spec.get("interrupt")
    if isinstance(rules, list):
        return [resolve_interrupt(config, {"interrupt": rule}) for rule in rules]
    return [resolve_interrupt(config, spec)] if rules else []


def interruptible_sleep(duration: float, stop_event, clock=time.monotonic, sleeper=time.sleep) -> None:
    end = clock() + duration
    while clock() < end:
        if stop_event.is_set():
            raise Aborted
        sleeper(min(0.05, max(0.0, end - clock())))


def _click_target(step: dict) -> dict | None:
    click = step.get("click")
    if click is None:
        return None
    if isinstance(click, dict):
        target = dict(click)
        if "point" not in target and "x" in target:
            target["point"] = [target.pop("x"), target.pop("y")]
        return target
    return {"point": click, "clicks": 1, "button": "left", "interval": 0.0}


def hover_point(step: dict) -> tuple[int, int] | None:
    if "hover" in step:
        point = [int(v) for v in step["hover"]]
        return (point[0], point[1]) if len(point) == 2 else None
    target = _click_target(step)
    if target is None or step.get("wait") is None:
        return None
    point = [int(v) for v in target["point"]]
    if len(point) != 2:
        return None
    waits = step["wait"]
    specs = waits if isinstance(waits, list) else [waits]
    for spec in specs:
        if not isinstance(spec, dict) or "probe" not in spec:
            continue
        probe = [int(v) for v in spec["probe"]]
        center_x = probe[0] + probe[2] // 2
        center_y = probe[1] + probe[3] // 2
        if abs(center_x - point[0]) <= 40 and abs(center_y - point[1]) <= 40:
            return point[0], point[1]
    return None


def away_point(window: GameWindow, spec) -> tuple[int, int] | None:
    if spec is None:
        return None
    if isinstance(spec, str):
        width, height = screen_size()
        center_x, center_y = window.origin
        viewport_width, viewport_height = window.viewport
        center_x += viewport_width // 2
        center_y += viewport_height // 2
        named = {
            "top": (center_x, 1),
            "bottom": (center_x, height - 2),
            "left": (1, center_y),
            "right": (width - 2, center_y),
            "top-left": (1, 1),
            "top-right": (width - 2, 1),
            "bottom-left": (1, height - 2),
            "bottom-right": (width - 2, height - 2),
            "outside-top": (center_x, max(0, window.origin[1] - 30)),
        }
        return named.get(spec.strip().lower())
    if isinstance(spec, (list, tuple)) and len(spec) == 2:
        return window.to_absolute(int(spec[0]), int(spec[1]))
    return None


class FlowRunner:
    def __init__(
        self,
        config: dict,
        window: GameWindow,
        grabber: ScreenGrabber,
        log,
        stop_event,
        dry_run: bool = False,
        wait_only: bool = False,
        activate_window: bool = True,
        shot_each_step: bool = False,
    ):
        self.config = config
        self.window = window
        self.grabber = grabber
        self.log = log
        self.stop_event = stop_event
        self.dry_run = dry_run
        self.wait_only = wait_only
        self.activate_window = activate_window
        self.shot_each_step = shot_each_step
        self.defaults = config.get("defaults", {}) or {}
        self._last_click = 0.0
        self.capture_dir = None

    def _setting(self, step: dict, key: str, fallback=None):
        if key in step:
            return step[key]
        if key in self.defaults:
            return self.defaults[key]
        return fallback

    def _capture(self, label: str) -> str | None:
        if self.capture_dir is None:
            return None
        stamp = time.strftime("%Y%m%d_%H%M%S")
        safe = "".join(ch if ch.isalnum() else "_" for ch in label)[:40]
        path = self.grabber.save(
            self.capture_dir / f"{stamp}_{safe}.png", self.window.region
        )
        return str(path)

    def _verify_window(self) -> None:
        if not self.window.refresh():
            raise StepFailed("遊戲視窗消失，重新定位失敗")
        if message := self.window.viewport_error():
            raise StepFailed(message)
        if not self.activate_window:
            return
        if self.window.is_foreground():
            return
        if not self.window.activate():
            raise StepFailed(
                "無法將遊戲視窗帶到前景，請手動點一下遊戲視窗後重跑"
            )
        interruptible_sleep(0.3, self.stop_event)

    def _verify_placement(self) -> None:
        before = self.window.hwnd, self.window.origin, self.window.viewport
        if not self.window.refresh():
            raise StepFailed("遊戲視窗消失，重新定位失敗")
        if before != (self.window.hwnd, self.window.origin, self.window.viewport):
            raise StepFailed("執行中遊戲視窗的位置或尺寸已變更，請重新執行")

    def _hover_point(self, step: dict) -> tuple[int, int] | None:
        return hover_point(step)

    def _move_pointer(self, point: tuple[int, int]) -> None:
        abs_x, abs_y = self.window.to_absolute(point[0], point[1])
        enter_distance = float(self.config.get("enter_distance", 30))
        pyautogui.moveTo(abs_x - enter_distance * self.window.coordinate_scale, abs_y, duration=0.02)
        pyautogui.moveTo(abs_x, abs_y, duration=0.02)

    def _run_wait(
        self, spec: dict, label: str, hover: tuple[int, int] | None = None, *, required_probes=()
    ) -> None:
        polls = {"count": 0, "last": None}

        def on_poll(actual):
            polls["count"] += 1
            polls["last"] = format_color(actual)
            if hover is not None:
                self._move_pointer(hover)
            if polls["count"] % 10 == 0:
                self.log.detail(
                    f"等待中 {polls['count'] * 0.1:.1f}s... 探測值 {polls['last']}"
                )

        started = time.monotonic()
        mode = str(spec.get("mode", "match")).lower()
        interrupts = resolve_interrupts(self.config, spec)
        interrupt_since: dict[int, float] = {}
        triggered = None

        def interrupt_matches():
            nonlocal triggered
            for index, interrupt in enumerate(interrupts):
                probes = interrupt.get("when", [])
                if not probes or not all(condition_met(self.grabber, self.window, probe) for probe in probes):
                    interrupt_since.pop(index, None)
                    continue
                hold = float(interrupt.get("hold", 0))
                now = time.monotonic()
                if now - interrupt_since.setdefault(index, now) >= hold:
                    triggered = interrupt
                    return True
            return False

        check_interrupt = interrupt_matches if interrupts else None
        try:
            if mode == "stable":
                result = wait_stable(
                    self.grabber, self.window, spec, self.stop_event,
                    interrupt_matches=check_interrupt,
                )
            else:
                result = wait_for(
                    self.grabber, self.window, spec, self.stop_event,
                    on_poll=on_poll, interrupt_matches=check_interrupt,
                    required_probes=required_probes,
                )
        except WaitAborted:
            raise Aborted
        except WaitTimeout:
            if recovery := spec.get("on_timeout"):
                self.log.detail(f"步驟「{label}」未等到預期畫面")
                raise StepInterrupted(resolve_interrupt(self.config, {"interrupt": recovery}))
            expected = (
                "畫面靜止" if mode == "stable"
                else format_color(parse_color(spec["expect"]))
            )
            shot = self._capture(f"timeout_{label}")
            message = (
                f"步驟「{label}」等待超時 "
                f"(mode={mode}, 期望={expected}, 最後讀值={polls['last']}, "
                f"輪詢 {polls['count']} 次, 上限 {spec.get('timeout', 30)}s)"
            )
            if shot:
                message += f"\n           截圖: {shot}"
            raise StepFailed(message)
        if triggered is not None:
            self.log.log(f"  偵測到「{triggered['name']}」")
            raise StepInterrupted(triggered)
        elapsed = time.monotonic() - started
        if mode == "stable":
            self.log.detail(f"畫面已靜止 (Δ={result:.2f}, 用時 {elapsed:.2f}s)")
        else:
            self.log.detail(f"條件命中 ({elapsed:.2f}s)")

    def _run_click(self, target: dict, label: str) -> None:
        if self.stop_event.is_set():
            raise Aborted
        self._verify_placement()
        point = [int(v) for v in target["point"]]
        if len(point) != 2:
            raise StepFailed(f"步驟「{label}」的 click 必須是 [x, y]: {target['point']!r}")
        jitter = int(self._setting(target, "jitter", 0) or 0)
        if jitter:
            point[0] += random.randint(-jitter, jitter)
            point[1] += random.randint(-jitter, jitter)
        abs_x, abs_y = self.window.to_absolute(point[0], point[1])
        button = str(target.get("button", "left")).lower()
        clicks = int(target.get("clicks", 1))
        interval = float(target.get("interval", 0.0))
        move_duration = float(target.get("move_duration", 0.05))
        if self.wait_only:
            self.log.detail(f"wait-only，略過點擊 ({abs_x}, {abs_y})")
            return
        if self.activate_window and not self.window.is_foreground():
            raise StepFailed(
                "焦點已離開遊戲視窗，為避免點錯視窗而中止；"
                "請讓遊戲保持前景後重跑"
            )
        pyautogui.moveTo(abs_x, abs_y, duration=move_duration)
        gap = time.monotonic() - self._last_click
        if gap < MIN_CLICK_INTERVAL:
            time.sleep(MIN_CLICK_INTERVAL - gap)
        if self.dry_run:
            self.log.detail(f"dry-run，未點擊 ({abs_x}, {abs_y})")
        else:
            if clicks > 1:
                pyautogui.click(button=button, clicks=clicks, interval=interval)
            else:
                pyautogui.click(button=button)
            self._last_click = time.monotonic()
            self.log.detail(f"點擊 ({abs_x}, {abs_y}) {button} x{clicks}")

    def _run_click_and_confirm(self, target: dict, label: str, check: dict) -> None:
        if self.stop_event.is_set():
            raise Aborted
        if self.dry_run or self.wait_only:
            self._run_click(target, label)
            return

        baseline = region_color(self.grabber, self.window, check)
        self._run_click(target, label)
        try:
            wait_changed(self.grabber, self.window, check, self.stop_event, baseline=baseline)
        except WaitAborted:
            raise Aborted
        except WaitTimeout:
            message = f"步驟「{label}」點擊後未偵測到預期的畫面變化"
            shot = self._capture(f"timeout_{label}")
            if shot:
                message += f"\n           截圖: {shot}"
            raise StepFailed(message)
        self.log.detail("點擊後已確認畫面變化")

    def run_step(self, step: dict, index: int, total: int, next_step: dict | None = None) -> None:
        self._verify_placement()
        label = str(step.get("name") or f"step_{index + 1}")
        self.log.log(f"  ({index + 1}/{total}) {label}")
        if self.shot_each_step:
            shot = self._capture(f"{index + 1:02d}_{label}_before")
            if shot:
                self.log.detail(f"截圖: {shot}")
        if not self.wait_only:
            away = away_point(self.window, step.get("away"))
            if away is not None:
                self.log.detail(
                    f"先把游標移到 ({away[0]}, {away[1]}) 讓提示消失"
                )
                pyautogui.moveTo(away[0], away[1], duration=0.08)
                interruptible_sleep(
                    float(step.get("away_settle", 0.45)), self.stop_event
                )
        hover = self._hover_point(step)
        if hover is not None and not self.wait_only:
            abs_x, abs_y = self.window.to_absolute(hover[0], hover[1])
            self.log.detail(f"先滑到 ({abs_x}, {abs_y}) 觸發 hover 狀態")
            self._move_pointer(hover)
            interruptible_sleep(0.6, self.stop_event)
        waits = step.get("wait")
        click = _click_target(step)
        confirmation = self.defaults.get("confirmation") if step.get("confirmation") else None
        if confirmation is not None:
            confirmation_probes = waits_of(step)
            if not confirmation_probes or any(
                str(probe.get("mode", "match")).lower() not in ("match", "same", "equals")
                for probe in confirmation_probes
            ):
                raise StepFailed(f"步驟「{label}」的共用確認流程需要 match 探測點")
        if waits is not None:
            specs = waits if isinstance(waits, list) else [waits]
            for position, spec in enumerate(specs):
                if position:
                    self.log.detail("附加條件")
                if confirmation is not None and spec is confirmation_probes[-1]:
                    self._run_wait(
                        spec | {"hold": confirmation["hold"]}, label, hover,
                        required_probes=confirmation_probes[:-1],
                    )
                else:
                    self._run_wait(spec, label, hover)
        repeat = step.get("repeat") if isinstance(step.get("repeat"), dict) else None
        if confirmation is not None and click is not None and not (self.dry_run or self.wait_only):
            def dialog_closed():
                return not all(
                    condition_met(self.grabber, self.window, probe) for probe in confirmation_probes
                )

            if not self._run_click_until(
                click, label, confirmation["repeat"], None,
                ready=confirmation_probes, complete=dialog_closed,
            ):
                message = f"步驟「{label}」重試後，確認對話框仍未關閉"
                if shot := self._capture(f"timeout_{label}"):
                    message += f"\n           截圖: {shot}"
                raise StepFailed(message)
        elif repeat is not None and click is not None:
            recovery = repeat.get("on_failure")
            if recovery and (self.dry_run or self.wait_only):
                self._run_click(click, label)
            else:
                ready_probes = waits_of(step) if repeat.get("while_ready") else ()
                completed = self._run_click_until(click, label, repeat, next_step, ready=ready_probes)
                if not completed and recovery:
                    self.log.detail(f"步驟「{label}」未確認畫面切換")
                    raise StepInterrupted(resolve_interrupt(self.config, {"interrupt": recovery}))
        elif click is not None and "confirm_change" in step:
            self._run_click_and_confirm(click, label, step["confirm_change"])
        elif click is not None:
            self._run_click(click, label)
        delay = float(self._setting(step, "delay", 0) or 0)
        if delay > 0:
            self.log.detail(f"固定延遲 {delay:.2f}s")
            interruptible_sleep(delay, self.stop_event)
        settle = self._setting(step, "settle", 0.15)
        if confirmation is not None and "settle" not in step:
            settle = confirmation.get("settle", settle)
        settle = float(settle or 0)
        if settle > 0:
            interruptible_sleep(settle, self.stop_event)

    def _run_click_until(
        self, click: dict, label: str, repeat: dict, next_step: dict | None, *, ready=(), complete=None
    ) -> bool:
        times = max(1, int(repeat.get("times", 3)))
        interval = float(repeat.get("interval", 1.5))
        settle = float(repeat.get("settle", 0.5))
        hover_settle = float(repeat.get("hover_settle", 0.6))
        check = repeat.get("check")
        check = check if isinstance(check, dict) and "region" in check else None
        probes = waits_of(next_step)
        specs = repeat.get("expect")
        if isinstance(specs, dict):
            specs = [specs]
        probes = [s for s in (specs or probes) if "probe" in s]
        if complete is None and probes:
            def probes_match():
                return all(condition_met(self.grabber, self.window, spec) for spec in probes)

            complete = probes_match
        if check is None and complete is None:
            self.log.detail(
                "沒有可驗證的下一個畫面條件，只點一次（避免重複點擊造成副作用）"
            )
            self._run_click(click, label)
            return True
        next_hover = hover_point(next_step) if next_step else None
        baseline = region_color(self.grabber, self.window, check) if check else None
        if check is not None:
            self.log.detail(
                f"盯著區域 {check['region']}，偵測變化後就去下一個按鈕"
            )
        for attempt in range(1, times + 1):
            if attempt > 1 and complete is not None and complete():
                self.log.detail(f"畫面已在重試前切換，停止重試（共點擊 {attempt - 1} 次）")
                return True
            if ready and not all(condition_met(self.grabber, self.window, spec) for spec in ready):
                self.log.detail("原本可點擊的畫面已消失")
                return False
            self._run_click(click, label)
            changed = check is None
            deadline = time.monotonic() + interval
            while True:
                if check is not None:
                    changed = changed_since(
                        baseline, region_color(self.grabber, self.window, check), check
                    )
                if changed:
                    break
                if time.monotonic() >= deadline:
                    break
                interruptible_sleep(0.15, self.stop_event)
            if check is not None and not changed:
                if attempt < times:
                    self.log.detail(
                        f"區域沒變化，{interval:.1f}s 後再點一次（第 {attempt} 次）"
                    )
                    interruptible_sleep(settle, self.stop_event)
                continue
            if complete is not None:
                if next_hover is not None and not self.wait_only:
                    self._move_pointer(next_hover)
                    interruptible_sleep(hover_settle, self.stop_event)
                while not complete():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    interruptible_sleep(min(0.15, remaining), self.stop_event)
                else:
                    self.log.detail(
                        f"確認下一個畫面已出現，停止重試（第 {attempt} 次點擊）"
                    )
                    return True
                if attempt < times:
                    self.log.detail(f"等待畫面變化逾時，再點一次（第 {attempt} 次）")
                    interruptible_sleep(settle, self.stop_event)
                    continue
                self.log.detail("仍未偵測到畫面變化")
                return False
            self.log.detail(
                f"確認下一個畫面已出現，停止重試（第 {attempt} 次點擊）"
            )
            return True
        self.log.detail(f"已重試 {times} 次，仍未偵測到畫面變化")
        return False

    def run_steps(self, steps: list, label: str) -> None:
        if not steps:
            return
        if label:
            self.log.log(label)
        total = len(steps)
        for index, step in enumerate(steps):
            next_step = steps[index + 1] if index + 1 < len(steps) else None
            self.run_step(step, index, total, next_step)

    def run_round(self, round_index: int) -> None:
        self._verify_window()
        self.log.log(f"第 {round_index} 輪開始")
        steps = self.config.get("steps", [])
        recovered = set()
        while True:
            try:
                self.run_steps(steps, "")
                return
            except StepInterrupted as exc:
                if self.dry_run or self.wait_only:
                    raise
                name = exc.interrupt["name"]
                if name in recovered:
                    message = f"{name}（同一輪重試後仍未解決）"
                    if shot := self._capture(f"timeout_{name}"):
                        message += f"\n           截圖: {shot}"
                    raise StepFailed(message) from exc
                recovered.add(name)
                if exc.interrupt.get("capture_on_restart") and (shot := self._capture(f"retry_{name}")):
                    self.log.detail(f"重試前截圖: {shot}")
                self.run_steps(exc.interrupt["steps"], "")
                if not exc.interrupt.get("restart_round"):
                    raise
                self._verify_window()
                self.log.log(f"{name}流程已完成，重新開始第 {round_index} 輪")
