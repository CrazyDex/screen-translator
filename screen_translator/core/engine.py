"""Кадр → строки (OCR) → абзацы → перевод → цвета плашек. Без интерфейса."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from screen_translator.core.capture import Frame, Monitor
from screen_translator.core.colors import sample_colors
from screen_translator.core.glossary import Glossary
from screen_translator.core.layout import Block, group_lines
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
