"""Генератор синтетических «игровых» скриншотов с известным текстом.

Имитирует типичные для Battle Brothers условия: тёмные и пергаментные панели
с шумом и виньеткой, шрифт с засечками, мелкий текст подсказок, цветные
числа, обводка текста поверх «карты». Оригинальные ресурсы игры не используются.

Запуск: python gen_synthetic.py out_dir [кол-во]
Для каждого N.png пишется N.json с эталонными строками и их рамками.
"""
import json, random, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = [
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]
SENTENCES = [
    "The men gather around the campfire, sharing stories of old battles.",
    "A peasant approaches, asking for help against the brigands in the hills.",
    "You may hire this sellsword for 1,250 crowns.",
    "Daily wage: 18 crowns",
    "Melee Skill +5, Resolve -10",
    "This shield has seen better days. Durability 24/32",
    "Hits to the head deal 50% more damage.",
    "We should leave before the undead return at nightfall.",
    "Contract: Escort the caravan to Hollowmarsh",
    "Reward: 900 crowns upon completion",
    "Your company has gained 3 renown.",
    "The beast lunges at Wolfram and misses (Chance: 42, Rolled: 77)",
    "Accept the offer",
    "Decline and move on",
    "Fatigue builds up with every swing of the axe.",
    "Hunger and low morale may cause desertion.",
    "Inventory is full. Sell or discard items first.",
    "Armor: 95/95  Helmet: 120/120",
    "A dense forest. Movement is slowed.",
    "He was a farmer once, before the war took everything from him.",
    "Ambushed! The enemy has the initiative this turn.",
    "Experience: 1,840 / 2,000",
    "Do you want to retire the company? All progress will be lost.",
    "Bandit Leader",
    "Ancient Dead",
    "Ironmonger's Shop",
]
PALETTES = [  # (фон1, фон2, цвет текста)
    ((38, 28, 20), (60, 45, 30), (225, 205, 165)),   # тёмное дерево
    ((205, 180, 135), (170, 140, 95), (45, 30, 20)),  # пергамент
    ((20, 20, 24), (45, 42, 40), (240, 240, 235)),    # тёмная подсказка
    ((70, 85, 60), (40, 55, 35), (255, 255, 255)),    # карта, обводка
]
ACCENTS = [(130, 200, 90), (220, 70, 60), (90, 160, 230), (230, 190, 70)]


def background(w, h, c1, c2, rng):
    y = np.linspace(0, 1, h)[:, None, None]
    base = np.array(c1) * (1 - y) + np.array(c2) * y
    img = np.broadcast_to(base, (h, w, 3)).astype(np.float32)
    img = img + rng.normal(0, 9, (h, w, 1))  # зерно
    yy, xx = np.mgrid[0:h, 0:w]
    v = 1 - 0.35 * (((xx - w / 2) / w) ** 2 + ((yy - h / 2) / h) ** 2)
    return Image.fromarray(np.clip(img * v[..., None], 0, 255).astype(np.uint8))


def make(i, out, rng):
    w, h = rng.choice([(1280, 720), (1920, 1080), (900, 600)])
    pal = PALETTES[i % len(PALETTES)]
    img = background(w, h, pal[0], pal[1], rng)
    d = ImageDraw.Draw(img)
    lines, y = [], int(rng.integers(20, 80))
    outline = pal is PALETTES[3]
    while y < h - 60:
        text = SENTENCES[rng.integers(len(SENTENCES))]
        size = int(rng.choice([13, 15, 17, 20, 24, 30]))
        font = ImageFont.truetype(FONTS[rng.integers(len(FONTS))], size)
        x = int(rng.integers(20, max(21, w // 4)))
        col = pal[2] if rng.random() > 0.2 else ACCENTS[rng.integers(len(ACCENTS))]
        box = d.textbbox((x, y), text, font=font)
        if box[2] > w - 10:
            y += size; continue
        kw = dict(stroke_width=2, stroke_fill=(0, 0, 0)) if outline else {}
        d.text((x, y), text, font=font, fill=col, **kw)
        lines.append({"text": text, "box": [int(v) for v in box], "size": size})
        y = box[3] + int(rng.integers(8, 40))
    if rng.random() < 0.3:  # лёгкое размытие масштабирования
        img = img.filter(ImageFilter.GaussianBlur(0.6))
    img.save(out / f"{i:03d}.png")
    (out / f"{i:03d}.json").write_text(json.dumps({"lines": lines}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 24
    rng = np.random.default_rng(42)
    for i in range(n):
        make(i, out, rng)
    print(f"{n} картинок в {out}")
