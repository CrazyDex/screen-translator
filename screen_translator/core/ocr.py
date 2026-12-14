"""Распознавание текста: PaddleOCR (PP-OCR) через ONNX Runtime — пакет rapidocr.

На Windows используется onnxruntime-directml: распознавание идёт на любой видеокарте
(NVIDIA, AMD, Intel) через DirectX 12. Если видеокарта не запустилась — на процессоре.
"""
from __future__ import annotations

import logging
import os

import numpy as np

from screen_translator.core.layout import Line

log = logging.getLogger(__name__)


def default_threads() -> int:
    """Половина ядер (но не меньше 2): вторая половина остаётся игре."""
    n = os.cpu_count() or 4
    return max(2, n // 2)


class Ocr:
    def __init__(self, gpu: str = "auto", threads: int = 0):
        from rapidocr import RapidOCR

        threads = threads or default_threads()
        base = {
            "Global.use_cls": False,          # в играх текст горизонтальный — поворот не проверяем (быстрее)
            "Global.log_level": "warning",
            "EngineConfig.onnxruntime.intra_op_num_threads": threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
        self.device = "cpu"
        self.engine = None
        if gpu in ("auto", "on") and _dml_available():
            try:
                self.engine = RapidOCR(params={**base, "EngineConfig.onnxruntime.use_dml": True})
                self.engine(np.zeros((64, 256, 3), np.uint8))  # проверка, что DirectML поднялся
                self.device = "gpu"
            except Exception as e:
                log.warning("Распознавание на видеокарте не запустилось (%s), работаю на процессоре", e)
                self.engine = None
        if self.engine is None:
            self.engine = RapidOCR(params=base)

    def __call__(self, bgr: np.ndarray, min_score: float = 0.0) -> list[Line]:
        """Кадр BGR (как в OpenCV) → строки текста с рамками в координатах кадра."""
        if bgr.size == 0 or min(bgr.shape[:2]) < 8:
            return []
        r = self.engine(bgr)
        if r.txts is None or r.boxes is None:
            return []
        scores = r.scores if r.scores is not None else [1.0] * len(r.txts)
        out = []
        for t, b, s in zip(r.txts, r.boxes, scores):
            if s < min_score or not t.strip():
                continue
            xs, ys = [p[0] for p in b], [p[1] for p in b]
            out.append(Line(t.strip(), (float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))), float(s)))
        return out


def _dml_available() -> bool:
    try:
        import onnxruntime as ort
        return "DmlExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False
