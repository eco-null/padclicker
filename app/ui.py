"""Main window: profiles, mappings, analog mappings, profile settings, settings, tray icon. UI text is Turkish."""
import copy
import json
import queue
import threading
import time
import tkinter as tk
import winreg
from tkinter import colorchooser, filedialog, messagebox, ttk
from tkinter import font as tkfont

from . import drivers, model, winapi
from .editors import AnalogDialog, Dialog, MappingDialog, hint, lbl, row, scrolled_listbox
from .overlay import Overlay

DARK = {"bg": "#09090b", "surface": "#18181b", "alt": "#27272a", "border": "#27272a", "hover": "#3f3f46",
        "ctl_border": "#3f3f46", "sel": "#303036",
        "text": "#fafafa", "muted": "#a1a1aa", "pri_bg": "#fafafa", "pri_fg": "#18181b",
        "pri_hover": "#d4d4d8", "on": "#10b981", "warn": "#fbbf24", "danger": "#f87171"}
LIGHT = {"bg": "#f7f7f8", "surface": "#ffffff", "alt": "#f4f4f5", "border": "#e4e4e7", "hover": "#e4e4e7",
         "ctl_border": "#d4d4d8", "sel": "#e4e4e7",
         "text": "#09090b", "muted": "#52525b", "pri_bg": "#18181b", "pri_fg": "#fafafa",
         "pri_hover": "#3f3f46", "on": "#047857", "warn": "#b45309", "danger": "#b91c1c"}
_element_seq = 0
HOTKEYS = "F9 veya Back + Start: tümünü durdur   ·   F10: duraklat / sürdür   ·   Ctrl + Alt + 1-4: yuva"


def system_is_light():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 1
    except OSError:
        return False


def pick_font(candidates, fallback):
    fams = set(tkfont.families())
    return next((c for c in candidates if c in fams), fallback)


