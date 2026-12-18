"""Win32 helpers: sending input, key names, window and process info."""
import ctypes
import os
import sys
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

# dwExtraInfo tag that lets the hook recognize input we sent ourselves.
MAGIC = 0x50434B31

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = (wintypes.HWND,)
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetKeyNameTextW.argtypes = (wintypes.LONG, wintypes.LPWSTR, ctypes.c_int)
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.IsWindowVisible.argtypes = (wintypes.HWND,)
user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.LONG)
user32.GetWindow.restype = wintypes.HWND
user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD))


# --- SendInput --------------------------------------------------------------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("_pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT

EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E,
                0x5B, 0x5C, 0x5D, 0x6F, 0x90, 0xA3, 0xA5}

# Mouse "codes": 1-6 match the virtual-key codes, the wheel gets pseudo codes.
MOUSE_LEFT, MOUSE_RIGHT, MOUSE_MIDDLE, MOUSE_X1, MOUSE_X2 = 1, 2, 4, 5, 6
WHEEL_UP, WHEEL_DOWN = 0x100, 0x101
MOUSE_NAMES = {MOUSE_LEFT: "Sol tık", MOUSE_RIGHT: "Sağ tık", MOUSE_MIDDLE: "Orta tık",
               MOUSE_X1: "Fare yan tuşu 1", MOUSE_X2: "Fare yan tuşu 2",
               WHEEL_UP: "Tekerlek yukarı", WHEEL_DOWN: "Tekerlek aşağı"}
_MOUSE_FLAGS = {  # code: (down, up, mouseData)
    MOUSE_LEFT: (0x0002, 0x0004, 0), MOUSE_RIGHT: (0x0008, 0x0010, 0),
    MOUSE_MIDDLE: (0x0020, 0x0040, 0), MOUSE_X1: (0x0080, 0x0100, 1), MOUSE_X2: (0x0080, 0x0100, 2),
}


class InputBlocked(OSError):
    pass


def _send(*items):
    arr = (INPUT * len(items))(*items)
    if user32.SendInput(len(items), arr, ctypes.sizeof(INPUT)) != len(items):
        raise InputBlocked("Windows girişi engelledi. Oyun yönetici olarak çalışıyorsa "
                           "padclicker'ı da yönetici olarak aç (Ayarlar).")


def _mouse(flags, dx=0, dy=0, data=0):
    i = INPUT(type=0)
    i.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, MAGIC)
    return i


def key(vk, up):
    """Presses or releases a keyboard key. Games mostly read scan codes."""
    scan = user32.MapVirtualKeyW(vk, 0)
    i = INPUT(type=1)
    if scan:
        flags = 0x0008 | (0x0001 if vk in EXTENDED_VKS else 0) | (0x0002 if up else 0)
        i.ki = KEYBDINPUT(0, scan, flags, 0, MAGIC)
    else:
        i.ki = KEYBDINPUT(vk, 0, 0x0002 if up else 0, 0, MAGIC)
    _send(i)


def mouse_button(code, up):
    if code in (WHEEL_UP, WHEEL_DOWN):
        if not up:
            _send(_mouse(0x0800, data=120 if code == WHEEL_UP else -120))
        return
    down_f, up_f, data = _MOUSE_FLAGS[code]
    _send(_mouse(up_f if up else down_f, data=data))


def move_abs(x, y):
    vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    vw, vh = max(user32.GetSystemMetrics(78), 2), max(user32.GetSystemMetrics(79), 2)
    nx = ((x - vx) * 65535 + (vw - 1) // 2) // (vw - 1)
    ny = ((y - vy) * 65535 + (vh - 1) // 2) // (vh - 1)
    _send(_mouse(0x0001 | 0x8000 | 0x4000, nx, ny))


def move_rel(dx, dy):
    if dx or dy:
        _send(_mouse(0x0001, int(dx), int(dy)))


def cursor_pos():
    p = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def screen_size():
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


# --- Names ------------------------------------------------------------------
def key_name(vk):
    scan = user32.MapVirtualKeyW(vk, 0)
    if scan:
        lparam = (scan << 16) | ((1 << 24) if vk in EXTENDED_VKS else 0)
        buf = ctypes.create_unicode_buffer(64)
        if user32.GetKeyNameTextW(lparam, buf, 64):
            v = buf.value
            return v.title() if len(v) > 1 else v.upper()
    return f"Tuş {vk:#04x}"


# --- Windows / processes -----------------------------------------------------
def _exe_of(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return pid.value, ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return pid.value, os.path.basename(buf.value)
        return pid.value, ""
    finally:
        kernel32.CloseHandle(h)


def window_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if not n:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def foreground():
    """(title, exe name) of the foreground window."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "", ""
    return window_title(hwnd), _exe_of(hwnd)[1]


_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = (_EnumProc, wintypes.LPARAM)


def open_windows():
    """Windows shown on the taskbar: [(title, exe)], excluding this program, sorted."""
    own = os.getpid()
    found = {}

    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x80:  # WS_EX_TOOLWINDOW
            return True
        cloaked = wintypes.DWORD()
        try:
            ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        except OSError:
            pass
        if cloaked.value:
            return True
        title = window_title(hwnd).strip()
        if not title or title == "Program Manager":
            return True
        pid, exe = _exe_of(hwnd)
        if pid != own and exe:
            found[(title, exe)] = None
        return True

    user32.EnumWindows(_EnumProc(visit), 0)
    return sorted(found, key=lambda t: t[0].lower())


# --- Window styles (overlay) ---------------------------------------------------
def make_click_through(tk_window):
    """Makes a Tk window click-through, non-activating and hidden from the taskbar."""
    tk_window.update_idletasks()
    hwnd = user32.GetParent(tk_window.winfo_id()) or tk_window.winfo_id()
    style = user32.GetWindowLongW(hwnd, -20)
    style |= 0x20 | 0x80000 | 0x80 | 0x08000000  # TRANSPARENT | LAYERED | TOOLWINDOW | NOACTIVATE
    user32.SetWindowLongW(hwnd, -20, style)


def dark_titlebar(tk_window, dark):
    try:
        tk_window.update_idletasks()
        hwnd = user32.GetParent(tk_window.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


# --- Elevation / process ------------------------------------------------------
def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def self_command(extra_args=()):
    """(exe, arguments) that start this program again."""
    if getattr(sys, "frozen", False):
        return sys.executable, list(extra_args)
    return sys.executable, [os.path.abspath(sys.argv[0])] + list(extra_args)


def _quote(a):
    return '"' + a.replace('"', '\\"') + '"' if (" " in a or not a) else a


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(SHELLEXECUTEINFOW),)
kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)


def run_elevated(exe, args, wait=True, show=0):
    """Runs elevated through UAC. Returns the exit code (wait) or None; 1223 when the user cancels."""
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = " ".join(_quote(a) for a in args)
    info.nShow = show
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        return ctypes.get_last_error() or 1
    if not wait or not info.hProcess:
        if info.hProcess:
            kernel32.CloseHandle(info.hProcess)
        return None
    try:
        kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(info.hProcess)
