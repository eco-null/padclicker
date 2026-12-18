"""Controller input through SDL2: Xbox, PS4/PS5, Switch Pro; gyro, touchpad, rumble, LED."""
import ctypes
import time
from ctypes import c_char_p, c_float, c_int, c_uint8, c_uint16, c_uint32, c_void_p

from .model import PAD_BUTTONS

SDL_INIT_JOYSTICK, SDL_INIT_GAMECONTROLLER, SDL_INIT_EVENTS, SDL_INIT_SENSOR = 0x200, 0x2000, 0x4000, 0x8000
SENSOR_GYRO = 2
TYPE_NAMES = {1: "Xbox 360", 2: "Xbox One", 3: "PS3", 4: "PS4", 5: "Switch Pro", 6: "Sanal", 7: "PS5",
              11: "Joy-Con sol", 12: "Joy-Con sağ", 13: "Joy-Con çift"}
PS5_TYPE = 7

# DualSense trigger effects (bytes from SDL's testgamecontroller sample).
_TRIGGER_BYTES = {"off": [0x05] + [0] * 10, "resist": [0x01, 0, 110] + [0] * 8,
                  "vibrate": [0x06, 15, 63, 128] + [0] * 7}


class _Event(ctypes.Structure):
    _fields_ = [("type", c_uint32), ("_pad", ctypes.c_byte * 60)]


class Controller:
    def __init__(self, lib, index):
        self.lib = lib
        self.handle = lib.SDL_GameControllerOpen(index)
        if not self.handle:
            raise OSError((lib.SDL_GetError() or b"").decode(errors="replace"))
        js = lib.SDL_GameControllerGetJoystick(self.handle)
        self.iid = lib.SDL_JoystickInstanceID(js)
        self.name = (lib.SDL_GameControllerName(self.handle) or b"Kumanda").decode(errors="replace")
        self.type = lib.SDL_GameControllerGetType(self.handle)
        self.has_gyro = bool(lib.SDL_GameControllerHasSensor(self.handle, SENSOR_GYRO))
        if self.has_gyro:
            lib.SDL_GameControllerSetSensorEnabled(self.handle, SENSOR_GYRO, 1)
        self.has_touch = lib.SDL_GameControllerGetNumTouchpads(self.handle) > 0
        self.has_led = bool(lib.SDL_GameControllerHasLED(self.handle))

    @property
    def label(self):
        t = TYPE_NAMES.get(self.type)
        return f"{self.name}" if not t or t in self.name else f"{self.name} ({t})"

    def close(self):
        if self.handle:
            self.lib.SDL_GameControllerClose(self.handle)
            self.handle = None


