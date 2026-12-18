"""Virtual Xbox 360 / DualShock 4 controller through ViGEmBus."""


class VirtualPad:
    """The full state is given every frame; nothing is sent to the driver when it did not change."""

    def __init__(self, kind, on_rumble=None):
        import vgamepad as vg  # raises here when the driver is missing
        self.vg, self.kind = vg, kind
        self.pad = vg.VX360Gamepad() if kind == "x360" else vg.VDS4Gamepad()
        self._last = None
        self._cb = None
        if on_rumble:
            def cb(client, target, large_motor, small_motor, led_number, user_data):
                on_rumble(large_motor / 255.0, small_motor / 255.0)
            try:
                self.pad.register_notification(callback_function=cb)
                self._cb = cb
            except Exception:
                pass
        if kind == "x360":
            B = vg.XUSB_BUTTON
            self._bmap = {"a": B.XUSB_GAMEPAD_A, "b": B.XUSB_GAMEPAD_B, "x": B.XUSB_GAMEPAD_X,
                          "y": B.XUSB_GAMEPAD_Y, "back": B.XUSB_GAMEPAD_BACK, "start": B.XUSB_GAMEPAD_START,
                          "guide": B.XUSB_GAMEPAD_GUIDE, "leftstick": B.XUSB_GAMEPAD_LEFT_THUMB,
                          "rightstick": B.XUSB_GAMEPAD_RIGHT_THUMB, "leftshoulder": B.XUSB_GAMEPAD_LEFT_SHOULDER,
                          "rightshoulder": B.XUSB_GAMEPAD_RIGHT_SHOULDER, "dpup": B.XUSB_GAMEPAD_DPAD_UP,
                          "dpdown": B.XUSB_GAMEPAD_DPAD_DOWN, "dpleft": B.XUSB_GAMEPAD_DPAD_LEFT,
                          "dpright": B.XUSB_GAMEPAD_DPAD_RIGHT}
        else:
            B, S = vg.DS4_BUTTONS, vg.DS4_SPECIAL_BUTTONS
            self._bmap = {"a": B.DS4_BUTTON_CROSS, "b": B.DS4_BUTTON_CIRCLE, "x": B.DS4_BUTTON_SQUARE,
                          "y": B.DS4_BUTTON_TRIANGLE, "back": B.DS4_BUTTON_SHARE, "start": B.DS4_BUTTON_OPTIONS,
                          "leftstick": B.DS4_BUTTON_THUMB_LEFT, "rightstick": B.DS4_BUTTON_THUMB_RIGHT,
                          "leftshoulder": B.DS4_BUTTON_SHOULDER_LEFT, "rightshoulder": B.DS4_BUTTON_SHOULDER_RIGHT}
            self._smap = {"guide": S.DS4_SPECIAL_BUTTON_PS, "touchpad": S.DS4_SPECIAL_BUTTON_TOUCHPAD}
            D = vg.DS4_DPAD_DIRECTIONS
            self._dpad = {(0, 0): D.DS4_BUTTON_DPAD_NONE, (0, 1): D.DS4_BUTTON_DPAD_NORTH,
                          (1, 1): D.DS4_BUTTON_DPAD_NORTHEAST, (1, 0): D.DS4_BUTTON_DPAD_EAST,
                          (1, -1): D.DS4_BUTTON_DPAD_SOUTHEAST, (0, -1): D.DS4_BUTTON_DPAD_SOUTH,
                          (-1, -1): D.DS4_BUTTON_DPAD_SOUTHWEST, (-1, 0): D.DS4_BUTTON_DPAD_WEST,
                          (-1, 1): D.DS4_BUTTON_DPAD_NORTHWEST}

    def apply(self, buttons, axes):
        """buttons: control names; axes: lx, ly, rx, ry (-1..1, up is +), lt, rt (0..1)."""
        key = (frozenset(buttons), tuple(round(axes[k], 3) for k in ("lx", "ly", "rx", "ry", "lt", "rt")))
        if key == self._last:
            return
        self._last = key
        p = self.pad
        p.reset()
        for b in buttons:
            if b in self._bmap:
                p.press_button(button=self._bmap[b])
        p.left_trigger_float(value_float=axes["lt"])
        p.right_trigger_float(value_float=axes["rt"])
        if self.kind == "x360":
            p.left_joystick_float(x_value_float=axes["lx"], y_value_float=axes["ly"])
            p.right_joystick_float(x_value_float=axes["rx"], y_value_float=axes["ry"])
        else:
            for b in buttons:
                if b in self._smap:
                    p.press_special_button(special_button=self._smap[b])
            dx = ("dpright" in buttons) - ("dpleft" in buttons)
            dy = ("dpup" in buttons) - ("dpdown" in buttons)
            p.directional_pad(direction=self._dpad[(dx, dy)])
            if axes["lt"] > 0.05:
                p.press_button(button=self.vg.DS4_BUTTONS.DS4_BUTTON_TRIGGER_LEFT)
            if axes["rt"] > 0.05:
                p.press_button(button=self.vg.DS4_BUTTONS.DS4_BUTTON_TRIGGER_RIGHT)
            p.left_joystick_float(x_value_float=axes["lx"], y_value_float=-axes["ly"])
            p.right_joystick_float(x_value_float=axes["rx"], y_value_float=-axes["ry"])
        p.update()

    def close(self):
        try:
            self.pad.reset()
            self.pad.update()
        except Exception:
            pass
        self.pad = None
