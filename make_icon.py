"""Builds padclicker.ico: a white geometric P on a rounded obsidian square (eco-null mark)."""
from pathlib import Path
from PIL import Image, ImageDraw

S = 1024  # draw large, then scale down (anti-aliasing)
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((0, 0, S - 1, S - 1), radius=224, fill="#09090b")
w = 92                     # stroke width
x0, top, mid, bot = 352, 240, 560, 784
r = (mid - top) // 2
d.line((x0, top - w // 2, x0, bot), fill="#fafafa", width=w)          # stem
d.line((x0, top, 560, top), fill="#fafafa", width=w)                  # top
d.line((x0, mid, 560, mid), fill="#fafafa", width=w)                  # middle
d.arc((560 - r - w // 2, top - w // 2, 560 + r + w // 2, mid + w // 2), -90, 90, fill="#fafafa", width=w)
out = Path(__file__).with_name("padclicker.ico")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.resize((256, 256), Image.LANCZOS).save(out.with_suffix(".png"))
print(out)
