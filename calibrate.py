from __future__ import annotations

import argparse
import json
import msvcrt
import sys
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

import win32api
import win32con
import win32gui

from detect import format_color, probe_origin
from screen import ScreenGrabber
from win import GameWindow, WindowNotFound, list_windows

BASE_DIR = Path(__file__).resolve().parent


def load_window_settings(config_path: Path, overrides: dict):
    settings = {"title": "", "offset": [0, 0], "class_name": "", "process": "", "min_size": [1, 1]}
    if config_path and Path(config_path).is_file():
        with Path(config_path).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        settings["title"] = data.get("window_title", "")
        settings["offset"] = data.get("origin_offset", [0, 0]) or [0, 0]
        settings["class_name"] = data.get("window_class", "")
        settings["process"] = data.get("window_process", "")
        settings["min_size"] = data.get("min_window_size", [1, 1]) or [1, 1]
        settings["expect_size"] = data.get("expect_size")
        settings["scale_to_window"] = bool(data.get("scale_to_window", False))
        settings["unscaled_sizes"] = data.get("unscaled_sizes")
    for key in list(settings):
        if overrides.get(key):
            settings[key] = overrides[key]
    return settings


def read_line(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="calibrate",
        description="互動校準：滑鼠移到目標位置後按鍵記錄座標與顏色",
    )
    parser.add_argument("--config", default=str(BASE_DIR / "config.json"))
    parser.add_argument("--title")
    parser.add_argument("--klass")
    parser.add_argument("--process")
    parser.add_argument("--offset", nargs=2, type=int, metavar=("DX", "DY"))
    parser.add_argument("--box", type=int, default=8, help="取色方塊邊長，預設 8")
    parser.add_argument("--out", default=str(BASE_DIR / "calibrated_steps.json"))
    args = parser.parse_args(argv)

    settings = load_window_settings(
        Path(args.config),
        {
            "title": args.title,
            "class_name": args.klass,
            "process": args.process,
            "offset": args.offset,
        },
    )
    offset = [int(v) for v in settings["offset"]]
    try:
        window = GameWindow(
            str(settings["title"]),
            (offset[0], offset[1]),
            class_name=str(settings["class_name"]),
            process=str(settings["process"]),
            min_size=(int(settings["min_size"][0]), int(settings["min_size"][1])),
            expect_size=settings.get("expect_size"),
            scale_to_window=settings.get("scale_to_window", False),
            unscaled_sizes=settings.get("unscaled_sizes"),
        )
        window.require()
    except ValueError as exc:
        print(f"設定檔錯誤: {exc}", file=sys.stderr)
        return 2
    except WindowNotFound:
        print("找不到視窗，目前可見視窗如下：", file=sys.stderr)
        for info in list_windows():
            print(
                f"  hwnd={info.hwnd} {info.width}x{info.height} "
                f"{info.process} {info.class_name} | {info.title}",
                file=sys.stderr,
            )
        print(
            "\n請調整 config.json 的 window_title / window_class / window_process，"
            "或用命令列參數覆蓋。",
            file=sys.stderr,
        )
        return 2
    if window.scale_to_window and (message := window.viewport_error()):
        print(message, file=sys.stderr)
        return 2

    grabber = ScreenGrabber()
    out_path = Path(args.out)
    entries: list = []
    if out_path.is_file():
        try:
            entries = json.loads(out_path.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                entries = []
        except Exception:
            entries = []

    print(f"視窗 client 原點 {window.origin}  尺寸 {window.size}  可視區 {window.viewport}")
    print(f"origin_offset 目前為 {offset}（原點 = client 原點 + origin_offset）")
    if window.scale_to_window:
        print(f"記錄座標以 {window.expect_size} 為基準，座標倍率 {window.coordinate_scale:.2%}")
    print("\n操作：滑鼠移到目標上，然後按")
    print("  Enter = 記錄點擊（跑到這個座標並點下去）")
    print("  a     = 插入『游標移開』步驟（讓 tooltip 消失用，會移到螢幕最上方）")
    print("  s     = 插入『等畫面靜止』步驟（動畫結束就繼續，不需挑顏色）")
    print("  b     = 記錄按鈕（等這個顏色出現 -> 點這個位置）")
    print("  p     = 只記錄探測點（等這個顏色出現）")
    print("  d     = 只記錄探測點（等這個顏色消失／改變）")
    print("  w     = 重新顯示視窗資訊")
    print("  q     = 結束並存檔\n")
    print("錄製『兩步驟』節奏建議：滑鼠移到按鈕按Enter -> 按 s -> 再移到下一顆按 Enter。")
    print("取樣建議：探測點放在按鈕『邊框／圖示』等固定不變的部位，")
    print("不要放在會隨 hover 變色或會閃爍動畫的地方。\n")

    running = True
    try:
        while running:
            abs_x, abs_y = win32api.GetCursorPos()
            rel_x, rel_y = window.to_relative(abs_x, abs_y)
            probe = {"probe": [rel_x, rel_y, args.box, args.box]}
            color = grabber.probe(*probe_origin(window, probe))
            covered = win32gui.GetAncestor(
                win32gui.WindowFromPoint((abs_x, abs_y)), win32con.GA_ROOT
            )
            if covered and window.hwnd and covered != window.hwnd:
                warn = " [注意] 這個位置被別的視窗蓋住，請把遊戲移到前景"
            else:
                warn = ""
            status = "  ".join(
                f"{key}= {desc}"
                for key, desc in (
                    ("Enter", "點擊"),
                    ("a", "游標移開"),
                    ("s", "等畫面靜止"),
                    ("b", "按鈕"),
                    ("p", "等出現"),
                    ("d", "等改變"),
                    ("q", "結束"),
                )
            )
            sys.stdout.write(
                f"\r滑鼠 絕對({abs_x},{abs_y}) 相對({rel_x},{rel_y}) "
                f"顏色#{format_color(color)}   {status}{warn}   "
            )
            sys.stdout.flush()
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                lowered = key.lower()
                if lowered == "q":
                    running = False
                elif lowered == "w":
                    window.refresh()
                    print(f"\n  視窗原點 {window.origin} 可視區 {window.viewport}")
                elif key in ("\r", "\n"):
                    name = read_line("  名稱: ") or f"點擊 {len(entries) + 1}"
                    entry = {"name": name, "click": [rel_x, rel_y]}
                    entries.append(entry)
                    _show(entry)
                elif lowered == "a":
                    name = read_line("  步驟名稱: ") or f"游標移開 {len(entries) + 1}"
                    where = read_line("  移去哪？top/bottom/left/right/outside-top（直接Enter=top）: ")
                    where = where.strip() or "top"
                    entry = {"name": name, "away": where, "away_settle": 0.45}
                    entries.append(entry)
                    _show(entry)
                    print("  提醒: 放在會出 tooltip 的按鈕『之前』，可避免提示擋住點擊")
                elif lowered == "s":
                    name = read_line("  步驟名稱: ") or f"等畫面靜止 {len(entries) + 1}"
                    entry = {
                        "name": name,
                        "wait": {
                            "mode": "stable",
                            "quiet": 0.8,
                            "diff": 3,
                            "timeout": 30,
                        },
                    }
                    entries.append(entry)
                    _show(entry)
                    print("  提醒: 放在『點擊』之後，等待動畫結束才繼續下一顆按鈕")
                elif lowered == "p":
                    name = read_line("  名稱: ") or f"等待出現 {len(entries) + 1}"
                    entry = {
                        "name": name,
                        "wait": {
                            "probe": [rel_x, rel_y, args.box, args.box],
                            "expect": format_color(color),
                            "timeout": 60,
                            "mode": "match",
                        },
                    }
                    entries.append(entry)
                    _show(entry)
                    print("  提醒: 此顏色必須在『目標狀態出現時』取樣，否則會一直等不到")
                elif lowered == "d":
                    name = read_line("  名稱: ") or f"等待改變 {len(entries) + 1}"
                    entry = {
                        "name": name,
                        "wait": {
                            "probe": [rel_x, rel_y, args.box, args.box],
                            "expect": format_color(color),
                            "timeout": 60,
                            "mode": "differ",
                        },
                    }
                    entries.append(entry)
                    _show(entry)
                    print("  提醒: 此顏色必須在『動畫／載入進行中』時取樣")
                elif lowered == "b":
                    name = read_line("  按鈕名稱: ") or f"按鈕 {len(entries) + 1}"
                    entry = {
                        "name": name,
                        "wait": {
                            "probe": [rel_x, rel_y, args.box, args.box],
                            "expect": format_color(color),
                            "timeout": 60,
                            "mode": "match",
                        },
                        "click": [rel_x, rel_y],
                        "settle": 0.3,
                    }
                    entries.append(entry)
                    _show(entry)
                    print("  提醒: 按鈕必須『目標畫面出現時』才記錄，"
                          "並把滑鼠停在按鈕上再按 b")
            time.sleep(0.03)
    finally:
        sys.stdout.write("\r" + " " * 100 + "\r")
        grabber.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"已存 {len(entries)} 個步驟 -> {out_path}")
    print("把 out_path 的內容複製到 config.json 的 steps 欄位即可。")
    return 0


def _show(entry: dict) -> None:
    print(f"\n  已記錄: {json.dumps(entry, ensure_ascii=False)}")


if __name__ == "__main__":
    sys.exit(main())
