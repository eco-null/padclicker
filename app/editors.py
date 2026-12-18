"""Editor dialogs: mapping, action (including macro and radial menu), analog mapping."""
import copy
import time
import tkinter as tk
from tkinter import filedialog, ttk

from . import model, winapi
from .model import VK_ESC, VK_F8, VK_F9, VK_F10

EXCLUDE = {("mouse", winapi.MOUSE_LEFT), ("mouse", winapi.MOUSE_RIGHT),
           ("key", VK_ESC), ("key", VK_F8), ("key", VK_F9), ("key", VK_F10)}

# Inputs that cannot be captured live or are hard to find: the "pick from list" menu.
PICK_INPUTS = ([{"kind": "mouse", "code": c} for c in model.MOUSE_CODES] +
               [{"kind": "pad", "code": c} for c in model.PAD_BUTTONS + model.PAD_PSEUDO])
PICK_HINT = "veya listeden seç…"


def _inv(d, label):
    return next(k for k, v in d.items() if v == label)


class Capture:
    """Captures a key, a shortcut or a cursor position by watching the engine's held-input snapshot."""

    def __init__(self, app, widget, mode, done):
        self.app, self.widget, self.mode, self.done = app, widget, mode, done
        self.base = set(app.engine.held_snapshot())
        self.got = set()
        self.active = True
        self.deadline = time.monotonic() + (60 if mode == "pos" else 15)
        widget.after(15, self._poll)

    def cancel(self):
        if self.active:
            self.active = False
            self.done(None)

    def _finish(self, value):
        self.active = False
        self.done(value)

    def _poll(self):
        if not self.active or not self.widget.winfo_exists():
            return
        held = set(self.app.engine.held_snapshot())
        self.base &= held
        new = held - self.base
        if ("key", VK_ESC) in held or time.monotonic() > self.deadline:
            return self._finish(None)
        if self.mode == "pos":
            if ("key", VK_F8) in new:
                return self._finish(winapi.cursor_pos())
        elif self.mode == "key":
            cand = sorted(k for k in new if k[0] == "key" and k not in EXCLUDE)
            if cand:
                return self._finish(cand[0][1])
        else:
            self.got |= {k for k in new if k not in EXCLUDE}
            if self.got and not (self.got & held):
                return self._finish([{"kind": k, "code": c} for k, c in sorted(self.got)[:4]])
        self.widget.after(15, self._poll)


