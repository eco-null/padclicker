# padclicker

Gamepad, keyboard and mouse remapping for Windows: macros, turbo, layers, a virtual controller and a multi-point autoclicker. Free and open source.

I built it because a friend uses a paid remapper and wanted a free one that does the same job. padclicker covers most of those features in one exe.

![padclicker main window, dark theme](docs/main-dark.png)

> The interface is in Turkish. The code, docs and releases are in English.

## Download

Get `padclicker.exe` from the [latest release](https://github.com/eco-null/padclicker/releases/latest). It is a single file, with nothing to install.

On first start, padclicker offers to install or update two drivers:
- [ViGEmBus](https://github.com/nefarius/ViGEmBus), for the virtual controller.
- [HidHide](https://github.com/nefarius/HidHide), for hiding your physical controller from games.

Windows asks for approval for each one, and HidHide may need a restart. Everything else works without them. You can install them later from **Ayarlar > Sürücüler** (Settings > Drivers).

## What it does

| Area | Details |
| --- | --- |
| Inputs | Xbox, PS4, PS5 and Switch Pro controllers (SDL2), keyboard, mouse buttons and wheel, stick directions, half and full trigger presses |
| Activators | Press, release, double tap, triple tap, long press, while held, toggle |
| Shortcuts | Buttons pressed together, such as LB + A |
| Actions | Key, mouse click (optionally at a fixed screen point), macro, virtual controller button, layer switch, profile switch, launch an app, radial menu, disable a key |
| Turbo | Repeat any held or toggled action every N seconds; this is also the autoclicker |
| Blocking | Keep the original keyboard or mouse input from reaching the game; controllers are hidden through HidHide |
| Layers | A main layer plus 9 shift layers; unmapped keys fall through to the main layer |
| Analog | Stick to mouse, Flick Stick, stick to wheel, gyro to mouse or stick, touchpad to mouse, mouse to virtual stick, dead zone and response curve |
| Virtual controller | Xbox 360 or DualShock 4 through ViGEmBus, with passthrough for unmapped controls and rumble forwarding |
| Profiles | Per-app profiles that switch on their own, 4 slots on Ctrl + Alt + 1-4, import and export as JSON |
| Controller extras | Rumble feedback, LED color, DualSense trigger effects |
| Overlay | Toasts, a crosshair and the radial menu (borderless windowed games) |
| App | Dark and light themes, system tray, single instance, command line |

## Quick start

1. Pick a profile on the left and open **Eşlemeler** (Mappings) > **Yeni ekle** (Add new).
2. Press **Algıla** (Detect), then press the key or button to map.
3. Choose when it runs and what it does, then save.
4. In **Profil ayarları** (Profile settings), add the game's exe so the profile turns on when the game is in front.

**Example:** "Click the bottom-left corner every 2 seconds while X is toggled on":
- Key: controller X
- When: toggle
- Action: left click at a fixed point
- Turbo: 2 seconds

| Hotkey | Action |
| --- | --- |
| `F9` or controller `Back + Start` | Stop everything |
| `F10` | Pause / resume mappings |
| `Ctrl + Alt + 1-4` | Switch to the profile in that slot |
| `F8` | Take the cursor position, or finish a live macro recording |

Command line (forwarded to the running instance):

```
padclicker.exe --profile "Diablo IV"
padclicker.exe --stop
padclicker.exe --toggle
padclicker.exe --quit
padclicker.exe --minimized
```

Settings live in `%APPDATA%\padclicker\config.json`.

| Mapping editor | Settings |
| --- | --- |
| ![Mapping editor](docs/mapping-editor.png) | ![Settings, light theme](docs/settings.png) |

## Good to know

- **Online games:** Many games, Diablo IV included, forbid third-party automation in their terms. Turbo and macros can get an account banned. padclicker never touches game files or memory and makes no attempt to hide from anti-cheat. Use it at your own risk.
- **Elevated games:** If a game runs as administrator, padclicker must too. Enable **Her zaman yönetici olarak başlat** (Always start as administrator).
- **Controller hiding:** It is turned off when padclicker exits. If padclicker crashes, start it and quit it once to restore your controller.
- **Antivirus:** Executables built with PyInstaller are sometimes flagged by antivirus tools as a false positive. You can build it yourself from source.

## Build from source

Requires Windows and Python 3.10 or newer.

```powershell
.\build.ps1
```

The script:
- creates a virtual environment in `%TEMP%`,
- installs pinned dependencies,
- downloads the signed ViGEmBus and HidHide installers,
- copies SDL2.dll,
- checks every file against a pinned SHA-256,
- writes `dist\padclicker.exe`.

To run without building:

```powershell
python padclicker.py
```

This also needs `pip install vgamepad pystray pillow` and `SDL2.dll` in `vendor\sdl`.

| Path | Purpose |
| --- | --- |
| `app/engine.py` | Mapping engine: activators, layers, turbo, macros, analog, virtual controller |
| `app/hooks.py` | Low-level keyboard and mouse hook with blocking |
| `app/sdl.py` | Controller input through SDL2 |
| `app/vpad.py` | Virtual controller through ViGEmBus |
| `app/drivers.py` | Driver detection, silent install, HidHide control |
| `app/ui.py`, `app/editors.py`, `app/overlay.py` | Tkinter interface and overlays |
| `app/model.py` | Settings model, validation, display names |

## License

MIT. See [LICENSE](LICENSE). Bundled components keep their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
