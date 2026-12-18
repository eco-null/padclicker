"""Low-level keyboard/mouse hook: reads input and can stop it from reaching the game."""
import ctypes
import queue
import threading
import time
from ctypes import wintypes

from . import winapi

user32 = winapi.user32
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
winapi.kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


_MOUSE_MSG = {0x201: (winapi.MOUSE_LEFT, True), 0x202: (winapi.MOUSE_LEFT, False),
              0x204: (winapi.MOUSE_RIGHT, True), 0x205: (winapi.MOUSE_RIGHT, False),
              0x207: (winapi.MOUSE_MIDDLE, True), 0x208: (winapi.MOUSE_MIDDLE, False)}


class InputHook(threading.Thread):
    """Events land in the `events` queue as (kind, code, down, time).

    When `should_block(kind, code)` returns True the input does not reach the game. The release
    of a blocked press is blocked too, so no key is left stuck.
    """

    def __init__(self, should_block=lambda kind, code: False):
        super().__init__(daemon=True, name="input-hook")
        self.should_block = should_block
        self.events = queue.SimpleQueue()
        self.held = set()             # (kind, code)
        self._blocked = set()
        self.capture_mouse = False    # while True, cursor motion is blocked and the delta is accumulated
        self._anchor = None
        self._dx = self._dy = 0
        self._lock = threading.Lock()
        self._tid = None
        self.ready = threading.Event()
        self.error = None

    # ---- called from outside
    def take_mouse_delta(self):
        with self._lock:
            d = (self._dx, self._dy)
            self._dx = self._dy = 0
        return d

    def stop(self):
        if self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT

    # ---- thread
    def run(self):
        self._tid = winapi.kernel32.GetCurrentThreadId()
        self._kproc = HOOKPROC(self._on_key)
        self._mproc = HOOKPROC(self._on_mouse)
        hmod = winapi.kernel32.GetModuleHandleW(None)
        kh = user32.SetWindowsHookExW(13, self._kproc, hmod, 0)
        mh = user32.SetWindowsHookExW(14, self._mproc, hmod, 0)
        if not kh or not mh:
            self.error = f"Klavye/fare hook'u kurulamadı (hata {ctypes.get_last_error()})."
        self.ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for h in (kh, mh):
            if h:
                user32.UnhookWindowsHookEx(h)

    def _edge(self, kind, code, down):
        """Records a state change; returns True when it must be blocked."""
        k = (kind, code)
        if down:
            if k in self.held:  # key repeat
                return k in self._blocked
            self.held.add(k)
            self.events.put((kind, code, True, time.perf_counter()))
            try:
                block = bool(self.should_block(kind, code))
            except Exception:
                block = False
            if block:
                self._blocked.add(k)
            return block
        self.held.discard(k)
        self.events.put((kind, code, False, time.perf_counter()))
        if k in self._blocked:
            self._blocked.discard(k)
            return True
        return False

    def _on_key(self, n, wparam, lparam):
        try:
            if n == 0:
                kb = KBDLLHOOKSTRUCT.from_address(lparam)
                if kb.dwExtraInfo != winapi.MAGIC:
                    down = wparam in (0x100, 0x104)
                    if self._edge("key", kb.vkCode, down):
                        return 1
        except Exception:
            pass
        return user32.CallNextHookEx(None, n, wparam, lparam)

    def _on_mouse(self, n, wparam, lparam):
        try:
            if n == 0:
                ms = MSLLHOOKSTRUCT.from_address(lparam)
                if ms.dwExtraInfo != winapi.MAGIC:
                    if wparam == 0x200:  # motion
                        if self.capture_mouse:
                            if self._anchor is None:
                                self._anchor = winapi.cursor_pos()
                            with self._lock:
                                self._dx += ms.pt.x - self._anchor[0]
                                self._dy += ms.pt.y - self._anchor[1]
                            return 1
                        self._anchor = None
                    elif wparam in _MOUSE_MSG:
                        code, down = _MOUSE_MSG[wparam]
                        if self._edge("mouse", code, down):
                            return 1
                    elif wparam in (0x20B, 0x20C):
                        code = winapi.MOUSE_X1 if (ms.mouseData >> 16) == 1 else winapi.MOUSE_X2
                        if self._edge("mouse", code, wparam == 0x20B):
                            return 1
                    elif wparam == 0x20A:
                        delta = ctypes.c_short(ms.mouseData >> 16).value
                        code = winapi.WHEEL_UP if delta > 0 else winapi.WHEEL_DOWN
                        b1 = self._edge("mouse", code, True)
                        b2 = self._edge("mouse", code, False)
                        if b1 or b2:
                            return 1
        except Exception:
            pass
        return user32.CallNextHookEx(None, n, wparam, lparam)
