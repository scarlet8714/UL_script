from __future__ import annotations

import time

import numpy as np

Color = tuple[int, int, int]


class WaitTimeout(Exception):
    pass


class WaitAborted(Exception):
    pass


def parse_color(value) -> Color:
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) != 6:
            raise ValueError(f"顏色格式錯誤: {value!r} (應為 RRGGBB)")
        try:
            return (
                int(text[0:2], 16),
                int(text[2:4], 16),
                int(text[4:6], 16),
            )
        except ValueError as exc:
            raise ValueError(f"顏色格式錯誤: {value!r}") from exc
    channels = list(value)
    if len(channels) != 3:
        raise ValueError(f"顏色格式錯誤: {value!r}")
    return int(channels[0]), int(channels[1]), int(channels[2])


def format_color(color) -> str:
    red, green, blue = (max(0, min(255, int(round(v)))) for v in color)
    return f"{red:02X}{green:02X}{blue:02X}"


def color_diff(actual, expected) -> float:
    return max(abs(int(actual[i]) - int(expected[i])) for i in range(3))


def matches(actual, expected, tolerance: float) -> bool:
    return color_diff(actual, expected) <= tolerance


def evaluate(actual, spec: dict) -> bool:
    expected = parse_color(spec["expect"])
    tolerance = float(spec.get("tolerance", 6))
    mode = str(spec.get("mode", "match")).lower()
    hit = matches(actual, expected, tolerance)
    if mode in ("match", "same", "equals"):
        return hit
    if mode in ("differ", "change", "not_match"):
        return not hit
    raise ValueError(f"未知的等待模式: {mode!r}")


def region_color(grabber, window, spec: dict) -> Color:
    left, top, width, height = probe_origin(window, spec)
    return grabber.probe(left, top, width, height)


def changed_since(baseline, current, spec: dict) -> bool:
    threshold = float(spec.get("diff", 8))
    return color_diff(baseline, current) > threshold


def wait_changed(grabber, window, spec: dict, stop_event, baseline=None,
                 clock=time.monotonic, sleeper=time.sleep) -> Color:
    if baseline is None:
        baseline = region_color(grabber, window, spec)
    timeout = float(spec.get("timeout", 10))
    interval = float(spec.get("interval", 0.15))
    deadline = clock() + timeout
    while True:
        current = region_color(grabber, window, spec)
        if changed_since(baseline, current, spec):
            return current
        if stop_event.is_set():
            raise WaitAborted
        if clock() >= deadline:
            raise WaitTimeout
        sleeper(interval)


def condition_met(grabber, window, spec: dict) -> bool:
    left, top, width, height = probe_origin(window, spec)
    return evaluate(grabber.probe(left, top, width, height), spec)


def waits_of(step: dict | None) -> list[dict]:
    if not step or not isinstance(step, dict):
        return []
    waits = step.get("wait")
    if waits is None:
        return []
    specs = waits if isinstance(waits, list) else [waits]
    return [s for s in specs if isinstance(s, dict) and "probe" in s]


def probe_origin(window, spec: dict) -> tuple[int, int, int, int]:
    rect = spec.get("probe")
    if rect is None:
        rect = spec.get("region")
    if rect is None:
        raise ValueError(
            f"需要 probe 或 region 欄位: {sorted(spec.keys())}"
        )
    x, y, w, h = (int(v) for v in rect)
    abs_x, abs_y = window.to_absolute(x, y)
    scale = window.coordinate_scale
    width = max(1, round(w * scale))
    height = max(1, round(h * scale))
    return abs_x - width // 2, abs_y - height // 2, width, height


def wait_stable(grabber, window, spec: dict, stop_event, clock=time.monotonic,
                sleeper=time.sleep, *, interrupt_matches=None) -> float | None:
    region = spec.get("region")
    if region:
        left, top, width, height = probe_origin(window, {"probe": list(region)})
    else:
        left, top, width, height = window.region["left"], window.region["top"], \
            window.region["width"], window.region["height"]
    stride = max(1, int(spec.get("stride", 4)))
    quiet = float(spec.get("quiet", 0.8))
    min_wait = float(spec.get("min_wait", 0.0))
    timeout = float(spec.get("timeout", 30))
    threshold = float(spec.get("diff", 3))
    interval = float(spec.get("interval", 0.15))

    started = clock()
    deadline = started + timeout
    stable_since = None
    previous = None
    last_delta = 0.0
    while True:
        if stop_event.is_set():
            raise WaitAborted
        if interrupt_matches is not None and interrupt_matches():
            return None
        frame = grabber.grab(left, top, width, height)[::stride, ::stride]
        current = frame.astype(np.int16)
        if previous is not None:
            last_delta = float(np.abs(current - previous).mean())
        previous = current
        now = clock()
        if last_delta > threshold:
            stable_since = None
        elif stable_since is None:
            stable_since = now
        if (
            previous is not None
            and stable_since is not None
            and now - stable_since >= quiet
            and now - started >= min_wait
        ):
            return last_delta
        if now >= deadline:
            raise WaitTimeout
        sleeper(interval)


def wait_for(
    grabber,
    window,
    spec: dict,
    stop_event,
    on_poll=None,
    clock=time.monotonic,
    sleeper=time.sleep,
    *,
    interrupt_matches=None,
    required_probes=(),
) -> Color | None:
    probe = [int(v) for v in spec["probe"]]
    if len(probe) != 4:
        raise ValueError(f"probe 必須是 [x, y, w, h]: {spec['probe']!r}")
    left, top, width, height = probe_origin(window, spec)
    timeout = float(spec.get("timeout", 30))
    interval = float(spec.get("interval", 0.1))
    hold = float(spec.get("hold", 0))
    deadline = clock() + timeout
    matched_since = None
    while True:
        if stop_event.is_set():
            raise WaitAborted
        if interrupt_matches is not None and interrupt_matches():
            return None
        actual = grabber.probe(left, top, width, height)
        now = clock()
        if evaluate(actual, spec) and all(
            condition_met(grabber, window, probe) for probe in required_probes
        ):
            if matched_since is None:
                matched_since = now
            if now - matched_since >= hold:
                return actual
        else:
            matched_since = None
        if now >= deadline:
            raise WaitTimeout
        if on_poll is not None and matched_since is None:
            on_poll(actual)
        sleeper(interval)
