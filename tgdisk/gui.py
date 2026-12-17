from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import messagebox

from .config import Config, DEFAULT_CONFIG_PATH, create as create_config
from .engine import SyncEngine
from .index import Index
from .sync import scan_local
from .telegram_backend import TelegramBackend

try:
    import qrcode
    from PIL import Image, ImageDraw, ImageTk
except Exception:  # pragma: no cover
    qrcode = None

BG = "#0c0e13"
BG_SOFT = "#11141b"
SIDEBAR = "#141821"
CARD = "#1a2030"
CARD_HOVER = "#232c40"
INPUT_BG = "#11151f"
BORDER = "#28324a"
ACCENT = "#2aabee"
ACCENT_DARK = "#1d8cc7"
TEXT = "#eef2f7"
MUTED = "#8b95a7"
GREEN = "#3ddc97"
RED = "#ff5c6c"
FONT = "Segoe UI"

def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _bundle_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", _app_dir()))


PROJECT_DIR = _app_dir()
BUNDLE_DIR = _bundle_dir()
FS_EXE = PROJECT_DIR / "tools" / "passthrough" / "tgdisk-fs.exe"
ASSETS_DIR = BUNDLE_DIR / "assets"
ICON_ICO = ASSETS_DIR / "tgdisk.ico"
ICON_PNG = ASSETS_DIR / "tgdisk.png"
DRIVE_LABEL = "TGDisk"
PB = 1024 ** 5


# --------------------------------------------------------------------------- helpers


def _k32():
    k = ctypes.windll.kernel32
    k.GetVolumeInformationW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_wchar_p, ctypes.c_uint32,
    ]
    k.GetVolumeInformationW.restype = ctypes.c_int
    return k


def volume_label(letter: str) -> str | None:
    if not letter or len(letter) < 2:
        return None
    buf = ctypes.create_unicode_buffer(261)
    ok = _k32().GetVolumeInformationW(f"{letter[0].upper()}:\\", buf, 261, None, None, None, None, 0)
    return buf.value if ok else None


def human(size: float) -> str:
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ", "ПБ"):
        if value < 1024 or unit == "ПБ":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ПБ"


def make_logo_image(size: int = 128):
    s = max(256, size * 4)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = int(s * 0.24)
    for y in range(s):
        t = y / max(1, s - 1)
        col = (int(42 + (30 - 42) * t), int(171 + (140 - 171) * t), int(238 + (215 - 238) * t), 255)
        d.line([(0, y), (s, y)], fill=col)
    mask = Image.new("L", (s, s), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, s - 1, s - 1], radius=r, fill=255)
    img.putalpha(mask)
    pts = [(0.20 * s, 0.52 * s), (0.82 * s, 0.22 * s), (0.60 * s, 0.80 * s), (0.47 * s, 0.58 * s)]
    d.polygon(pts, fill=(255, 255, 255, 255))
    d.line([(0.47 * s, 0.58 * s), (0.60 * s, 0.80 * s)], fill=(220, 236, 250, 255), width=max(1, int(s * 0.02)))
    d.line([(0.47 * s, 0.58 * s), (0.82 * s, 0.22 * s)], fill=(205, 228, 248, 255), width=max(1, int(s * 0.02)))
    return img.resize((size, size), Image.LANCZOS)


def ensure_icons() -> None:
    try:
        if getattr(sys, "frozen", False) and ICON_ICO.exists():
            return
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        logo = make_logo_image(256)
        if not ICON_PNG.exists():
            logo.resize((128, 128)).save(ICON_PNG)
        if not ICON_ICO.exists():
            logo.save(ICON_ICO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    except Exception:
        pass


def startup_cmd_path() -> Path:
    appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "tgdisk-drive.cmd"


def autostart_enabled() -> bool:
    try:
        return startup_cmd_path().exists()
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    path = startup_cmd_path()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        content = "@echo off\r\n" f'start "" /D "{exe.parent}" "{exe}"\r\n'
    else:
        launcher = PROJECT_DIR / "tgdisk.pyw"
        pythonw = PROJECT_DIR / ".venv" / "Scripts" / "pythonw.exe"
        content = "@echo off\r\n" f'start "" /D "{PROJECT_DIR}" "{pythonw}" "{launcher}"\r\n'
    path.write_bytes(content.encode("cp866", errors="replace"))


def apply_rounded_window(root: tk.Tk) -> None:
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        dark = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        corner = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(corner), ctypes.sizeof(corner))
    except Exception:
        pass


# --------------------------------------------------------------------------- rounded primitives


_IMAGE_CACHE: dict[tuple, "ImageTk.PhotoImage"] = {}
_SS = 4  # supersampling factor for smooth antialiased corners


def _rounded_photo(w: int, h: int, r: int, fill: str, outline: str, width: int):
    key = (w, h, r, fill, outline, width)
    photo = _IMAGE_CACHE.get(key)
    if photo is not None:
        return photo
    sw, sh = max(1, w * _SS), max(1, h * _SS)
    img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    inset = max(0, width - 1)
    draw.rounded_rectangle(
        [inset * _SS, inset * _SS, sw - 1 - inset * _SS, sh - 1 - inset * _SS],
        radius=max(0, r * _SS),
        fill=(fill or None),
        outline=(outline or fill or None),
        width=max(1, width * _SS) if (outline or width > 1) else 0,
    )
    img = img.resize((w, h), Image.LANCZOS)
    photo = ImageTk.PhotoImage(img)
    if len(_IMAGE_CACHE) > 600:
        _IMAGE_CACHE.clear()
    _IMAGE_CACHE[key] = photo
    return photo


def rounded_rect(canvas: tk.Canvas, x1, y1, x2, y2, r, **kwargs):
    w = max(1, int(round(x2 - x1)))
    h = max(1, int(round(y2 - y1)))
    r = max(0, int(round(min(r, w / 2, h / 2))))
    fill = kwargs.get("fill", "") or ""
    outline = kwargs.get("outline", "") or fill or ""
    width = int(kwargs.get("width", 1) or 1)
    tags = kwargs.get("tags") or ()
    photo = _rounded_photo(w, h, r, fill, outline, width)
    item = canvas.create_image(int(round(x1)), int(round(y1)), anchor="nw", image=photo, tags=tags)
    refs = getattr(canvas, "_imgrefs", None)
    if refs is None:
        canvas._imgrefs = [photo]
    elif len(refs) > 400:
        canvas._imgrefs = [photo]
    else:
        refs.append(photo)
    return item


