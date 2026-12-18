"""On-screen overlays: toast, crosshair, radial menu. Click-through and never steal focus.

Visible while the game runs borderless (windowed fullscreen); not in exclusive fullscreen.
"""
import math
import tkinter as tk

from . import winapi

KEY = "#010203"  # transparent color key


def _layer(root):
    w = tk.Toplevel(root)
    w.withdraw()
    w.title("padclicker-overlay")
    w.overrideredirect(True)
    w.attributes("-topmost", True)
    w.configure(bg=KEY)
    w.attributes("-transparentcolor", KEY)
    winapi.make_click_through(w)
    return w


class Overlay:
    def __init__(self, root, font_ui):
        self.root, self.font_ui = root, font_ui
        self._toast = None
        self._toast_after = None
        self._cross = None
        self._radial = None
        self._labels = []

    # ---- toast
    def toast(self, text):
        if self._toast is None:
            t = self._toast = tk.Toplevel(self.root)
            t.withdraw()
            t.title("padclicker-overlay")
            t.overrideredirect(True)
            t.attributes("-topmost", True)
            t.attributes("-alpha", 0.94)
            t.configure(bg="#27272a")
            self._toast_lbl = tk.Label(t, bg="#18181b", fg="#fafafa", font=(self.font_ui, 11), padx=18, pady=9)
            self._toast_lbl.pack(padx=1, pady=1)
            winapi.make_click_through(t)
        t = self._toast
        self._toast_lbl.configure(text=text)
        t.update_idletasks()
        sw = winapi.screen_size()[0]
        t.geometry(f"+{(sw - t.winfo_reqwidth()) // 2}+40")
        t.deiconify()
        t.lift()
        if self._toast_after:
            self.root.after_cancel(self._toast_after)
        self._toast_after = self.root.after(1600, t.withdraw)

    # ---- crosshair
    def crosshair(self, cfg):
        if not cfg.get("enabled"):
            if self._cross:
                self._cross.withdraw()
            return
        if self._cross is None:
            self._cross = _layer(self.root)
            self._cv = tk.Canvas(self._cross, bg=KEY, highlightthickness=0)
            self._cv.pack()
        size, th, gap, col = cfg["size"], cfg["thickness"], cfg["gap"], cfg["color"]
        box = size + th * 2 + 4
        cv = self._cv
        cv.configure(width=box, height=box)
        cv.delete("all")
        c, r = box / 2, size / 2
        shape = cfg["shape"]
        if shape in ("cross", "cross_dot"):
            for x0, y0, x1, y1 in ((c - r, c, c - gap, c), (c + gap, c, c + r, c),
                                   (c, c - r, c, c - gap), (c, c + gap, c, c + r)):
                cv.create_line(x0, y0, x1, y1, fill=col, width=th)
        if shape in ("dot", "cross_dot"):
            d = max(th, 2)
            cv.create_oval(c - d, c - d, c + d, c + d, fill=col, outline=col)
        if shape == "circle":
            cv.create_oval(c - r, c - r, c + r, c + r, outline=col, width=th)
        sw, sh = winapi.screen_size()
        self._cross.geometry(f"{box}x{box}+{int(sw / 2 - c)}+{int(sh / 2 - c)}")
        self._cross.deiconify()
        self._cross.lift()

    # ---- radial menu
    def radial_show(self, labels):
        if self._radial is None:
            self._radial = _layer(self.root)
            self._rcv = tk.Canvas(self._radial, bg=KEY, highlightthickness=0, width=340, height=340)
            self._rcv.pack()
        self._labels = labels
        sw, sh = winapi.screen_size()
        self._radial.geometry(f"340x340+{sw // 2 - 170}+{sh // 2 - 170}")
        self._draw_radial(None)
        self._radial.deiconify()
        self._radial.lift()

    def radial_sel(self, idx):
        if self._radial is not None:
            self._draw_radial(idx)

    def radial_hide(self):
        if self._radial is not None:
            self._radial.withdraw()

    def _draw_radial(self, sel):
        cv, n = self._rcv, max(len(self._labels), 1)
        cv.delete("all")
        c, r, ri = 170, 160, 52
        step = 360 / n
        for i, label in enumerate(self._labels):
            center = 90 - i * step  # slice 0 points up, then clockwise
            fill = "#3f3f46" if i == sel else "#18181b"
            cv.create_arc(c - r, c - r, c + r, c + r, start=center - step / 2, extent=step,
                          fill=fill, outline="#27272a", width=2, style="pieslice")
            ang = math.radians(center)
            tx, ty = c + math.cos(ang) * (r + ri) / 2, c - math.sin(ang) * (r + ri) / 2
            cv.create_text(tx, ty, text=label, fill="#fafafa", font=(self.font_ui, 10, "bold"), width=110)
        cv.create_oval(c - ri, c - ri, c + ri, c + ri, fill="#09090b", outline="#27272a", width=2)
        cv.create_text(c, c, text="Seç ve bırak", fill="#a1a1aa", font=(self.font_ui, 9))
