"""Картинка «как в игре» для самопроверки собранной программы (без материалов игры).

    python packaging/make_test_image.py test.png
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def font(size, bold=False):
    for p in (["C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/arialbd.ttf"] if bold else
              ["C:/Windows/Fonts/georgia.ttf", "C:/Windows/Fonts/arial.ttf"]) + \
             ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


img = Image.new("RGB", (1280, 720), (38, 30, 24))
d = ImageDraw.Draw(img)
d.rectangle([300, 120, 980, 560], fill=(62, 48, 36), outline=(150, 120, 80), width=3)
d.text((640, 160), "ALONG THE ROAD...", font=font(30, True), fill=(230, 180, 60), anchor="mm")
y = 220
for line in ["While marching along, a lone merchant with his packhorse",
             "emerges onto your path. He offers you a fine Kite Shield."]:
    d.text((330, y), line, font=font(22), fill=(225, 215, 195))
    y += 30
d.text((330, 330), "Melee Defense + 15", font=font(22), fill=(120, 200, 120))
d.text((330, 370), "Ranged Defense + 25", font=font(22), fill=(120, 200, 120))
# Русская строка с английскими словами (как в справке программы) — её переводить не нужно.
d.text((330, 420), "Включите режим «Borderless Windowed» (Options → Video).", font=font(20), fill=(200, 200, 200))
d.rectangle([400, 470, 880, 520], fill=(90, 40, 30), outline=(170, 120, 60), width=2)
d.text((640, 495), "Not interested.", font=font(24), fill=(240, 200, 90), anchor="mm")
img.save(sys.argv[1] if len(sys.argv) > 1 else "test.png")
