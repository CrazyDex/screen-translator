"""Склейка строк OCR в абзацы.

OCR отдаёт отдельные строки, а переводить по строкам нельзя: предложение рвётся
посередине, и перевод выходит бессвязным. Склеиваем строки, которые стоят вплотную
друг под другом, и переводим абзац целиком.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median


@dataclass
class Line:
    text: str
    box: tuple[float, float, float, float]  # x0, y0, x1, y1
    score: float = 1.0

    @property
    def h(self) -> float:
        return self.box[3] - self.box[1]


@dataclass
class Block:
    lines: list[Line] = field(default_factory=list)
    translation: str = ""
    bg: tuple[int, int, int] = (20, 20, 20)     # цвет фона под текстом
    fg: tuple[int, int, int] = (235, 235, 235)  # цвет текста оригинала

    @property
    def text(self) -> str:
        out = ""
        for ln in self.lines:
            t = ln.text.strip()
            if out.endswith("-") and t[:1].islower():  # перенос слова: "possi-" + "bly"
                out = out[:-1] + t
            else:
                out = f"{out} {t}" if out else t
        return out

    @property
    def box(self) -> tuple[float, float, float, float]:
        return (min(l.box[0] for l in self.lines), min(l.box[1] for l in self.lines),
                max(l.box[2] for l in self.lines), max(l.box[3] for l in self.lines))

    @property
    def line_h(self) -> float:
        return median(l.h for l in self.lines)


def _is_caps(t: str) -> bool:
    letters = [c for c in t if c.isalpha()]
    return len(letters) >= 3 and all(c.isupper() for c in letters)


def _continues(prev: Line, nxt: Line) -> bool:
    h = max(prev.h, nxt.h)
    if h <= 0 or prev.h <= 0:
        return False
    pitch = nxt.box[1] - prev.box[1]  # шаг строк: в абзаце ≈ высота строки, между кнопками заметно больше
    if pitch > 1.4 * h or pitch < 0.5 * h:
        return False
    if not 0.7 < nxt.h / prev.h < 1.4:  # другой размер шрифта — другой элемент интерфейса
        return False
    overlap = min(prev.box[2], nxt.box[2]) - max(prev.box[0], nxt.box[0])
    if overlap < 0.3 * min(prev.box[2] - prev.box[0], nxt.box[2] - nxt.box[0]):
        return False
    a, b = prev.text.strip(), nxt.text.strip()
    if not a or not b:
        return False
    if _is_caps(a) != _is_caps(b):  # ЗАГОЛОВОК над обычным текстом
        return False
    # Строка без точки, а следующая с заглавной — это список (характеристики, пункты меню,
    # журнал боя), а не перенос внутри предложения. Длинная строка прозы может перенестись
    # перед именем собственным, поэтому правило — только для строк до 7 слов.
    if b[0].isupper() and a[-1].isalnum() and (len(a.split()) <= 7 or a[-1].isdigit()):
        return False
    # Перенесённая строка доходит до правого края колонки.
    if prev.box[2] < nxt.box[2] - 0.2 * (nxt.box[2] - nxt.box[0]):
        return False
    # Абзац выровнен по левому краю. Следующая строка может начинаться левее
    # (текст обтекает картинку), но не правее, иначе это центрированные кнопки.
    return nxt.box[0] - prev.box[0] < 0.6 * h


def group_lines(lines: list[Line]) -> list[Block]:
    lines = sorted(lines, key=lambda l: (l.box[1], l.box[0]))
    blocks: list[Block] = []
    for ln in lines:
        # Ищем абзац, последняя строка которого стоит прямо над этой.
        for b in reversed(blocks[-6:]):
            if _continues(b.lines[-1], ln):
                b.lines.append(ln)
                break
        else:
            blocks.append(Block([ln]))
    return blocks