class App:
    def __init__(self, root, cfg, engine, notice="", minimized=False):
        self.root, self.cfg, self.engine = root, cfg, engine
        self.f_ui = pick_font(("Segoe UI Variable Text", "Segoe UI"), "TkDefaultFont")
        self.f_mono = pick_font(("Cascadia Mono", "Consolas"), "TkFixedFont")
        self.sel_profile = engine.profile["name"]
        self.snap = {}
        self.tray = None
        self.tray_q = queue.SimpleQueue()
        self.notice = ""
        self._notice_until = 0.0
        self._quitting = False
        if notice:
            self.say(notice, 15)
        root.title(model.APP)
        root.geometry("1240x760")
        root.minsize(1080, 620)
        ico = drivers.resource("padclicker.ico")
        if ico.exists():
            root.iconbitmap(default=str(ico))
        self._build_all()
        self._setup_tray()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(60, self._poll)
        root.after(500, self._poll_commands)
        if minimized:
            root.after(10, root.withdraw if self.tray else root.iconify)
        root.after(700, self._first_run_drivers)

    # =================================================================== theme and layout
    def _resolve_theme(self):
        t = self.cfg["settings"]["theme"]
        self.light = system_is_light() if t == "system" else t == "light"
        self.c = LIGHT if self.light else DARK

    def _build_all(self):
        self._resolve_theme()
        self._active_cache = None
        self._status_cache = None
        self._form_saved = None
        self._style()
        self._build()
        winapi.dark_titlebar(self.root, not self.light)
        self.overlay = Overlay(self.root, self.f_ui)
        self.overlay.crosshair(self.cfg["settings"]["crosshair"])
        self._refresh_profiles()
        self._refresh_profile_view()
        if self.snap:
            self._update_status()

    def rebuild(self):
        """Rebuilds the whole UI when the theme changes."""
        for w in self.root.winfo_children():
            w.destroy()
        self._build_all()

    def listbox_opts(self):
        c = self.c
        return dict(bg=c["surface"], fg=c["text"], selectbackground=c["alt"], selectforeground=c["text"],
                    highlightthickness=1, highlightbackground=c["border"], highlightcolor=c["border"],
                    borderwidth=0, relief="flat", font=(self.f_ui, 10), disabledforeground=c["muted"])

    def _style(self):
        c, s = self.c, ttk.Style()
        s.theme_use("clam")
        self.root.configure(bg=c["bg"])
        s.configure(".", background=c["bg"], foreground=c["text"], font=(self.f_ui, 10),
                    fieldbackground=c["alt"], bordercolor=c["border"], lightcolor=c["border"],
                    darkcolor=c["border"], troughcolor=c["alt"], focuscolor=c["muted"],
                    selectbackground=c["hover"], selectforeground=c["text"], insertcolor=c["text"])
        s.configure("TFrame", background=c["bg"])
        s.configure("Card.TFrame", background=c["surface"])
        s.configure("TLabel", background=c["bg"], foreground=c["text"])
        s.configure("Card.TLabel", background=c["surface"])
        s.configure("Title.TLabel", font=(self.f_ui, 15, "bold"))
        s.configure("Section.TLabel", font=(self.f_ui, 10, "bold"), background=c["surface"])
        s.configure("Side.TLabel", font=(self.f_ui, 10, "bold"))
        s.configure("Muted.TLabel", foreground=c["muted"])
        s.configure("CardMuted.TLabel", foreground=c["muted"], background=c["surface"])
        s.configure("Mono.TLabel", font=(self.f_mono, 9), foreground=c["muted"])
        s.configure("CardMono.TLabel", font=(self.f_mono, 10), background=c["surface"])
        s.configure("On.TLabel", foreground=c["on"], font=(self.f_ui, 10, "bold"))
        s.configure("Off.TLabel", foreground=c["muted"], font=(self.f_ui, 10, "bold"))
        s.configure("Warn.TLabel", foreground=c["warn"])
        s.configure("WarnBold.TLabel", foreground=c["warn"], font=(self.f_ui, 10, "bold"))
        s.configure("Danger.TLabel", foreground=c["danger"])
        s.configure("CardOn.TLabel", foreground=c["on"], background=c["surface"])
        s.configure("CardWarn.TLabel", foreground=c["warn"], background=c["surface"])
        s.configure("CardDanger.TLabel", foreground=c["danger"], background=c["surface"])
        cb = c["ctl_border"]
        s.configure("TButton", background=c["alt"], foreground=c["text"], padding=(12, 6), borderwidth=1,
                    relief="raised", bordercolor=cb, lightcolor=c["alt"], darkcolor=c["alt"])
        s.map("TButton", relief=[("pressed", "raised")])
        s.map("TButton", background=[("disabled", c["alt"]), ("pressed", c["hover"]), ("active", c["hover"])],
              lightcolor=[("pressed", c["hover"]), ("active", c["hover"])],
              darkcolor=[("pressed", c["hover"]), ("active", c["hover"])],
              bordercolor=[("disabled", c["border"])], foreground=[("disabled", c["muted"])])
        s.configure("Primary.TButton", background=c["pri_bg"], foreground=c["pri_fg"], font=(self.f_ui, 10, "bold"),
                    bordercolor=c["pri_bg"], lightcolor=c["pri_bg"], darkcolor=c["pri_bg"])
        s.map("Primary.TButton", background=[("pressed", c["pri_hover"]), ("active", c["pri_hover"])],
              lightcolor=[("pressed", c["pri_hover"]), ("active", c["pri_hover"])],
              darkcolor=[("pressed", c["pri_hover"]), ("active", c["pri_hover"])],
              bordercolor=[("pressed", c["pri_hover"]), ("active", c["pri_hover"])])
        s.configure("Danger.TButton", foreground=c["danger"])
        self._checkbox_style()
        field = dict(bordercolor=cb, lightcolor=c["alt"], darkcolor=c["alt"])
        s.configure("TEntry", foreground=c["text"], insertcolor=c["text"], padding=5, **field)
        s.map("TEntry", fieldbackground=[("disabled", c["surface"])], foreground=[("disabled", c["muted"])],
              bordercolor=[("focus", c["muted"])])
        s.configure("TSpinbox", foreground=c["text"], insertcolor=c["text"], arrowcolor=c["muted"], padding=5,
                    background=c["alt"], **field)
        s.map("TSpinbox", fieldbackground=[("disabled", c["surface"])], foreground=[("disabled", c["muted"])],
              arrowcolor=[("disabled", c["border"]), ("active", c["text"])], bordercolor=[("focus", c["muted"])])
        s.configure("TCombobox", foreground=c["text"], arrowcolor=c["muted"], background=c["alt"], padding=5, **field)
        s.map("TCombobox", fieldbackground=[("disabled", c["surface"]), ("readonly", c["alt"])],
              foreground=[("disabled", c["muted"]), ("readonly", c["text"])],
              background=[("active", c["hover"]), ("readonly", c["alt"])],
              arrowcolor=[("disabled", c["border"]), ("active", c["text"])], bordercolor=[("focus", c["muted"])],
              selectbackground=[("readonly", c["alt"])], selectforeground=[("readonly", c["text"])])
        s.configure("Treeview", background=c["surface"], foreground=c["text"], fieldbackground=c["surface"],
                    rowheight=32, borderwidth=0)
        s.configure("Treeview.Heading", background=c["surface"], foreground=c["muted"], relief="flat",
                    font=(self.f_ui, 9), padding=(8, 6), bordercolor=c["surface"], lightcolor=c["surface"],
                    darkcolor=c["border"])
        s.map("Treeview.Heading", background=[("active", c["surface"])])
        s.map("Treeview", background=[("selected", c["sel"])], foreground=[("selected", c["text"])])
        s.configure("Vertical.TScrollbar", background=c["alt"], troughcolor=c["surface"], bordercolor=c["surface"],
                    arrowcolor=c["muted"], lightcolor=c["alt"], darkcolor=c["alt"], gripcount=0, arrowsize=12)
        s.map("Vertical.TScrollbar", background=[("active", c["hover"])])
        s.configure("TNotebook", background=c["bg"], borderwidth=0, tabmargins=(0, 0, 0, 0))
        s.configure("TNotebook.Tab", background=c["bg"], foreground=c["muted"], padding=(16, 7), borderwidth=1,
                    bordercolor=c["border"], lightcolor=c["bg"])
        s.map("TNotebook.Tab", background=[("selected", c["surface"]), ("active", c["alt"])],
              foreground=[("selected", c["text"])], lightcolor=[("selected", c["surface"])],
              padding=[("selected", (16, 7))], expand=[("selected", (0, 0, 0, 0))])
        self.root.option_add("*TCombobox*Listbox.background", c["alt"])
        self.root.option_add("*TCombobox*Listbox.foreground", c["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", c["hover"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", c["text"])
        self.root.option_add("*TCombobox*Listbox.font", (self.f_ui, 10))

    def _checkbox_style(self):
        """Checkbox: filled square with a check mark, matching the brand (instead of clam's cross)."""
        global _element_seq
        from PIL import Image, ImageDraw, ImageTk
        c, s = self.c, ttk.Style()
        n = max(14, round(16 * self.root.winfo_fpixels("1i") / 96))
        gap = max(6, round(n * 0.5))  # gap between box and label
        big = n * 4

        def make(fill, line, check):
            im = Image.new("RGBA", (big + gap * 4, big), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle((2, 2, big - 3, big - 3), radius=big // 5, fill=fill, outline=line, width=max(4, big // 16))
            if check:
                d.line([(big * 0.26, big * 0.52), (big * 0.43, big * 0.68), (big * 0.75, big * 0.34)],
                       fill=check, width=max(6, big // 9), joint="curve")
            return ImageTk.PhotoImage(im.resize((n + gap, n), Image.LANCZOS), master=self.root)

        self._ind = {"off": make(c["alt"], "#a1a1aa" if self.light else "#52525b", None),
                     "on": make(c["pri_bg"], c["pri_bg"], c["pri_fg"]),
                     "off_dis": make(c["surface"], c["border"], None),
                     "on_dis": make(c["border"], c["border"], c["muted"])}
        _element_seq += 1
        name = f"pc{_element_seq}.indicator"
        s.element_create(name, "image", self._ind["off"],
                         ("disabled", "selected", self._ind["on_dis"]), ("disabled", self._ind["off_dis"]),
                         ("selected", self._ind["on"]), sticky="w")
        layout = [("Checkbutton.padding", {"sticky": "nswe", "children": [
            (name, {"side": "left", "sticky": ""}),
            ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                ("Checkbutton.label", {"sticky": "nswe"})]})]})]
        for st, bg in (("TCheckbutton", c["bg"]), ("Card.TCheckbutton", c["surface"])):
            s.layout(st, layout)
            s.configure(st, background=bg, foreground=c["text"], padding=(0, 2), focuscolor=bg)
            s.map(st, background=[("active", bg)], foreground=[("disabled", c["muted"])])

    def _card(self, parent):
        return tk.Frame(parent, bg=self.c["surface"], highlightthickness=1, highlightbackground=self.c["border"])

    def _build(self):
        root = self.root
        head = ttk.Frame(root, padding=(20, 14, 20, 10))
        head.pack(fill="x")
        ttk.Label(head, text=model.APP, style="Title.TLabel").pack(side="left")
        self.lbl_listen = ttk.Label(head, text="")
        self.lbl_listen.pack(side="left", padx=(16, 0))
        self.lbl_state = ttk.Label(head, text="", style="Muted.TLabel")
        self.lbl_state.pack(side="left", padx=(12, 0))
        ttk.Button(head, text="Tümünü durdur", style="Danger.TButton",
                   command=lambda: self.engine.call(self.engine.stop_all)).pack(side="right")
        self.btn_listen = ttk.Button(head, text="Duraklat", width=10, command=self._toggle_listening)
        self.btn_listen.pack(side="right", padx=(0, 8))
        ttk.Button(head, text="Ayarlar", command=self._settings).pack(side="right", padx=(0, 8))
        self.lbl_pads = ttk.Label(head, text="", style="Mono.TLabel")
        self.lbl_pads.pack(side="right", padx=(0, 16))

        body = ttk.Frame(root, padding=(20, 0, 20, 0))
        body.pack(fill="both", expand=True)

        side = ttk.Frame(body)
        side.pack(side="left", fill="y", padx=(0, 16))
        ttk.Label(side, text="Profiller", style="Side.TLabel").pack(anchor="w", pady=(0, 6))
        box, self.lb_prof = scrolled_listbox(side, self, 10, 28)
        box.configure(style="TFrame")
        box.pack(fill="both", expand=True)
        self.lb_prof.bind("<<ListboxSelect>>", self._on_profile_select)
        self.lb_prof.bind("<Double-1>", lambda _: self._activate_profile())
        g = ttk.Frame(side)
        g.pack(fill="x", pady=(8, 0))
        for i, (text, cmd) in enumerate((("Yeni", self._new_profile), ("Kopyala", self._copy_profile),
                                         ("Etkinleştir", self._activate_profile), ("Sil", self._delete_profile),
                                         ("İçe aktar", self._import_profile), ("Dışa aktar", self._export_profile))):
            ttk.Button(g, text=text, command=cmd).grid(row=i // 2, column=i % 2, sticky="we",
                                                       padx=(0, 4 if i % 2 == 0 else 0), pady=(0, 4))
        g.columnconfigure(0, weight=1, uniform="b")
        g.columnconfigure(1, weight=1, uniform="b")

        self.nb = ttk.Notebook(body)
        self.nb.pack(side="left", fill="both", expand=True)
        self._build_mappings_tab()
        self._build_analog_tab()
        self._build_profile_tab()
        self.nb.bind("<<NotebookTabChanged>>", lambda _: self.root.focus_set())

        foot = ttk.Frame(root, padding=(20, 8, 20, 12))
        foot.pack(fill="x")
        self.lbl_status = ttk.Label(foot, text="", style="Muted.TLabel")
        self.lbl_status.pack(side="left")
        ttk.Label(foot, text=HOTKEYS, style="Mono.TLabel").pack(side="right")

    def _tree(self, parent, cols):
        card = self._card(parent)
        card.pack(fill="both", expand=True)
        tv = ttk.Treeview(card, columns=[c[0] for c in cols], show="headings", selectmode="browse")
        for key, head, w, stretch in cols:
            tv.heading(key, text=head, anchor="w")
            tv.column(key, width=w, minwidth=50, anchor="w", stretch=stretch)
        tv.tag_configure("on", foreground=self.c["on"])
        sb = ttk.Scrollbar(card, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", pady=1)
        tv.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=1)
        empty = ttk.Label(card, style="CardMuted.TLabel", justify="center")
        return tv, empty

    def _build_mappings_tab(self):
        tab = ttk.Frame(self.nb, padding=(0, 10, 0, 0))
        self.nb.add(tab, text="Eşlemeler")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Button(bar, text="Yeni ekle", style="Primary.TButton", command=self._add_mapping).pack(side="left")
        self.map_btns = []
        for text, cmd in (("Düzenle", self._edit_mapping), ("Kopyala", self._copy_mapping),
                          ("Aç / kapat", self._toggle_mapping), ("Sil", self._delete_mapping)):
            b = ttk.Button(bar, text=text, command=cmd)
            b.pack(side="left", padx=(8, 0))
            self.map_btns.append(b)
        self.tv_map, self.empty_map = self._tree(tab, (
            ("layer", "Katman", 86, False), ("name", "Ad", 110, True), ("src", "Tuş", 230, True),
            ("act", "Ne zaman", 96, False), ("do", "Ne yapar", 190, True), ("turbo", "Turbo", 58, False),
            ("block", "Orijinal tuş", 88, False), ("state", "Durum", 62, False)))
        self.empty_map.configure(text="Bu profilde henüz eşleme yok.\n\"Yeni ekle\" ile bir tuşa görev ver.")
        self.tv_map.bind("<<TreeviewSelect>>", lambda _: self._update_map_buttons())
        self.tv_map.bind("<Double-1>", lambda _: self._edit_mapping())
        self.tv_map.bind("<Delete>", lambda _: self._delete_mapping())

    def _build_analog_tab(self):
        tab = ttk.Frame(self.nb, padding=(0, 10, 0, 0))
        self.nb.add(tab, text="Çubuk ve jiroskop")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Button(bar, text="Yeni ekle", style="Primary.TButton", command=self._add_analog).pack(side="left")
        self.an_btns = []
        for text, cmd in (("Düzenle", self._edit_analog), ("Sil", self._delete_analog)):
            b = ttk.Button(bar, text=text, command=cmd)
            b.pack(side="left", padx=(8, 0))
            self.an_btns.append(b)
        self.tv_an, self.empty_an = self._tree(tab, (
            ("src", "Kaynak", 150, True), ("tgt", "Hedef", 180, True), ("sens", "Hassasiyet", 84, False),
            ("dz", "Ölü bölge", 80, False), ("cond", "Ne zaman", 280, True)))
        self.empty_an.configure(text="Analog eşleme yok.\nÖrnek: sağ çubuk → fare imleci, jiroskop → fare imleci,\n"
                                     "fare hareketi → sanal sağ çubuk.")
        self.tv_an.bind("<<TreeviewSelect>>", lambda _: self._update_an_buttons())
        self.tv_an.bind("<Double-1>", lambda _: self._edit_analog())
        self.tv_an.bind("<Delete>", lambda _: self._delete_analog())
        zone = ttk.Frame(tab, padding=(0, 12, 0, 0))
        zone.pack(fill="x")
        ttk.Label(zone, text="Algılama eşikleri", style="Side.TLabel").pack(side="left", padx=(0, 8))
        self.v_zone = {}
        for key, label in (("stick_deadzone", "Çubuk yönü"), ("trigger_low", "Tetik yarım basış"),
                           ("trigger_high", "Tetik tam basış")):
            ttk.Label(zone, text=label, style="Muted.TLabel").pack(side="left", padx=(12, 6))
            v = self.v_zone[key] = tk.StringVar()
            ttk.Spinbox(zone, textvariable=v, from_=0.02, to=1.0, increment=0.05, width=6).pack(side="left")
        ttk.Button(zone, text="Uygula", command=self._apply_zones).pack(side="left", padx=(12, 0))

    def _build_profile_tab(self):
        tab = ttk.Frame(self.nb, padding=(0, 10, 0, 0))
        self.nb.add(tab, text="Profil ayarları")
        card = self._card(tab)
        card.pack(fill="both", expand=True)
        f = ttk.Frame(card, style="Card.TFrame", padding=(20, 16))
        f.pack(fill="both", expand=True)
        self.pv = {k: tk.StringVar() for k in ("name", "title", "slot", "vpad", "led", "effect", "app")}
        self.pb = {k: tk.BooleanVar() for k in ("hide", "pass")}

        def line(label, pady=(0, 12)):
            r = row(f, pady=pady)
            ttk.Label(r, text=label, style="Card.TLabel", width=22).pack(side="left", anchor="n", pady=(4, 0))
            col = ttk.Frame(r, style="Card.TFrame")
            col.pack(side="left", fill="x", expand=True)
            return col

        col = line("Ad")
        ttk.Entry(col, textvariable=self.pv["name"], width=32).pack(anchor="w")

        col = line("Uygulamalar")
        rr = row(col)
        self.cb_app = ttk.Combobox(rr, textvariable=self.pv["app"], width=50)
        self.cb_app.configure(postcommand=lambda: self.cb_app.configure(
            values=[f"{t} — {e}" for t, e in winapi.open_windows()]))
        self.cb_app.pack(side="left")
        ttk.Button(rr, text="Ekle", command=self._add_app).pack(side="left", padx=(6, 0))
        rr = row(col, pady=(6, 0))
        box, self.lb_apps = scrolled_listbox(rr, self, 3, 46)
        box.pack(side="left")
        ttk.Button(rr, text="Kaldır", command=self._remove_app).pack(side="left", padx=(6, 0), anchor="n")
        hint(col, "Bu uygulamalardan biri öndeyken profil kendiliğinden etkinleşir; diğer uygulamalarda "
                  "eşlemeler bekler. Açık pencerelerden seçebilir ya da exe adını yazabilirsin.", wrap=720, pady=(6, 0))

        col = line("Pencere başlığı")
        rr = row(col)
        ttk.Entry(rr, textvariable=self.pv["title"], width=32).pack(side="left")
        lbl(rr, "Başlıkta bu metin geçerse de etkinleşir (isteğe bağlı).", padx=(10, 0))

        col = line("Yuva")
        rr = row(col)
        ttk.Combobox(rr, textvariable=self.pv["slot"], state="readonly", width=8,
                     values=["Yok", "1", "2", "3", "4"]).pack(side="left")
        lbl(rr, "Ctrl + Alt + yuva numarası ile bu profile geçilir.", padx=(10, 0))

        col = line("Sanal kumanda")
        rr = row(col)
        ttk.Combobox(rr, textvariable=self.pv["vpad"], state="readonly", width=14,
                     values=list(model.VPAD_KINDS.values())).pack(side="left")
        ttk.Checkbutton(rr, text="Eşlenmemiş tuşları sanal kumandaya aktar", variable=self.pb["pass"],
                        style="Card.TCheckbutton").pack(side="left", padx=(14, 0))

        col = line("Gerçek kumanda")
        ttk.Checkbutton(col, text="Oyundan gizle (oyun yalnızca sanal kumandayı görür; HidHide gerekir)",
                        variable=self.pb["hide"], style="Card.TCheckbutton").pack(anchor="w", pady=(3, 0))
        hint(col, "Otomatik: kumanda tuşu gönderen bir eşleme varsa bağlı kumandanın kopyası açılır; HidHide "
                  "kuruluysa gerçek kumanda kendiliğinden gizlenir.", wrap=720, pady=(4, 0))

        col = line("Kumanda ışığı")
        rr = row(col)
        self.led_swatch = tk.Label(rr, width=3, bg=self.c["alt"], relief="flat", highlightthickness=1,
                                   highlightbackground=self.c["border"])
        self.led_swatch.pack(side="left", ipady=3)
        ttk.Button(rr, text="Renk seç", command=self._pick_led).pack(side="left", padx=(8, 0))
        ttk.Button(rr, text="Varsayılan", command=lambda: self._set_led("")).pack(side="left", padx=(6, 0))
        lbl(rr, "DualShock 4 ve DualSense'te çalışır.", padx=(10, 0))

        col = line("DualSense tetik efekti")
        ttk.Combobox(col, textvariable=self.pv["effect"], state="readonly", width=20,
                     values=list(model.TRIGGER_EFFECTS.values())).pack(anchor="w")

        r = row(f, pady=(6, 0))
        ttk.Button(r, text="Profili kaydet", style="Primary.TButton", command=self._save_profile_form).pack(side="left")
        self.prof_msg = ttk.Label(r, text="", style="CardMuted.TLabel")
        self.prof_msg.pack(side="left", padx=(12, 0))

    # =================================================================== helpers
    def say(self, text, seconds=8):
        """Shows a short-lived message in the status line."""
        self.notice = text
        self._notice_until = time.monotonic() + seconds

    def profile(self, name=None):
        name = name or self.sel_profile
        return next((p for p in self.cfg["profiles"] if p["name"] == name), self.cfg["profiles"][0])

    def _commit(self):
        """Validates, saves and sends the settings to the engine."""
        self.cfg = model.validate(copy.deepcopy(self.cfg))
        try:
            model.save(self.cfg)
        except OSError as e:
            self.say(f"Ayarlar kaydedilemedi: {e}")
        self.engine.call(self.engine.set_config, copy.deepcopy(self.cfg))
        names = [p["name"] for p in self.cfg["profiles"]]
        if self.sel_profile not in names:
            self.sel_profile = names[0]
        self._refresh_profiles()
        self._refresh_profile_view()

    def _modal(self, dialog_cls, *args):
        self.engine.call(self.engine.set_suspended, True)
        try:
            d = dialog_cls(self, *args)
            self.root.wait_window(d)
            return d.result
        finally:
            self.engine.call(self.engine.set_suspended, False)

    # =================================================================== profiles
    def _refresh_profiles(self):
        active = self.snap.get("profile", self.engine.profile["name"])
        self.lb_prof.delete(0, "end")
        for i, p in enumerate(self.cfg["profiles"]):
            parts = [p["name"]]
            if p["slot"]:
                parts.append(f"Yuva {p['slot']}")
            if p["apps"] or p["title"]:
                parts.append("Otomatik")
            self.lb_prof.insert("end", ("● " if p["name"] == active else "   ") + "  ·  ".join(parts))
            if p["name"] == self.sel_profile:
                self.lb_prof.selection_set(i)
                self.lb_prof.see(i)

    def _on_profile_select(self, _=None):
        sel = self.lb_prof.curselection()
        if not sel:
            return
        name = self.cfg["profiles"][sel[0]]["name"]
        if name == self.sel_profile:
            return
        if self._form_dirty():
            ans = messagebox.askyesnocancel(
                model.APP, "Profil ayarlarında kaydedilmemiş değişiklikler var. Kaydedilsin mi?", parent=self.root)
            if ans is None:
                self._refresh_profiles()
                return
            if ans and not self._save_profile_form():
                self._refresh_profiles()
                return
        self.sel_profile = name
        self._refresh_profiles()
        self._refresh_profile_view()

    def _unique(self, base):
        names = {p["name"].lower() for p in self.cfg["profiles"]}
        name, n = base, 2
        while name.lower() in names:
            name, n = f"{base} {n}", n + 1
        return name

    def _new_profile(self):
        p = model.new_profile(self._unique("Yeni profil"))
        self.cfg["profiles"].append(p)
        self.sel_profile = p["name"]
        self._commit()
        self.nb.select(2)

    def _copy_profile(self):
        p = copy.deepcopy(self.profile())
        p["name"] = self._unique(p["name"] + " (kopya)")
        p["slot"] = 0
        for m in p["mappings"] + p["analog"]:
            m["id"] = model.new_id()
        self.cfg["profiles"].append(p)
        self.sel_profile = p["name"]
        self._commit()

    def _delete_profile(self):
        if len(self.cfg["profiles"]) == 1:
            return messagebox.showinfo(model.APP, "En az bir profil kalmalı.", parent=self.root)
        p = self.profile()
        if not messagebox.askyesno(model.APP, f"\"{p['name']}\" profili silinsin mi? Bu işlem geri alınamaz.",
                                   parent=self.root):
            return
        self.cfg["profiles"].remove(p)
        self.sel_profile = self.cfg["profiles"][0]["name"]
        self._commit()

    def _activate_profile(self):
        self.engine.call(self.engine.select_profile_now, self.sel_profile)

    def _import_profile(self):
        path = filedialog.askopenfilename(parent=self.root, title="Profil içe aktar",
                                          filetypes=[("padclicker profili", "*.json"), ("Tüm dosyalar", "*.*")])
        if not path:
            return
        try:
            p = model.import_profile(path, [x["name"] for x in self.cfg["profiles"]])
        except (OSError, ValueError) as e:
            return messagebox.showerror(model.APP, f"Profil içe aktarılamadı.\n\n{e}", parent=self.root)
        p["slot"] = 0
        self.cfg["profiles"].append(p)
        self.sel_profile = p["name"]
        self._commit()
        self.say(f"\"{p['name']}\" profili içe aktarıldı.")

    def _export_profile(self):
        p = self.profile()
        path = filedialog.asksaveasfilename(parent=self.root, title="Profili dışa aktar", defaultextension=".json",
                                            initialfile=f"{p['name']}.padclicker.json",
                                            filetypes=[("padclicker profili", "*.json")])
        if path:
            try:
                model.export_profile(p, path)
                self.say(f"\"{p['name']}\" profili dışa aktarıldı.")
            except OSError as e:
                messagebox.showerror(model.APP, f"Dosya kaydedilemedi.\n\n{e}", parent=self.root)

    # =================================================================== profile view
    def _refresh_profile_view(self):
        p = self.profile()
        self._active_cache = None
        tv = self.tv_map
        sel = tv.selection()
        tv.delete(*tv.get_children())
        for m in sorted(p["mappings"], key=lambda m: m["layer"]):
            tv.insert("", "end", iid=m["id"], values=(
                model.LAYERS[m["layer"]], m["name"] or "—", model.source_name(m["source"]),
                model.ACTIVATORS_SHORT[m["activator"]], model.action_name(m["action"]),
                f'{m["turbo"]:g} sn' if m["turbo"] else "—", "Engellenir" if m["block"] else "Geçer", ""))
        if sel and tv.exists(sel[0]):
            tv.selection_set(sel[0])
        self._place_empty(self.empty_map, p["mappings"])
        self._update_map_buttons()

        ta = self.tv_an
        ta.delete(*ta.get_children())
        for a in p["analog"]:
            ta.insert("", "end", iid=a["id"], values=(
                model.ANALOG_SOURCES[a["source"]], model.ANALOG_TARGETS[a["target"]], f'{a["sens"]:g}',
                f'{a["deadzone"]:g}', (model.input_name(a["while"]) + " basılıyken") if a["while"] else "Her zaman"))
        self._place_empty(self.empty_an, p["analog"])
        self._update_an_buttons()
        for k, v in self.v_zone.items():
            v.set(f"{p[k]:g}")

        self.pv["name"].set(p["name"])
        self.pv["title"].set(p["title"])
        self.pv["slot"].set(str(p["slot"]) if p["slot"] else "Yok")
        self.pv["vpad"].set(model.VPAD_KINDS[p["vpad"]])
        self.pv["effect"].set(model.TRIGGER_EFFECTS[p["trigger_effect"]])
        self.pv["app"].set("")
        self.pb["hide"].set(p["hide_pad"])
        self.pb["pass"].set(p["passthrough"])
        self.apps = list(p["apps"])
        self._refresh_apps()
        self._set_led(p["led"])
        self.prof_msg.configure(text="")
        self._form_saved = self._form_state()

    def _form_state(self):
        return (tuple(v.get() for k, v in sorted(self.pv.items()) if k != "app"),
                tuple(v.get() for _, v in sorted(self.pb.items())), tuple(self.apps))

    def _form_dirty(self):
        return self._form_saved is not None and self._form_state() != self._form_saved

    @staticmethod
    def _place_empty(label, items):
        if items:
            label.place_forget()
        else:
            label.place(relx=0.5, rely=0.5, anchor="center")

    def _refresh_apps(self):
        self.lb_apps.delete(0, "end")
        for a in self.apps:
            self.lb_apps.insert("end", a)

    def _add_app(self):
        v = self.pv["app"].get().strip()
        if " — " in v:
            v = v.rsplit(" — ", 1)[1]
        v = v.lower()
        if v and not v.endswith(".exe"):
            v += ".exe"
        if v and v not in self.apps:
            self.apps.append(v)
            self._refresh_apps()
        self.pv["app"].set("")

    def _remove_app(self):
        s = self.lb_apps.curselection()
        if s:
            del self.apps[s[0]]
            self._refresh_apps()

    def _set_led(self, color):
        self.pv["led"].set(color)
        self.led_swatch.configure(bg=color or self.c["alt"])

    def _pick_led(self):
        col = colorchooser.askcolor(color=self.pv["led"].get() or "#10b981", parent=self.root, title="Kumanda ışığı")
        if col and col[1]:
            self._set_led(col[1])

    def _save_profile_form(self):
        p = self.profile()
        old = p["name"]
        name = self.pv["name"].get().strip()
        if not name:
            self.prof_msg.configure(text="Profil adı boş olamaz.", style="CardDanger.TLabel")
            return False
        if name.lower() != old.lower() and name.lower() in {x["name"].lower() for x in self.cfg["profiles"]}:
            self.prof_msg.configure(text="Bu adda bir profil zaten var.", style="CardDanger.TLabel")
            return False
        slot = 0 if self.pv["slot"].get() == "Yok" else int(self.pv["slot"].get())
        if slot:
            for other in self.cfg["profiles"]:
                if other is not p and other["slot"] == slot:
                    other["slot"] = 0
        p.update(name=name, title=self.pv["title"].get().strip(), slot=slot, apps=list(self.apps),
                 vpad=next(k for k, v in model.VPAD_KINDS.items() if v == self.pv["vpad"].get()),
                 trigger_effect=next(k for k, v in model.TRIGGER_EFFECTS.items() if v == self.pv["effect"].get()),
                 hide_pad=self.pb["hide"].get(), passthrough=self.pb["pass"].get(), led=self.pv["led"].get())
        if name != old:
            s = self.cfg["settings"]
            for k in ("default_profile", "active_profile"):
                if s[k] == old:
                    s[k] = name
            if self.snap.get("profile") == old:
                s["active_profile"] = name
            for q in self.cfg["profiles"]:
                for m in q["mappings"]:
                    a = m["action"]
                    if a["type"] == "profile" and a["name"] == old:
                        a["name"] = name
        self.sel_profile = name
        self.say("")
        if p["hide_pad"] and not drivers.installed("hidhide"):
            self.say("Kumandayı gizlemek için HidHide gerekli: Ayarlar > Sürücüler.")
        elif p["vpad"] != "none" and not drivers.installed("vigem"):
            self.say("Sanal kumanda için güncel ViGEmBus gerekli: Ayarlar > Sürücüler.")
        self._commit()
        self.prof_msg.configure(text="Kaydedildi.", style="CardOn.TLabel")
        return True

    def _apply_zones(self):
        p = self.profile()
        try:
            vals = {k: float(v.get().replace(",", ".")) for k, v in self.v_zone.items()}
        except ValueError:
            self.say("Eşik değerleri 0 ile 1 arasında bir sayı olmalı.")
            return
        p.update(vals)
        self._commit()
        self.say("Algılama eşikleri uygulandı.")

    # =================================================================== mappings
    def _sel_map(self):
        s = self.tv_map.selection()
        return next((m for m in self.profile()["mappings"] if s and m["id"] == s[0]), None)

    def _update_map_buttons(self):
        st = ["!disabled"] if self.tv_map.selection() else ["disabled"]
        for b in self.map_btns:
            b.state(st)

    def _add_mapping(self):
        m = self._modal(MappingDialog, None, self.profile())
        if m:
            self.profile()["mappings"].append(m)
            self._commit()
            if self.tv_map.exists(m["id"]):
                self.tv_map.selection_set(m["id"])
                self.tv_map.see(m["id"])

    def _edit_mapping(self):
        m = self._sel_map()
        if not m:
            return
        new = self._modal(MappingDialog, m, self.profile())
        if new:
            ms = self.profile()["mappings"]
            ms[ms.index(m)] = new
            self._commit()

    def _copy_mapping(self):
        m = self._sel_map()
        if m:
            n = copy.deepcopy(m)
            n["id"] = model.new_id()
            n["name"] = (m["name"] or "Eşleme") + " (kopya)"
            self.profile()["mappings"].append(n)
            self._commit()

    def _delete_mapping(self):
        m = self._sel_map()
        if m and messagebox.askyesno(model.APP, "Seçili eşleme silinsin mi?", parent=self.root):
            self.profile()["mappings"].remove(m)
            self._commit()

    def _toggle_mapping(self):
        m = self._sel_map()
        if not m:
            return
        if self.profile()["name"] != self.snap.get("profile"):
            self.say("Bu profil etkin değil. Önce \"Etkinleştir\"e bas.")
            return
        self.engine.call(self.engine.toggle_mapping, m["id"])

    # =================================================================== analog
    def _sel_an(self):
        s = self.tv_an.selection()
        return next((a for a in self.profile()["analog"] if s and a["id"] == s[0]), None)

    def _update_an_buttons(self):
        st = ["!disabled"] if self.tv_an.selection() else ["disabled"]
        for b in self.an_btns:
            b.state(st)

    def _add_analog(self):
        a = self._modal(AnalogDialog, None)
        if a:
            self.profile()["analog"].append(a)
            self._commit()

    def _edit_analog(self):
        a = self._sel_an()
        if not a:
            return
        new = self._modal(AnalogDialog, a)
        if new:
            lst = self.profile()["analog"]
            lst[lst.index(a)] = new
            self._commit()

    def _delete_analog(self):
        a = self._sel_an()
        if a and messagebox.askyesno(model.APP, "Seçili analog eşleme silinsin mi?", parent=self.root):
            self.profile()["analog"].remove(a)
            self._commit()

    # =================================================================== status
    def _toggle_listening(self):
        self.engine.call(lambda: self.engine.set_listening(not self.engine.listening))

    def _poll(self):
        try:
            while True:
                try:
                    ev = self.engine.ui.get_nowait()
                except queue.Empty:
                    break
                kind = ev[0]
                if kind == "toast":
                    self.overlay.toast(ev[1])
                elif kind == "radial_show":
                    self.overlay.radial_show(ev[1])
                elif kind == "radial_sel":
                    self.overlay.radial_sel(ev[1])
                elif kind == "radial_hide":
                    self.overlay.radial_hide()
            while True:
                try:
                    self._tray_action(self.tray_q.get_nowait())
                except queue.Empty:
                    break
            if self.notice and time.monotonic() > self._notice_until:
                self.notice = ""
            snap = self.engine.snapshot
            if snap and snap is not self.snap:
                prev = self.snap
                self.snap = snap
                if prev.get("profile") != snap["profile"]:
                    self._refresh_profiles()
                self._update_status()
        finally:
            if not self._quitting:
                self.root.after(60, self._poll)

    def _update_status(self):
        s = self.snap
        key = (s["listening"], s["paused"], s["profile"], s["layer"], tuple(s["pads"]), s["error"], s["notice"],
               s["vpad"], s["hid"], self.notice)
        if key != self._status_cache:
            self._status_cache = key
            if not s["listening"]:
                self.lbl_listen.configure(text="○ Duraklatıldı", style="Off.TLabel")
            elif s["paused"]:
                self.lbl_listen.configure(text="● Beklemede", style="WarnBold.TLabel")
            else:
                self.lbl_listen.configure(text="● Etkin", style="On.TLabel")
            parts = [f"Profil: {s['profile']}", model.LAYERS[s["layer"]]]
            if s["vpad"]:
                parts.append(("Kumanda kopyası: " if s.get("mirror") else "Sanal kumanda: ") + s["vpad"])
            if s["hid"]:
                parts.append("Kumanda gizli")
            self.lbl_state.configure(text="  ·  ".join(parts))
            self.btn_listen.configure(text="Duraklat" if s["listening"] else "Sürdür")
            pads = s["pads"]
            text = ", ".join(pads) if pads else "Kumanda bağlı değil"
            self.lbl_pads.configure(text=text if len(text) <= 48 else text[:47] + "…")
            if s["error"]:
                self.lbl_status.configure(text=s["error"], style="Danger.TLabel")
            elif self.notice or s["notice"]:
                self.lbl_status.configure(text=self.notice or s["notice"], style="Warn.TLabel")
            elif not s["listening"]:
                self.lbl_status.configure(text="Eşlemeler duraklatıldı. Sürdürmek için F10'a bas.", style="Muted.TLabel")
            elif s["paused"]:
                self.lbl_status.configure(text="Profilin uygulaması önde değil; eşlemeler bekliyor.", style="Muted.TLabel")
            else:
                self.lbl_status.configure(text="Hazır", style="Muted.TLabel")
            if self.tray:
                try:
                    self.tray.update_menu()
                except Exception:
                    pass
        active = frozenset(s["active"]) if s["profile"] == self.profile()["name"] else frozenset()
        if active != self._active_cache:
            self._active_cache = active
            for iid in self.tv_map.get_children():
                on = iid in active
                self.tv_map.set(iid, "state", "● Açık" if on else "")
                self.tv_map.item(iid, tags=("on",) if on else ())

    # =================================================================== settings / drivers
    def _settings(self):
        d = SettingsDialog(self)
        self.root.wait_window(d)
        if d.result:
            old_theme = self.cfg["settings"]["theme"]
            self.cfg["settings"].update(d.result)
            self._commit()
            self.overlay.crosshair(self.cfg["settings"]["crosshair"])
            if self.cfg["settings"]["theme"] != old_theme:
                self.rebuild()

    def _first_run_drivers(self):
        s = self.cfg["settings"]
        if s["drivers_asked"]:
            return
        s["drivers_asked"] = True
        self._commit()
        if drivers.missing():
            DriverDialog(self, drivers.missing())

    def install_drivers(self, which, on_done=None):
        return DriverDialog(self, which, on_done)

    # =================================================================== tray / commands
    def _setup_tray(self):
        try:
            import pystray
            from PIL import Image
            png = drivers.resource("padclicker.png")
            image = Image.open(png) if png.exists() else Image.new("RGB", (64, 64), "#09090b")
            q = self.tray_q
            item, Menu = pystray.MenuItem, pystray.Menu
            menu = Menu(item("Göster", lambda: q.put("show"), default=True),
                        item("Eşlemeler etkin", lambda: q.put("listen"),
                             checked=lambda _: bool(self.snap.get("listening", True))),
                        item("Tümünü durdur", lambda: q.put("stop")),
                        Menu.SEPARATOR,
                        item("Çıkış", lambda: q.put("quit")))
            self.tray = pystray.Icon(model.APP, image, model.APP, menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None

    def _tray_action(self, a):
        if a == "show":
            self.show()
        elif a == "listen":
            self._toggle_listening()
        elif a == "stop":
            self.engine.call(self.engine.stop_all)
        elif a == "quit":
            self.quit()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _poll_commands(self):
        path = model.config_path().with_name("command.json")
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                path.unlink()
                self.run_command(data)
        except (OSError, ValueError):
            pass
        if not self._quitting:
            self.root.after(500, self._poll_commands)

    def run_command(self, data):
        cmd, arg = data.get("cmd"), data.get("arg")
        if cmd == "show":
            self.show()
        elif cmd == "profile" and arg:
            self.engine.call(self.engine.select_profile_now, arg)
        elif cmd == "stop":
            self.engine.call(self.engine.stop_all)
        elif cmd == "toggle":
            self._toggle_listening()
        elif cmd == "quit":
            self.quit()

    def _on_close(self):
        if self.cfg["settings"]["close_to_tray"] and self.tray:
            self.root.withdraw()
            self.overlay.toast("padclicker sistem tepsisinde çalışmaya devam ediyor")
        else:
            self.quit()

    def quit(self):
        if self._quitting:
            return
        self._quitting = True
        active = self.snap.get("profile")
        if active and any(p["name"] == active for p in self.cfg["profiles"]):
            self.cfg["settings"]["active_profile"] = active
            try:
                model.save(self.cfg)
            except OSError:
                pass
        self.engine.stop()
        self.engine.join(5)
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()


class SettingsDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Ayarlar")
        s = copy.deepcopy(app.cfg["settings"])
        body = ttk.Frame(self, padding=(18, 16, 18, 4))
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", anchor="n")
        right = ttk.Frame(body)
        right.pack(side="left", fill="both", padx=(12, 0), anchor="n")

        g = self.section(left, "Genel")
        self.b = {}
        for k, text in (("autodetect", "Öndeki uygulamaya göre profili otomatik değiştir"),
                        ("overlay", "Ekranda bildirim göster (profil, katman, aç / kapat)"),
                        ("close_to_tray", "Pencere kapatılınca sistem tepsisinde çalışmaya devam et"),
                        ("start_minimized", "Küçültülmüş olarak başlat"),
                        ("always_admin", "Her zaman yönetici olarak başlat"),
                        ("restore_cursor", "Belirli bir noktaya tıkladıktan sonra imleci geri getir")):
            self.b[k] = tk.BooleanVar(value=s[k])
            ttk.Checkbutton(g, text=text, variable=self.b[k], style="Card.TCheckbutton").pack(anchor="w", pady=(0, 5))
        hint(g, "Oyun yönetici olarak çalışıyorsa padclicker da yönetici olarak çalışmalı.", wrap=400)
        r = row(g, pady=(10, 0))
        ttk.Label(r, text="Varsayılan profil", style="Card.TLabel", width=18).pack(side="left")
        self.v_def = tk.StringVar(value=s["default_profile"])
        ttk.Combobox(r, textvariable=self.v_def, state="readonly", width=22,
                     values=[p["name"] for p in app.cfg["profiles"]]).pack(side="left")
        hint(g, "Otomatik değiştirmede, hiçbir profilin uygulaması önde değilken kullanılır.", wrap=400, pady=(4, 0))

        g = self.section(left, "Görünüm ve zamanlama")
        r = row(g)
        ttk.Label(r, text="Tema", style="Card.TLabel", width=34).pack(side="left")
        self.v_theme = tk.StringVar(value=model.THEMES[s["theme"]])
        ttk.Combobox(r, textvariable=self.v_theme, state="readonly", width=14,
                     values=list(model.THEMES.values())).pack(side="left")
        self.n = {}
        for k, text, lo, hi, inc in (("tap_window_ms", "Çift / üç basış aralığı (ms)", 100, 1000, 25),
                                     ("long_press_ms", "Uzun basış süresi (ms)", 150, 3000, 50),
                                     ("counts_per_360", "Flick Stick: 360° için fare hareketi", 100, 100000, 100)):
            r = row(g, pady=(8, 0))
            ttk.Label(r, text=text, style="Card.TLabel", width=34).pack(side="left")
            v = self.n[k] = tk.StringVar(value=str(s[k]))
            ttk.Spinbox(r, textvariable=v, from_=lo, to=hi, increment=inc, width=10).pack(side="left")

        c = s["crosshair"]
        g = self.section(right, "Nişangah")
        self.v_ch = tk.BooleanVar(value=c["enabled"])
        ttk.Checkbutton(g, text="Ekranın ortasında nişangah göster", variable=self.v_ch,
                        style="Card.TCheckbutton").pack(anchor="w")
        r = row(g, pady=(8, 0))
        ttk.Label(r, text="Şekil", style="Card.TLabel", width=10).pack(side="left")
        self.v_shape = tk.StringVar(value=model.CROSSHAIR_SHAPES[c["shape"]])
        ttk.Combobox(r, textvariable=self.v_shape, state="readonly", width=14,
                     values=list(model.CROSSHAIR_SHAPES.values())).pack(side="left")
        self.ch = {}
        for k, text, lo, hi in (("size", "Boyut", 6, 200), ("thickness", "Kalınlık", 1, 10), ("gap", "Boşluk", 0, 50)):
            r = row(g, pady=(6, 0))
            ttk.Label(r, text=text, style="Card.TLabel", width=10).pack(side="left")
            v = self.ch[k] = tk.StringVar(value=str(c[k]))
            ttk.Spinbox(r, textvariable=v, from_=lo, to=hi, increment=1, width=6).pack(side="left")
            lbl(r, "piksel", padx=(6, 0))
        r = row(g, pady=(8, 0))
        ttk.Label(r, text="Renk", style="Card.TLabel", width=10).pack(side="left")
        self.v_color = c["color"]
        self.sw = tk.Label(r, width=3, bg=self.v_color, highlightthickness=1, highlightbackground=self.c["border"])
        self.sw.pack(side="left", ipady=3)
        ttk.Button(r, text="Renk seç", command=self._color).pack(side="left", padx=(8, 0))
        hint(g, "Oyun \"pencereli tam ekran\" modundayken görünür.", pady=(8, 0))

        g = self.section(right, "Sürücüler")
        self.drv = {}
        for w in drivers.INSTALLERS:
            r = row(g, pady=(0, 6))
            ttk.Label(r, text=drivers.NAMES[w], style="Card.TLabel", width=26).pack(side="left")
            st = ttk.Label(r, text="", width=13)
            st.pack(side="left")
            btn = ttk.Button(r, text="Kur", width=11, command=lambda w=w: self._install(w))
            btn.pack(side="left")
            self.drv[w] = (st, btn)
        hint(g, "Sanal kumanda ve kumanda gizleme bu sürücüleri kullanır. Kurulum Windows onayı ister; "
                "HidHide'dan sonra yeniden başlatma gerekebilir.", wrap=380, pady=(2, 0))
        self._drv_refresh()
        self.buttons(self._save)
        self.finish_setup()

    def _drv_refresh(self):
        look = {"ok": ("Kurulu", "CardOn.TLabel", "Yeniden kur"), "old": ("Eski sürüm", "CardWarn.TLabel", "Güncelle"),
                "missing": ("Kurulu değil", "CardMuted.TLabel", "Kur")}
        for w, (st, btn) in self.drv.items():
            text, style, action = look[drivers.status(w)]
            st.configure(text=text, style=style)
            btn.configure(text=action)

    def _install(self, w):
        self.grab_release()
        d = self.app.install_drivers([w], on_done=lambda: self.winfo_exists() and self._drv_refresh())
        self.wait_window(d)
        if self.winfo_exists():
            self.grab_set()

    def _color(self):
        col = colorchooser.askcolor(color=self.v_color, parent=self, title="Nişangah rengi")
        if col and col[1]:
            self.v_color = col[1]
            self.sw.configure(bg=self.v_color)

    def _save(self):
        try:
            nums = {k: int(float(v.get().replace(",", "."))) for k, v in self.n.items()}
            ch = {k: int(float(v.get().replace(",", "."))) for k, v in self.ch.items()}
        except ValueError:
            return self.fail("Sayı alanlarına yalnızca sayı yazılabilir.")
        res = {k: v.get() for k, v in self.b.items()}
        res.update(nums, default_profile=self.v_def.get(),
                   theme=next(k for k, v in model.THEMES.items() if v == self.v_theme.get()))
        res["crosshair"] = dict(enabled=self.v_ch.get(), color=self.v_color,
                                shape=next(k for k, v in model.CROSSHAIR_SHAPES.items() if v == self.v_shape.get()), **ch)
        self.result = res
        self.destroy()


class DriverDialog(Dialog):
    """Installs drivers one by one in the background and shows the result."""

    def __init__(self, app, which, on_done=None):
        super().__init__(app, "Sürücü kurulumu")
        self.which, self.on_done = list(which), on_done
        self.busy = True
        body = ttk.Frame(self, padding=(18, 16, 18, 4))
        body.pack(fill="both", expand=True)
        s = self.section(body, "Sanal kumanda sürücüleri")
        ttk.Label(s, text="Kurulacak: " + ", ".join(drivers.NAMES[w] for w in self.which),
                  style="Card.TLabel").pack(anchor="w")
        hint(s, "Her biri için Windows onay isteyecek; sürücü yayımcısı için ayrıca \"Yükle\" onayı da "
                "istenebilir. Kurulum birkaç saniye sürer.", wrap=380, pady=(4, 0))
        self.lbl = ttk.Label(s, text="Başlıyor…", style="CardMuted.TLabel", justify="left", wraplength=380)
        self.lbl.pack(anchor="w", pady=(12, 0))
        bar = ttk.Frame(self, padding=(18, 6, 18, 16))
        bar.pack(fill="x")
        self.btn = ttk.Button(bar, text="Tamam", style="Primary.TButton", command=self.close)
        self.btn.pack(side="right")
        self.btn.state(["disabled"])
        self.finish_setup()
        self.results = []
        threading.Thread(target=self._run, daemon=True).start()

    def close(self):
        if not self.busy:
            self.destroy()

    def _run(self):
        for w in self.which:
            self.after(0, lambda w=w: self.lbl.configure(text=f"{drivers.NAMES[w]} kuruluyor…"))
            self.results.append(drivers.install(w))
        self.after(0, self._done)

    def _done(self):
        self.busy = False
        ok = all(r[0] for r in self.results)
        self.lbl.configure(text="\n".join(r[2] for r in self.results), style="CardOn.TLabel" if ok else "CardWarn.TLabel")
        self.btn.state(["!disabled"])
        if any(r[0] for r in self.results):
            self.app.engine.call(self.app.engine._apply_devices)
        if self.on_done:
            self.on_done()
