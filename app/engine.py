"""Mapping engine: reads inputs, resolves activators, produces outputs. Runs on its own thread."""
import heapq
import itertools
import math
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque

from . import model, winapi
from .model import VK_F9, VK_F10

TICK = 0.004
TAP_S = 0.035      # press-to-release gap (games can miss a press that lasts one frame)
SETTLE_S = 0.015   # wait after moving the cursor
VPAD_TAP_S = 0.06
TAP_TYPES = {"key", "mouse", "macro", "vpad", "profile", "launch", "none", "shift"}
PANIC = {("pad", "back"), ("pad", "start")}
CTRL = {("key", 0xA2), ("key", 0xA3)}
ALT = {("key", 0xA4), ("key", 0xA5)}


class Outputs:
    """Real outputs. Tests replace this with a fake."""

    def key(self, vk, up):
        winapi.key(vk, up)

    def mouse(self, code, up):
        winapi.mouse_button(code, up)

    def move_abs(self, x, y):
        winapi.move_abs(x, y)

    def move_rel(self, dx, dy):
        winapi.move_rel(dx, dy)

    def cursor(self):
        return winapi.cursor_pos()

    def launch(self, path, args):
        cmd = f'"{path}" {args}'.strip()
        threading.Thread(target=lambda: subprocess.Popen(cmd, cwd=os.path.dirname(path) or None),
                         daemon=True).start()


class Group:
    """Mappings that share one source (key or shortcut); multi-tap and long press are resolved here."""
    __slots__ = ("inputs", "maps", "down", "down_t", "count", "last_release", "long_fired", "resolve_at")

    def __init__(self, inputs):
        self.inputs = inputs
        self.maps = {}
        self.down = False
        self.down_t = 0.0
        self.count = 0
        self.last_release = -1e9
        self.long_fired = False
        self.resolve_at = None


class Runtime:
    __slots__ = ("active", "next", "busy", "restore")

    def __init__(self):
        self.active = False
        self.next = 0.0
        self.busy = False
        self.restore = None


