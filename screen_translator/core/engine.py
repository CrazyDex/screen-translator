"""Кадр → строки (OCR) → абзацы → перевод → цвета плашек. Без интерфейса."""
from __future__ import annotations

import copy
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from screen_translator.core.capture import Frame, Monitor
from screen_translator.core.colors import sample_colors
from screen_translator.core.glossary import Glossary
from screen_translator.core.layout import Block, Line, group_lines
from screen_translator.core.translator import Translator, worth_translating

log = logging.getLogger(__name__)


@dataclass
class Result:
    blocks: list[Block]                    # рамки — в физических пикселях рабочего стола
    monitor: Monitor | None = None
    area: tuple[int, int, int, int] = (0, 0, 0, 0)  # где был снимок: left, top, w, h
    ocr_ms: int = 0
    mt_ms: int = 0
    stats: dict = field(default_factory=dict)
    pending: list[int] = field(default_factory=list)  # абзацы, которые ещё ждут перевода ИИ
    shown: bool = False                    # уже показан (по частям, пока ждали ИИ)
    # Места убранных абзацев (рамки на рабочем столе), которые ещё не распознаны заново: их закрыло
    # всплывшее окно. Когда картинка рядом сменится (окно закрылось), они распознаются снова.
    holes: list = field(default_factory=list)
    # Абзацы, убранные сразу, как только под ними сменилась картинка (ещё до распознавания). Это ещё не
    # «дыры»: если сейчас всплыло окно, распознаём только его, а эти места станут дырами после этого.
    hidden: list = field(default_factory=list)


