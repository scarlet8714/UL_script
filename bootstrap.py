from __future__ import annotations

import glob
import os
import subprocess
import sys

MODULES = ("win32gui", "win32api", "pyautogui", "mss", "numpy", "PIL")


def _missing_modules(executable: str) -> bool:
    code = "import " + ", ".join(MODULES)
    try:
        result = subprocess.run(
            [executable, "-c", code], capture_output=True, timeout=90
        )
    except Exception:
        return True
    return result.returncode != 0


def _candidates() -> list[str]:
    local = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    program_files_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    patterns = [
        os.path.join(local, "Programs", "Python", "Python*", "python.exe"),
        os.path.join(local, "Programs", "Python", "Python*", "python3.exe"),
        os.path.join(program_files, "Python*", "python.exe"),
        os.path.join(program_files_x86, "Python*", "python.exe"),
    ]
    found: list[str] = []
    for pattern in patterns:
        for path in sorted(glob.glob(pattern), reverse=True):
            if path not in found:
                found.append(path)
    return found


def _report_failure() -> None:
    print(
        "\n找不到已安裝必要套件的 Python。\n"
        "目前的 python 是: "
        f"{sys.executable}\n\n"
        "請改用這個指令安裝後再試:",
        file=sys.stderr,
    )
    for candidate in _candidates()[:1] or ["<你的Python路徑>"]:
        print(f'  "{candidate}" -m pip install pyautogui mss numpy pillow pywin32',
              file=sys.stderr)
    sys.exit(3)


def ensure() -> None:
    if not _missing_modules(sys.executable):
        return
    script = os.path.abspath(sys.argv[0])
    current = os.path.normcase(os.path.abspath(sys.executable))
    for candidate in _candidates():
        if os.path.normcase(os.path.abspath(candidate)) == current:
            continue
        if _missing_modules(candidate):
            continue
        process = subprocess.Popen([candidate, script, *sys.argv[1:]])
        sys.exit(process.wait())
    _report_failure()