class Engine(threading.Thread):
    def __init__(self, cfg, outputs=None, hook=None, pads=None, vpad_factory=None, hidhide=None, ui=None):
        super().__init__(daemon=True, name="engine")
        self.cfg = cfg
        self.out = outputs or Outputs()
        self.hook = hook
        self.pads = pads                    # None: SDL is opened inside run() (same thread)
        self.vpad_factory = vpad_factory
        self.hidhide = hidhide              # function(enable) -> (ok, message)
        self.ui = ui if ui is not None else queue.SimpleQueue()
        self.cmds = queue.SimpleQueue()
        self.listening = True
        self.suspended = False
        self.paused = False
        self.layer = 0
        self.layer_stack = []
        self.profile = None
        self.groups = {}
        self.by_input = {}
        self.rt = {}
        self.effective = []
        self.block_set = frozenset()
        self.pad_block = frozenset()
        self.kb_held = set()
        self.pad_held = set()
        self.held = frozenset()
        self.axes = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.0}
        self.gyro = None
        self.touch = None
        self._touch_last = None
        self.timers = []
        self._seq = itertools.count()
        self.key_count = {}
        self.mouse_count = {}
        self.vpad_count = {}
        self.cursor_jobs = deque()
        self.cursor_busy = False
        self.analog_state = {}
        self.vpad = None
        self.vpad_kind = "none"
        self.hid_on = False
        self.radial = None
        self.record = None
        self.last_error = ""
        self.notice = ""
        self._quiet = False
        self._vpad_warned = False
        self.mirror = False
        self._fg = ("", "")
        self._fg_next = 0.0
        self._own_exe = os.path.basename(sys.executable).lower()
        self._pad_count = -1
        self._pending_profile = None
        self._mouse_delta = (0, 0)
        self.snapshot = {}
        self._snap_next = 0.0
        self._stop = threading.Event()
        self._now = time.perf_counter()
        self.select_profile_now(cfg["settings"]["active_profile"], quiet=True, devices=False)
        self._snapshot()

    # ================================================================ called from the UI
    def call(self, fn, *args):
        self.cmds.put((fn, args))

    def stop(self):
        self._stop.set()

    def held_snapshot(self):
        return self.held

    def should_block(self, kind, code):  # called from the hook thread
        return (kind, code) in self.block_set

    # ================================================================ helpers
    def s(self, key):
        return self.cfg["settings"][key]

    def _toast(self, text):
        if self.s("overlay") and not self._quiet:
            self.ui.put(("toast", text))

    def _later(self, delay, fn, *args):
        heapq.heappush(self.timers, (self._now + delay, next(self._seq), fn, args))

    def _safe(self, fn, *args):
        try:
            fn(*args)
        except OSError as e:
            self.last_error = str(e)

    # ================================================================ profile / layer
    def _find_profile(self, name):
        return next((p for p in self.cfg["profiles"] if p["name"] == name), None)

    def select_profile_now(self, name, quiet=False, devices=True):
        p = self._find_profile(name) or self.cfg["profiles"][0]
        if self.profile is not None:
            self._release_all()
        self.profile = p
        self.cfg["settings"]["active_profile"] = p["name"]
        self.layer, self.layer_stack = 0, []
        self.analog_state = {}
        self._rebuild()
        if devices:
            self._apply_devices()
        if not quiet:
            self._toast(f"Profil: {p['name']}")
            self.ui.put(("profile", p["name"]))

    def set_config(self, cfg):
        name = self.profile["name"] if self.profile else cfg["settings"]["active_profile"]
        self._release_all()
        self.cfg = cfg
        self.profile = self._find_profile(name) or self._find_profile(cfg["settings"]["active_profile"]) \
            or cfg["profiles"][0]
        self.cfg["settings"]["active_profile"] = self.profile["name"]
        self.layer, self.layer_stack = 0, []
        self._rebuild()
        self._apply_devices()

    def _set_layer(self, layer):
        if layer == self.layer:
            return
        self.layer = layer
        self._rebuild()
        self._toast(model.LAYERS[layer])

    def _rebuild(self):
        """Rebuilds the effective mappings, groups and block set for the active layer."""
        ms = self.profile["mappings"]
        if self.layer:
            top = [m for m in ms if m["layer"] == self.layer]
            used = {self._skey(m) for m in top}
            eff = top + [m for m in ms if m["layer"] == 0 and self._skey(m) not in used]
        else:
            eff = [m for m in ms if m["layer"] == 0]
        ids = {m["id"] for m in eff}
        for mid in list(self.rt):
            if mid not in ids:
                m = self._mapping(mid)
                if m and self.rt[mid].active:
                    self._deactivate(m)
                self.rt.pop(mid, None)
        self.effective = eff
        groups, by_input = {}, {}
        for m in eff:
            k = self._skey(m)
            if k not in groups:
                ng = Group(list(k))
                old = self.groups.get(k)
                if old:
                    ng.down, ng.down_t = old.down, old.down_t
                else:
                    ng.down = all(i in self.held for i in ng.inputs)
                groups[k] = ng
                for i in k:
                    by_input.setdefault(i, []).append(ng)
            groups[k].maps.setdefault(m["activator"], []).append(m)
        self.groups, self.by_input = groups, by_input
        self._update_blocks()

    def _mapping(self, mid):
        return next((m for m in self.profile["mappings"] if m["id"] == mid), None)

    @staticmethod
    def _skey(m):
        return tuple(sorted(model.input_key(i) for i in m["source"]))

    def _active(self):
        return self.listening and not self.paused and not self.suspended

    def _update_blocks(self):
        if not self._active():
            self.block_set = frozenset()
            self.pad_block = frozenset()
            if self.hook:
                self.hook.capture_mouse = False
            return
        blk = {model.input_key(i) for m in self.effective if m["block"] for i in m["source"]}
        self.block_set = frozenset(k for k in blk if k[0] in ("key", "mouse"))
        self.pad_block = frozenset(k[1] for k in blk if k[0] == "pad")
        if self.hook:
            self.hook.capture_mouse = any(a["source"] == "mouse" and a["block"] for a in self.profile["analog"])

    # ================================================================ device settings
    def _apply_devices(self):
        p = self.profile
        if self.pads:
            try:
                self.pads.set_led(p["led"])
                self.pads.set_trigger_effect(p["trigger_effect"])
            except Exception:
                pass
        self._vpad_warned = False
        # Mirror mode: the profile sends controller buttons but has no virtual controller chosen. The game then
        # gets a copy of the connected controller (same family), carrying the user's own input plus ours.
        self.mirror = p["vpad"] == "none" and model.uses_vpad(p)
        if self.mirror:
            ps = bool(self.pads) and any(c.type in (4, 7) for c in self.pads.ctrls.values())  # PS4 / PS5
            want = "ds4" if ps else "x360"
        else:
            want = p["vpad"]
        if want != self.vpad_kind or (want != "none" and not self.vpad):
            if self.vpad:
                self.vpad.close()
                self.vpad = None
            self.vpad_kind = "none"
            if want != "none" and self.vpad_factory:
                try:
                    if self.pads:
                        self.pads.ignore_new(want, 3.0)  # scan existing controllers first, then create
                    self.vpad = self.vpad_factory(want, self._on_vpad_rumble)
                    self.vpad_kind = want
                    self.notice = ""
                except Exception as e:
                    low = str(e).lower()
                    if "plugged" in low or "version" in low:
                        self.notice = "Sanal kumanda açılamadı: ViGEmBus eski; Ayarlar > Sürücüler > Kur ile güncelle."
                    elif "vigem" in low or "bus" in low or isinstance(e, (OSError, ImportError)):
                        self.notice = "Sanal kumanda açılamadı: ViGEmBus gerekli (Ayarlar > Sürücüler)."
                    else:
                        self.notice = f"Sanal kumanda açılamadı: {e}"
        want_hide = bool(p["hide_pad"])
        if self.mirror and self.vpad and not want_hide and self.hidhide:
            from .drivers import installed
            if installed("hidhide"):
                want_hide = True  # one controller in the game: hide the real one, keep the copy
            elif not self.notice:
                self.notice = ("Oyun iki kumanda görüyor: kendi kumandan ve kopyası. Oyun yalnızca birini dinliyorsa "
                               "HidHide'ı kur (Ayarlar > Sürücüler).")
        if want_hide != self.hid_on and self.hidhide:
            self.hid_on = want_hide

            def job(enable=want_hide):
                ok, msg = self.hidhide(enable)
                self.notice = msg
                if not ok:
                    self.hid_on = not enable
            threading.Thread(target=job, daemon=True).start()

    def _on_vpad_rumble(self, large, small):  # called from the ViGEm thread
        self.call(lambda: self.pads and self.pads.rumble(large, small, 250))

    # ================================================================ output: key counters
    def _key_down(self, vk):
        n = self.key_count.get(vk, 0)
        self.key_count[vk] = n + 1
        if n == 0:
            self._safe(self.out.key, vk, False)

    def _key_up(self, vk):
        n = self.key_count.get(vk, 0)
        if n <= 1:
            self.key_count.pop(vk, None)
            if n == 1:
                self._safe(self.out.key, vk, True)
        else:
            self.key_count[vk] = n - 1

    def _mouse_down(self, code):
        if code in (winapi.WHEEL_UP, winapi.WHEEL_DOWN):
            self._safe(self.out.mouse, code, False)
            return
        n = self.mouse_count.get(code, 0)
        self.mouse_count[code] = n + 1
        if n == 0:
            self._safe(self.out.mouse, code, False)

    def _mouse_up(self, code):
        if code in (winapi.WHEEL_UP, winapi.WHEEL_DOWN):
            return
        n = self.mouse_count.get(code, 0)
        if n <= 1:
            self.mouse_count.pop(code, None)
            if n == 1:
                self._safe(self.out.mouse, code, True)
        else:
            self.mouse_count[code] = n - 1

    def _vpad_press(self, c, delta):
        if delta > 0 and not self.vpad and not self._vpad_warned:
            # Never fail silently: the game gets nothing while there is no virtual controller.
            self._vpad_warned = True
            reason = self.notice or "Sanal kumanda açılamadı (Ayarlar > Sürücüler > ViGEmBus)."
            self.notice = "Kumanda tuşları oyuna gitmiyor. " + reason
            self.ui.put(("toast", "Kumanda tuşları gönderilemiyor: durum satırına bak"))
        n = self.vpad_count.get(c, 0) + delta
        if n > 0:
            self.vpad_count[c] = n
        else:
            self.vpad_count.pop(c, None)

    def _input_down(self, inp):
        k, c = inp["kind"], inp["code"]
        if k == "key":
            self._key_down(c)
        elif k == "mouse":
            self._mouse_down(c)
        elif k == "vpad":
            self._vpad_press(c, 1)

    def _input_up(self, inp):
        k, c = inp["kind"], inp["code"]
        if k == "key":
            self._key_up(c)
        elif k == "mouse":
            self._mouse_up(c)
        elif k == "vpad":
            self._vpad_press(c, -1)

    # ================================================================ sequences (cursor, macro)
    def _sequence(self, steps, done=None):
        """steps: [(function, seconds until the next step)]; runs on timers without blocking the engine."""
        def run(i):
            if i >= len(steps):
                if done:
                    done()
                return
            fn, wait = steps[i]
            self._safe(fn)
            self._later(wait, run, i + 1)
        run(0)

    def _cursor_job(self, steps, rt=None):
        """Jobs that move the cursor run one at a time so they never overlap."""
        if rt is not None:
            rt.busy = True
        self.cursor_jobs.append((steps, rt))
        if not self.cursor_busy:
            self._next_cursor_job()

    def _next_cursor_job(self):
        if not self.cursor_jobs:
            self.cursor_busy = False
            return
        self.cursor_busy = True
        steps, rt = self.cursor_jobs.popleft()

        def done():
            if rt is not None:
                rt.busy = False
            self._next_cursor_job()
        self._sequence(steps, done)

    def _click_steps(self, a, hold_only=False):
        old = self.out.cursor()
        code = a["button"]
        steps = [(lambda: self.out.move_abs(a["x"], a["y"]), SETTLE_S), (lambda: self._mouse_down(code), TAP_S)]
        if hold_only:
            return steps, old
        steps.append((lambda: self._mouse_up(code), SETTLE_S))
        if self.s("restore_cursor"):
            steps.append((lambda: self.out.move_abs(*old), 0))
        return steps, old

    def _run_macro(self, steps, rt):
        seq = []
        for s in steps:
            op = s["op"]
            if op == "wait":
                if seq:
                    seq[-1] = (seq[-1][0], seq[-1][1] + s["ms"] / 1000)
                else:
                    seq.append((lambda: None, s["ms"] / 1000))
            elif op == "move":
                seq.append((lambda s=s: self.out.move_abs(s["x"], s["y"]), SETTLE_S))
            elif op == "tap":
                seq.append((lambda i=s["input"]: self._input_down(i), TAP_S))
                seq.append((lambda i=s["input"]: self._input_up(i), 0.01))
            elif op == "down":
                seq.append((lambda i=s["input"]: self._input_down(i), 0.01))
            elif op == "up":
                seq.append((lambda i=s["input"]: self._input_up(i), 0.01))
        if rt is not None:
            rt.busy = True
        self._sequence(seq, (lambda: setattr(rt, "busy", False)) if rt is not None else None)

    # ================================================================ actions
    def _tap(self, m, action=None):
        a = action or m["action"]
        t = a["type"]
        rt = self.rt.setdefault(m["id"], Runtime()) if m else None
        if t == "key":
            self._key_down(a["vk"])
            self._later(TAP_S, self._key_up, a["vk"])
        elif t == "mouse":
            if a.get("x") is not None:
                if rt and rt.busy:
                    return
                self._cursor_job(self._click_steps(a)[0], rt)
            else:
                self._mouse_down(a["button"])
                self._later(TAP_S, self._mouse_up, a["button"])
        elif t == "macro":
            if rt and rt.busy:
                return
            self._run_macro(a["steps"], rt)
        elif t == "vpad":
            self._vpad_press(a["control"], 1)
            self._later(VPAD_TAP_S, self._vpad_press, a["control"], -1)
        elif t == "shift":
            if a["mode"] == "jump":
                self.layer_stack = []
                self._set_layer(a["layer"])
            else:
                self._set_layer(0 if self.layer == a["layer"] else a["layer"])
        elif t == "profile":
            self._pending_profile = a["name"]
        elif t == "launch":
            try:
                self.out.launch(a["path"], a.get("args", ""))
            except OSError as e:
                self.last_error = f"Uygulama başlatılamadı: {e}"

    def _hold_start(self, m):
        a, rt = m["action"], self.rt.setdefault(m["id"], Runtime())
        t = a["type"]
        if t == "key":
            self._key_down(a["vk"])
        elif t == "mouse":
            if a.get("x") is not None:
                steps, rt.restore = self._click_steps(a, hold_only=True)
                self._cursor_job(steps)
            else:
                self._mouse_down(a["button"])
        elif t == "vpad":
            self._vpad_press(a["control"], 1)
        elif t == "shift" and a["mode"] == "hold":
            self.layer_stack.append(self.layer)
            self._set_layer(a["layer"])
        elif t == "radial":
            self.radial = {"m": m, "sel": None, "start": self.out.cursor()}
            self.ui.put(("radial_show", [it["label"] for it in a["items"]]))
        else:
            self._tap(m)

    def _hold_end(self, m):
        a, rt = m["action"], self.rt.setdefault(m["id"], Runtime())
        t = a["type"]
        if t == "key":
            self._key_up(a["vk"])
        elif t == "mouse":
            if a.get("x") is not None:
                old = rt.restore
                steps = [(lambda: self._mouse_up(a["button"]), SETTLE_S)]
                if old and self.s("restore_cursor"):
                    steps.append((lambda: self.out.move_abs(*old), 0))
                self._cursor_job(steps)
            else:
                self._mouse_up(a["button"])
        elif t == "vpad":
            self._vpad_press(a["control"], -1)
        elif t == "shift" and a["mode"] == "hold":
            self._set_layer(self.layer_stack.pop() if self.layer_stack else 0)
        elif t == "radial" and self.radial and self.radial["m"] is m:
            sel = self.radial["sel"]
            self.radial = None
            self.ui.put(("radial_hide", sel))
            if sel is not None:
                self._tap(None, a["items"][sel]["action"])

    def _turbo_ok(self, m):
        return m["turbo"] > 0 and m["action"]["type"] in TAP_TYPES - {"shift", "profile"}

    def _label(self, m):
        return m["name"] or model.source_name(m["source"])

    def _activate(self, m):
        rt = self.rt.setdefault(m["id"], Runtime())
        if rt.active:
            return
        rt.active = True
        if m["rumble"]:
            self._rumble()
        if self._turbo_ok(m):
            rt.next = self._now
        else:
            self._hold_start(m)
        if m["activator"] == "toggle":
            self._toast(f"{self._label(m)}: açıldı")

    def _deactivate(self, m):
        rt = self.rt.get(m["id"])
        if not rt or not rt.active:
            return
        rt.active = False
        if not self._turbo_ok(m):
            self._hold_end(m)
        if m["activator"] == "toggle":
            self._toast(f"{self._label(m)}: kapatıldı")

    def _fire(self, m):
        if m["rumble"]:
            self._rumble()
        self._tap(m)

    def _rumble(self):
        if self.pads:
            try:
                self.pads.rumble(0.4, 0.4, 120)
            except Exception:
                pass

    def toggle_mapping(self, mid):
        m = next((x for x in self.effective if x["id"] == mid), None)
        if not m:
            return
        rt = self.rt.get(mid)
        (self._deactivate if rt and rt.active else self._activate)(m)

    # ================================================================ activators
    def _press(self, g, t):
        g.down, g.down_t, g.long_fired = True, t, False
        for m in g.maps.get("hold", []):
            self._activate(m)
        for m in g.maps.get("toggle", []):
            rt = self.rt.get(m["id"])
            (self._deactivate if rt and rt.active else self._activate)(m)
        window = self.s("tap_window_ms") / 1000
        g.count = g.count + 1 if t - g.last_release <= window else 1
        g.resolve_at = None
        mp = g.maps
        multi = "double" in mp or "triple" in mp
        if "press" in mp and not multi and "long" not in mp:
            for m in mp["press"]:
                self._fire(m)
        if g.count >= 3 and "triple" in mp:
            for m in mp["triple"]:
                self._fire(m)
            g.count = 0
        elif g.count == 2 and "double" in mp and "triple" not in mp:
            for m in mp["double"]:
                self._fire(m)
            g.count = 0

    def _release(self, g, t):
        g.down, g.last_release = False, t
        mp = g.maps
        for m in mp.get("hold", []):
            self._deactivate(m)
        for m in mp.get("release", []):
            self._fire(m)
        if g.long_fired:
            g.count = 0
            return
        multi = "double" in mp or "triple" in mp
        if "press" in mp and not multi and "long" in mp:
            for m in mp["press"]:
                self._fire(m)
            g.count = 0
        elif multi and g.count > 0:
            g.resolve_at = t + self.s("tap_window_ms") / 1000

    def _tick_groups(self, now):
        long_s = self.s("long_press_ms") / 1000
        for g in list(self.groups.values()):
            mp = g.maps
            if g.down and "long" in mp and not g.long_fired and now - g.down_t >= long_s:
                g.long_fired, g.count = True, 0
                for m in mp["long"]:
                    self._fire(m)
            if g.resolve_at is not None and now >= g.resolve_at and not g.down:
                if g.count == 1 and "press" in mp:
                    for m in mp["press"]:
                        self._fire(m)
                elif g.count == 2 and "double" in mp:
                    for m in mp["double"]:
                        self._fire(m)
                g.count, g.resolve_at = 0, None

    def _edge(self, k, t):
        for g in list(self.by_input.get(k, ())):
            now_down = all(i in self.held for i in g.inputs)
            if now_down and not g.down:
                self._press(g, t)
            elif g.down and not now_down:
                self._release(g, t)

    # ================================================================ global state
    def stop_all(self):
        self._release_all()
        self.layer, self.layer_stack = 0, []
        self._rebuild()
        self._toast("Tümü durduruldu")

    def _release_all(self):
        self._quiet = True
        try:
            for mid, rt in list(self.rt.items()):
                m = self._mapping(mid)
                if rt.active and m:
                    self._deactivate(m)
        finally:
            self._quiet = False
        self.rt.clear()
        if self.radial:
            self.radial = None
            self.ui.put(("radial_hide", None))
        self.timers.clear()
        self.cursor_jobs.clear()
        self.cursor_busy = False
        for vk in list(self.key_count):
            self._safe(self.out.key, vk, True)
        for code in list(self.mouse_count):
            self._safe(self.out.mouse, code, True)
        self.key_count.clear()
        self.mouse_count.clear()
        self.vpad_count.clear()
        for g in self.groups.values():
            g.count, g.resolve_at = 0, None

    def set_listening(self, on):
        if on == self.listening:
            return
        self.listening = on
        if not on:
            self._release_all()
        self._resync_groups()
        self._update_blocks()
        self._toast("Eşlemeler sürdürüldü" if on else "Eşlemeler duraklatıldı")

    def set_suspended(self, on):
        self.suspended = on
        if on:
            self._release_all()
        self._resync_groups()
        self._update_blocks()

    def _set_paused(self, on):
        if on == self.paused:
            return
        self.paused = on
        if on:
            for m in self.effective:
                rt = self.rt.get(m["id"])
                if rt and rt.active:
                    if m["activator"] == "toggle":
                        if not self._turbo_ok(m):
                            self._hold_end(m)
                    else:
                        self._deactivate(m)
        else:
            for m in self.effective:
                rt = self.rt.get(m["id"])
                if rt and rt.active and not self._turbo_ok(m):
                    self._hold_start(m)
        self._resync_groups()
        self._update_blocks()

    def _resync_groups(self):
        for g in self.groups.values():
            g.down = all(i in self.held for i in g.inputs)
            g.count, g.resolve_at = 0, None

    # ================================================================ foreground / auto profile
    @staticmethod
    def _matches(p, title, exe):
        if p["apps"] and exe.lower() in p["apps"]:
            return True
        return bool(p["title"]) and p["title"].lower() in title.lower()

    def _check_foreground(self):
        title, exe = winapi.foreground()
        changed = exe != self._fg[1]
        self._fg = (title, exe)
        own = exe.lower() == self._own_exe
        if self.s("autodetect") and changed and not own:
            target = next((p for p in self.cfg["profiles"] if self._matches(p, title, exe)), None) \
                or self._find_profile(self.s("default_profile"))
            if target and target is not self.profile:
                self.select_profile_now(target["name"])
        p = self.profile
        scoped = bool(p["apps"] or p["title"])
        self._set_paused(scoped and not self._matches(p, title, exe))

    # ================================================================ analog
    @staticmethod
    def _stick(x, y, dz, curve):
        mag = math.hypot(x, y)
        if mag <= dz:
            return 0.0, 0.0
        n = min((mag - dz) / (1 - dz), 1.0) ** curve
        return x / mag * n, y / mag * n

    def _analog(self, dt):
        """Produces mouse motion and wheel; returns contributions to the virtual controller axes."""
        vax = {}
        mdx, mdy = self._mouse_delta
        for a in self.profile["analog"]:
            if a["while"] and model.input_key(a["while"]) not in self.held:
                self.analog_state.pop(a["id"], None)
                continue
            st = self.analog_state.setdefault(a["id"], {"rx": 0.0, "ry": 0.0, "flick": None, "sx": 0.0, "sy": 0.0})
            src, tgt = a["source"], a["target"]
            inv = -1 if a["invert_y"] else 1
            if src in ("ls", "rs"):
                x, y = (self.axes["lx"], self.axes["ly"]) if src == "ls" else (self.axes["rx"], self.axes["ry"])
                if tgt == "flick":
                    self._flick(st, x, y)
                    continue
                sx, sy = self._stick(x, y, a["deadzone"], a["curve"])
                if tgt == "mouse":
                    self._emit_move(st, sx * a["sens"] * 1400 * dt, -sy * inv * a["sens"] * 1400 * dt)
                elif tgt == "scroll":
                    st["sy"] += sy * inv * a["sens"] * 12 * dt
                    while abs(st["sy"]) >= 1:
                        up = st["sy"] > 0
                        self._safe(self.out.mouse, winapi.WHEEL_UP if up else winapi.WHEEL_DOWN, False)
                        st["sy"] -= 1 if up else -1
                else:
                    pre = "l" if tgt == "vpad_ls" else "r"
                    vax[pre + "x"] = vax.get(pre + "x", 0) + sx * a["sens"]
                    vax[pre + "y"] = vax.get(pre + "y", 0) + sy * inv * a["sens"]
            elif src in ("lt", "rt"):
                v = self.axes[src]
                v = 0.0 if v <= a["deadzone"] else min((v - a["deadzone"]) / (1 - a["deadzone"]) * a["sens"], 1)
                k = "lt" if tgt == "vpad_lt" else "rt"
                vax[k] = max(vax.get(k, 0), v)
            elif src == "gyro" and self.gyro:
                gx, gy, _ = self.gyro
                thr = a["deadzone"] * 0.3
                gx = 0.0 if abs(gx) < thr else gx
                gy = 0.0 if abs(gy) < thr else gy
                if tgt == "mouse":
                    self._emit_move(st, -gy * a["sens"] * 600 * dt, -gx * inv * a["sens"] * 600 * dt)
                else:
                    pre = "l" if tgt == "vpad_ls" else "r"
                    vax[pre + "x"] = vax.get(pre + "x", 0) - gy * a["sens"] * 0.5
                    vax[pre + "y"] = vax.get(pre + "y", 0) + gx * inv * a["sens"] * 0.5
            elif src == "touchpad":
                if self.touch and self._touch_last:
                    dx = (self.touch[0] - self._touch_last[0]) * a["sens"] * 1500
                    dy = (self.touch[1] - self._touch_last[1]) * inv * a["sens"] * 1500
                    self._emit_move(st, dx, dy)
            elif src == "mouse" and dt > 0:
                k = a["sens"] / 1500.0
                tx = max(-1.0, min(1.0, mdx / dt * k))
                ty = max(-1.0, min(1.0, -mdy * inv / dt * k))
                st["sx"] = st["sx"] * 0.55 + tx * 0.45
                st["sy"] = st["sy"] * 0.55 + ty * 0.45
                pre = "l" if tgt == "vpad_ls" else "r"
                vax[pre + "x"] = vax.get(pre + "x", 0) + st["sx"]
                vax[pre + "y"] = vax.get(pre + "y", 0) + st["sy"]
        self._touch_last = self.touch
        return vax

    def _emit_move(self, st, dx, dy):
        st["rx"] += dx
        st["ry"] += dy
        ix, iy = int(st["rx"]), int(st["ry"])
        if ix or iy:
            st["rx"] -= ix
            st["ry"] -= iy
            self._safe(self.out.move_rel, ix, iy)

    def _flick(self, st, x, y):
        mag = math.hypot(x, y)
        cps = self.s("counts_per_360")
        if mag >= 0.9:
            ang = math.atan2(x, y)
            turn = ang if st["flick"] is None else (ang - st["flick"] + math.pi) % (2 * math.pi) - math.pi
            st["flick"] = ang
            self._emit_move(st, turn / (2 * math.pi) * cps, 0)
        elif mag < 0.7:
            st["flick"] = None

    def _vpad_flush(self, vax):
        if not self.vpad:
            return
        p = self.profile
        hidden = {a["source"] for a in p["analog"] if a["block"] and a["source"] in ("ls", "rs", "lt", "rt")}
        hidden |= {c[:2] for c in self.pad_block if c[:2] in ("ls", "rs", "lt", "rt")}
        axes = {k: 0.0 for k in ("lx", "ly", "rx", "ry", "lt", "rt")}
        buttons = set()
        if (p["passthrough"] or self.mirror) and self._active():
            buttons = {b for b in self.pad_held if b in model.PAD_BUTTONS and b not in self.pad_block}
            for stick, keys in (("ls", ("lx", "ly")), ("rs", ("rx", "ry")), ("lt", ("lt",)), ("rt", ("rt",))):
                if stick not in hidden:
                    for k in keys:
                        axes[k] = self.axes[k]
        elif p["passthrough"] or self.mirror:
            buttons = {b for b in self.pad_held if b in model.PAD_BUTTONS}
            axes.update(self.axes)
        for k, v in vax.items():
            axes[k] += v
        for c in self.vpad_count:
            if c in ("lt", "rt"):
                axes[c] = 1.0
            elif c[:3] in ("ls_", "rs_"):
                pre, d = c[0], c[3:]
                if d in ("up", "down"):
                    axes[pre + "y"] += 1.0 if d == "up" else -1.0
                else:
                    axes[pre + "x"] += 1.0 if d == "right" else -1.0
            else:
                buttons.add(c)
        for k in axes:
            axes[k] = max(0.0 if k in ("lt", "rt") else -1.0, min(1.0, axes[k]))
        try:
            self.vpad.apply(buttons, axes)
        except Exception as e:
            self.last_error = f"Sanal kumanda hatası: {e}"

    # ================================================================ radial menu
    def _radial_tick(self):
        r = self.radial
        n = len(r["m"]["action"]["items"])
        x, y = self.axes["rx"], self.axes["ry"]
        if math.hypot(x, y) < 0.5:
            cx, cy = self.out.cursor()
            sx, sy = r["start"]
            x, y = cx - sx, -(cy - sy)
            if math.hypot(x, y) < 40:
                return
        ang = (math.atan2(x, y) + 2 * math.pi) % (2 * math.pi)
        sel = int((ang + math.pi / n) // (2 * math.pi / n)) % n
        if sel != r["sel"]:
            r["sel"] = sel
            self.ui.put(("radial_sel", sel))

    # ================================================================ loop
    def _pseudo(self, buttons, axes):
        p = self.profile
        out = set(buttons)
        lo, hi, dz = p["trigger_low"], p["trigger_high"], p["stick_deadzone"]
        for t in ("lt", "rt"):
            if axes[t] >= lo:
                out.add(t)
            if axes[t] >= hi:
                out.add(t + "_full")
        for s, (xk, yk) in (("ls", ("lx", "ly")), ("rs", ("rx", "ry"))):
            x, y = axes[xk], axes[yk]
            if y > dz:
                out.add(s + "_up")
            if y < -dz:
                out.add(s + "_down")
            if x > dz:
                out.add(s + "_right")
            if x < -dz:
                out.add(s + "_left")
        return out

    def _handle_edge(self, k, down, t):
        if down and k == ("key", VK_F9):
            self.stop_all()
            return
        if down and k == ("key", VK_F10):
            self.set_listening(not self.listening)
            return
        if k[0] == "pad" and PANIC <= self.held:
            if down:
                self.stop_all()
            return
        if down and k[0] == "key" and 0x31 <= k[1] <= 0x34 and CTRL & self.held and ALT & self.held:
            p = next((p for p in self.cfg["profiles"] if p["slot"] == k[1] - 0x30), None)
            if p:
                self.select_profile_now(p["name"])
            return
        if self._active():
            self._edge(k, t)

    def step(self, now, events=(), pad_state=None):
        """One engine frame. Tests can call it directly."""
        dt = max(0.0, now - self._now)
        self._now = now
        while True:
            try:
                fn, args = self.cmds.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args)
            except Exception as e:
                self.last_error = f"İç hata: {e}"
        pad_k = {("pad", c) for c in self.pad_held}
        for kind, code, down, t in events:  # in order, so a press and release in the same frame are not lost
            k = (kind, code)
            (self.kb_held.add if down else self.kb_held.discard)(k)
            self.held = frozenset(self.kb_held | pad_k)
            if self.record is not None and kind in ("key", "mouse") and code not in model.RESERVED_VKS:
                self.record.append((kind, code, down, t, self.out.cursor() if kind == "mouse" else None))
            self._handle_edge(k, down, t)
        if pad_state is not None:
            buttons, self.axes, self.gyro, self.touch = pad_state
            new_pad = self._pseudo(buttons, self.axes)
            old_pad = self.pad_held
            self.pad_held = new_pad
            self.held = frozenset(self.kb_held | {("pad", c) for c in new_pad})
            for c in sorted(new_pad - old_pad):
                self._handle_edge(("pad", c), True, now)
            for c in sorted(old_pad - new_pad):
                self._handle_edge(("pad", c), False, now)
        else:
            self.held = frozenset(self.kb_held | pad_k)

        while self.timers and self.timers[0][0] <= now:
            _, _, fn, args = heapq.heappop(self.timers)
            fn(*args)
        vax = {}
        if self._active():
            self._tick_groups(now)
            for m in list(self.effective):
                rt = self.rt.get(m["id"])
                if rt and rt.active and self._turbo_ok(m) and now >= rt.next:
                    self._tap(m)
                    nxt = rt.next + m["turbo"]
                    rt.next = nxt if nxt > now else now + m["turbo"]
            if self.radial:
                self._radial_tick()
            vax = self._analog(dt)
        self._vpad_flush(vax)
        if self._pending_profile:
            name, self._pending_profile = self._pending_profile, None
            self.select_profile_now(name)

    def _snapshot(self):
        self.snapshot = {
            "listening": self.listening, "paused": self.paused, "profile": self.profile["name"],
            "layer": self.layer, "pads": self.pads.names() if self.pads else [],
            "active": {mid for mid, rt in self.rt.items() if rt.active},
            "error": self.last_error, "notice": self.notice,
            "vpad": model.VPAD_KINDS[self.vpad_kind] if self.vpad else "", "hid": self.hid_on, "mirror": self.mirror,
            "fg": self._fg[1],
        }

    def run(self):
        from . import sdl
        if self.pads is None:
            try:
                self.pads = sdl.Pads(sdl_path())
            except Exception as e:
                self.notice = f"Kumanda desteği başlatılamadı: {e}"
                self.pads = None
        if self.hook:
            self.hook.should_block = self.should_block
            if not self.hook.is_alive():
                self.hook.start()
                self.hook.ready.wait(2)
                if self.hook.error:
                    self.last_error = self.hook.error
        self._apply_devices()
        self._now = time.perf_counter()
        try:
            while not self._stop.is_set():
                now = time.perf_counter()
                events = []
                if self.hook:
                    while True:
                        try:
                            events.append(self.hook.events.get_nowait())
                        except queue.Empty:
                            break
                    self._mouse_delta = self.hook.take_mouse_delta()
                pad_state = None
                if self.pads:
                    try:
                        self.pads.poll()
                        pad_state = self.pads.read()
                        n = len(self.pads.ctrls)
                        if n != self._pad_count:
                            if n > self._pad_count:
                                self.pads.set_led(self.profile["led"])
                                self.pads.set_trigger_effect(self.profile["trigger_effect"])
                            self._pad_count = n
                    except Exception as e:
                        self.notice = f"Kumanda okuma hatası: {e}"
                if now >= self._fg_next:
                    self._fg_next = now + 0.25
                    self._check_foreground()
                self.step(now, events, pad_state)
                if now >= self._snap_next:
                    self._snap_next = now + 0.1
                    self._snapshot()
                time.sleep(TICK)
        finally:
            self._release_all()
            if self.vpad:
                self.vpad.close()
            if self.hid_on and self.hidhide:
                self.hidhide(False)
            if self.pads:
                self.pads.close()
            if self.hook:
                self.hook.stop()


def sdl_path():
    from .drivers import resource
    return resource("vendor", "sdl", "SDL2.dll")
