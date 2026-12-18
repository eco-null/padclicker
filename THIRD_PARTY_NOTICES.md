# Third-party notices

The released `padclicker.exe` bundles the following software. Each keeps its own license.

| Component | Version | License | Source |
| --- | --- | --- | --- |
| ViGEmBus installer (Nefarius Software Solutions) | 1.22.0 | BSD-3-Clause | https://github.com/nefarius/ViGEmBus |
| HidHide installer (Nefarius Software Solutions) | 1.5.230 | MIT | https://github.com/nefarius/HidHide |
| SDL2 | 2.32.10 | zlib | https://github.com/libsdl-org/SDL |
| vgamepad (includes ViGEmClient) | 0.2.0 | MIT | https://github.com/yannbouteiller/vgamepad |
| pystray | 0.19.5 | LGPL-3.0 | https://github.com/moses-palmer/pystray |
| Pillow | 13.0.0 | MIT-CMU | https://github.com/python-pillow/Pillow |
| Python and Tcl/Tk | 3.14 / 8.6 | PSF / Tcl license | https://www.python.org |
| PyInstaller bootloader | 6.22.3 | GPL-2.0 with bootloader exception | https://github.com/pyinstaller/pyinstaller |

The driver installers run unchanged, and only after the user accepts the Windows elevation prompt.
pystray is loaded as a separate Python module; you can rebuild the executable with a modified copy
using `build.ps1`.