class Engine:
    def __init__(self, model_dir: Path, gpu: str = "auto", threads: int = 0, glossary: Glossary | None = None,
                 cache_file: Path | None = None, cuda_dirs: list[Path] | None = None):
        from screen_translator.core.ocr import Ocr

        t0 = time.perf_counter()
        self.ocr = Ocr(gpu=gpu, threads=threads)
        self.llm = None  # LlmTranslator — подключается потоком перевода, когда ИИ загрузится
        self.translator = Translator(model_dir, device=gpu, threads=threads or 0, glossary=glossary,
                                     cache_file=cache_file, cuda_dirs=cuda_dirs)
        log.info("Модели загружены за %.1f с: распознавание — %s, перевод — %s/%s",
                 time.perf_counter() - t0, self.ocr.device, self.translator.device, self.translator.compute_type)

    @property
    def devices(self) -> tuple[str, str]:
        return self.ocr.device, self.translator.device

    def process(self, frame: Frame, min_score: float = 0.6, crops: list[tuple[int, int, int, int]] | None = None,
                keep: list[Block] | tuple = ()) -> Result:
        """crops — распознать только эти куски кадра (x0, y0, x1, y1 в пикселях кадра): там, где картинка
        сменилась (всплыла подсказка, открылось меню). Остальной перевод берётся готовым из keep —
        это абзацы в координатах рабочего стола, которые не задевают куски."""
        t0 = time.perf_counter()
        if crops is not None:
            lines, done = [], []
            H, W = frame.bgr.shape[:2]
            for x0, y0, x1, y1 in crops:
                widened = False
                # Строка, обрезанная краем куска, значит, что кусок прошёл по тексту (например, закрылось
                # окно, под которым был абзац). Расширяем кусок в ту сторону и распознаём ещё раз.
                # Расширяем до трёх раз и после последнего расширения распознаём ещё раз: раньше после третьего
                # расширения строки у края просто выбрасывались, и низ абзаца оставался без перевода.
                for attempt in range(4):
                    part = self.ocr(np.ascontiguousarray(frame.bgr[y0:y1, x0:x1]), min_score=min_score)
                    good, cut, edge = [], set(), []
                    for ln in part:
                        a, b, c, d = ln.box
                        sides = {s for s, hit in (("l", a <= 2 and x0 > 0), ("t", b <= 2 and y0 > 0),
                                                  ("r", c >= x1 - x0 - 2 and x1 < W),
                                                  ("b", d >= y1 - y0 - 2 and y1 < H)) if hit}
                        if sides:
                            # хвостик строки у края (текст рядом с подсказкой) не расширяет кусок
                            if c - a > 150:
                                cut |= sides
                                edge.append(ln)
                        else:
                            good.append(ln)
                    if not cut:
                        break
                    if attempt == 3:  # расширять дальше некуда: берём и строки у края, лучше так, чем без перевода
                        good += edge
                        break
                    x0, x1 = max(0, x0 - 400) if "l" in cut else x0, min(W, x1 + 400) if "r" in cut else x1
                    y0, y1 = max(0, y0 - 60) if "t" in cut else y0, min(H, y1 + 60) if "b" in cut else y1
                    widened = True
                for ln in good:
                    a, b, c, d = ln.box
                    ln.box = (a + x0, b + y0, c + x0, d + y0)
                    lines.append(ln)
                if widened:
                    done.append((x0 + frame.left, y0 + frame.top, x1 + frame.left, y1 + frame.top))
            lines.sort(key=lambda ln: (ln.box[1], ln.box[0]))
            # куски могут перекрываться (полоса субтитров и рамка видео): одна строка распознана дважды —
            # без этого над субтитром висели две одинаковые плашки
            uniq = []
            for ln in lines:
                if not any(_mostly_same_place(ln.box, u.box) for u in uniq):
                    uniq.append(ln)
            lines = uniq
            # готовые абзацы, на которые наехал расширенный кусок, распознаны заново — старые убираем
            keep = [k for k in keep if not any(k.box[0] < r[2] and k.box[2] > r[0] and k.box[1] < r[3]
                                                and k.box[3] > r[1] for r in done)]
        else:
            lines = self.ocr(frame.bgr, min_score=min_score)
        t1 = time.perf_counter()
        blocks = [b for b in group_lines(lines) if worth_translating(b.text)]
        if blocks:
            for b, t in zip(blocks, self.translator.translate([b.text for b in blocks])):
                b.translation = t
        t2 = time.perf_counter()
        rgb = frame.rgb
        # Готовый абзац, на месте которого сейчас распознан новый, убираем: иначе на мгновение висели две
        # плашки друг на друге (старый и новый субтитр, тот же заголовок дважды).
        if keep and blocks:
            fresh = [_shifted_box(b.box, frame.left, frame.top) for b in blocks]
            keep = [k for k in keep if not any(_mostly_same_place(k.box, f) for f in fresh)]
        out, pending = list(keep), []
        llm = self.llm
        for b in blocks:
            if not b.translation.strip() or b.translation.strip() == b.text.strip():
                continue  # перевод совпал с оригиналом (имя, число) — плашка не нужна
            if llm is not None:
                better = llm.cached(b.text)
                if better:
                    b.translation = better
                elif (llm.wants(b.text) if hasattr(llm, "wants") else needs_llm(b.text)):
                    pending.append(len(out))
            b.bg, b.fg = sample_colors(rgb, _pad(b.box, 2, rgb.shape))
            out.append(_shift(b, frame.left, frame.top))
        h, w = frame.bgr.shape[:2]
        return Result(out, frame.monitor, (frame.left, frame.top, w, h),
                      round((t1 - t0) * 1000), round((t2 - t1) * 1000),
                      {"lines": len(lines), "blocks": len(out)}, pending)


