from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bootstrap

bootstrap.ensure()

if not sys.stdout.isatty():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import dpi

dpi.enable()

import pyautogui

from detect import format_color
from flow import Aborted, FlowRunner, StepFailed, hover_point, resolve_interrupts
from hotkey import KeyWatcher, parse_vk
from logger import Logger, error
from screen import ScreenGrabber
from win import GameWindow, WindowNotFound, list_windows

BASE_DIR = Path(__file__).resolve().parent
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.03


def load_config(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"找不到設定檔: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("設定檔最外層必須是物件")
    data.setdefault("steps", [])
    return data


def load_steps(path: Path) -> list:
    if not path.is_file():
        raise FileNotFoundError(f"找不到步驟檔: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        data = data.get("steps", [])
    if not isinstance(data, list):
        raise ValueError(f"步驟檔必須是陣列或含 steps 欄位: {path}")
    return data


def build_window(config: dict, args) -> GameWindow:
    title = args.title or config.get("window_title", "")
    offset = config.get("origin_offset", [0, 0]) or [0, 0]
    if args.offset:
        offset = list(args.offset)
    class_name = args.klass or config.get("window_class", "")
    process = args.process or config.get("window_process", "")
    min_size = config.get("min_window_size", [1, 1]) or [1, 1]
    return GameWindow(
        str(title),
        (int(offset[0]), int(offset[1])),
        class_name=str(class_name),
        process=str(process),
        min_size=(int(min_size[0]), int(min_size[1])),
        hwnd=args.hwnd or config.get("window_hwnd"),
        expect_size=config.get("expect_size"),
        scale_to_window=bool(config.get("scale_to_window", False)),
        unscaled_sizes=config.get("unscaled_sizes"),
    )


def describe(window: GameWindow) -> str:
    parts = []
    if window.hwnd_pin:
        parts.append(f"HWND={window.hwnd_pin}")
    if window.title:
        parts.append(f"標題含 {window.title!r}")
    if window.class_name:
        parts.append(f"類別含 {window.class_name!r}")
    if window.process:
        parts.append(f"程式含 {window.process!r}")
    return " + ".join(parts) or "（無條件）"


def cmd_list_windows() -> int:
    print(f"{'HWND':>10}  {'SIZE':>11}  {'PROCESS':<18} {'CLASS':<26} TITLE")
    for info in list_windows():
        size = f"{info.width}x{info.height}"
        print(
            f"{info.hwnd:>10}  {size:>11}  {info.process:<18} "
            f"{info.class_name:<26} {info.title}"
        )
    return 0


def cmd_probe(window: GameWindow, grabber: ScreenGrabber, args) -> int:
    from detect import probe_origin

    spec = {"probe": [int(args.probe[0]), int(args.probe[1]), int(args.size), int(args.size)]}
    left, top, width, height = probe_origin(window, spec)
    color = grabber.probe(left, top, width, height)
    print(f"相對座標 ({spec['probe'][0]}, {spec['probe'][1]}) -> 取色區塊 "
          f"({left}, {top}, {width}, {height})")
    print(f"平均色 {format_color(color)}  rgb{color}")
    return 0


def cmd_check(window: GameWindow, grabber: ScreenGrabber, config: dict) -> int:
    from detect import color_diff, condition_met, evaluate, parse_color, probe_origin

    steps = config.get("steps", [])
    if not steps:
        error("設定檔沒有 steps")
        return 1
    if not window.is_foreground():
        if window.activate():
            time.sleep(0.4)
            print("（已把遊戲視窗帶到前景，讀值才準確）\n")
        else:
            print("（無法帶到前景，讀到的可能是別的視窗，結果僅供參考）\n")
    print(f"可視區 {window.viewport} @ {window.origin}  前景={'是' if window.is_foreground() else '否'}")
    print("狀態說明: 命中=現在畫面已滿足等待條件; 未命中=還沒出現（正常）")
    print("（會先把滑鼠移到按鈕上再讀值，跟實際執行一致，會動到你的滑鼠）\n")
    for index, step in enumerate(steps, start=1):
        waits = step.get("wait")
        if waits is None:
            print(f"{index}. {step.get('name', '?')}  (無等待條件，直接點擊)")
            continue
        hover = hover_point(step)
        if hover is not None:
            abs_x, abs_y = window.to_absolute(hover[0], hover[1])
            pyautogui.moveTo(abs_x + 2, abs_y, duration=0.02)
            pyautogui.moveTo(abs_x, abs_y, duration=0.02)
            time.sleep(0.6)
        specs = waits if isinstance(waits, list) else [waits]
        for spec in specs:
            mode = str(spec.get("mode", "match")).lower()
            if mode == "stable":
                print(
                    f"{index}. {step.get('name', '?')}\n"
                    f"   等畫面靜止 (quiet={spec.get('quiet', 0.8)}s, "
                    f"diff={spec.get('diff', 3)}, 上限 {spec.get('timeout', 30)}s) "
                    f"-> 不需指定顏色"
                )
            else:
                point_x, point_y, box_w, box_h = (int(v) for v in spec["probe"])
                left, top, width, height = probe_origin(window, spec)
                actual = grabber.probe(left, top, width, height)
                expected = parse_color(spec["expect"])
                hit = evaluate(actual, spec)
                diff = color_diff(actual, expected)
                print(
                    f"{index}. {step.get('name', '?')}\n"
                    f"   probe=({point_x},{point_y},{box_w},{box_h}) mode={mode} "
                    f"期望={format_color(expected)} "
                    f"現在={format_color(actual)} 差={diff} -> "
                    f"{'命中（條件已成立）' if hit else '未命中'}"
                )
            try:
                interrupts = resolve_interrupts(config, spec)
            except StepFailed as exc:
                error(str(exc))
                return 1
            for interrupt in interrupts:
                probes = interrupt.get("when", [])
                if probes:
                    hits = sum(condition_met(grabber, window, probe) for probe in probes)
                    print(f"   例外「{interrupt['name']}」探測點命中 {hits}/{len(probes)}")
    return 0


def cmd_info(window: GameWindow) -> int:
    print(f"比對條件: {describe(window)}")
    print(f"視窗句柄 0x{window.hwnd:X}")
    print(f"client 尺寸 {window.size}  origin_offset {list(window.offset)}")
    print(f"遊戲可視區原點 {window.origin}  尺寸 {window.viewport}")
    if window.expect_size is not None:
        print(f"校準尺寸 {window.expect_size}  座標倍率 {window.coordinate_scale:.2%}")
    if message := window.viewport_error():
        print(message)
    print(f"DPI awareness: {dpi.status()} (ctx={dpi.thread_context()})")
    return 0


def cmd_shot(window: GameWindow, grabber: ScreenGrabber, target: str) -> int:
    path = grabber.save(target, window.region)
    print(f"已存可視區截圖: {path}")
    return 0


def cmd_run(args, config: dict, window: GameWindow, grabber: ScreenGrabber, log: Logger) -> int:
    stop_event = threading.Event()
    runner = FlowRunner(
        config,
        window,
        grabber,
        log,
        stop_event,
        dry_run=args.dry_run,
        wait_only=args.wait_only,
        activate_window=bool(config.get("activate_window", True)),
        shot_each_step=args.shot_steps,
    )
    runner.capture_dir = log.dir / "shots"

    hotkey = parse_vk(args.hotkey)
    watcher = KeyWatcher(hotkey, stop_event.set)
    watcher.start()
    watcher.wait_ready()

    mode = "dry-run" if args.dry_run else ("wait-only" if args.wait_only else "執行")
    log.banner(
        f"{mode} | 視窗: {describe(window)} | "
        f"可視區 {window.viewport} @ {window.origin} | "
        f"中止鍵: {args.hotkey.upper()} | 滑鼠推左上角亦可中止"
    )

    limit = args.rounds
    executed = 0
    status = 0
    try:
        runner.run_steps(config.get("once_steps", []), "開場步驟")
        while not stop_event.is_set():
            executed += 1
            runner.run_round(executed)
            if limit and executed >= limit:
                break
    except StepFailed as exc:
        log.banner(f"中止：{exc}")
        status = 1
    except Aborted:
        pass
    except KeyboardInterrupt:
        log.log("收到 Ctrl+C")
    finally:
        if stop_event.is_set():
            log.log(f"收到 {args.hotkey.upper()}，停止")
        watcher.stop()
    log.log(f"共執行 {executed} 輪，log: {log.path}")
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bot",
        description="回合制固定流程自動點擊工具（以條件取代固定等待）",
    )
    parser.add_argument(
        "mode", nargs="?", choices=("surrender", "winner"), default="surrender",
        help="surrender 為投降方（預設），winner 為勝利方",
    )
    parser.add_argument("--config", default=str(BASE_DIR / "config.json"))
    parser.add_argument("--steps", help="使用校準產生的步驟檔，覆蓋目前模式的每輪步驟")
    parser.add_argument("--title", help="覆蓋設定檔的 window_title")
    parser.add_argument("--klass", help="覆蓋設定檔的 window_class")
    parser.add_argument("--process", help="覆蓋設定檔的 window_process")
    parser.add_argument("--hwnd", type=int, help="直接指定視窗句柄（最穩，但重開程式後會失效）")
    parser.add_argument("--offset", nargs=2, type=int, metavar=("DX", "DY"))
    parser.add_argument("--dry-run", action="store_true", help="移動滑鼠但不點擊")
    parser.add_argument("--wait-only", action="store_true", help="只等待條件，完全不動滑鼠")
    parser.add_argument("--rounds", type=int, default=0, help="執行幾輪後結束，0 = 無限")
    parser.add_argument("--hotkey", default="F8", help="中止按鍵，預設 F8")
    parser.add_argument("--shot-steps", action="store_true",
                        help="每個步驟執行前都存一張可視區截圖（debug 用）")
    parser.add_argument("--list-windows", action="store_true", help="列出可見視窗")
    parser.add_argument("--check", action="store_true",
                        help="比對每個探測點的期望色與目前畫面，用來debug條件")
    parser.add_argument("--info", action="store_true", help="顯示遊戲視窗座標與尺寸")
    parser.add_argument("--shot", nargs="?", const="log/window.png",
                        help="存下遊戲視窗截圖（校準用）")
    parser.add_argument("--probe", nargs=2, type=int, metavar=("X", "Y"))
    parser.add_argument("--size", type=int, default=8, help="probe 取色區塊大小，預設 8")
    args = parser.parse_args(argv)

    if args.list_windows:
        return cmd_list_windows()

    try:
        config = load_config(Path(args.config))
        if args.mode == "winner":
            winner = config.get("winner", {})
            if not isinstance(winner, dict):
                raise ValueError("winner 必須是物件")
            config["steps"] = winner.get("steps", [])
            config["once_steps"] = winner.get("once_steps", [])
        if args.steps:
            config["steps"] = load_steps(Path(args.steps))
        elif "post_battle_steps" in config:
            config["steps"] = config["steps"] + config["post_battle_steps"]
        needs_steps = not args.info and (args.check or not (args.probe or args.shot))
        if args.mode == "winner" and needs_steps:
            steps = config["steps"]
            if not isinstance(steps, list) or not steps:
                raise ValueError("缺少勝利方步驟，請設定 winner.steps、post_battle_steps 或用 --steps 指定步驟檔")
        window = build_window(config, args)
    except Exception as exc:
        error(f"設定檔錯誤: {exc}")
        return 2

    grabber = ScreenGrabber()
    try:
        try:
            window.require()
        except WindowNotFound as exc:
            error(str(exc))
            error("先用 --list-windows 查看 HWND / 類別 / 程式，再調整 config.json 的 "
                  "window_title、window_class、window_process")
            return 2

        if args.info:
            return cmd_info(window)
        if window.scale_to_window and (args.check or args.probe):
            if message := window.viewport_error():
                error(message)
                return 2
        if args.check:
            return cmd_check(window, grabber, config)
        if args.probe:
            return cmd_probe(window, grabber, args)
        if args.shot:
            return cmd_shot(window, grabber, args.shot)

        if message := window.viewport_error():
            error(message)
            return 1
        with Logger(BASE_DIR / "log") as log:
            return cmd_run(args, config, window, grabber, log)
    finally:
        grabber.close()


if __name__ == "__main__":
    sys.exit(main())