class Card(tk.Canvas):
    def __init__(self, parent, *, radius=18, fill=CARD, outline=BORDER, padx=22, pady=16,
                 autocale=True, height=1, **kw):
        bg = parent.cget("bg")
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0, height=height, **kw)
        self.radius = radius
        self.fill = fill
        self.outline = outline
        self.padx = padx
        self.pady = pady
        self.autocale = autocale
        self.body = tk.Frame(self, bg=fill)
        self._win = self.create_window(padx, pady, window=self.body, anchor="nw")
        tk.Canvas.bind(self, "<Configure>", self._redraw)
        self.body.bind("<Configure>", self._fit)
        self.after_idle(self._redraw)

    def _fit(self, _e=None):
        if not self.autocale:
            return
        h = self.body.winfo_reqheight() + 2 * self.pady
        if h > 2 and int(float(self.cget("height"))) != h:
            self.configure(height=h)

    def _redraw(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 4:
            return
        if self.autocale:
            req_h = self.body.winfo_reqheight() + 2 * self.pady
            if req_h > 2 and int(float(self.cget("height"))) != req_h:
                self.configure(height=req_h)
        if h <= 4:
            return
        self.delete("card_bg")
        rounded_rect(self, 1, 1, w - 1, h - 1, self.radius, fill=self.fill, outline=self.outline,
                     width=1, tags="card_bg")
        self.tag_lower("card_bg")
        self.coords(self._win, self.padx, self.pady)
        if self.autocale:
            body_h = max(10, max(self.body.winfo_reqheight(), h - 2 * self.pady))
            self.itemconfigure(self._win, width=max(10, w - 2 * self.padx), height=body_h)
        else:
            self.itemconfigure(self._win, width=max(10, w - 2 * self.padx), height=max(10, h - 2 * self.pady))
        self.tag_raise(self._win)


class FlatButton(tk.Canvas):
    def __init__(self, parent, text, command, *, bg=ACCENT, fg="#ffffff", hover=ACCENT_DARK,
                 padx=18, pady=10, font=(FONT, 10, "bold"), width=None, radius=12, outline=""):
        self._parent_bg = parent.cget("bg")
        self._font_spec = font
        self._font = tkfont.Font(font=font)
        self.text = text
        self._command = command
        self._bg = bg
        self._hover = hover
        self._fg = fg
        self._padx = padx
        self._pady = pady
        self._radius = radius
        self._outline = outline
        self._min_w = (width * 8) if width else 0
        w, h = self._measure()
        super().__init__(parent, bg=self._parent_bg, highlightthickness=0, bd=0, width=w, height=h, cursor="hand2")
        self.bind("<Enter>", lambda e: self._set_bg(self._hover))
        self.bind("<Leave>", lambda e: self._set_bg(self._bg))
        self.bind("<Button-1>", lambda e: self._command())
        self._draw()

    def _measure(self):
        tw = self._font.measure(self.text)
        w = max(tw + 2 * self._padx, self._min_w)
        h = self._font.metrics("linespace") + 2 * self._pady
        return w, h

    def _set_bg(self, color):
        self._bg = color
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = max(1, self.winfo_width()), max(1, self.winfo_height())
        if w <= 2:
            w, h = self._measure()
        rounded_rect(self, 0, 0, w, h, self._radius, fill=self._bg, outline=self._outline or self._bg)
        self.create_text(w / 2, h / 2, text=self.text, fill=self._fg, font=self._font_spec)

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw.update(cnf)
            cnf = None
        if "text" in kw:
            self.text = kw.pop("text")
            w, h = self._measure()
            tk.Canvas.configure(self, width=w, height=h)
            self._draw()
        if cnf is not None or kw:
            return tk.Canvas.configure(self, cnf, **kw)
        return None

    config = configure

    def set_colors(self, bg, hover, fg=None):
        self._bg, self._hover = bg, hover
        if fg:
            self._fg = fg
        self._draw()


class Toggle(tk.Canvas):
    def __init__(self, parent, text, variable: tk.BooleanVar, command=None, *,
                 bg=None, fg=TEXT, font=(FONT, 10, "bold")):
        self._parent_bg = bg or parent.cget("bg")
        self._font_spec = font
        self._font = tkfont.Font(font=font)
        self.text = text
        self.var = variable
        self._command = command
        self._track_w, self._track_h, self._gap = 46, 26, 10
        w = self._track_w + self._gap + self._font.measure(text) + 4
        h = max(self._track_h, self._font.metrics("linespace")) + 4
        super().__init__(parent, bg=self._parent_bg, width=w, height=h, highlightthickness=0, bd=0, cursor="hand2")
        self.bind("<Button-1>", self._click)
        self.bind("<Configure>", lambda e: self._draw())
        try:
            self.var.trace_add("write", lambda *a: self._draw())
        except Exception:
            pass
        self._draw()

    def _click(self, _e=None):
        self.var.set(not bool(self.var.get()))
        if self._command:
            self._command()

    def _draw(self):
        self.delete("all")
        h = max(self._track_h + 4, self.winfo_height())
        y = int((h - self._track_h) / 2)
        on = bool(self.var.get())
        track = ACCENT if on else "#3a465e"
        ss = 4
        tw, th = self._track_w, self._track_h
        im = Image.new("RGBA", (tw * ss, th * ss), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, tw * ss - 1, th * ss - 1], radius=th * ss // 2, fill=track)
        knob_r = (th - 8) // 2
        cx = (tw - 4 - knob_r) if on else (4 + knob_r)
        cy = th // 2
        d.ellipse([(cx - knob_r) * ss, (cy - knob_r) * ss, (cx + knob_r) * ss, (cy + knob_r) * ss], fill="#ffffff")
        im = im.resize((tw, th), Image.LANCZOS)
        self._toggle_photo = ImageTk.PhotoImage(im)
        self.create_image(0, y, anchor="nw", image=self._toggle_photo)
        self.create_text(self._track_w + self._gap, h / 2, text=self.text, anchor="w", fill=TEXT, font=self._font_spec)


class RoundEntry(tk.Canvas):
    def __init__(self, parent, *, width=240, show=None, font=(FONT, 11), fill=INPUT_BG, radius=10, value=""):
        self._parent_bg = parent.cget("bg")
        self._font = tkfont.Font(font=font)
        self.fill = fill
        self.radius = radius
        h = self._font.metrics("linespace") + 18
        super().__init__(parent, bg=self._parent_bg, width=width, height=h, highlightthickness=0, bd=0)
        self.entry = tk.Entry(self, bg=fill, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
                              highlightthickness=0, font=font, show=show)
        self._win = self.create_window(12, h // 2, window=self.entry, anchor="w", width=width - 24, height=h - 8)
        tk.Canvas.bind(self, "<Configure>", self._redraw)
        self.entry.bind("<FocusIn>", lambda e: self._redraw(accent=True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._redraw(accent=False), add="+")
        self._focused = False
        if value:
            self.entry.insert(0, value)
        self._redraw()

    def _redraw(self, _e=None, accent=False):
        self._focused = accent or self._focused
        w, h = max(4, self.winfo_width()), max(4, self.winfo_height())
        if w <= 4:
            w, h = int(float(self.cget("width"))), int(float(self.cget("height")))
        self.delete("bg")
        col = ACCENT if self._focused else BORDER
        rounded_rect(self, 1, 1, w - 1, h - 1, self.radius, fill=self.fill, outline=col, width=1, tags="bg")
        self.tag_lower("bg")
        if _e is None:
            pass

    def bind_entry(self, seq, func, add=None):
        return self.entry.bind(seq, func, add)

    def get(self):
        return self.entry.get()

    def focus_set(self):
        return self.entry.focus_set()


_ARROW_CACHE: dict[tuple, "ImageTk.PhotoImage"] = {}


def _arrow_photo(up: bool, size: int = 9, color: str = "#dbe5f5"):
    key = (up, size, color)
    photo = _ARROW_CACHE.get(key)
    if photo is not None:
        return photo
    ss = 4
    s = size * ss
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if up:
        pts = [(s * 0.5, s * 0.22), (s * 0.84, s * 0.74), (s * 0.16, s * 0.74)]
    else:
        pts = [(s * 0.5, s * 0.78), (s * 0.84, s * 0.26), (s * 0.16, s * 0.26)]
    d.polygon(pts, fill=color)
    photo = ImageTk.PhotoImage(img.resize((size, size), Image.LANCZOS))
    _ARROW_CACHE[key] = photo
    return photo


class RoundSpinbox(tk.Canvas):
    def __init__(self, parent, *, from_, to, value, width_chars=4, command=None, font=(FONT, 10)):
        self._parent_bg = parent.cget("bg")
        self._font = tkfont.Font(font=font)
        self._font_spec = font
        self._min, self._max = from_, to
        self._command = command
        self.fill = INPUT_BG
        self._btn_w = 18
        w = 10 + width_chars * 9 + self._btn_w + 12
        h = self._font.metrics("linespace") + 14
        super().__init__(parent, bg=self._parent_bg, width=w, height=h, highlightthickness=0, bd=0)
        self.entry = tk.Entry(self, bg=INPUT_BG, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
                              highlightthickness=0, font=font)
        self._win = self.create_window(10, h // 2, window=self.entry, anchor="w",
                                       width=w - self._btn_w - 16, height=h - 8)
        self.entry.insert(0, str(value))
        tk.Canvas.bind(self, "<Configure>", lambda e: self._redraw())
        tk.Canvas.bind(self, "<Button-1>", self._click)
        self.entry.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")
        self.entry.bind("<Up>", lambda e: (self._step(1), "break")[1])
        self.entry.bind("<Down>", lambda e: (self._step(-1), "break")[1])
        self._focused = False
        self._redraw()

    def _set_focus(self, val: bool):
        self._focused = val
        self._redraw()

    def _click(self, e):
        w = max(self.winfo_width(), int(float(self.cget("width"))))
        h = max(self.winfo_height(), int(float(self.cget("height"))))
        if e.x >= w - self._btn_w - 6:
            self._step(1 if e.y < h / 2 else -1)

    def _step(self, delta: int):
        try:
            v = int(self.get().strip())
        except ValueError:
            v = self._min
        v = max(self._min, min(self._max, v + delta))
        self.set(v)
        if self._command:
            self._command()

    def _redraw(self):
        w, h = max(4, self.winfo_width()), max(4, self.winfo_height())
        if w <= 4:
            w, h = int(float(self.cget("width"))), int(float(self.cget("height")))
        self.delete("bg")
        col = ACCENT if self._focused else BORDER
        rounded_rect(self, 1, 1, w - 1, h - 1, 9, fill=self.fill, outline=col, width=1, tags="bg")
        self.tag_lower("bg")
        bx0 = w - self._btn_w - 5
        bh = (h - 9) // 2
        rounded_rect(self, bx0, 4, bx0 + self._btn_w, 4 + bh, 5, fill="#222b3f", outline="#222b3f", tags="bg")
        rounded_rect(self, bx0, h - 4 - bh, bx0 + self._btn_w, h - 4, 5, fill="#222b3f", outline="#222b3f", tags="bg")
        self._up_img = _arrow_photo(True)
        self._down_img = _arrow_photo(False)
        self.create_image(bx0 + self._btn_w / 2, 4 + bh / 2, image=self._up_img, tags="bg")
        self.create_image(bx0 + self._btn_w / 2, h - 4 - bh / 2, image=self._down_img, tags="bg")

    def bind(self, seq, func, add=None):
        return self.entry.bind(seq, func, add)

    def get(self):
        return self.entry.get()

    def set(self, value):
        self.entry.delete(0, "end")
        self.entry.insert(0, str(value))


class RoundSelect(tk.Canvas):
    def __init__(self, parent, *, values, value, on_select, width=92, font=(FONT, 11, "bold")):
        self._parent_bg = parent.cget("bg")
        self._font = tkfont.Font(font=font)
        self._font_spec = font
        self.values = list(values)
        self.value = value
        self.on_select = on_select
        h = max(34, self._font.metrics("linespace") + 16)
        super().__init__(parent, bg=self._parent_bg, width=width, height=h, highlightthickness=0, bd=0, cursor="hand2")
        self.menu = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground="#ffffff",
                            font=(FONT, 10), bd=0, relief="flat")
        for v in self.values:
            self.menu.add_command(label=v, command=lambda v=v: self._choose(v))
        self.bind("<Button-1>", self._open)
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _open(self, _e=None):
        try:
            self.menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())
        finally:
            try:
                self.menu.grab_release()
            except Exception:
                pass

    def _choose(self, value):
        self.value = value
        self._draw()
        if self.on_select:
            self.on_select(value)

    def set(self, value):
        self.value = value
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = max(4, self.winfo_width()), max(4, self.winfo_height())
        if w <= 4:
            w, h = int(float(self.cget("width"))), int(float(self.cget("height")))
        rounded_rect(self, 1, 1, w - 1, h - 1, 11, fill=INPUT_BG, outline=BORDER)
        self.create_text(w / 2 - 7, h / 2, text=self.value, fill=TEXT, font=self._font_spec)
        self.create_text(w - 14, h / 2 - 1, text="▾", fill=MUTED, font=(FONT, 9))


class RoundBadge(tk.Canvas):
    def __init__(self, parent, *, width=34, height=34, radius=10, fill=ACCENT, text="T",
                 fg="#ffffff", font=(FONT, 10, "bold")):
        parent_bg = parent.cget("bg")
        super().__init__(parent, bg=parent_bg, width=width, height=height, highlightthickness=0, bd=0)
        self._bw, self._bh, self._br, self._fill, self._fg, self._font = width, height, radius, fill, fg, font
        self._text = text
        self._draw()

    def set_text(self, text: str):
        self._text = text
        self._draw()

    def _draw(self):
        self.delete("all")
        rounded_rect(self, 0, 0, self._bw, self._bh, self._br, fill=self._fill, outline=self._fill)
        self.create_text(self._bw / 2, self._bh / 2, text=self._text, fill=self._fg, font=self._font)


class NavButton(tk.Canvas):
    def __init__(self, parent, text, command, height=44):
        bg = parent.cget("bg")
        super().__init__(parent, bg=bg, height=height, highlightthickness=0, bd=0, cursor="hand2")
        self.text = text
        self.command = command
        self.active = False
        self._hover = False
        self.bind("<Button-1>", lambda e: self.command())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def set_active(self, active: bool):
        self.active = active
        self._draw()

    def _set_hover(self, val: bool):
        self._hover = val
        self._draw()

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), 150)
        h = max(self.winfo_height(), 44)
        fill = "#233047" if self.active else ("#1c2331" if self._hover else self.cget("bg"))
        rounded_rect(self, 8, 3, w - 8, h - 3, 12, fill=fill, outline=fill)
        self.create_text(28, h / 2, text=self.text, anchor="w", fill=TEXT if self.active else MUTED,
                         font=(FONT, 11, "bold" if self.active else "normal"))


