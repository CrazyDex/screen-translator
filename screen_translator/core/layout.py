"""Склейка строк OCR в абзацы.

OCR отдаёт отдельные строки, а переводить по строкам нельзя: предложение рвётся
посередине, и перевод выходит бессвязным. Склеиваем строки, которые стоят вплотную
друг под другом, и переводим абзац целиком.
"""
from __future__ import annotations

import re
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
    def centered(self) -> bool:
        """Строки абзаца выровнены по центру."""
        pairs = list(zip(self.lines, self.lines[1:]))
        return bool(pairs) and all(_same_center(a, b) for a, b in pairs) \
            and any(centered_pair(a, b) for a, b in pairs)

    @property
    def line_h(self) -> float:
        return median(l.h for l in self.lines)


_WORD = re.compile(r"[^\W\d_]{3,}")
_LIST_ITEM = re.compile(r"^(?:\d+(?:\.\d+)*[.)]\s|[•●▪◦·*–-]\s)")


def _is_caps(t: str) -> bool:
    letters = [c for c in t if c.isalpha()]
    return len(letters) >= 3 and all(c.isupper() for c in letters)


_URLISH = re.compile(r"^(?:https?://)?(?:[\w-]+\.)+[a-z]{2,6}(?:[/?#]\S*)?$", re.IGNORECASE)
_ABBR_END = re.compile(r"(?:\b[A-Z]\.){2,}$|\b(?:e\.g|i\.e|etc|vs|Mr|Mrs|Ms|Dr|St|No|approx)\.$")


def _continues(prev: Line, nxt: Line) -> bool:
    h = max(prev.h, nxt.h)
    if h <= 0 or prev.h <= 0:
        return False
    pitch = nxt.box[1] - prev.box[1]  # шаг строк: в абзаце ≈ высота строки, между кнопками заметно больше
    # Строки прозы с общим левым краем (статья, книга): межстрочный интервал бывает и в полторы высоты
    # рамки OCR, если в обеих строках нет хвостов букв, — абзац Википедии иначе резался на куски.
    # Но если строка кончает предложение (и сноски «[10][11]» после точки), больший интервал — уже новый абзац.
    tail = re.sub(r"(\[[^\]]{1,4}\])+$", "", prev.text.strip())
    # «…the smallest economies. U.S.» + «Armed Forces…»: точка сокращения (U.S., D.C., e.g.) — не конец предложения.
    ends = tail[-1:] in ".!?:" and not _ABBR_END.search(tail)
    prose = len(prev.text.split()) >= 6 and len(nxt.text.split()) >= 3 \
        and abs(nxt.box[0] - prev.box[0]) < 0.6 * h and not ends
    # Высота для шага строк: рамку строки со сносками «[10][11]» или хвостами букв раздувает, по ней шаг до
    # следующего абзаца казался обычным межстрочным — первая строка нового абзаца прилипала к прошлому.
    # Важно только после конца предложения: там и начинается новый абзац.
    hp = max(min(prev.h, nxt.h), 0.75 * h) if ends else h
    if pitch > (1.6 if prose else 1.4) * hp or pitch < 0.5 * h:
        return False
    if not 0.6 < nxt.h / prev.h < 1.65:  # другой размер шрифта (рамки OCR неточны: индексы, хвосты букв) — другой элемент интерфейса
        return False
    overlap = min(prev.box[2], nxt.box[2]) - max(prev.box[0], nxt.box[0])
    if overlap < 0.3 * min(prev.box[2] - prev.box[0], nxt.box[2] - nxt.box[0]):
        return False
    a, b = prev.text.strip(), nxt.text.strip()
    if not a or not b:
        return False
    if not _WORD.search(a) or not _WORD.search(b):  # «467 mi», «752 km», «+15» — не часть абзаца
        return False
    if _URLISH.match(a) or _URLISH.match(b):
        return False  # строка адреса браузера — не начало абзаца (под ней закладки, вкладки)
    if len(a.split()) <= 2 and len(b.split()) <= 2 and not b[0].islower():
        return False  # «Standard» / «Large» — пункты настроек одно под другим, а не перенос
    if _LIST_ITEM.match(b):  # «3.1. Using…», «• пункт», «- пункт» — новый пункт списка
        return False
    if _is_caps(a) != _is_caps(b):  # ЗАГОЛОВОК над обычным текстом
        return False
    # Строка без точки, а следующая с заглавной — это список (характеристики, пункты меню,
    # журнал боя), а не перенос внутри предложения. Длинная строка прозы может перенестись
    # перед именем собственным, поэтому правило — только для строк до 7 слов.
    # Исключения — узкая колонка прозы (текст обтекает картинку): строка кончается служебным словом
    # («…on the» / «Kenai Peninsula») или следующая начинается с имени из нескольких слов
    # («…called the Alaska» / «Central Railroad began…»).
    # Предложение кончилось, а следующая строка с заглавной и левее — новый абзац под отступом
    # (пометка «This article is about…» над статьёй, цитата), а не красная строка.
    if a[-1] in ".!?" and b[0].isupper() and prev.box[0] - nxt.box[0] > 0.6 * h:
        return False
    # Субтитр в две строки по центру: «He simply added a hundred random» / «Russian speakers on Skype…» —
    # перенос перед словом с заглавной, а не список. Строки длинные, первая без точки в конце.
    # И «and starts having conversations» / «with them right away.» — вторая строка короче и правее.
    if (a[-1].isalpha() or a[-1] == ",") and len(a.split()) >= 3 and len(b.split()) >= 3 \
            and (b[0].isupper() or b[0].islower()) \
            and _same_center(prev, nxt) and abs(prev.box[0] - nxt.box[0]) > 0.15 * h:
        return abs(nxt.box[0] - prev.box[0]) < 6 * h  # по центру: строки разной длины
    if b[0].isupper() and a[-1].isalnum() and (len(a.split()) <= 7 or a[-1].isdigit()) \
            and not _prose_wrap(a, b):
        return False
    # Абзац, выровненный по центру (заголовки сайтов): строки с общим центром, последняя короче.
    if centered_pair(prev, nxt) and b[0].islower() and len(a.split()) >= 5:
        return True
    # Перенесённая строка доходит до правого края колонки. Если следующая строка начинается
    # с маленькой буквы или кавычки, это точно продолжение (заголовки новостей с рваным краем).
    soft = (b[0].islower() or b[0] in "'\"‘“«") and a[-1] not in ".!?:" and " " in b
    if not soft and prev.box[2] < nxt.box[2] - 0.2 * (nxt.box[2] - nxt.box[0]):
        return False
    # Абзац выровнен по левому краю. Следующая строка может начинаться чуть левее (красная строка),
    # но не правее, иначе это центрированные кнопки. Строка намного левее — текст перестал обтекать
    # картинку: общая плашка такого абзаца легла бы буквой «Г» на подпись под картинкой.
    return -3 * h < nxt.box[0] - prev.box[0] < 0.6 * h


