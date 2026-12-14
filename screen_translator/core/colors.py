"""Цвет фона и текста под надписью — чтобы плашка с переводом выглядела как часть игры."""
from __future__ import annotations

import numpy as np


def _lum(c: np.ndarray) -> np.ndarray:
    return c[..., 0] * 0.3 + c[..., 1] * 0.59 + c[..., 2] * 0.11


def sample_colors(rgb: np.ndarray, box: tuple[float, float, float, float]) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Фон — медиана средней по яркости половины пикселей рамки; текст — крайние по яркости пиксели,
    дальние от фона (светлый текст на тёмном дереве, тёмный — на пергаменте).
    Текст дополнительно делается контрастнее, чтобы перевод читался на плашке."""
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, max(x0 + 1, x1)), min(h, max(y0 + 1, y1))
    crop = rgb[y0:y1, x0:x1].reshape(-1, 3)
    if crop.shape[0] == 0:
        return (20, 20, 20), (235, 235, 235)
    if crop.shape[0] > 4000:  # для цвета хватит выборки
        crop = crop[:: crop.shape[0] // 4000 + 1]
    lum = _lum(crop.astype(np.float32))
    order = np.argsort(lum)
    n = len(order)
    mid = crop[order[n // 4: max(n // 4 + 1, 3 * n // 4)]]
    bg = np.median(mid, axis=0)
    tail = max(1, n // 12)
    dark, light = crop[order[:tail]], crop[order[-tail:]]
    bl = float(_lum(bg))
    ext = light if abs(float(_lum(np.median(light, 0))) - bl) >= abs(float(_lum(np.median(dark, 0))) - bl) else dark
    fg = np.median(ext, axis=0)
    return _tuple(bg), _tuple(ensure_contrast(fg, bg))


def ensure_contrast(fg: np.ndarray, bg: np.ndarray, min_diff: float = 110.0) -> np.ndarray:
    """Если текст почти сливается с фоном — сдвигаем его к белому или чёрному."""
    fg = np.asarray(fg, np.float32)
    bl, fl = float(_lum(np.asarray(bg, np.float32))), float(_lum(fg))
    if abs(fl - bl) >= min_diff:
        return fg
    target = np.array([255, 255, 255], np.float32) if bl < 128 else np.array([0, 0, 0], np.float32)
    for k in np.linspace(0.1, 1.0, 10):
        c = fg + (target - fg) * k
        if abs(float(_lum(c)) - bl) >= min_diff:
            return c
    return target


def _tuple(c) -> tuple[int, int, int]:
    return tuple(int(max(0, min(255, round(float(v))))) for v in c)  # type: ignore[return-value]