# ------------------------------------------------------------------ shared parts
class Dialog(tk.Toplevel):
    def __init__(self, app, title):
        super().__init__(app.root)
        self.app, self.c = app, app.c
        self.result = None
        self.withdraw()
        self.title(title)
        self.configure(bg=self.c["bg"])
        self.resizable(False, False)
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        self.destroy()

    def finish_setup(self):
        self.update_idletasks()
        root = self.app.root
        x = root.winfo_rootx() + max(0, (root.winfo_width() - self.winfo_reqwidth()) // 2)
        y = root.winfo_rooty() + max(20, (root.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry(f"+{x}+{y}")
        self.deiconify()
        winapi.dark_titlebar(self, not self.app.light)
        self.grab_set()
        self.focus_set()

    def section(self, parent, title, **pack):
        f = tk.Frame(parent, bg=self.c["surface"], highlightthickness=1, highlightbackground=self.c["border"])
        f.pack(fill="x", pady=(0, 10), **pack)
        inner = ttk.Frame(f, style="Card.TFrame", padding=(14, 10, 14, 12))
        inner.pack(fill="both", expand=True)
        ttk.Label(inner, text=title, style="Section.TLabel").pack(anchor="w", pady=(0, 8))
        return inner

    def buttons(self, on_save, save_text="Kaydet"):
        self.msg = ttk.Label(self, text="", style="Danger.TLabel", padding=(18, 0))
        self.msg.pack(anchor="w")
        bar = ttk.Frame(self, padding=(18, 6, 18, 16))
        bar.pack(fill="x")
        ttk.Button(bar, text=save_text, style="Primary.TButton", command=on_save).pack(side="right")
        ttk.Button(bar, text="Vazgeç", command=self.close).pack(side="right", padx=(0, 8))

    def fail(self, text):
        self.msg.configure(text=text)


def row(parent, style="Card.TFrame", **pack):
    f = ttk.Frame(parent, style=style)
    f.pack(anchor="w", fill="x", **pack)
    return f


def lbl(parent, text, style="CardMuted.TLabel", **pack):
    w = ttk.Label(parent, text=text, style=style)
    w.pack(side="left", **pack)
    return w


def hint(parent, text, wrap=360, **pack):
    w = ttk.Label(parent, text=text, style="CardMuted.TLabel", wraplength=wrap, justify="left")
    w.pack_opts = dict(anchor="w", **pack)
    if text:
        w.pack(**w.pack_opts)
    return w


def set_hint(w, text):
    """Updates a hint; hides it when empty so it takes no space."""
    w.configure(text=text)
    packed = bool(w.winfo_manager())
    if text and not packed:
        w.pack(**w.pack_opts)
    elif not text and packed:
        w.pack_forget()


def scrolled_listbox(parent, app, height, width):
    box = ttk.Frame(parent, style="Card.TFrame")
    lb = tk.Listbox(box, height=height, width=width, activestyle="none", exportselection=False,
                    **app.listbox_opts())
    sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview)
    lb.configure(yscrollcommand=sb.set)
    lb.pack(side="left", fill="both", expand=True)
    sb.pack(side="left", fill="y")
    return box, lb


# ------------------------------------------------------------------ action
class ActionEditor(ttk.Frame):
    def __init__(self, parent, app, action, allowed=None, profile_names=(), on_change=None):
        super().__init__(parent, style="Card.TFrame")
        self.app = app
        self.on_change = on_change
        self.allowed = allowed or list(model.ACTION_TYPES)
        self.profile_names = list(profile_names)
        a = copy.deepcopy(action) if action else {"type": "key", "vk": None}
        self.capture = None
        self.vk = a.get("vk")
        self.steps = list(a.get("steps") or [])
        self.items = list(a.get("items") or [])
        self.rec = None

        self.v_type = tk.StringVar(value=model.ACTION_TYPES[a["type"] if a["type"] in self.allowed else "key"])
        cb = ttk.Combobox(self, textvariable=self.v_type, state="readonly", width=38,
                          values=[model.ACTION_TYPES[t] for t in self.allowed])
        cb.pack(anchor="w")
        cb.bind("<<ComboboxSelected>>", lambda _: self._show())
        self.frames = {}
        self.body = ttk.Frame(self, style="Card.TFrame")
        self.body.pack(fill="both", expand=True, pady=(12, 0))

        # keyboard key
        f = self.frames["key"] = ttk.Frame(self.body, style="Card.TFrame")
        r = row(f)
        self.key_lbl = lbl(r, "", "CardMono.TLabel")
        self.key_btn = ttk.Button(r, text="Algıla", command=lambda: self._cap("key", self._set_vk, self.key_btn))
        self.key_btn.pack(side="left", padx=(12, 0))
        hint(f, "\"Algıla\"ya bas, ardından gönderilecek klavye tuşuna bas.", pady=(8, 0))

        # mouse
        f = self.frames["mouse"] = ttk.Frame(self.body, style="Card.TFrame")
        self.v_mbtn = tk.StringVar(value=winapi.MOUSE_NAMES[a.get("button", winapi.MOUSE_LEFT)])
        ttk.Combobox(f, textvariable=self.v_mbtn, state="readonly", width=20,
                     values=[winapi.MOUSE_NAMES[c] for c in model.MOUSE_CODES]).pack(anchor="w")
        self.v_at = tk.BooleanVar(value=a.get("x") is not None)
        ttk.Checkbutton(f, text="Ekranda belirli bir noktaya tıkla", variable=self.v_at,
                        style="Card.TCheckbutton", command=self._pos_state).pack(anchor="w", pady=(10, 6))
        r = row(f)
        self.v_x = tk.StringVar(value=str(a.get("x") if a.get("x") is not None else 0))
        self.v_y = tk.StringVar(value=str(a.get("y") if a.get("y") is not None else 0))
        lbl(r, "X")
        self.e_x = ttk.Entry(r, textvariable=self.v_x, width=7)
        self.e_x.pack(side="left", padx=(6, 12))
        lbl(r, "Y")
        self.e_y = ttk.Entry(r, textvariable=self.v_y, width=7)
        self.e_y.pack(side="left", padx=(6, 12))
        self.pos_btn = ttk.Button(r, text="Konum seç", command=lambda: self._cap("pos", self._set_pos, self.pos_btn))
        self.pos_btn.pack(side="left")
        hint(f, "\"Konum seç\"e bas, imleci hedefe götür ve F8'e bas. Oyun içindeyken de çalışır.", pady=(8, 0))

        # macro
        f = self.frames["macro"] = ttk.Frame(self.body, style="Card.TFrame")
        top = row(f)
        box, self.steps_lb = scrolled_listbox(top, app, 8, 40)
        box.pack(side="left", fill="both", expand=True)
        side = ttk.Frame(top, style="Card.TFrame")
        side.pack(side="left", padx=(8, 0), anchor="n")
        for text, cmd in (("Yukarı", lambda: self._move_step(-1)), ("Aşağı", lambda: self._move_step(1)),
                          ("Sil", self._del_step), ("Temizle", self._clear_steps)):
            ttk.Button(side, text=text, command=cmd, width=9).pack(pady=(0, 4))
        r = row(f, pady=(10, 0))
        lbl(r, "Ekleme biçimi", padx=(0, 6))
        self.v_op = tk.StringVar(value=model.STEP_OPS["tap"])
        ttk.Combobox(r, textvariable=self.v_op, state="readonly", width=12,
                     values=list(model.STEP_OPS.values())).pack(side="left")
        r = row(f, pady=(6, 0))
        self.mkey_btn = ttk.Button(r, text="Klavye tuşu ekle",
                                   command=lambda: self._cap("key", self._add_key_step, self.mkey_btn))
        self.mkey_btn.pack(side="left")
        self.v_mstep = tk.StringVar(value=winapi.MOUSE_NAMES[winapi.MOUSE_LEFT])
        ttk.Combobox(r, textvariable=self.v_mstep, state="readonly", width=15,
                     values=[winapi.MOUSE_NAMES[c] for c in model.MOUSE_CODES]).pack(side="left", padx=(10, 4))
        ttk.Button(r, text="Fare ekle", command=self._add_mouse_step).pack(side="left")
        r = row(f, pady=(6, 0))
        self.v_vstep = tk.StringVar(value=model.VPAD_NAMES["a"])
        ttk.Combobox(r, textvariable=self.v_vstep, state="readonly", width=22,
                     values=[model.VPAD_NAMES[c] for c in model.VPAD_CONTROLS]).pack(side="left", padx=(0, 4))
        ttk.Button(r, text="Kumanda tuşu ekle", command=self._add_vpad_step).pack(side="left")
        r = row(f, pady=(6, 0))
        self.v_wait = tk.StringVar(value="100")
        ttk.Spinbox(r, textvariable=self.v_wait, from_=1, to=60000, increment=50, width=7).pack(side="left")
        lbl(r, "ms", padx=(4, 6))
        ttk.Button(r, text="Bekleme ekle", command=self._add_wait).pack(side="left")
        self.mpos_btn = ttk.Button(r, text="İmleç konumu ekle",
                                   command=lambda: self._cap("pos", self._add_move, self.mpos_btn))
        self.mpos_btn.pack(side="left", padx=(8, 0))
        r = row(f, pady=(10, 0))
        self.rec_btn = ttk.Button(r, text="Canlı kayıt başlat", command=self._toggle_record)
        self.rec_btn.pack(side="left")
        lbl(r, "Bastığın tuşlar ve tıklamalar, aradaki sürelerle eklenir.", padx=(10, 0))

        # virtual controller
        f = self.frames["vpad"] = ttk.Frame(self.body, style="Card.TFrame")
        self.v_vpad = tk.StringVar(value=model.VPAD_NAMES[a.get("control", "a")])
        ttk.Combobox(f, textvariable=self.v_vpad, state="readonly", width=26,
                     values=[model.VPAD_NAMES[c] for c in model.VPAD_CONTROLS]).pack(anchor="w")
        hint(f, "Tuş, bağlı kumandanın bir kopyası üzerinden oyuna gider. Oyunun tek kumanda görmesi için HidHide gerekir (Ayarlar > Sürücüler).", wrap=400, pady=(8, 0))

        # layer
        f = self.frames["shift"] = ttk.Frame(self.body, style="Card.TFrame")
        r = row(f)
        self.v_layer = tk.StringVar(value=model.LAYERS[a.get("layer", 1)])
        ttk.Combobox(r, textvariable=self.v_layer, state="readonly", width=12, values=model.LAYERS).pack(side="left")
        self.v_smode = tk.StringVar(value=model.SHIFT_MODES[a.get("mode", "hold")])
        sm = ttk.Combobox(r, textvariable=self.v_smode, state="readonly", width=22,
                          values=list(model.SHIFT_MODES.values()))
        sm.pack(side="left", padx=(8, 0))
        sm.bind("<<ComboboxSelected>>", lambda _: self._changed())
        hint(f, "Katmanda tanımlı olmayan tuşlar ana katmandaki gibi çalışır.", pady=(8, 0))

        # profile
        f = self.frames["profile"] = ttk.Frame(self.body, style="Card.TFrame")
        self.v_prof = tk.StringVar(value=a.get("name") or (self.profile_names[0] if self.profile_names else ""))
        ttk.Combobox(f, textvariable=self.v_prof, state="readonly", width=26, values=self.profile_names).pack(anchor="w")

        # launch an app
        f = self.frames["launch"] = ttk.Frame(self.body, style="Card.TFrame")
        r = row(f)
        self.v_path = tk.StringVar(value=a.get("path", ""))
        ttk.Entry(r, textvariable=self.v_path, width=36).pack(side="left")
        ttk.Button(r, text="Gözat", command=self._browse).pack(side="left", padx=(6, 0))
        r = row(f, pady=(8, 0))
        lbl(r, "Parametreler", padx=(0, 6))
        self.v_args = tk.StringVar(value=a.get("args", ""))
        ttk.Entry(r, textvariable=self.v_args, width=26).pack(side="left")
        lbl(r, "isteğe bağlı", padx=(8, 0))

        # radial menu
        f = self.frames["radial"] = ttk.Frame(self.body, style="Card.TFrame")
        top = row(f)
        box, self.items_lb = scrolled_listbox(top, app, 8, 40)
        box.pack(side="left", fill="both", expand=True)
        side = ttk.Frame(top, style="Card.TFrame")
        side.pack(side="left", padx=(8, 0), anchor="n")
        for text, cmd in (("Ekle", self._add_item), ("Düzenle", self._edit_item), ("Sil", self._del_item)):
            ttk.Button(side, text=text, command=cmd, width=9).pack(pady=(0, 4))
        hint(f, "Tuşu basılı tut, sağ çubukla ya da fareyle bir seçeneğe yönel; bırakınca o seçenek çalışır. "
                "En fazla 8 seçenek.", wrap=420, pady=(8, 0))

        # nothing
        f = self.frames["none"] = ttk.Frame(self.body, style="Card.TFrame")
        hint(f, "Bu tuş hiçbir şey yapmaz. \"Orijinal tuşu oyuna gönderme\" seçeneğiyle birlikte kullanılırsa "
                "tuş tamamen devre dışı kalır.", wrap=400)

        self._refresh_lists()
        self._pos_state()
        self._show()

    # ---- general
    def kind(self):
        return _inv(model.ACTION_TYPES, self.v_type.get())

    def shift_mode(self):
        return _inv(model.SHIFT_MODES, self.v_smode.get())

    def _changed(self):
        if self.on_change:
            self.on_change()

    def _show(self):
        for f in self.frames.values():
            f.pack_forget()
        self.frames[self.kind()].pack(fill="both", expand=True)
        self._changed()

    def _pos_state(self):
        st = ["!disabled"] if self.v_at.get() else ["disabled"]
        for w in (self.e_x, self.e_y, self.pos_btn):
            w.state(st)

    def _cap(self, mode, setter, btn):
        if self.capture and self.capture.active:
            self.capture.cancel()
        text = btn.cget("text")
        btn.configure(text="İmleci götür, F8'e bas" if mode == "pos" else "Bir tuşa bas…  (Esc: iptal)")

        def done(v):
            if btn.winfo_exists():
                btn.configure(text=text)
            if v is not None:
                setter(v)
        self.capture = Capture(self.app, self, mode, done)

    def _refresh_lists(self):
        self.key_lbl.configure(text=winapi.key_name(self.vk) if self.vk else "Tuş seçilmedi")
        self.steps_lb.delete(0, "end")
        for s in self.steps:
            self.steps_lb.insert("end", model.step_name(s))
        self.items_lb.delete(0, "end")
        for it in self.items:
            self.items_lb.insert("end", f"{it['label']}  ·  {model.action_name(it['action'])}")

    def _set_vk(self, vk):
        self.vk = vk
        self._refresh_lists()

    def _set_pos(self, pos):
        self.v_x.set(str(pos[0]))
        self.v_y.set(str(pos[1]))
        self.v_at.set(True)
        self._pos_state()

    def _browse(self):
        p = filedialog.askopenfilename(parent=self, title="Uygulama seç",
                                       filetypes=[("Uygulamalar", "*.exe *.bat *.cmd *.lnk"), ("Tüm dosyalar", "*.*")])
        if p:
            self.v_path.set(p.replace("/", "\\"))

    # ---- macro
    def _op(self):
        return _inv(model.STEP_OPS, self.v_op.get())

    def _add_step(self, s):
        self.steps.append(s)
        self._refresh_lists()
        self.steps_lb.see("end")

    def _add_key_step(self, vk):
        self._add_step({"op": self._op(), "input": {"kind": "key", "code": vk}})

    def _add_mouse_step(self):
        self._add_step({"op": self._op(), "input": {"kind": "mouse", "code": _inv(winapi.MOUSE_NAMES, self.v_mstep.get())}})

    def _add_vpad_step(self):
        self._add_step({"op": self._op(), "input": {"kind": "vpad", "code": _inv(model.VPAD_NAMES, self.v_vstep.get())}})

    def _add_wait(self):
        try:
            ms = int(float(self.v_wait.get().replace(",", ".")))
        except ValueError:
            return
        self._add_step({"op": "wait", "ms": max(1, ms)})

    def _add_move(self, pos):
        self._add_step({"op": "move", "x": pos[0], "y": pos[1]})

    @staticmethod
    def _sel(lb):
        s = lb.curselection()
        return s[0] if s else None

    def _move_step(self, d):
        i = self._sel(self.steps_lb)
        if i is None or not 0 <= i + d < len(self.steps):
            return
        self.steps[i], self.steps[i + d] = self.steps[i + d], self.steps[i]
        self._refresh_lists()
        self.steps_lb.selection_set(i + d)

    def _del_step(self):
        i = self._sel(self.steps_lb)
        if i is not None:
            del self.steps[i]
            self._refresh_lists()

    def _clear_steps(self):
        self.steps = []
        self._refresh_lists()

    def _toggle_record(self):
        eng = self.app.engine
        if self.rec is None:
            self.rec = []
            eng.call(setattr, eng, "record", self.rec)
            self.rec_btn.configure(text="Kaydı bitir (F8)")
            self._rec_poll()
            return
        eng.call(setattr, eng, "record", None)
        rec, self.rec = self.rec, None
        self.rec_btn.configure(text="Canlı kayıt başlat")
        self.after(60, lambda: self._import_record(list(rec)))

    def _rec_poll(self):
        if self.rec is None or not self.winfo_exists():
            return
        if any(e[0] == "key" and e[1] == VK_F8 for e in self.rec):
            self._toggle_record()
            return
        self.after(30, self._rec_poll)

    def _import_record(self, rec):
        last = None
        for kind, code, down, t, pos in rec:
            if kind == "key" and code == VK_F8:
                continue
            if last is not None:
                ms = int(round((t - last) * 1000))
                if ms >= 10:
                    self.steps.append({"op": "wait", "ms": ms})
            last = t
            if kind == "mouse" and code in (winapi.WHEEL_UP, winapi.WHEEL_DOWN):
                if down:
                    self.steps.append({"op": "tap", "input": {"kind": kind, "code": code}})
                continue
            if kind == "mouse" and down and pos:
                self.steps.append({"op": "move", "x": pos[0], "y": pos[1]})
            self.steps.append({"op": "down" if down else "up", "input": {"kind": kind, "code": code}})
        self._refresh_lists()

    # ---- radial menu
    def _add_item(self):
        if len(self.items) >= 8:
            return
        d = RadialItemDialog(self.app, None, self.profile_names)
        self.wait_window(d)
        if d.result:
            self.items.append(d.result)
            self._refresh_lists()

    def _edit_item(self):
        i = self._sel(self.items_lb)
        if i is None:
            return
        d = RadialItemDialog(self.app, self.items[i], self.profile_names)
        self.wait_window(d)
        if d.result:
            self.items[i] = d.result
            self._refresh_lists()

    def _del_item(self):
        i = self._sel(self.items_lb)
        if i is not None:
            del self.items[i]
            self._refresh_lists()

    # ---- result
    def get(self):
        """The action dict; raises ValueError(message) when something is missing."""
        t = self.kind()
        if t == "key":
            if not self.vk:
                raise ValueError("Gönderilecek klavye tuşunu seç (\"Algıla\").")
            return {"type": "key", "vk": self.vk}
        if t == "mouse":
            a = {"type": "mouse", "button": _inv(winapi.MOUSE_NAMES, self.v_mbtn.get()), "x": None, "y": None}
            if self.v_at.get():
                try:
                    a["x"], a["y"] = int(self.v_x.get()), int(self.v_y.get())
                except ValueError:
                    raise ValueError("X ve Y tam sayı olmalı. \"Konum seç\" ile alabilirsin.")
            return a
        if t == "macro":
            if not self.steps:
                raise ValueError("Makroya en az bir adım ekle.")
            return {"type": "macro", "steps": copy.deepcopy(self.steps)}
        if t == "vpad":
            return {"type": "vpad", "control": _inv(model.VPAD_NAMES, self.v_vpad.get())}
        if t == "shift":
            layer = model.LAYERS.index(self.v_layer.get())
            mode = self.shift_mode()
            if layer == 0 and mode != "jump":
                raise ValueError("Ana katmana yalnızca \"Kalıcı olarak geç\" ile dönülebilir.")
            return {"type": "shift", "layer": layer, "mode": mode}
        if t == "profile":
            if not self.v_prof.get():
                raise ValueError("Geçilecek profili seç.")
            return {"type": "profile", "name": self.v_prof.get()}
        if t == "launch":
            if not self.v_path.get().strip():
                raise ValueError("Başlatılacak uygulamayı seç.")
            return {"type": "launch", "path": self.v_path.get().strip(), "args": self.v_args.get().strip()}
        if t == "radial":
            if not self.items:
                raise ValueError("Dairesel menüye en az bir seçenek ekle.")
            return {"type": "radial", "items": copy.deepcopy(self.items)}
        return {"type": "none"}

    def close(self):
        if self.capture and self.capture.active:
            self.capture.cancel()
        if self.rec is not None:
            self.app.engine.call(setattr, self.app.engine, "record", None)
            self.rec = None


class RadialItemDialog(Dialog):
    def __init__(self, app, item, profile_names):
        super().__init__(app, "Dairesel menü seçeneği")
        body = ttk.Frame(self, padding=(18, 16, 18, 4))
        body.pack(fill="both", expand=True)
        s = self.section(body, "Etiket")
        self.v_label = tk.StringVar(value=(item or {}).get("label", ""))
        ttk.Entry(s, textvariable=self.v_label, width=32).pack(anchor="w")
        hint(s, "Menüde görünecek kısa ad. Boş bırakılırsa eylemin adı kullanılır.", pady=(6, 0))
        s = self.section(body, "Ne yapsın?")
        allowed = [t for t in model.ACTION_TYPES if t not in ("radial", "shift")]
        self.editor = ActionEditor(s, app, (item or {}).get("action"), allowed, profile_names)
        self.editor.pack(fill="both", expand=True)
        self.buttons(self._save)
        self.finish_setup()

    def close(self):
        self.editor.close()
        self.destroy()

    def _save(self):
        try:
            a = self.editor.get()
        except ValueError as e:
            return self.fail(str(e))
        self.result = {"label": self.v_label.get().strip() or model.action_name(a), "action": a}
        self.close()


# ------------------------------------------------------------------ mapping
class MappingDialog(Dialog):
    def __init__(self, app, mapping, profile):
        super().__init__(app, "Eşlemeyi düzenle" if mapping else "Yeni eşleme")
        m = copy.deepcopy(mapping) if mapping else model.new_mapping()
        self.mapping = m
        self.source = list(m["source"])
        self.capture = None
        self.profile = profile
        names = [p["name"] for p in app.cfg["profiles"]]

        body = ttk.Frame(self, padding=(18, 16, 18, 4))
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", anchor="n")
        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0), anchor="n")

        s = self.section(left, "1. Ad")
        self.v_name = tk.StringVar(value=m["name"])
        ttk.Entry(s, textvariable=self.v_name, width=36).pack(anchor="w")
        hint(s, "İsteğe bağlı. Listede ve ekran bildirimlerinde görünür.", pady=(6, 0))

        s = self.section(left, "2. Tuş")
        self.src_lbl = ttk.Label(s, text="", style="CardMono.TLabel", wraplength=330, justify="left")
        self.src_lbl.pack(anchor="w")
        r = row(s, pady=(8, 0))
        self.src_btn = ttk.Button(r, text="Algıla", command=self._cap_source)
        self.src_btn.pack(side="left")
        self.v_pick = tk.StringVar(value=PICK_HINT)
        pick = ttk.Combobox(r, textvariable=self.v_pick, state="readonly", width=26,
                            values=[model.input_name(i) for i in PICK_INPUTS])
        pick.pack(side="left", padx=(8, 0))
        pick.bind("<<ComboboxSelected>>", self._picked)
        hint(s, "Kumanda, klavye ya da fare tuşu. Birlikte bastığın tuşlar kısayol olur (örneğin LB + A). "
                "Sol ve sağ tık, tekerlek ve çubuk yönleri listede.", wrap=340, pady=(6, 0))

        s = self.section(left, "3. Ne zaman çalışsın?")
        self.v_act = tk.StringVar(value=model.ACTIVATORS[m["activator"]])
        self.act_cb = ttk.Combobox(s, textvariable=self.v_act, state="readonly", width=32,
                                   values=list(model.ACTIVATORS.values()))
        self.act_cb.pack(anchor="w")
        self.act_cb.bind("<<ComboboxSelected>>", lambda _: self._sync())
        self.act_hint = hint(s, "", wrap=340, pady=(6, 0), after=self.act_cb)

        s = self.section(left, "5. Seçenekler")
        r = row(s)
        self.v_turbo_on = tk.BooleanVar(value=m["turbo"] > 0)
        self.turbo_cb = ttk.Checkbutton(r, text="Turbo: her", variable=self.v_turbo_on, style="Card.TCheckbutton",
                                        command=self._sync)
        self.turbo_cb.pack(side="left")
        self.v_turbo = tk.StringVar(value=f'{m["turbo"]:g}' if m["turbo"] else "0.1")
        self.turbo_sp = ttk.Spinbox(r, textvariable=self.v_turbo, from_=0.02, to=3600, increment=0.05, width=7)
        self.turbo_sp.pack(side="left", padx=6)
        lbl(r, "saniyede bir tekrarla")
        self.v_block = tk.BooleanVar(value=m["block"])
        block_cb = ttk.Checkbutton(s, text="Orijinal tuşu oyuna gönderme", variable=self.v_block,
                                   style="Card.TCheckbutton")
        block_cb.pack(anchor="w", pady=(8, 0))
        self.block_hint = hint(s, "", wrap=340, pady=(2, 0), after=block_cb)
        self.v_rumble = tk.BooleanVar(value=m["rumble"])
        ttk.Checkbutton(s, text="Çalışınca kumandayı titret", variable=self.v_rumble,
                        style="Card.TCheckbutton").pack(anchor="w", pady=(6, 0))
        r = row(s, pady=(10, 0))
        lbl(r, "Katman", padx=(0, 6))
        self.v_layer = tk.StringVar(value=model.LAYERS[m["layer"]])
        ttk.Combobox(r, textvariable=self.v_layer, state="readonly", width=12, values=model.LAYERS).pack(side="left")

        s = self.section(right, "4. Ne yapsın?")
        self.editor = ActionEditor(s, app, m["action"] if mapping else None, None, names, on_change=self._sync)
        self.editor.pack(fill="both", expand=True)

        self.buttons(self._save)
        self._update_src()
        self._sync()
        self.finish_setup()

    def _sync(self):
        """Disables options that do not apply to the current choices and updates the hints."""
        if not hasattr(self, "turbo_cb"):
            return
        t = self.editor.kind() if hasattr(self, "editor") else "key"
        forced = t == "radial" or (t == "shift" and self.editor.shift_mode() == "hold")
        if forced:
            self.v_act.set(model.ACTIVATORS["hold"])
            self.act_cb.state(["disabled"])
            set_hint(self.act_hint, "Bu eylem, tuş basılı tutulduğu sürece çalışır.")
        else:
            self.act_cb.state(["!disabled", "readonly"])
            act = _inv(model.ACTIVATORS, self.v_act.get())
            set_hint(self.act_hint, {
                "double": "Kısa aralıkla iki kez bas. Aralık Ayarlar'dan değiştirilebilir.",
                "triple": "Kısa aralıkla üç kez bas.",
                "long": "Tuşu bir süre basılı tut. Süre Ayarlar'dan değiştirilebilir.",
                "toggle": "Bir kez basınca açılır, tekrar basınca kapanır. Turbo ile otomatik tıklayıcı olur.",
            }.get(act, ""))
        act = _inv(model.ACTIVATORS, self.v_act.get())
        turbo_ok = act in model.HOLD_ACTIVATORS and t not in ("shift", "profile", "radial")
        self.turbo_cb.state(["!disabled"] if turbo_ok else ["disabled"])
        self.turbo_sp.state(["!disabled"] if turbo_ok and self.v_turbo_on.get() else ["disabled"])
        pad = any(i["kind"] == "pad" for i in self.source)
        set_hint(self.block_hint, "Kumanda tuşları için profil ayarlarında \"Oyundan gizle\" açık olmalı."
                 if pad else "")

    def _update_src(self):
        self.src_lbl.configure(text=model.source_name(self.source) if self.source else "Tuş seçilmedi")
        self._sync()

    def _cap_source(self):
        if self.capture and self.capture.active:
            self.capture.cancel()
        self.src_btn.configure(text="Tuşlara bas…  (Esc: iptal)")

        def done(v):
            if self.src_btn.winfo_exists():
                self.src_btn.configure(text="Algıla")
            if v:
                self.source = v
                self._update_src()
        self.capture = Capture(self.app, self, "source", done)

    def _picked(self, _):
        name = self.v_pick.get()
        inp = next((i for i in PICK_INPUTS if model.input_name(i) == name), None)
        if inp:
            self.source = [inp]
            self._update_src()
        self.v_pick.set(PICK_HINT)

    def close(self):
        if self.capture and self.capture.active:
            self.capture.cancel()
        self.editor.close()
        self.destroy()

    def _save(self):
        if not self.source:
            return self.fail("Bir tuş seç: \"Algıla\"ya bas ya da listeden seç.")
        try:
            action = self.editor.get()
        except ValueError as e:
            return self.fail(str(e))
        act = _inv(model.ACTIVATORS, self.v_act.get())
        turbo = 0.0
        if self.v_turbo_on.get() and act in model.HOLD_ACTIVATORS:
            try:
                turbo = float(self.v_turbo.get().replace(",", "."))
            except ValueError:
                return self.fail("Turbo süresi bir sayı olmalı (örneğin 0.1).")
            if turbo < 0.02:
                return self.fail("Turbo süresi en az 0.02 saniye olmalı.")
        m = dict(self.mapping, name=self.v_name.get().strip(), source=self.source, activator=act, action=action,
                 turbo=turbo, block=self.v_block.get(), rumble=self.v_rumble.get(),
                 layer=model.LAYERS.index(self.v_layer.get()))
        v = model.valid_mapping(m)
        if not v:
            return self.fail("Eşleme kaydedilemedi; alanları kontrol et.")
        self.result = v
        self.close()