_GLUE = {"the", "a", "an", "of", "in", "on", "at", "to", "by", "for", "from", "with", "and", "or", "as",
         "into", "onto", "near", "via", "called", "named", "between", "that", "which", "his", "her", "its",
         "their", "this", "these", "those", "than", "is", "was", "were", "are", "be", "been"}


def _prose_wrap(a: str, b: str) -> bool:
    if a[-1].isdigit():
        return False
    wa, wb = a.split(), b.split()
    if len(wa) >= 3 and wa[-1] in _GLUE:
        return True
    # «…called the Alaska» + «Central Railroad…»: название из нескольких слов разорвано переносом.
    return len(wa) >= 5 and wa[-2].lower() == "the" and wa[-1][:1].isupper() \
        and len(wb) >= 3 and wb[1][:1].isupper()


def _same_center(a: Line, b: Line) -> bool:
    return abs((a.box[0] + a.box[2]) / 2 - (b.box[0] + b.box[2]) / 2) < 0.5 * max(a.h, b.h, 1.0)


def centered_pair(a: Line, b: Line) -> bool:
    """Строки с общим центром, но разным левым краем — текст выровнен по центру."""
    return _same_center(a, b) and abs(a.box[0] - b.box[0]) > 0.6 * max(a.h, b.h, 1.0)


def _join_row_pieces(blocks: list[Block]) -> list[Block]:
    """Строка абзаца, разорванная распознаванием на два куска (значок, транскрипция, сноска посередине:
    «Alaska (/ə.ˈlæs.kə/ 🔊» + «, ə-LASS-kə) is a U.S. state…»). Правый кусок оставался отдельным абзацем
    и его плашка ложилась поверх плашки абзаца. Приклеиваем такой кусок к строке абзаца на той же высоте."""
    out: list[Block] = []
    hosts = [a for a in blocks if len(a.lines) >= 2]
    for b in blocks:
        if len(b.lines) != 1:
            out.append(b)
            continue
        piece = b.lines[0]
        px0, py0, px1, py1 = piece.box
        host = None
        for a in hosts:
            ax0, _, ax1, _ = a.box
            if px0 < ax0 - 2 or px1 > ax1 + 0.5 * piece.h:  # кусок внутри ширины абзаца
                continue
            for i, ln in enumerate(a.lines):
                lx0, ly0, lx1, ly1 = ln.box
                ov = min(py1, ly1) - max(py0, ly0)
                if ov < 0.6 * min(piece.h, ln.h) or not 0.75 < piece.h / max(ln.h, 1.0) < 1.33:
                    continue
                if -0.6 * min(piece.h, ln.h) <= px0 - lx1 < 2.5 * max(piece.h, ln.h) and px0 > lx0 + 0.5 * (lx1 - lx0):
                    host = (a, i)
                    break
            if host:
                break
        if host is None:
            out.append(b)
            continue
        a, i = host
        ln = a.lines[i]
        a.lines[i] = Line(f"{ln.text} {piece.text}".strip(),
                          (ln.box[0], min(ln.box[1], py0), px1, max(ln.box[3], py1)), min(ln.score, piece.score))
    return out


def group_lines(lines: list[Line]) -> list[Block]:
    lines = sorted(lines, key=lambda l: (l.box[1], l.box[0]))
    blocks: list[Block] = []
    for ln in lines:
        # Ищем абзац, последняя строка которого стоит прямо над этой. Смотрим все абзацы, а не несколько
        # последних: на странице в несколько колонок (Википедия: оглавление, текст, таблица) между двумя
        # строками одного абзаца встают строки других колонок, и абзац резался на куски по 2–3 строки.
        for b in reversed(blocks):
            last = b.lines[-1]
            if last.box[3] < ln.box[1] - 2 * max(ln.h, last.h):
                continue
            if _continues(last, ln):
                b.lines.append(ln)
                break
        else:
            blocks.append(Block([ln]))
    blocks = _join_row_pieces(blocks)
    for b in blocks:
        # Верхняя строка, срезанная краем окна при прокрутке: она ниже остальных строк абзаца и читается
        # с ошибками («tne center or tne state»). Переводить её — только портить начало абзаца.
        if len(b.lines) >= 2:
            first, rest = b.lines[0], b.lines[1:]
            if first.score < 0.97 and first.h < 0.85 * median(l.h for l in rest):
                b.lines.pop(0)
    return blocks
