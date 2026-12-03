"""Screenshot ONE window (not the whole screen) to a PNG, so Claude can check a GUI without capturing
browser tabs, mail or anything else that happens to be on screen.

Usage:
  python screenshot.py --list                       list visible windows (title, process, size)
  python screenshot.py "Fritzing" [out.png]         capture the first window whose title contains "Fritzing"
  python screenshot.py "gate_driver.fzz" out.png --restore   un-minimize it first if needed

Matching is case-insensitive on the window title; --exe fritzing.exe narrows it by process name.
Default output: %TEMP%\\claude-screenshots\\<title>_<time>.png (path is printed).

Uses Windows' PrintWindow(PW_RENDERFULLCONTENT), so the window is captured even when other windows cover it.
Needs only ctypes and Pillow. Minimized windows can't be captured (use --restore).
"""
import argparse
import ctypes
import os
import re
import sys
import time
from ctypes import wintypes
from pathlib import Path

from PIL import Image

user32, gdi32, dwmapi, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.dwmapi, ctypes.windll.kernel32
psapi = ctypes.windll.psapi

# Physical pixels, not DPI-scaled ones (this PC runs at a scaled resolution).
try:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # PER_MONITOR_AWARE_V2
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        user32.SetProcessDPIAware()

PW_RENDERFULLCONTENT = 2
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
SW_RESTORE = 9


def exe_name(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ''
    buf = ctypes.create_unicode_buffer(260)
    size = wintypes.DWORD(260)
    ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
    kernel32.CloseHandle(h)
    return os.path.basename(buf.value) if ok else ''


def frame_rect(hwnd):
    r = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def windows():
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return True
        cloaked = wintypes.DWORD()
        dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:
            return True                                         # hidden UWP/virtual-desktop windows
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        found.append((hwnd, buf.value, exe_name(hwnd)))
        return True

    user32.EnumWindows(cb, 0)
    return found


def capture(hwnd):
    wr = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wr))
    w, h = wr.right - wr.left, wr.bottom - wr.top
    hdc_win = user32.GetWindowDC(hwnd)
    hdc = gdi32.CreateCompatibleDC(hdc_win)
    bmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    gdi32.SelectObject(hdc, bmp)
    ok = user32.PrintWindow(hwnd, hdc, PW_RENDERFULLCONTENT)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG), ('biHeight', wintypes.LONG),
                    ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                    ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG),
                    ('biYPelsPerMeter', wintypes.LONG), ('biClrUsed', wintypes.DWORD),
                    ('biClrImportant', wintypes.DWORD)]

    bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(hdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(hdc)
    user32.ReleaseDC(hwnd, hdc_win)
    if not ok:
        raise SystemExit('PrintWindow failed for this window')
    img = Image.frombuffer('RGB', (w, h), buf, 'raw', 'BGRX', 0, 1)
    # crop the invisible resize borders: keep only the visible frame
    l, t, r, b = frame_rect(hwnd)
    return img.crop((l - wr.left, t - wr.top, r - wr.left, b - wr.top))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('title', nargs='?', help='part of the window title (case-insensitive)')
    ap.add_argument('out', nargs='?')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--exe', help='only windows of this process, e.g. Fritzing.exe')
    ap.add_argument('--restore', action='store_true', help='un-minimize the window first')
    a = ap.parse_args()

    wins = windows()
    if a.exe:
        wins = [w for w in wins if w[2].lower() == a.exe.lower()]
    if a.list or not a.title:
        for hwnd, title, exe in wins:
            l, t, r, b = frame_rect(hwnd)
            state = ' (minimized)' if user32.IsIconic(hwnd) else ''
            print(f'{exe:<24} {r - l:>5}x{b - t:<5} {title}{state}')
        return
    hits = [w for w in wins if a.title.lower() in w[1].lower()]
    if not hits:
        raise SystemExit(f'no visible window title contains "{a.title}" (try --list)')
    hwnd, title, exe = hits[0]
    if user32.IsIconic(hwnd):
        if not a.restore:
            raise SystemExit(f'"{title}" is minimized; add --restore')
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.8)
    img = capture(hwnd)
    if a.out:
        out = Path(a.out)
    else:
        d = Path(os.environ.get('TEMP', '.')) / 'claude-screenshots'
        d.mkdir(exist_ok=True)
        safe = re.sub(r'[^A-Za-z0-9._-]+', '_', title)[:60].strip('_')
        out = d / f'{safe}_{time.strftime("%Y%m%d-%H%M%S")}.png'
    img.save(out)
    print(f'{out}  ({img.width}x{img.height}, "{title}", {exe})')
    if len(hits) > 1:
        print(f'note: {len(hits)} windows matched; captured the first. Others: '
              + '; '.join(t for _, t, _ in hits[1:4]), file=sys.stderr)


if __name__ == '__main__':
    main()
