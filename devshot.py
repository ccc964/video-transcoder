# -*- coding: utf-8 -*-
"""开发调试用：把 pywebview 窗口置顶 + 截图。

用法：
    python devshot.py --name home
    python devshot.py --name lib --click navLibrary
"""
import argparse
import ctypes
import time
from ctypes import wintypes
from pathlib import Path

from PIL import ImageGrab

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()

SHOT_DIR = Path(__file__).parent / "devshots"
TITLE_HINT = "ccc964"


def find_window():
    res = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _):
        if not user32.IsWindowVisible(h):
            return True
        n = user32.GetWindowTextLengthW(h)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, buf, n + 1)
        if TITLE_HINT in buf.value:
            res.append((h, buf.value))
        return True

    user32.EnumWindows(cb, 0)
    return res[0] if res else (None, None)


def bring_top(hwnd):
    # 注意别用 SW_RESTORE(9) —— 那会把最大化窗口还原成普通大小
    user32.BringWindowToTop(hwnd)
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    SWP_NOMOVE, SWP_NOSIZE = 0x0002, 0x0001
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
    time.sleep(0.25)
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.5)


def shot(name, crop=None):
    SHOT_DIR.mkdir(exist_ok=True)
    p = SHOT_DIR / f"{name}.png"
    img = ImageGrab.grab()
    if crop:
        img = img.crop(crop)
    img.save(p)
    print(f"SHOT {p} {img.size}")
    return p


def click(x, y):
    """在屏幕坐标 (x, y) 点一下左键。"""
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.2)
    user32.mouse_event(0x0002, 0, 0, 0, 0)   # LEFTDOWN
    time.sleep(0.06)
    user32.mouse_event(0x0004, 0, 0, 0, 0)   # LEFTUP
    time.sleep(0.6)
    print(f"CLICK {x},{y}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="win")
    ap.add_argument("--max", action="store_true", help="最大化窗口")
    ap.add_argument("--crop", default="", help="裁剪区域 x,y,w,h")
    ap.add_argument("--click", default="", help="点击坐标 x,y（可多次）")
    args = ap.parse_args()
    hwnd, title = find_window()
    if not hwnd:
        print("WINDOW NOT FOUND")
        return 1
    print(f"WINDOW {hwnd} '{title}'")
    bring_top(hwnd)
    if args.max:
        user32.ShowWindow(hwnd, 3)      # SW_MAXIMIZE
        time.sleep(1.0)
        bring_top(hwnd)
    for pair in [p for p in args.click.split(";") if p.strip()]:
        x, y = (int(v) for v in pair.split(","))
        click(x, y)
    crop = None
    if args.crop:
        x, y, w, h = (int(v) for v in args.crop.split(","))
        crop = (x, y, x + w, y + h)
    shot(args.name, crop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