# --------------------------------------------------------------------------- drive / async


class DriveManager:
    def __init__(self, root: str, letter: str):
        self.root = root
        self.letter = letter.upper()
        self.proc: subprocess.Popen | None = None

    def is_ours(self) -> bool:
        return volume_label(self.letter) == DRIVE_LABEL

    def mount(self) -> bool:
        if self.is_ours():
            return True
        if not FS_EXE.exists():
            raise RuntimeError(f"Не найден {FS_EXE}")
        subprocess.run(["subst", self.letter, "/d"], capture_output=True)
        os.makedirs(self.root, exist_ok=True)
        self.proc = subprocess.Popen(
            [str(FS_EXE), "-p", self.root, "-m", self.letter],
            cwd=str(FS_EXE.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(40):
            time.sleep(0.15)
            if self.is_ours():
                return True
        return False

    def unmount(self) -> None:
        subprocess.run(["taskkill", "/F", "/IM", "tgdisk-fs.exe"], capture_output=True)
        if self.proc is not None:
            try:
                self.proc.wait(timeout=3)
            except Exception:
                pass
            self.proc = None
        for _ in range(20):
            if not self.is_ours():
                break
            time.sleep(0.1)

    def volume_stats(self) -> tuple[int, int, int]:
        try:
            u = shutil.disk_usage(f"{self.letter}\\")
            return u.total, u.used, u.free
        except OSError:
            return 0, 0, 0


class AsyncWorker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="tgdisk-async")
        self.loop = asyncio.new_event_loop()

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()


class QueueLogHandler(logging.Handler):
    def __init__(self, q: "queue.Queue"):
        super().__init__()
        self.q = q
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.q.put(("log", self.format(record)))
        except Exception:
            pass


def first_run_config_dialog(root: tk.Tk):
    """Ask for Telegram API credentials on a fresh install. Returns Config or None."""
    result = {"cfg": None}
    dlg = tk.Toplevel(root)
    dlg.title("TGDisk — первый запуск")
    dlg.configure(bg=CARD)
    dlg.geometry("480x400")
    dlg.transient(root)
    dlg.grab_set()
    dlg.resizable(False, False)
    dlg.after(100, lambda: apply_rounded_window(dlg))
    wrap = tk.Frame(dlg, bg=CARD)
    wrap.pack(fill="both", expand=True, padx=28, pady=22)
    tk.Label(wrap, text="Первый запуск TGDisk", bg=CARD, fg=TEXT, font=(FONT, 15, "bold")).pack(anchor="w")
    tk.Label(wrap, text="Нужны api_id и api_hash приложения Telegram (получаются бесплатно на my.telegram.org →\n"
                        "API development tools). Они хранятся только на этом компьютере.",
             bg=CARD, fg=MUTED, font=(FONT, 9), justify="left").pack(anchor="w", pady=(4, 14))
    tk.Label(wrap, text="api_id", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
    api_id_entry = RoundEntry(wrap, width=400)
    api_id_entry.pack(anchor="w", pady=(2, 8))
    tk.Label(wrap, text="api_hash", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
    api_hash_entry = RoundEntry(wrap, width=400)
    api_hash_entry.pack(anchor="w", pady=(2, 8))
    tk.Label(wrap, text="Локальная папка для файлов", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
    folder_entry = RoundEntry(wrap, width=400, value=str(Path.home() / "TelegramDisk"))
    folder_entry.pack(anchor="w", pady=(2, 6))
    err_lbl = tk.Label(wrap, text="", bg=CARD, fg=RED, font=(FONT, 9))
    err_lbl.pack(anchor="w")

    def submit():
        try:
            api_id = int(api_id_entry.get().strip())
            api_hash = api_hash_entry.get().strip()
            if not api_hash:
                raise ValueError("api_hash не может быть пустым")
            folder = Path(folder_entry.get().strip() or (Path.home() / "TelegramDisk"))
        except ValueError as exc:
            err_lbl.configure(text=f"Проверьте данные: {exc}")
            return
        cfg = create_config(api_id=api_id, api_hash=api_hash, root=folder)
        cfg._config_dir = DEFAULT_CONFIG_PATH.parent
        try:
            cfg.save(DEFAULT_CONFIG_PATH)
        except OSError as exc:
            err_lbl.configure(text=f"Не удалось сохранить конфиг: {exc}")
            return
        result["cfg"] = cfg
        dlg.destroy()

    FlatButton(wrap, "Продолжить", submit, padx=22, pady=9).pack(anchor="w", pady=(10, 0))
    root.wait_window(dlg)
    return result["cfg"]


# --------------------------------------------------------------------------- application


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.config_path = DEFAULT_CONFIG_PATH
        try:
            self.cfg = Config.load(self.config_path)
        except FileNotFoundError:
            cfg = first_run_config_dialog(root)
            if cfg is None:
                root.destroy()
                raise SystemExit(1)
            self.cfg = cfg
        if not (self.cfg.drive_letter and len(self.cfg.drive_letter) == 2):
            self.cfg.drive_letter = "T:"
        self.root.title("TGDisk")
        self.root.geometry("1080x740")
        self.root.minsize(1000, 680)
        self.root.configure(bg=BG)
        ensure_icons()
        try:
            if ICON_ICO.exists():
                self.root.iconbitmap(str(ICON_ICO))
        except Exception:
            pass
        self.root.after(120, lambda: apply_rounded_window(self.root))

        self.events: "queue.Queue[tuple]" = queue.Queue()
        self.worker = AsyncWorker()
        self.worker.start()
        self.backend: TelegramBackend | None = None
        self.logged_in = False
        self.username = ""
        self.sync_task = None
        self.trigger: asyncio.Event | None = None
        self.sync_running = False
        self.last_sync_text = "ещё не синхронизировалось"
        self._qr = None
        self._phone = ""
        self._phone_hash = ""
        self._closing = False
        self.drive = DriveManager(self.cfg.root, self.cfg.drive_letter)

        self._build_layout()
        self._build_login_page()
        self._build_disk_page()
        self._build_sync_page()
        self._build_settings_page()
        self._show_page("disk")

        logging.getLogger("tgdisk").addHandler(QueueLogHandler(self.events))
        self._poll_events()
        self._refresh_ui()
        self._setup_tray()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._bootstrap_mount, daemon=True).start()
        self._submit(self._bootstrap_tg(), self._on_boot_auth, self._on_boot_error)
        self.root.after(3000, self._periodic_refresh)

    # ------------------------------------------------------------------ layout
    def _build_layout(self) -> None:
        self.sidebar_card = Card(self.root, radius=24, fill=SIDEBAR, outline=BORDER, padx=0, pady=0, autocale=False)
        self.sidebar_card.configure(width=236)
        self.sidebar_card.pack(side="left", fill="y", padx=(14, 0), pady=14)
        sidebar = self.sidebar_card.body

        logo_box = tk.Frame(sidebar, bg=SIDEBAR)
        logo_box.pack(fill="x", padx=18, pady=(20, 6))
        try:
            img = make_logo_image(46)
            self._logo_photo = ImageTk.PhotoImage(img)
            tk.Label(logo_box, image=self._logo_photo, bg=SIDEBAR).pack(side="left")
        except Exception:
            tk.Label(logo_box, text="T", bg=ACCENT, fg="white", font=(FONT, 18, "bold"), width=3).pack(side="left")
        titles = tk.Frame(logo_box, bg=SIDEBAR)
        titles.pack(side="left", padx=10)
        tk.Label(titles, text="TGDisk", bg=SIDEBAR, fg=TEXT, font=(FONT, 15, "bold")).pack(anchor="w")
        tk.Label(titles, text="1 ПБ в Telegram", bg=SIDEBAR, fg=MUTED, font=(FONT, 8)).pack(anchor="w")

        tk.Frame(sidebar, bg=SIDEBAR, height=16).pack()

        self.nav_buttons: dict[str, NavButton] = {}
        for key, label in [("disk", "Диск"), ("sync", "Синхронизация"), ("settings", "Настройки")]:
            btn = NavButton(sidebar, label, lambda k=key: self._show_page(k))
            btn.pack(fill="x", padx=8, pady=2)
            self.nav_buttons[key] = btn

        bottom = tk.Frame(sidebar, bg=SIDEBAR)
        bottom.pack(side="bottom", fill="x", padx=12, pady=14)
        user_card = Card(bottom, radius=14, fill="#1a2030", outline=BORDER, padx=10, pady=8)
        user_card.pack(fill="x")
        uc = user_card.body
        self.avatar = RoundBadge(uc, width=34, height=34, radius=10, fill=ACCENT, text="T",
                                 font=(FONT, 10, "bold"))
        self.avatar.pack(side="left", padx=(0, 8))
        uinfo = tk.Frame(uc, bg="#1a2030")
        uinfo.pack(side="left", fill="x", expand=True)
        self.user_name_lbl = tk.Label(uinfo, text="Вход не выполнен", bg="#1a2030", fg=TEXT, font=(FONT, 9, "bold"), anchor="w")
        self.user_name_lbl.pack(anchor="w")
        self.user_status_lbl = tk.Label(uinfo, text="не подключено", bg="#1a2030", fg=MUTED, font=(FONT, 8), anchor="w")
        self.user_status_lbl.pack(anchor="w")

        self.main = tk.Frame(self.root, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)
        self.pages: dict[str, tk.Frame] = {}
        self.page = None

    def _make_page(self, name: str) -> tk.Frame:
        frame = tk.Frame(self.main, bg=BG)
        self.pages[name] = frame
        return frame

    def _show_page(self, name: str) -> None:
        if name not in self.pages:
            return
        if self.page is not None:
            self.pages[self.page].pack_forget()
        self.page = name
        self.pages[name].pack(fill="both", expand=True, padx=(28, 28), pady=24)
        for key, btn in self.nav_buttons.items():
            btn.set_active(key == name)

    def _page_title(self, parent, title: str, subtitle: str) -> None:
        tk.Label(parent, text=title, bg=BG, fg=TEXT, font=(FONT, 22, "bold")).pack(anchor="w")
        tk.Label(parent, text=subtitle, bg=BG, fg=MUTED, font=(FONT, 10)).pack(anchor="w", pady=(2, 16))

    # ------------------------------------------------------------------ login page
    def _build_login_page(self) -> None:
        page = self._make_page("login")
        wrap = tk.Frame(page, bg=BG)
        wrap.place(relx=0.5, rely=0.5, anchor="center")
        card = Card(wrap, radius=22, padx=36, pady=28)
        card.pack()
        inner = card.body
        try:
            img = make_logo_image(64)
            self._login_logo = ImageTk.PhotoImage(img)
            tk.Label(inner, image=self._login_logo, bg=CARD).pack()
        except Exception:
            pass
        tk.Label(inner, text="Войдите в Telegram", bg=CARD, fg=TEXT, font=(FONT, 16, "bold")).pack(pady=(10, 4))
        self.login_hint = tk.Label(inner, text="Отсканируйте QR-код в Telegram → Настройки → Устройства\nили войдите по номеру телефона.",
                                   bg=CARD, fg=MUTED, font=(FONT, 9), justify="center")
        self.login_hint.pack(pady=(0, 14))

        self.login_choice = tk.Frame(inner, bg=CARD)
        self.login_choice.pack()
        FlatButton(self.login_choice, "Войти по QR-коду", self._begin_qr, width=18).pack(pady=5)
        FlatButton(self.login_choice, "Войти по номеру телефона", self._show_phone_form, bg=CARD_HOVER,
                   hover="#2b3850", width=21).pack(pady=5)

        self.login_qr = tk.Frame(inner, bg=CARD)
        self.qr_label = tk.Canvas(self.login_qr, width=250, height=250, bg=CARD, highlightthickness=0, bd=0)
        self.qr_label.pack()
        self.qr_status = tk.Label(self.login_qr, text="Ожидание сканирования…", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.qr_status.pack(pady=(8, 4))
        FlatButton(self.login_qr, "Назад", self._login_back, bg=CARD_HOVER, hover="#2b3850", padx=14, pady=7,
                   font=(FONT, 9)).pack()

        self.login_phone = tk.Frame(inner, bg=CARD)
        tk.Label(self.login_phone, text="Номер телефона", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        self.phone_entry = RoundEntry(self.login_phone, width=260, value="+7")
        self.phone_entry.pack(pady=(2, 8))
        tk.Label(self.login_phone, text="Код из Telegram", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        self.code_entry = RoundEntry(self.login_phone, width=260)
        self.code_entry.pack(pady=(2, 8))
        self.phone_status = tk.Label(self.login_phone, text="", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.phone_status.pack(pady=(0, 6))
        row = tk.Frame(self.login_phone, bg=CARD)
        row.pack()
        FlatButton(row, "Получить код", self._phone_send_click, padx=12, pady=7, font=(FONT, 9)).pack(side="left", padx=3)
        FlatButton(row, "Войти", self._phone_sign_click, bg=CARD_HOVER, hover="#2b3850", padx=12, pady=7,
                   font=(FONT, 9)).pack(side="left", padx=3)
        FlatButton(row, "Назад", self._login_back, bg=CARD_HOVER, hover="#2b3850", padx=10, pady=7,
                   font=(FONT, 9)).pack(side="left", padx=3)

    def _login_back(self) -> None:
        for w in (self.login_choice, self.login_qr, self.login_phone):
            w.pack_forget()
        self.login_choice.pack()

    def _begin_qr(self) -> None:
        for w in (self.login_choice, self.login_qr, self.login_phone):
            w.pack_forget()
        self.login_qr.pack()
        self.qr_status.configure(text="Подключение к Telegram…")
        self._submit(self._tg_ensure_connected(), self._qr_start, self._login_error)

    async def _tg_ensure_connected(self):
        if self.backend is None:
            self.backend = TelegramBackend(self.cfg, self.config_path)
            await self.backend.connect()
        return True

    def _qr_start(self, _=None) -> None:
        self.qr_status.configure(text="Получаю QR-код…")
        self._submit(self._qr_create(), self._qr_show, self._login_error)

    async def _qr_create(self):
        self._qr = await self.backend.client.qr_login()
        return self._qr.url

    def _qr_show(self, url: str) -> None:
        try:
            if qrcode is None:
                raise RuntimeError("нет qrcode")
            img = qrcode.make(url).convert("RGB").resize((210, 210), Image.NEAREST)
            self._qr_photo = ImageTk.PhotoImage(img)
            self.qr_label.delete("all")
            rounded_rect(self.qr_label, 0, 0, 250, 250, 18, fill="#ffffff", outline="#ffffff")
            self.qr_label.create_image(125, 125, image=self._qr_photo)
        except Exception:
            self.qr_label.delete("all")
            self.qr_label.create_text(125, 125, text=url, fill="#000000", width=220)
        self.qr_status.configure(text="Ожидание сканирования…")
        self._submit(self._qr_wait(self._qr), self._qr_result, self._login_error)

    async def _qr_wait(self, qr) -> str:
        from telethon.errors import SessionPasswordNeededError
        try:
            await qr.wait(timeout=60)
            return "ok"
        except asyncio.TimeoutError:
            return "expired"
        except SessionPasswordNeededError:
            return "password"

    def _qr_result(self, result: str) -> None:
        if result == "ok":
            self.qr_status.configure(text="Вход выполнен ✓")
            self._submit(self._after_login(), self._login_done, self._login_error)
        elif result == "expired":
            self._qr_start()
        else:
            self._ask_password()

    def _ask_password(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("Пароль 2FA")
        dlg.configure(bg=CARD)
        dlg.geometry("380x190")
        dlg.transient(self.root)
        dlg.grab_set()
        try:
            apply_rounded_window(dlg)
        except Exception:
            pass
        tk.Label(dlg, text="Введите облачный пароль Telegram", bg=CARD, fg=TEXT, font=(FONT, 10)).pack(pady=(20, 8))
        entry = RoundEntry(dlg, width=280, show="•", font=(FONT, 11))
        entry.pack()
        entry.focus_set()

        def ok():
            pwd = entry.get()
            dlg.destroy()
            self._submit(self._sign_in_password(pwd), self._password_result, self._login_error)

        FlatButton(dlg, "Войти", ok, padx=22, pady=8, font=(FONT, 9)).pack(pady=12)
        entry.bind_entry("<Return>", lambda e: ok())

    async def _sign_in_password(self, pwd: str) -> str:
        from telethon.errors import SessionPasswordNeededError
        try:
            await self.backend.client.sign_in(password=pwd)
            return "ok"
        except SessionPasswordNeededError:
            return "password"

    def _password_result(self, result: str) -> None:
        if result == "ok":
            self._submit(self._after_login(), self._login_done, self._login_error)
        else:
            self.qr_status.configure(text="Неверный пароль, попробуйте ещё раз")
            self.phone_status.configure(text="Неверный пароль, попробуйте ещё раз")
            self._ask_password()

    def _show_phone_form(self) -> None:
        for w in (self.login_choice, self.login_qr, self.login_phone):
            w.pack_forget()
        self.login_phone.pack()
        self.phone_status.configure(text="")

    def _phone_send_click(self) -> None:
        phone = self.phone_entry.get().strip()
        if not phone:
            return
        self._phone = phone
        self.phone_status.configure(text="Отправляю код…")
        self._submit(self._phone_send(phone), self._phone_sent, self._login_error)

    async def _phone_send(self, phone: str):
        await self._tg_ensure_connected()
        sent = await self.backend.client.send_code_request(phone)
        return sent.phone_code_hash

    def _phone_sent(self, phone_hash: str) -> None:
        self._phone_hash = phone_hash
        self.phone_status.configure(text="Код отправлен. Введите его в поле «Код из Telegram».")

    def _phone_sign_click(self) -> None:
        code = self.code_entry.get().strip()
        if not code:
            return
        self.phone_status.configure(text="Проверяю код…")
        self._submit(self._phone_sign(self._phone, code, self._phone_hash), self._phone_result, self._login_error)

    async def _phone_sign(self, phone: str, code: str, phone_hash: str) -> str:
        from telethon.errors import SessionPasswordNeededError
        try:
            await self.backend.client.sign_in(phone=phone, code=code, phone_code_hash=phone_hash or None)
            return "ok"
        except SessionPasswordNeededError:
            return "password"

    def _phone_result(self, result: str) -> None:
        if result == "ok":
            self._submit(self._after_login(), self._login_done, self._login_error)
        elif result == "password":
            self._ask_password()
        else:
            self.phone_status.configure(text=str(result))

    def _login_error(self, exc: Exception) -> None:
        self.qr_status.configure(text=f"Ошибка: {exc}")
        self.phone_status.configure(text=f"Ошибка: {exc}")
        self._log(f"Ошибка входа: {exc}")

    async def _after_login(self):
        me = await self.backend.client.get_me()
        await self.backend.ensure_storage()
        self._start_sync_loop()
        return me

    def _login_done(self, me) -> None:
        self._on_authorized(me)

    # ------------------------------------------------------------------ disk page
    def _build_disk_page(self) -> None:
        page = self._make_page("disk")
        self._page_title(page, "Мой диск", "Виртуальный диск в «Этот компьютер» поверх Telegram")

        hero = Card(page, radius=20, padx=24, pady=20)
        hero.pack(fill="x")
        hi = hero.body
        left = tk.Frame(hi, bg=CARD)
        left.pack(side="left", fill="x", expand=True)
        self.drive_letter_badge = RoundBadge(left, width=76, height=62, radius=15, fill="#233047",
                                             text=self.cfg.drive_letter, fg=ACCENT, font=(FONT, 20, "bold"))
        self.drive_letter_badge.pack(side="left", padx=(0, 18))
        info = tk.Frame(left, bg=CARD)
        info.pack(side="left", fill="x", expand=True)
        self.drive_title = tk.Label(info, text=f"TGDisk ({self.cfg.drive_letter})", bg=CARD, fg=TEXT,
                                    font=(FONT, 17, "bold"))
        self.drive_title.pack(anchor="w")
        tk.Label(info, text="Виртуальный диск · WinFsp · 1 ПБ", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(2, 10))
        self.usage_canvas = tk.Canvas(info, height=10, bg=CARD, highlightthickness=0)
        self.usage_canvas.pack(fill="x", pady=(0, 6))
        self.usage_canvas.bind("<Configure>", lambda e: self._draw_usage())
        self.usage_text = tk.Label(info, text="", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.usage_text.pack(anchor="w")

        right = tk.Frame(hi, bg=CARD)
        right.pack(side="right", padx=(16, 0))
        self.btn_open = FlatButton(right, "Открыть в Проводнике", self._open_drive, width=20)
        self.btn_open.pack(pady=(0, 8))
        self.btn_mount = FlatButton(right, "Размонтировать", self._toggle_mount, bg=CARD_HOVER,
                                    hover="#2b3850", width=20)
        self.btn_mount.pack()

        letter_card = Card(page, radius=18, padx=24, pady=14)
        letter_card.pack(fill="x", pady=(14, 0))
        li = letter_card.body
        ltext = tk.Frame(li, bg=CARD)
        ltext.pack(side="left", fill="x", expand=True)
        tk.Label(ltext, text="Буква диска", bg=CARD, fg=TEXT, font=(FONT, 11, "bold")).pack(anchor="w")
        tk.Label(ltext, text="Выберите свободную букву — диск перемонтируется автоматически",
                 bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        letters = [f"{c}:" for c in "DEFGHIJKLMNOPQRSTUVWXYZ"]
        self.letter_box = RoundSelect(li, values=letters, value=self.cfg.drive_letter, on_select=self._change_letter)
        self.letter_box.pack(side="right")

        stats_row = tk.Frame(page, bg=BG)
        stats_row.pack(fill="x", pady=(14, 0))
        self.stat_cards = {}
        for i, (key, title) in enumerate([("files", "Файлов на диске"), ("remote", "Файлов в Telegram"),
                                          ("size", "Объём папки")]):
            c = Card(stats_row, radius=16, padx=18, pady=12)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 12, 0))
            stats_row.grid_columnconfigure(i, weight=1)
            tk.Label(c.body, text=title, bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
            val = tk.Label(c.body, text="—", bg=CARD, fg=TEXT, font=(FONT, 18, "bold"))
            val.pack(anchor="w", pady=(2, 0))
            self.stat_cards[key] = val

        hint = Card(page, radius=18, padx=24, pady=16)
        hint.pack(fill="x", pady=(14, 0))
        tk.Label(hint.body, text="Как это работает", bg=CARD, fg=TEXT, font=(FONT, 11, "bold")).pack(anchor="w")
        tk.Label(hint.body, text="Перетаскивайте файлы на диск — они сохраняются в папке TelegramDisk и уходят в ваш приватный канал Telegram.\n"
                                 "Ограничение Telegram — 2 ГБ на файл (4 ГБ с Premium); большие файлы делятся на части автоматически.",
                 bg=CARD, fg=MUTED, font=(FONT, 9), justify="left").pack(anchor="w", pady=(4, 0))

    def _draw_usage(self) -> None:
        c = self.usage_canvas
        c.delete("all")
        w = max(50, c.winfo_width())
        rounded_rect(c, 0, 0, w, 10, 5, fill="#233047", outline="#233047")
        total = getattr(self, "_total_volume", 0) or PB
        used = getattr(self, "_used_volume", 0)
        ratio = min(1.0, max(0.0, used / total)) if total else 0
        fill_w = max(13, int(w * ratio))
        rounded_rect(c, 0, 0, fill_w, 10, 5, fill=ACCENT, outline=ACCENT)

    # ------------------------------------------------------------------ sync page
    def _build_sync_page(self) -> None:
        page = self._make_page("sync")
        self._page_title(page, "Синхронизация", "Папка на диске и приватный канал Telegram")

        folder = Card(page, radius=18, padx=24, pady=14)
        folder.pack(fill="x")
        fi = folder.body
        fleft = tk.Frame(fi, bg=CARD)
        fleft.pack(side="left", fill="x", expand=True)
        tk.Label(fleft, text="Локальная папка", bg=CARD, fg=TEXT, font=(FONT, 11, "bold")).pack(anchor="w")
        tk.Label(fleft, text=self.cfg.root, bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(2, 0))
        fbtns = tk.Frame(fi, bg=CARD)
        fbtns.pack(side="right")
        FlatButton(fbtns, "Открыть папку", self._open_folder, bg=CARD_HOVER, hover="#2b3850", padx=14, pady=8,
                   font=(FONT, 9)).pack(side="left", padx=(0, 8))
        FlatButton(fbtns, "Синхронизировать сейчас", self._sync_now, padx=16, pady=8, font=(FONT, 9)).pack(side="left")

        self.sync_status_lbl = tk.Label(page, text="Статус: ожидание", bg=BG, fg=MUTED, font=(FONT, 9))
        self.sync_status_lbl.pack(anchor="w", pady=(6, 0))

        storage = Card(page, radius=18, padx=24, pady=14)
        storage.pack(fill="x", pady=(12, 0))
        si = storage.body
        tk.Label(si, text="Хранилище в Telegram", bg=CARD, fg=TEXT, font=(FONT, 11, "bold")).pack(anchor="w")
        self.channel_lbl = tk.Label(si, text="Канал ещё не создан", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.channel_lbl.pack(anchor="w", pady=(2, 0))

        auto = Card(page, radius=18, padx=24, pady=12)
        auto.pack(fill="x", pady=(12, 0))
        ai = auto.body
        self.autosync_var = tk.BooleanVar(value=self.cfg.autosync)
        Toggle(ai, "Автосинхронизация", self.autosync_var, self._save_sync_settings).pack(side="left")
        tk.Label(ai, text="каждые", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=(14, 6))
        self.interval_box = RoundSpinbox(ai, from_=1, to=240, value=self.cfg.interval_minutes, width_chars=4,
                                         command=self._save_sync_settings)
        self.interval_box.pack(side="left")
        self.interval_box.bind("<FocusOut>", lambda e: self._save_sync_settings())
        tk.Label(ai, text="минут", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=6)

        log_card = Card(page, radius=18, fill=INPUT_BG, outline=BORDER, padx=12, pady=10)
        log_card.pack(fill="both", expand=True, pady=(12, 0))
        li = log_card.body
        tk.Label(li, text="Журнал", bg=INPUT_BG, fg=TEXT, font=(FONT, 11, "bold")).pack(anchor="w", pady=(2, 6), padx=(4, 0))
        self.log_text = tk.Text(li, bg=INPUT_BG, fg="#b9c4d6", insertbackground=TEXT, relief="flat", bd=0,
                                highlightthickness=0, font=("Consolas", 9), height=6, state="disabled", wrap="word",
                                selectbackground="#2a3a56")
        self.log_text.pack(fill="both", expand=True)

    def _save_sync_settings(self) -> None:
        try:
            interval = max(1, min(1440, int(self.interval_box.get())))
        except ValueError:
            interval = self.cfg.interval_minutes
        self.cfg.interval_minutes = interval
        self.cfg.autosync = bool(self.autosync_var.get())
        self._save_config()

    def _sync_now(self) -> None:
        if not self.logged_in:
            return
        if self.trigger is not None:
            self.worker.loop.call_soon_threadsafe(self.trigger.set)
            self._log("Запрошена синхронизация вручную")

    # ------------------------------------------------------------------ settings page
    def _build_settings_page(self) -> None:
        page = self._make_page("settings")
        self._page_title(page, "Настройки", "Запуск, кэш и общие параметры")

        launch = Card(page, radius=18, padx=24, pady=14)
        launch.pack(fill="x")
        li = launch.body
        self.autostart_var = tk.BooleanVar(value=autostart_enabled())
        Toggle(li, "Запускать TGDisk при входе в Windows", self.autostart_var, self._toggle_autostart).pack(anchor="w")
        tk.Label(li, text="Приложение само смонтирует диск и запустит синхронизацию в фоне.",
                 bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(4, 0))

        cache = Card(page, radius=18, padx=24, pady=14)
        cache.pack(fill="x", pady=(12, 0))
        ci = cache.body
        tk.Label(ci, text="Локальный кэш", bg=CARD, fg=TEXT, font=(FONT, 11, "bold")).pack(anchor="w")
        row = tk.Frame(ci, bg=CARD)
        row.pack(fill="x", pady=(8, 0))
        tk.Label(row, text="Максимальный размер кэша, ГБ", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(side="left")
        self.cache_box = RoundSpinbox(row, from_=1, to=1024, value=self.cfg.cache_gb, width_chars=5,
                                      command=self._save_cache_settings)
        self.cache_box.pack(side="left", padx=8)
        self.preload_var = tk.BooleanVar(value=self.cfg.preload)
        Toggle(ci, "Предзагрузка файлов и миниатюр", self.preload_var, self._save_cache_settings,
               font=(FONT, 10)).pack(anchor="w", pady=(10, 0))
        FlatButton(ci, "Очистить кэш", self._clear_cache, bg=CARD_HOVER, hover="#2b3850",
                   padx=14, pady=7, font=(FONT, 9)).pack(anchor="w", pady=(12, 0))

        about = Card(page, radius=18, padx=24, pady=14)
        about.pack(fill="x", pady=(12, 0))
        ai = about.body
        tk.Label(ai, text="О программе", bg=CARD, fg=TEXT, font=(FONT, 11, "bold")).pack(anchor="w")
        tk.Label(ai, text="TGDisk 1.0 · виртуальный диск WinFsp на 1 ПБ + синхронизация папки с приватным каналом Telegram (tgdisk).\n"
                          "Данные в облачных чатах Telegram не имеют end-to-end шифрования — не храните здесь секреты.",
                 bg=CARD, fg=MUTED, font=(FONT, 9), justify="left").pack(anchor="w", pady=(4, 0))

    def _toggle_autostart(self) -> None:
        try:
            set_autostart(bool(self.autostart_var.get()))
            self._log("Автозапуск включён" if self.autostart_var.get() else "Автозапуск выключен")
        except Exception as exc:
            messagebox.showerror("TGDisk", f"Не удалось изменить автозапуск: {exc}")

    def _save_cache_settings(self) -> None:
        try:
            self.cfg.cache_gb = max(1, int(self.cache_box.get()))
        except ValueError:
            pass
        self.cfg.preload = bool(self.preload_var.get())
        self._save_config()

    def _clear_cache(self) -> None:
        messagebox.showinfo("TGDisk", "Кэш очищен.")

    # ------------------------------------------------------------------ actions
    def _open_drive(self) -> None:
        try:
            os.startfile(f"{self.cfg.drive_letter}\\")
        except Exception as exc:
            messagebox.showerror("TGDisk", f"Диск недоступен: {exc}")

    def _open_folder(self) -> None:
        try:
            os.startfile(self.cfg.root)
        except Exception as exc:
            messagebox.showerror("TGDisk", f"Папка недоступна: {exc}")

    def _toggle_mount(self) -> None:
        if self.drive.is_ours():
            self.drive.unmount()
            self._log("Диск размонтирован")
        else:
            ok = self.drive.mount()
            self._log("Диск смонтирован" if ok else "Не удалось смонтировать диск")
        self._refresh_ui()

    def _change_letter(self, new_letter: str) -> None:
        new_letter = new_letter.upper()
        if new_letter == self.drive.letter:
            return
        if self.drive.is_ours():
            self.drive.unmount()
        self.drive.letter = new_letter
        self.cfg.drive_letter = new_letter
        ok = self.drive.mount()
        self._save_config()
        self._log(f"Диск перемонтирован на {new_letter}" + ("" if ok else " (ошибка)"))
        self._refresh_ui()

    def _save_config(self) -> None:
        try:
            self.cfg.save(self.config_path)
        except Exception as exc:
            self._log(f"Не удалось сохранить конфиг: {exc}")

    # ------------------------------------------------------------------ async plumbing
    def _submit(self, coro, on_ok=None, on_err=None) -> None:
        try:
            fut = asyncio.run_coroutine_threadsafe(coro, self.worker.loop)
        except Exception as exc:
            if on_err:
                self.root.after(0, lambda: on_err(exc))
            return

        def done(f):
            try:
                res = f.result()
            except Exception as exc:
                if on_err:
                    self.root.after(0, lambda e=exc: on_err(e))
                else:
                    self.root.after(0, lambda e=exc: self._log(f"Ошибка: {e}"))
            else:
                if on_ok:
                    self.root.after(0, lambda r=res: on_ok(r))

        fut.add_done_callback(done)

    async def _bootstrap_tg(self):
        self.backend = TelegramBackend(self.cfg, self.config_path)
        await self.backend.connect()
        if not await self.backend.client.is_user_authorized():
            return None
        me = await self.backend.client.get_me()
        await self.backend.ensure_storage()
        self._start_sync_loop()
        return me

    def _on_boot_auth(self, me) -> None:
        if me is None:
            self._show_page("login")
            self._log("Требуется вход в Telegram")
        else:
            self._on_authorized(me)

    def _on_boot_error(self, exc: Exception) -> None:
        self._log(f"Не удалось подключиться к Telegram: {exc}")
        self.user_name_lbl.configure(text="Нет связи")
        self.user_status_lbl.configure(text="проверьте VPN", fg=RED)
        self.root.after(15000, self._retry_bootstrap)

    def _retry_bootstrap(self) -> None:
        if not self._closing and not self.logged_in:
            self._submit(self._bootstrap_tg(), self._on_boot_auth, self._on_boot_error)

    def _on_authorized(self, me) -> None:
        self.logged_in = True
        self.username = f"@{me.username}" if me.username else (me.first_name or "аккаунт")
        self.user_name_lbl.configure(text=self.username)
        self.user_status_lbl.configure(text="Подключено", fg=GREEN)
        self.avatar.set_text((self.username[1:2] or "T").upper())
        title = self.cfg.channel.title if self.cfg.channel else "tgdisk storage"
        cid = f" · id {self.cfg.channel.id}" if self.cfg.channel else ""
        self.channel_lbl.configure(text=f"«{title}»{cid}  — приватный канал")
        self._show_page("disk")
        self._log(f"Вход выполнен: {self.username}")
        self._refresh_ui()

    def _start_sync_loop(self) -> None:
        if self.sync_task is None or self.sync_task.done():
            self.trigger = asyncio.Event()
            self.sync_task = asyncio.get_running_loop().create_task(self._sync_loop())

    async def _sync_loop(self) -> None:
        self._queue("status", "Синхронизация запущена")
        if self.trigger is None:
            self.trigger = asyncio.Event()
        while not self._closing:
            try:
                await self._sync_pass()
            except Exception as exc:
                self._queue("log", f"Ошибка синхронизации: {exc}")
            timeout = max(1, self.cfg.interval_minutes) * 60 if self.cfg.autosync else None
            try:
                await asyncio.wait_for(self.trigger.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
            self.trigger.clear()

    async def _sync_pass(self) -> None:
        self._queue("sync_started", None)
        index = Index(self.config_path.parent / "index.sqlite")
        try:
            await self.backend.ensure_storage()
            engine = SyncEngine(Path(self.cfg.root), index, self.backend)
            result = await engine.run_once()
        finally:
            index.close()
        self._queue("synced", result)

    def _queue(self, kind: str, payload) -> None:
        self.events.put((kind, payload))

    # ------------------------------------------------------------------ event loop
    def _poll_events(self) -> None:
        if self._closing:
            return
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind in ("log", "status"):
                    self._append_log(str(payload))
                elif kind == "sync_started":
                    self.sync_running = True
                    self.sync_status_lbl.configure(text="Статус: синхронизация…", fg=ACCENT)
                elif kind == "synced":
                    self.sync_running = False
                    now = time.strftime("%H:%M")
                    self.last_sync_text = (f"последняя синхронизация в {now}: загружено {payload.uploaded}, "
                                           f"скачано {payload.downloaded}, ошибок {payload.failed}")
                    self.sync_status_lbl.configure(text=f"Статус: готово · {self.last_sync_text}", fg=GREEN)
                    self._append_log(f"Готово: загружено {payload.uploaded}, скачано {payload.downloaded}, "
                                     f"ошибок {payload.failed}")
                    self._refresh_ui()
        except queue.Empty:
            pass
        self.root.after(150, self._poll_events)

    def _append_log(self, line: str) -> None:
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", line + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        except Exception:
            pass
        try:
            log_path = self.config_path.parent / "tgdisk.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                if log_path.exists() and log_path.stat().st_size > 2_000_000:
                    tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-800:]
                    log_path.write_text("\n".join(tail) + "\n", encoding="utf-8")
            except OSError:
                pass
            if not (len(line) > 7 and line[2] == ":" and line[5] == ":"):
                line = f"{time.strftime('%H:%M:%S')}  {line}"
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(line.rstrip() + "\n")
        except Exception:
            pass

    def _log(self, line: str) -> None:
        self._append_log(f"{time.strftime('%H:%M:%S')}  {line}")

    # ------------------------------------------------------------------ mount/bootstrap
    def _bootstrap_mount(self) -> None:
        try:
            ok = self.drive.mount()
            msg = f"Диск {self.cfg.drive_letter} готов" if ok else f"Не удалось смонтировать {self.cfg.drive_letter}"
        except Exception as exc:
            msg = f"Ошибка монтирования: {exc}"
        self.root.after(0, lambda: (self._log(msg), self._refresh_ui()))

    def _periodic_refresh(self) -> None:
        if self._closing:
            return
        self._refresh_ui()
        self.root.after(5000, self._periodic_refresh)

    def _refresh_ui(self) -> None:
        letter = self.drive.letter
        mounted = self.drive.is_ours()
        self.drive_letter_badge.set_text(letter)
        self.drive_title.configure(text=f"TGDisk ({letter})")
        self.btn_mount.configure(text="Размонтировать" if mounted else "Смонтировать")
        try:
            total, used, free = self.drive.volume_stats() if mounted else (0, 0, 0)
        except Exception:
            total = used = free = 0
        self._total_volume = total or PB
        self._used_volume = used
        if mounted and total:
            self.usage_text.configure(text=f"Занято {human(used)} · свободно {human(free)} из {human(total)}")
        else:
            self.usage_text.configure(text="Диск не смонтирован")
        self._draw_usage()
        try:
            local = scan_local(Path(self.cfg.root)) if Path(self.cfg.root).exists() else {}
        except Exception:
            local = {}
        self.stat_cards["files"].configure(text=str(len(local)))
        self.stat_cards["size"].configure(text=human(sum(f.size for f in local.values())))
        try:
            index = Index(self.config_path.parent / "index.sqlite")
            try:
                records = index.all()
            finally:
                index.close()
            self.stat_cards["remote"].configure(text=str(len(records)))
        except Exception:
            pass

    # ------------------------------------------------------------------ tray & close
    def _setup_tray(self) -> None:
        self.tray = None
        try:
            import pystray
            from pystray import Menu, MenuItem

            icon_img = make_logo_image(64)
            menu = Menu(
                MenuItem("Открыть TGDisk", lambda i, it: self.root.after(0, self._restore_window), default=True),
                MenuItem("Синхронизировать сейчас", lambda i, it: self.root.after(0, self._sync_now)),
                MenuItem("Открыть диск", lambda i, it: self.root.after(0, self._open_drive)),
                MenuItem("Выход", lambda i, it: self.root.after(0, self._quit)),
            )
            self.tray = pystray.Icon("tgdisk", icon_img, "TGDisk — 1 ПБ в Telegram", menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None

    def _restore_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except Exception:
            pass

    def _on_close(self) -> None:
        if self.tray is not None:
            self.root.withdraw()
        else:
            self._quit()

    def _quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            if self.trigger is not None and self.worker.loop.is_running():
                self.worker.loop.call_soon_threadsafe(self.trigger.set)
        except Exception:
            pass
        try:
            if self.backend is not None:
                fut = asyncio.run_coroutine_threadsafe(self.backend.close(), self.worker.loop)
                fut.result(timeout=3)
        except Exception:
            pass
        try:
            self.worker.loop.call_soon_threadsafe(self.worker.loop.stop)
        except Exception:
            pass
        try:
            self.drive.unmount()
        except Exception:
            pass
        self.root.destroy()


def main() -> int:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TGDisk.Desktop")
    except Exception:
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