# ------------------------------------------------------------------ analog
class AnalogDialog(Dialog):
    def __init__(self, app, analog):
        super().__init__(app, "Analog eşlemeyi düzenle" if analog else "Yeni analog eşleme")
        a = copy.deepcopy(analog) if analog else model.new_analog()
        self.analog = a
        self.while_inp = a.get("while")
        self.capture = None
        body = ttk.Frame(self, padding=(18, 16, 18, 4))
        body.pack(fill="both", expand=True)

        s = self.section(body, "Kaynak ve hedef")
        r = row(s)
        self.v_src = tk.StringVar(value=model.ANALOG_SOURCES[a["source"]])
        cb = ttk.Combobox(r, textvariable=self.v_src, state="readonly", width=20,
                          values=list(model.ANALOG_SOURCES.values()))
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda _: self._targets())
        lbl(r, "→", padx=8)
        self.v_tgt = tk.StringVar(value=model.ANALOG_TARGETS[a["target"]])
        self.tgt_cb = ttk.Combobox(r, textvariable=self.v_tgt, state="readonly", width=26)
        self.tgt_cb.pack(side="left")
        self.tgt_cb.bind("<<ComboboxSelected>>", lambda _: self._targets())
        self.tgt_hint = hint(s, "", wrap=420, pady=(6, 0), after=r)

        s = self.section(body, "Ayarlar")
        self.vars = {}
        for key, label, lo, hi, inc in (("sens", "Hassasiyet", 0.05, 20, 0.1), ("deadzone", "Ölü bölge", 0, 0.9, 0.05),
                                        ("curve", "Tepki eğrisi (1 = doğrusal)", 0.5, 4, 0.1)):
            r = row(s, pady=(0, 6))
            ttk.Label(r, text=label, style="Card.TLabel", width=26).pack(side="left")
            v = self.vars[key] = tk.StringVar(value=f"{a[key]:g}")
            ttk.Spinbox(r, textvariable=v, from_=lo, to=hi, increment=inc, width=8).pack(side="left")
        self.v_inv = tk.BooleanVar(value=a["invert_y"])
        ttk.Checkbutton(s, text="Dikey ekseni ters çevir", variable=self.v_inv,
                        style="Card.TCheckbutton").pack(anchor="w", pady=(4, 0))
        self.v_block = tk.BooleanVar(value=a["block"])
        ttk.Checkbutton(s, text="Orijinal girişi oyuna gönderme", variable=self.v_block,
                        style="Card.TCheckbutton").pack(anchor="w", pady=(4, 0))

        s = self.section(body, "Yalnızca şu tuş basılıyken (isteğe bağlı)")
        r = row(s)
        self.while_lbl = ttk.Label(r, text="", style="CardMono.TLabel")
        self.while_lbl.pack(side="left")
        self.while_btn = ttk.Button(r, text="Algıla", command=self._cap_while)
        self.while_btn.pack(side="left", padx=(12, 0))
        ttk.Button(r, text="Temizle", command=lambda: self._set_while(None)).pack(side="left", padx=(6, 0))
        hint(s, "Örnek: jiroskop yalnızca LT basılıyken fareyi hareket ettirsin.", pady=(6, 0))

        self._targets()
        self._set_while(self.while_inp)
        self.buttons(self._save)
        self.finish_setup()

    def _targets(self):
        src = _inv(model.ANALOG_SOURCES, self.v_src.get())
        vals = [model.ANALOG_TARGETS[t] for t in model.ANALOG_COMBOS[src]]
        self.tgt_cb.configure(values=vals)
        if self.v_tgt.get() not in vals:
            self.v_tgt.set(vals[0])
        tgt = _inv(model.ANALOG_TARGETS, self.v_tgt.get())
        text = ""
        if tgt.startswith("vpad"):
            text = "Bağlı kumandanın bir kopyası üzerinden oyuna gider."
        elif tgt == "flick":
            text = "Çubuğu ittiğin yöne anında döner. 360° için gereken fare hareketi Ayarlar'dan ayarlanır."
        if src == "mouse":
            text += (" " if text else "") + "Orijinal giriş engellenirse imleç hareket etmez."
        set_hint(self.tgt_hint, text)

    def _set_while(self, inp):
        self.while_inp = inp
        self.while_lbl.configure(text=model.input_name(inp) if inp else "Her zaman")

    def _cap_while(self):
        if self.capture and self.capture.active:
            self.capture.cancel()
        self.while_btn.configure(text="Bir tuşa bas…  (Esc: iptal)")

        def done(v):
            if self.while_btn.winfo_exists():
                self.while_btn.configure(text="Algıla")
            if v:
                self._set_while(v[0])
        self.capture = Capture(self.app, self, "source", done)

    def close(self):
        if self.capture and self.capture.active:
            self.capture.cancel()
        self.destroy()

    def _save(self):
        try:
            vals = {k: float(v.get().replace(",", ".")) for k, v in self.vars.items()}
        except ValueError:
            return self.fail("Ayarlar sayı olmalı.")
        a = dict(self.analog, source=_inv(model.ANALOG_SOURCES, self.v_src.get()),
                 target=_inv(model.ANALOG_TARGETS, self.v_tgt.get()), invert_y=self.v_inv.get(),
                 block=self.v_block.get(), **vals)
        a["while"] = self.while_inp
        v = model.valid_analog(a)
        if not v:
            return self.fail("Bu kaynak ve hedef birlikte kullanılamaz.")
        self.result = v
        self.close()
