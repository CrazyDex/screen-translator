"""Картинки-превью: как будет выглядеть перевод поверх кадра (это ещё не оверлей, просто PIL).

    python render_preview.py кадр.png результат.json --over over.png --subs subs.png

результат.json — из pipeline.py --json. Режимы:
  over — перевод на месте оригинала: под каждой строкой плашка цвета фона, текст цвета оригинала;
  subs — все переводы полосой субтитров внизу экрана.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from statistics import median

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout import Line, _is_caps  # noqa: E402

FONT_CANDIDATES = {
    "regular": ["C:/Windows/Fonts/georgia.ttf", "C:/Windows/Fonts/times.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"],
    "bold": ["C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/timesbd.ttf",
             "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"],
}


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for p in FONT_CANDIDATES["bold" if bold else "regular"]:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


def colors(img: Image.Image, box) -> tuple[tuple, tuple]:
    """Цвет фона и цвет текста внутри рамки строки.
    Фон — большинство пикселей (медиана); текст — край яркости, дальний от фона
    (светлый текст на тёмном дереве, тёмный — на пергаменте)."""
    crop = img.crop(tuple(int(v) for v in box)).convert("RGB")
    data = crop.get_flattened_data() if hasattr(crop, "get_flattened_data") else crop.getdata()
    px = sorted(data, key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
    n = len(px)
    bg = tuple(int(median(c[i] for c in px[n // 4: 3 * n // 4])) for i in range(3))
    lum = lambda c: c[0] * 0.3 + c[1] * 0.6 + c[2] * 0.1
    tail = max(1, n // 12)
    dark, light = px[:tail], px[-tail:]
    ext = light if abs(lum(light[tail // 2]) - lum(bg)) >= abs(lum(dark[tail // 2]) - lum(bg)) else dark
    fg = tuple(int(median(c[i] for c in ext)) for i in range(3))
    return bg, fg


def wrap_into(words: list[str], widths: list[float], f) -> tuple[list[str], list[str]]:
    """Раскладывает слова по строкам заданной ширины. Возвращает строки и слова, которые не влезли."""
    rows, i = [], 0
    for w in widths:
        row = ""
        while i < len(words):
            cand = f"{row} {words[i]}" if row else words[i]
            if row and f.getlength(cand) > w:
                break
            row, i = cand, i + 1
        rows.append(row)
    return rows, words[i:]


def analyze(blocks: list[dict]) -> list[dict]:
    """Для каждого абзаца: высота строки для шрифта, выравнивание и ширина колонки.

    Строки, начинающиеся с одного x (±5 px), — один столбец текста, выровненный по левому краю.
    Высота рамки OCR у отдельной строки «гуляет», поэтому шрифт одиночной строки берём по столбцу.
    Одиночная надпись, ни с кем не выровненная или заметно крупнее соседей по столбцу, — кнопка
    или заголовок: её ставим по центру исходной надписи.
    """
    all_lines = [bx for b in blocks for bx in b["line_boxes"]]
    info = []
    for b in blocks:
        x0 = b["line_boxes"][0][0]
        col = [bx for bx in all_lines if abs(bx[0] - x0) <= 5]
        own_h = median(bx[3] - bx[1] for bx in b["line_boxes"])
        col_h = median(bx[3] - bx[1] for bx in col)
        single = b["lines"] == 1
        caps = _is_caps(b["en"])
        centered = single and (caps or len(col) == 1 or own_h >= 1.35 * col_h)
        info.append({
            "caps": caps, "single": single, "centered": centered,
            "lh": own_h if centered or not single else min(own_h, col_h * 1.1),
            "col_right": max(bx[2] for bx in col),
            "col_size": len(col),
        })
    return info


def render_over(img: Image.Image, blocks: list[dict]) -> Image.Image:
    out = img.convert("RGBA")
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    texts = []  # текст рисуем после всех плашек, чтобы плашка соседа его не закрыла
    for b, inf in zip(blocks, analyze(blocks)):
        lines = [Line(t, tuple(bx)) for t, bx in zip(b["line_texts"], b["line_boxes"])]
        right = max(l.box[2] for l in lines)
        own_h = median(l.h for l in lines)
        pitch = median([lines[i + 1].box[1] - lines[i].box[1] for i in range(len(lines) - 1)] or [own_h * 1.05])
        caps, single, centered, lh = inf["caps"], inf["single"], inf["centered"], inf["lh"]
        bg, fg = colors(img, b["box"])
        words = b["ru"].split()
        base = int(lh * 0.82)
        ow = lines[0].box[2] - lines[0].box[0]
        if centered:
            # Кнопку можно расширить в стороны; шрифт уменьшаем не больше чем на 20%.
            sizes = range(base, int(base * 0.8) - 1, -1)
        else:
            # Абзац лучше чуть уменьшить, чем вылезти за рамку; одиночную строку — перенести на вторую.
            sizes = range(base, max(9, int(base * (0.72 if not single else 0.8))) - 1, -1)
        for size in sizes:
            f = font(size, caps)
            if centered:
                widths = [ow * 1.4 if size > sizes[-1] else 10 ** 6]
            elif single:
                # Можно дотянуть до правого края своей колонки текста; одинокую строку — на 20%.
                widths = [max(ow * 1.02, inf["col_right"] - lines[0].box[0]) if inf["col_size"] > 1 else ow * 1.2]
            else:
                widths = [right - l.box[0] for l in lines]
            rows, rest = wrap_into(words, widths, f)
            if not rest:
                break
        # Не влезло даже мелким шрифтом — добавляем строки снизу.
        extra_x = lines[-1].box[0]
        extra_w = max(right - extra_x, ow)
        while rest:
            more, rest = wrap_into(rest, [extra_w], f)
            rows += more
        for i, row in enumerate(rows):
            if not row:
                continue
            src = lines[min(i, len(lines) - 1)]
            if i < len(lines):
                x0, y0 = src.box[0], src.box[1]
            else:
                x0, y0 = extra_x, src.box[1] + pitch * (i - len(lines) + 1)
            tw = f.getlength(row)
            if centered:
                x0 = (src.box[0] + src.box[2]) / 2 - tw / 2
            x1 = max(x0 + tw, src.box[2] if i < len(lines) else 0)
            y1 = y0 + min(pitch, lh * 1.1)
            d.rectangle([min(x0, src.box[0] if i < len(lines) else x0) - 4, y0 - 3, x1 + 4, y1 + 2],
                        fill=bg + (252,))
            texts.append(((x0, y0 + (lh - size) / 2 - size * 0.12), row, f, fg))
    for xy, row, f, fg in texts:
        d.text(xy, row, font=f, fill=fg + (255,))
    return Image.alpha_composite(out, layer).convert("RGB")


def render_subs(img: Image.Image, blocks: list[dict]) -> Image.Image:
    W, H = img.size
    info = analyze(blocks)
    gold, white = (255, 205, 110), (240, 236, 228)
    items = []  # (text, color, bold)
    choices = []
    for n, (b, inf) in enumerate(zip(blocks, info)):
        caps = inf["caps"]
        if n and caps and len(b["en"].split()) == 1:
            continue  # подпись на карте (DUNKELWALD) — в субтитрах не нужна
        is_choice = inf["centered"] and not caps  # вариант ответа (кнопка)
        if is_choice:
            choices.append(b["ru"])
            continue
        if choices:
            items.append(("   ".join(f"{i}) {c}" for i, c in enumerate(choices, 1)), gold, True))
            choices = []
        items.append((b["ru"], gold if _is_caps(b["en"]) else white, _is_caps(b["en"])))
    if choices:
        items.append(("   ".join(f"{i}) {c}" for i, c in enumerate(choices, 1)), gold, True))

    margin, pad = int(W * 0.05), 18
    maxw = W - 2 * margin - 2 * pad
    for size in range(int(H * 0.024), 13, -1):
        rows = []
        for text, col, bold in items:
            f = font(size, bold)
            r, rest = [], text.split()
            while rest:
                more, rest = wrap_into(rest, [maxw], f)
                r += more
            rows += [(x, col, f) for x in r]
        step = int(size * 1.32)
        if len(rows) * step + 2 * pad < H * 0.42:
            break
    box_h = len(rows) * step + 2 * pad
    y0 = H - box_h - int(H * 0.02)
    out = img.convert("RGBA")
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle([margin, y0, W - margin, y0 + box_h], radius=14, fill=(12, 10, 8, 205))
    shadow = Image.new("RGBA", out.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for i, (row, col, f) in enumerate(rows):
        x = (W - f.getlength(row)) / 2
        y = y0 + pad + i * step
        sd.text((x + 1, y + 2), row, font=f, fill=(0, 0, 0, 255))
        d.text((x, y), row, font=f, fill=col + (255,))
    out = Image.alpha_composite(out, layer)
    out = Image.alpha_composite(out, shadow.filter(ImageFilter.GaussianBlur(1)))
    # текст поверх тени
    d2 = ImageDraw.Draw(out)
    for i, (row, col, f) in enumerate(rows):
        d2.text(((W - f.getlength(row)) / 2, y0 + pad + i * step), row, font=f, fill=col + (255,))
    return out.convert("RGB")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("result_json")
    ap.add_argument("--over")
    ap.add_argument("--subs")
    a = ap.parse_args()
    data = json.loads(Path(a.result_json).read_text("utf-8"))
    entry = next((e for e in data if Path(e["image"]).name == Path(a.image).name), data[0])
    img = Image.open(a.image)
    if a.over:
        render_over(img, entry["blocks"]).save(a.over)
    if a.subs:
        render_subs(img, entry["blocks"]).save(a.subs)


if __name__ == "__main__":
    main()
