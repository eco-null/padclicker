"""Entry point: single instance, command line, relaunch as administrator, engine + UI.

Command line (forwarded to the running instance when one is open):
  padclicker.exe --profile "Diablo"   activate a profile
  padclicker.exe --stop               stop everything
  padclicker.exe --toggle             pause / resume mappings
  padclicker.exe --quit               quit
  padclicker.exe --minimized          start minimized
"""
import argparse
import copy
import ctypes
import json
import sys
import time

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # coordinates are physical pixels
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

from . import drivers, model, winapi  # noqa: E402

MUTEX = "Local\\padclicker-v2-single-instance"


def _args(argv):
    ap = argparse.ArgumentParser(prog="padclicker", add_help=False)
    ap.add_argument("--profile")
    ap.add_argument("--minimized", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--toggle", action="store_true")
    ap.add_argument("--quit", action="store_true")
    ap.add_argument("--hidhide", choices=["on", "off"])
    ap.add_argument("--relaunched", action="store_true")
    return ap.parse_known_args(argv)[0]


def _mutex(wait_s=0.0):
    k = winapi.kernel32
    k.CreateMutexW.restype = ctypes.c_void_p
    k.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    deadline = time.monotonic() + wait_s
    while True:
        h = k.CreateMutexW(None, False, MUTEX)
        if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
            return h
        k.CloseHandle(h)
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.2)


def _send_command(a):
    cmd = {"cmd": "show"}
    if a.profile:
        cmd = {"cmd": "profile", "arg": a.profile}
    elif a.stop:
        cmd = {"cmd": "stop"}
    elif a.toggle:
        cmd = {"cmd": "toggle"}
    elif a.quit:
        cmd = {"cmd": "quit"}
    path = model.config_path().with_name("command.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cmd), encoding="utf-8")


def main(argv=None):
    a = _args(sys.argv[1:] if argv is None else argv)
    if a.hidhide:  # helper process started through UAC
        sys.exit(drivers.hidhide_apply_direct(a.hidhide == "on"))

    mutex = _mutex(10.0 if a.relaunched else 0.0)
    if not mutex:
        _send_command(a)
        return

    cfg, notice = model.load()
    if cfg["settings"]["always_admin"] and not winapi.is_admin() and not a.relaunched:
        winapi.kernel32.CloseHandle(mutex)
        exe, args = winapi.self_command([x for x in sys.argv[1:] if x != "--relaunched"] + ["--relaunched"])
        if winapi.run_elevated(exe, args, wait=False, show=1) is None:
            return
        mutex = _mutex(2.0)  # elevation refused: continue without it
        notice = "Yönetici izni verilmedi; normal yetkiyle çalışıyor."
    if a.profile and any(p["name"] == a.profile for p in cfg["profiles"]):
        cfg["settings"]["active_profile"] = a.profile

    import tkinter as tk
    from .engine import Engine
    from .hooks import InputHook
    from .ui import App
    from .vpad import VirtualPad

    hook = InputHook()
    engine = Engine(copy.deepcopy(cfg), hook=hook, vpad_factory=VirtualPad, hidhide=drivers.hidhide_apply)
    engine.start()
    root = tk.Tk()
    App(root, cfg, engine, notice=notice or "", minimized=a.minimized or cfg["settings"]["start_minimized"])
    try:
        root.mainloop()
    finally:
        if engine.is_alive():
            engine.stop()
            engine.join(5)
        if mutex:
            winapi.kernel32.CloseHandle(mutex)