def _norm(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def same_text(a: str, b: str) -> bool:
    """Тот же ли это текст, прочитанный распознаванием чуть по-разному. Фон под надписью в игре или видео
    меняется, и OCR каждый раз путает пару букв («Battle»/«Battie», лишняя запятая). Тот же текст — те же
    слова (их число не меняется), те же цифры (сменившееся число — уже новый текст: здоровье, золото) и
    почти те же буквы. Дописанное слово (автосубтитры) — новый текст."""
    na, nb = _norm(a), _norm(b)
    if na == nb:
        return True
    wa, wb = na.split(), nb.split()
    if not wa or len(wa) != len(wb):
        return False
    if [c for c in na if c.isdigit()] != [c for c in nb if c.isdigit()]:
        return False
    import difflib
    return difflib.SequenceMatcher(None, na, nb, autojunk=False).ratio() >= 0.85


def box_iou(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def steady_blocks(blocks: list[Block], prev: list[Block]) -> list[int]:
    """Новый абзац — это уже показанный (то же место, тот же текст, прочитанный чуть иначе): оставляем
    показанный целиком — его перевод, рамку и цвета. Иначе в игре под лупой перевод каждую секунду
    менялся (OCR читал по-разному — переводчик переводил по-разному), а плашка прыгала на пару пикселей.
    Меняет blocks на месте, возвращает номера абзацев, оставленных как были."""
    used, out = {id(b) for b in blocks}, []
    for i, b in enumerate(blocks):
        if not b.lines:
            continue
        box, text = b.box, b.text
        best, score = None, 0.5
        for p in prev:
            if id(p) in used or p is b or not p.lines or not p.translation:
                continue
            s = box_iou(box, p.box)
            if s > score and same_text(text, p.text):
                best, score = p, s
        if best is not None:
            used.add(id(best))
            out.append(i)
            blocks[i] = best
    return out


def needs_llm(text: str) -> bool:
    """Короткие подписи (кнопки, характеристики) быстрый переводчик со словарём переводит не хуже —
    ИИ тратим на фразы и предложения."""
    words = [w for w in text.split() if any(c.isalpha() for c in w)]
    return len(words) >= 4 or (len(words) >= 2 and text.rstrip()[-1:] in ".!?")


def _shifted_box(box, dx, dy):
    return (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)


def _mostly_same_place(a, b) -> bool:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return False
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return small > 0 and w * h > 0.5 * small


def _pad(box, p, shape):
    h, w = shape[:2]
    return (max(0, box[0] - p), max(0, box[1] - p), min(w, box[2] + p), min(h, box[3] + p))


def _shift(b: Block, dx: int, dy: int) -> Block:
    for ln in b.lines:
        x0, y0, x1, y1 = ln.box
        ln.box = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
    return b


def stale_blocks(blocks: list[Block], area: tuple[int, int, int, int], old_thumb: np.ndarray,
                 new_thumb: np.ndarray, cell: int = 10, old_gray=None, new_gray=None) -> list[int]:
    """Номера абзацев, под которыми картинка изменилась (текст пропал или сменился) — их плашки убрать сразу,
    не дожидаясь нового распознавания."""
    from screen_translator.core.capture import changed_cells

    mask = changed_cells(old_thumb, new_thumb)
    left, top = area[0], area[1]
    # thumbnail: шаг 2 пикселя, клетка cell//2 → одна клетка = cell пикселей кадра
    step = max(1, cell // 2) * 2
    out = []
    for i, b in enumerate(blocks):
        if _touched(b.box, mask, left, top, step) and not (
                old_gray is not None and new_gray is not None and same_letters(b.box, area, old_gray, new_gray)):
            out.append(i)
    return out


def _letters(crop: np.ndarray) -> np.ndarray | None:
    """Маска букв в куске серого кадра: пиксели «меньшинства» по яркости (светлые буквы на тёмной подложке
    субтитров или тёмные буквы на светлой странице). None — куска без контраста не разобрать."""
    if crop.size < 16:
        return None
    lo, hi = np.percentile(crop, (5, 95))
    if hi - lo < 60:
        return None
    m = crop > (lo + hi) / 2
    return m if m.mean() < 0.5 else ~m


def same_letters(box, area, old_gray: np.ndarray, new_gray: np.ndarray) -> bool:
    """Те же ли буквы под абзацем, хотя картинка вокруг них сменилась. Под субтитрами видео фон меняется
    каждый кадр, а сам текст держится секунды: без этой проверки перевод снимался бы сразу после показа."""
    left, top = area[0], area[1]
    x0, y0, x1, y1 = (int(round((v - o) / 2)) for v, o in zip(box, (left, top, left, top)))
    h, w = old_gray.shape[:2]
    if old_gray.shape != new_gray.shape:
        return False
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 8 or y1 - y0 < 4:
        return False
    a, b = _letters(old_gray[y0:y1, x0:x1]), _letters(new_gray[y0:y1, x0:x1])
    if a is None or b is None:
        return False
    import cv2
    k = np.ones((3, 3), np.uint8)
    da = cv2.dilate(a.astype(np.uint8), k).astype(bool)
    db = cv2.dilate(b.astype(np.uint8), k).astype(bool)
    # почти каждая буква старого кадра есть в новом и наоборот (с допуском в пиксель)
    na, nb = int(a.sum()), int(b.sum())
    if na == 0 or nb == 0:
        return False
    if not ((a & db).sum() / na > 0.85 and (b & da).sum() / nb > 0.85):
        return False
    # Допуск в пиксель прощает слишком много мелкому плотному тексту: другой адрес в строке браузера
    # или другая надпись в поле поиска проходили за «те же буквы», и старый перевод висел на новой
    # странице. Сами буквы должны совпасть и по яркости: там, где буква была или стала, пиксели почти те же.
    u = a | b
    diff = np.abs(old_gray[y0:y1, x0:x1].astype(np.int16) - new_gray[y0:y1, x0:x1].astype(np.int16))
    return float((diff[u] > 50).mean()) < 0.2


def _touched(box, mask, left: int, top: int, step: int) -> bool:
    """Сменилась ли картинка под абзацем. Крайние клетки большого абзаца не считаем: выпадающий список
    или меню, вставшее вплотную к тексту, задевает его край на пару пикселей, а сам текст виден."""
    x0, y0, x1, y1 = box
    cx0, cy0 = int((x0 - left) // step), int((y0 - top) // step)
    cx1, cy1 = int((x1 - left) // step) + 1, int((y1 - top) // step) + 1
    if cx1 - cx0 > 4:
        cx0, cx1 = cx0 + 1, cx1 - 1
    if cy1 - cy0 > 4:
        cy0, cy1 = cy0 + 1, cy1 - 1
    sub = mask[max(0, cy0):max(0, cy1), max(0, cx0):max(0, cx1)]
    return sub.size == 0 or bool(sub.any())


def plan_crop(blocks: list[Block], area: tuple[int, int, int, int], old_thumb: np.ndarray, new_thumb: np.ndarray,
              cell: int = 10, margin: int = 12, max_part: float = 0.6, holes=(), hidden=()):
    """Если картинка сменилась в нескольких местах (подсказка, меню, всплывающее окно, строка адреса
    ссылки внизу), вернуть (crops, keep): куски кадра, которые надо распознать заново, и абзацы, которые
    остаются как были. None — сменилось слишком много (прокрутка, другая страница): распознаём весь кадр."""
    import cv2

    from screen_translator.core.capture import changed_cells

    mask = changed_cells(old_thumb, new_thumb)
    if not mask.any():
        return None
    step = max(1, cell // 2) * 2
    left, top, w, h = area
    m = cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8))  # соседние клетки — одно место
    n, _, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    rects = []
    for i in range(1, n):
        x, y, cw, ch = (int(v) for v in stats[i, :4])
        rects.append([max(0, x * step - margin), max(0, y * step - margin),
                      min(w, (x + cw) * step + margin), min(h, (y + ch) * step + margin)])
    rects = merge_rects(rects)
    # Абзацы, которые задевает кусок, убираем: их закрыло всплывшее окно (или они сменились), а остальной
    # перевод остаётся как был. Когда окно закроется, экран вернётся к прежнему — его перевод программа помнит.
    def hits(box, r):
        return box[0] - left < r[2] and box[2] - left > r[0] and box[1] - top < r[3] and box[3] - top > r[1]

    # Места абзацев, убранных раньше (их закрывало всплывшее окно), которые задевает кусок, распознаём целиком:
    # окно закрылось — абзац снова виден.
    rest = list(holes)
    grew = True
    while grew:
        grew = False
        left_over = []
        for hb in rest:
            r = next((r for r in rects if hits(hb, r)), None)
            if r is None:
                left_over.append(hb)
                continue
            r[0], r[1] = max(0, min(r[0], int(hb[0] - left) - margin)), max(0, min(r[1], int(hb[1] - top) - margin))
            r[2], r[3] = min(w, max(r[2], int(hb[2] - left) + margin)), min(h, max(r[3], int(hb[3] - top) + margin))
            grew = True
        rest = left_over
    keep, gone = [], []
    for b in blocks:
        (gone if any(hits(b.box, r) for r in rects) and _touched(b.box, mask, left, top, step) else keep).append(b)
    # Убранный абзац распознаём целиком, даже если сменилась только его часть: иначе строки за краем куска
    # пропадали (первая строка абзаца переводилась отдельно, остальные оставались без перевода; подсказка
    # по ссылке закрыла середину абзаца — его строки ниже подсказки оставались без перевода). Кусок,
    # выросший до абзаца, может задеть соседние абзацы — их тоже распознаём заново, а не оставляем дважды.
    grew = bool(gone)
    while grew:
        grew = False
        for b in gone:
            r = next((r for r in rects if hits(b.box, r)), None)
            if r is None:
                continue
            nr = [max(0, min(r[0], int(b.box[0] - left) - margin)), max(0, min(r[1], int(b.box[1] - top) - margin)),
                  min(w, max(r[2], int(b.box[2] - left) + margin)), min(h, max(r[3], int(b.box[3] - top) + margin))]
            if nr != r:
                r[:] = nr
                grew = True
        if grew:
            moved = [b for b in keep if any(hits(b.box, r) for r in rects)]
            if moved:
                keep = [b for b in keep if b not in moved]
                gone += moved
    if sum((r[2] - r[0]) * (r[3] - r[1]) for r in rects) > max_part * w * h:
        return None
    return [tuple(r) for r in rects], keep, rest + [tuple(b.box) for b in gone] + [tuple(b) for b in hidden]


def merge_rects(rects: list[list[int]], slack: float = 1.3, extra: int = 8000) -> list[list[int]]:
    """Склеить соседние куски (вкладки браузера, строка значков): каждое распознавание куска стоит секунду-две
    само по себе, а одна полоса вместо десятка кусочков — один раз. Далёкие куски не склеиваем, чтобы
    не распознавать лишнее между ними."""
    rs = [list(r) for r in rects]

    def area(r):
        return max(0, r[2] - r[0]) * max(0, r[3] - r[1])
    merged = True
    while merged and len(rs) > 1:
        merged = False
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a, b = rs[i], rs[j]
                u = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                if area(u) <= slack * (area(a) + area(b)) + extra:
                    rs[i] = u
                    del rs[j]
                    merged = True
                    break
            if merged:
                break
    return rs


def small_gray(bgr: np.ndarray) -> np.ndarray:
    """Серая копия кадра в половину размера — для поиска сдвига картинки (прокрутка, камера)."""
    g = bgr[::2, ::2].astype(np.float32)
    return g[..., 0] * 0.11 + g[..., 1] * 0.59 + g[..., 2] * 0.30


def find_shift(old: np.ndarray, new: np.ndarray) -> tuple[float, float] | None:
    """Сдвиг картинки (dx, dy) в пикселях половинного кадра или None, если сдвига нет / он неясен."""
    import cv2

    if old is None or new is None or old.shape != new.shape or min(old.shape) < 32:
        return None
    win = cv2.createHanningWindow((old.shape[1], old.shape[0]), cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(old, new, win)
    if resp < 0.05 or (abs(dx) < 1 and abs(dy) < 1):
        return None
    if abs(dx) > old.shape[1] * 0.6 or abs(dy) > old.shape[0] * 0.6:
        return None
    return dx, dy


def _patch(img: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray | None:
    h, w = img.shape
    if x0 < 0 or y0 < 0 or x1 > w or y1 > h or x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return img[y0:y1, x0:x1]


def shift_blocks(blocks: list[Block], area: tuple[int, int, int, int], old: np.ndarray, new: np.ndarray,
                 tol: float = 14.0) -> tuple[list[Block], tuple[float, float]] | None:
    """Прокрутили страницу или сдвинули камеру: передвинуть готовые плашки вместе с текстом, не дожидаясь
    распознавания. Каждый абзац проверяется: под новой рамкой должна быть та же картинка, что была под старой.
    Неподвижные абзацы (шапка сайта, интерфейс игры) остаются на месте, пропавшие — убираются.
    None — сдвига нет."""
    sh = find_shift(old, new)
    if sh is None:
        return None
    dx, dy = sh
    left, top = area[0], area[1]
    out = []
    for b in blocks:
        x0, y0, x1, y1 = b.box
        sx0, sy0, sx1, sy1 = (int((x0 - left) / 2), int((y0 - top) / 2), int((x1 - left) / 2) + 1, int((y1 - top) / 2) + 1)
        before = _patch(old, sx0, sy0, sx1, sy1)
        if before is None:
            continue
        idx, idy = int(round(dx)), int(round(dy))
        moved = _patch(new, sx0 + idx, sy0 + idy, sx1 + idx, sy1 + idy)
        if moved is not None and float(np.abs(moved - before).mean()) < tol:
            nb = copy.copy(b)
            nb.lines = [Line(ln.text, (ln.box[0] + dx * 2, ln.box[1] + dy * 2, ln.box[2] + dx * 2, ln.box[3] + dy * 2),
                             ln.score) for ln in b.lines]
            out.append(nb)
            continue
        same = _patch(new, sx0, sy0, sx1, sy1)
        if same is not None and float(np.abs(same - before).mean()) < tol:
            out.append(b)  # не сдвинулся (неподвижная часть экрана)
    return out, (dx * 2, dy * 2)
