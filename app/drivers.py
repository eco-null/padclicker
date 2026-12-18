"""ViGEmBus (virtual controller) and HidHide (hide the physical controller) drivers: detection, install, setup."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import winreg
from pathlib import Path

from . import winapi

INSTALLERS = {"vigem": "ViGEmBus_1.22.0_x64_x86_arm64.exe", "hidhide": "HidHide_1.5.230_x64.exe"}
NAMES = {"vigem": "ViGEmBus (sanal kumanda)", "hidhide": "HidHide (kumanda gizleme)"}
_SERVICES = {"vigem": "ViGEmBus", "hidhide": "HidHide"}


def resource(*parts):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base.joinpath(*parts)


MIN_VERSION = {"vigem": (1, 22), "hidhide": (1, 2)}  # the vgamepad client needs ViGEmBus 1.22


def _file_version(path):
    import ctypes
    ver = ctypes.WinDLL("version")
    size = ver.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
        return None
    ptr, n = ctypes.c_void_p(), ctypes.c_uint()
    if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(n)):
        return None
    ms, ls = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32 * 4)).contents[2:4]
    return (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)


def version(which):
    """Installed driver version, or None when it is not installed."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services" + "\\" + _SERVICES[which]) as k:
            image = winreg.QueryValueEx(k, "ImagePath")[0]
    except OSError:
        return None
    path = os.path.expandvars(image.replace("\\SystemRoot", "%SystemRoot%").lstrip("\\??\\"))
    if not os.path.isabs(path):
        path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), path)
    return _file_version(path) or (0, 0, 0, 0)


def status(which):
    """'ok', 'old' (needs an update) or 'missing'."""
    v = version(which)
    if v is None:
        return "missing"
    return "ok" if v[:2] >= MIN_VERSION[which] or v == (0, 0, 0, 0) else "old"


def installed(which):
    return status(which) == "ok"


def missing():
    return [w for w in INSTALLERS if status(w) != "ok"]


def install(which):
    """Runs the bundled official installer silently, elevated through UAC.

    Returns (succeeded, reboot needed, message).
    """
    src = resource("vendor", "drivers", INSTALLERS[which])
    if not src.exists():
        return False, False, f"Kurulum dosyası bulunamadı: {src.name}"
    tmp = Path(tempfile.gettempdir()) / "padclicker-drivers"
    tmp.mkdir(exist_ok=True)
    dst = tmp / src.name
    shutil.copyfile(src, dst)
    code = winapi.run_elevated(str(dst), ["/exenoui", "/qn", "/norestart"])
    if code == 0:
        return True, False, f"{NAMES[which]} kuruldu."
    if code in (3010, 1641):
        return True, True, f"{NAMES[which]} kuruldu. Bilgisayarı yeniden başlatman gerekiyor."
    if code == 1223:
        return False, False, "Kurulum iptal edildi (Windows izni verilmedi)."
    return False, False, f"{NAMES[which]} kurulamadı (kod {code})."


# --- HidHide ------------------------------------------------------------------
def hidhide_cli():
    roots = {os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles"), r"C:\Program Files"}
    for r in filter(None, roots):
        p = Path(r) / "Nefarius Software Solutions" / "HidHide" / "x64" / "HidHideCLI.exe"
        if p.exists():
            return p
    return None


def _run_cli(cli, *args):
    r = subprocess.run([str(cli), *args], capture_output=True, text=True, timeout=20,
                       creationflags=0x08000000)  # CREATE_NO_WINDOW
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _device_paths(text):
    paths = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k.lower() == "deviceinstancepath" and isinstance(v, str):
                    paths.append(v)
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    try:
        walk(json.loads(text))
    except ValueError:
        paths = [p.replace("\\\\", "\\") for p in re.findall(r'"deviceInstancePath"\s*:\s*"([^"]+)"', text)]
    return [p for p in paths if "VIGEM" not in p.upper()]  # never hide our own virtual controller


def hidhide_apply_direct(enable):
    """Runs elevated. Returns 0 on success."""
    cli = hidhide_cli()
    if not cli:
        return 2
    if not enable:
        return _run_cli(cli, "--cloak-off")[0]
    exe = winapi.self_command()[0]
    _run_cli(cli, "--app-reg", exe)
    code, out = _run_cli(cli, "--dev-gaming")
    for p in _device_paths(out):
        _run_cli(cli, "--dev-hide", p)
    return _run_cli(cli, "--cloak-on")[0]


def hidhide_apply(enable):
    """Starts an elevated helper process when needed. Returns (succeeded, message)."""
    if not installed("hidhide") or not hidhide_cli():
        return False, "HidHide kurulu değil."
    if winapi.is_admin():
        code = hidhide_apply_direct(enable)
    else:
        exe, args = winapi.self_command(["--hidhide", "on" if enable else "off"])
        code = winapi.run_elevated(exe, args)
    if code == 0:
        return True, "Kumanda oyundan gizlendi." if enable else "Kumanda gizleme kapatıldı."
    if code == 1223:
        return False, "Kumanda gizleme için Windows izni verilmedi."
    return False, f"HidHide ayarlanamadı (kod {code})."