class Pads:
    """Merged state of every connected controller."""

    def __init__(self, dll_path):
        lib = ctypes.CDLL(str(dll_path))
        self.lib = lib
        lib.SDL_SetHint.argtypes = (c_char_p, c_char_p)
        lib.SDL_GetError.restype = c_char_p
        lib.SDL_Init.argtypes = (c_uint32,)
        lib.SDL_GameControllerOpen.restype = c_void_p
        lib.SDL_GameControllerOpen.argtypes = (c_int,)
        lib.SDL_GameControllerGetJoystick.restype = c_void_p
        lib.SDL_GameControllerGetJoystick.argtypes = (c_void_p,)
        lib.SDL_JoystickInstanceID.argtypes = (c_void_p,)
        lib.SDL_JoystickGetDeviceInstanceID.argtypes = (c_int,)
        lib.SDL_IsGameController.argtypes = (c_int,)
        lib.SDL_GameControllerName.restype = c_char_p
        lib.SDL_GameControllerName.argtypes = (c_void_p,)
        lib.SDL_GameControllerGetType.argtypes = (c_void_p,)
        lib.SDL_GameControllerGetAttached.argtypes = (c_void_p,)
        lib.SDL_GameControllerClose.argtypes = (c_void_p,)
        lib.SDL_GameControllerGetButton.argtypes = (c_void_p, c_int)
        lib.SDL_GameControllerGetButton.restype = c_uint8
        lib.SDL_GameControllerGetAxis.argtypes = (c_void_p, c_int)
        lib.SDL_GameControllerGetAxis.restype = ctypes.c_int16
        lib.SDL_GameControllerHasSensor.argtypes = (c_void_p, c_int)
        lib.SDL_GameControllerSetSensorEnabled.argtypes = (c_void_p, c_int, c_int)
        lib.SDL_GameControllerGetSensorData.argtypes = (c_void_p, c_int, ctypes.POINTER(c_float), c_int)
        lib.SDL_GameControllerGetNumTouchpads.argtypes = (c_void_p,)
        lib.SDL_GameControllerGetTouchpadFinger.argtypes = (
            c_void_p, c_int, c_int, ctypes.POINTER(c_uint8), ctypes.POINTER(c_float),
            ctypes.POINTER(c_float), ctypes.POINTER(c_float))
        lib.SDL_GameControllerRumble.argtypes = (c_void_p, c_uint16, c_uint16, c_uint32)
        lib.SDL_GameControllerHasLED.argtypes = (c_void_p,)
        lib.SDL_GameControllerSetLED.argtypes = (c_void_p, c_uint8, c_uint8, c_uint8)
        lib.SDL_GameControllerSendEffect.argtypes = (c_void_p, c_void_p, c_int)
        lib.SDL_PollEvent.argtypes = (ctypes.POINTER(_Event),)
        # Xbox controllers are read through XInput: RawInput/WGI are unreliable while the game is in front and we are in the background.
        # PS4/PS5/Switch controllers are read through HIDAPI, which also works in the background.
        for k, v in ((b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"1"),
                     (b"SDL_JOYSTICK_RAWINPUT", b"0"),
                     (b"SDL_JOYSTICK_WGI", b"0"),
                     (b"SDL_XINPUT_ENABLED", b"1"),
                     (b"SDL_JOYSTICK_HIDAPI_PS4_RUMBLE", b"1"),
                     (b"SDL_JOYSTICK_HIDAPI_PS5_RUMBLE", b"1"),
                     (b"SDL_HINT_NO_SIGNAL_HANDLERS", b"1")):
            lib.SDL_SetHint(k, v)
        if lib.SDL_Init(SDL_INIT_JOYSTICK | SDL_INIT_GAMECONTROLLER | SDL_INIT_EVENTS | SDL_INIT_SENSOR) != 0:
            raise OSError("SDL başlatılamadı: " + (lib.SDL_GetError() or b"").decode(errors="replace"))
        lib.SDL_GameControllerTypeForIndex.argtypes = (c_int,)
        self.ctrls = {}
        self.ignored = set()
        self._ignore_until = 0.0
        self._ignore_types = set()
        self._next_scan = 0.0
        self._ev = _Event()
        self._gyro = (c_float * 3)()
        self._tf = (c_uint8(), c_float(), c_float(), c_float())

    # ---- devices
    def ignore_new(self, kind, seconds=3.0):
        """Ignore the device of the same type as our virtual controller that appears shortly after.

        Physical controllers connected before are already open and are not affected.
        """
        self._scan()
        self._ignore_types = {1, 2} if kind == "x360" else {4}
        self._ignore_until = time.monotonic() + seconds
        self._next_scan = 0.0

    def _scan(self):
        lib = self.lib
        for iid, c in list(self.ctrls.items()):
            if not lib.SDL_GameControllerGetAttached(c.handle):
                c.close()
                del self.ctrls[iid]
        now = time.monotonic()
        for i in range(lib.SDL_NumJoysticks()):
            iid = lib.SDL_JoystickGetDeviceInstanceID(i)
            if iid in self.ctrls or iid in self.ignored or not lib.SDL_IsGameController(i):
                continue
            if now < self._ignore_until and lib.SDL_GameControllerTypeForIndex(i) in self._ignore_types:
                self.ignored.add(iid)
                self._ignore_until = 0.0  # only one device: our virtual controller
                continue
            try:
                c = Controller(lib, i)
                self.ctrls[c.iid] = c
            except OSError:
                self.ignored.add(iid)

    def poll(self):
        lib, changed = self.lib, False
        while lib.SDL_PollEvent(ctypes.byref(self._ev)):
            if self._ev.type in (0x605, 0x606, 0x653, 0x654):  # device added/removed
                changed = True
        now = time.monotonic()
        if changed or now >= self._next_scan:
            self._scan()
            self._next_scan = now + 1.0
        lib.SDL_GameControllerUpdate()

    def names(self):
        return [c.label for c in self.ctrls.values()]

    # ---- state
    def read(self):
        """(button set, axes, gyro (rad/s) or None, touch (x, y) or None)."""
        lib = self.lib
        buttons = set()
        axes = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.0}
        gyro = touch = None
        for c in self.ctrls.values():
            h = c.handle
            for idx, name in enumerate(PAD_BUTTONS):
                if lib.SDL_GameControllerGetButton(h, idx):
                    buttons.add(name)
            vals = [lib.SDL_GameControllerGetAxis(h, a) / 32767.0 for a in range(6)]
            for key, v in zip(("lx", "ly", "rx", "ry", "lt", "rt"), vals):
                if key in ("ly", "ry"):
                    v = -v  # up is positive
                if abs(v) > abs(axes[key]):
                    axes[key] = max(-1.0, min(1.0, v))
            if c.has_gyro and gyro is None:
                if lib.SDL_GameControllerGetSensorData(h, SENSOR_GYRO, self._gyro, 3) == 0:
                    gyro = (self._gyro[0], self._gyro[1], self._gyro[2])
            if c.has_touch and touch is None:
                st, x, y, p = self._tf
                if lib.SDL_GameControllerGetTouchpadFinger(h, 0, 0, ctypes.byref(st), ctypes.byref(x),
                                                           ctypes.byref(y), ctypes.byref(p)) == 0 and st.value:
                    touch = (x.value, y.value)
        return buttons, axes, gyro, touch

    # ---- output
    def rumble(self, low, high, ms):
        for c in self.ctrls.values():
            self.lib.SDL_GameControllerRumble(c.handle, int(low * 65535), int(high * 65535), int(ms))

    def set_led(self, color):
        if not color:
            return
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        for c in self.ctrls.values():
            if c.has_led:
                self.lib.SDL_GameControllerSetLED(c.handle, r, g, b)

    def set_trigger_effect(self, kind):
        data = (c_uint8 * 47)()
        data[0] = 0x04 | 0x08
        for i, v in enumerate(_TRIGGER_BYTES.get(kind, _TRIGGER_BYTES["off"])):
            data[10 + i] = v
            data[21 + i] = v
        for c in self.ctrls.values():
            if c.type == PS5_TYPE:
                self.lib.SDL_GameControllerSendEffect(c.handle, data, 47)

    def close(self):
        for c in self.ctrls.values():
            c.close()
        self.ctrls.clear()
        self.lib.SDL_Quit()
