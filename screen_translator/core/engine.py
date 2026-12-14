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

    def process(self, frame: Frame, min_score: float = 0.6) -> Result:
        t0 = time.perf_counter()
        lines = self.ocr(frame.bgr, min_score=min_score)
        t1 = time.perf_counter()
        blocks = [b for b in group_lines(lines) if worth_translating(b.text)]
        if blocks:
            for b, t in zip(blocks, self.translator.translate([b.text for b in blocks])):
                b.translation = t
        t2 = time.perf_counter()
        rgb = frame.rgb
        out, pending = [], []
        llm = self.llm
        for b in blocks:
            if not b.translation.strip() or b.translation.strip() == b.text.strip():
                continue  # перевод совпал с оригиналом (имя, число) — плашка не нужна
            if llm is not None:
                better = llm.cached(b.text)
                if better:
                    b.translation = better
                elif needs_llm(b.text):
                    pending.append(len(out))
            b.bg, b.fg = sample_colors(rgb, _pad(b.box, 2, rgb.shape))
            out.append(_shift(b, frame.left, frame.top))
        h, w = frame.bgr.shape[:2]
        return Result(out, frame.monitor, (frame.left, frame.top, w, h),
                      round((t1 - t0) * 1000), round((t2 - t1) * 1000),
                      {"lines": len(lines), "blocks": len(out)}, pending)


def needs_llm(text: str) -> bool:
    """Короткие подписи (кнопки, характеристики) быстрый переводчик со словарём переводит не хуже —
    ИИ тратим на фразы и предложения."""
    words = [w for w in text.split() if any(c.isalpha() for c in w)]
    return len(words) >= 4 or (len(words) >= 2 and text.rstrip()[-1:] in ".!?")


def _pad(box, p, shape):
    h, w = shape[:2]
    return (max(0, box[0] - p), max(0, box[1] - p), min(w, box[2] + p), min(h, box[3] + p))


def _shift(b: Block, dx: int, dy: int) -> Block:
    for ln in b.lines:
        x0, y0, x1, y1 = ln.box
        ln.box = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
    return b


def stale_blocks(blocks: list[Block], area: tuple[int, int, int, int], old_thumb: np.ndarray,
                 new_thumb: np.ndarray, cell: int = 10) -> list[int]:
    """Номера абзацев, под которыми картинка изменилась (текст пропал или сменился) — их плашки убрать сразу,
    не дожидаясь нового распознавания."""
    from screen_translator.core.capture import changed_cells

    mask = changed_cells(old_thumb, new_thumb)
    left, top = area[0], area[1]
    # thumbnail: шаг 2 пикселя, клетка cell//2 → одна клетка = cell пикселей кадра
    step = max(1, cell // 2) * 2
    out = []
    for i, b in enumerate(blocks):
        x0, y0, x1, y1 = b.box
        cx0, cy0 = int((x0 - left) // step), int((y0 - top) // step)
        cx1, cy1 = int((x1 - left) // step) + 1, int((y1 - top) // step) + 1
        sub = mask[max(0, cy0):max(0, cy1), max(0, cx0):max(0, cx1)]
        if sub.size == 0 or sub.any():
            out.append(i)
    return out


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
