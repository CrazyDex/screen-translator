"""Снимок экрана (монитора или области) через mss: на Windows — BitBlt с рабочего стола.

Игра должна быть в режиме «Оконный без рамки» (borderless) или в окне: в эксклюзивном
полноэкранном режиме Windows не показывает поверх игры другие окна, и снимок может быть чёрным.
Окно перевода исключается из снимка (SetWindowDisplayAffinity), поэтому себя мы не читаем.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Monitor:
    index: int      # 1, 2, … как в mss (0 — все мониторы сразу)
    left: int
    top: int
    width: int
    height: int


@dataclass
class Frame:
    bgr: np.ndarray  # H×W×3, uint8
    left: int        # где на рабочем столе левый верхний угол кадра (физические пиксели)
    top: int
    monitor: Monitor
    source: str = "screen"  # screen — снимок экрана; game — кадр, полученный изнутри игры

    @property
    def rgb(self) -> np.ndarray:
        return self.bgr[:, :, ::-1]


def list_monitors() -> list[Monitor]:
    with _mss() as s:
        return [Monitor(i, m["left"], m["top"], m["width"], m["height"]) for i, m in enumerate(s.monitors) if i > 0]


class Grabber:
    """Создавать и вызывать в одном потоке (так требует mss на Windows)."""

    def __init__(self):
        self._mss = _mss()

    def close(self) -> None:
        try:
            self._mss.close()
        except Exception:
            pass

    def monitor(self, index: int) -> Monitor:
        mons = self._mss.monitors
        if not 1 <= index < len(mons):
            index = 1
        m = mons[index]
        return Monitor(index, m["left"], m["top"], m["width"], m["height"])

    def grab(self, monitor_index: int, region: list[int] | None = None) -> Frame:
        """region — [x, y, w, h] относительно левого верхнего угла монитора."""
        mon = self.monitor(monitor_index)
        left, top, w, h = mon.left, mon.top, mon.width, mon.height
        if region:
            x, y, rw, rh = region
            x, y = max(0, min(x, w - 8)), max(0, min(y, h - 8))
            rw, rh = max(8, min(rw, w - x)), max(8, min(rh, h - y))
            left, top, w, h = left + x, top + y, rw, rh
        shot = self._mss.grab({"left": left, "top": top, "width": w, "height": h})
        bgra = np.frombuffer(shot.raw, np.uint8).reshape(shot.height, shot.width, 4)
        return Frame(np.ascontiguousarray(bgra[:, :, :3]), left, top, mon)


def looks_black(bgr: np.ndarray) -> bool:
    """Чёрный кадр — признак эксклюзивного полноэкранного режима или защиты от захвата."""
    small = bgr[::16, ::16]
    return small.size > 0 and int(small.max()) < 8


def thumbnail(bgr: np.ndarray, cell: int = 10) -> np.ndarray:
    """Уменьшенная серая копия кадра (среднее по клеткам cell×cell) — чтобы быстро понять,
    изменился ли экран. Среднее, а не выборка точек: иначе тонкие буквы проскакивают между точками."""
    g = bgr[::2, ::2].astype(np.uint16)
    g = (g[..., 0] * 11 + g[..., 1] * 59 + g[..., 2] * 30) // 100
    c = max(1, cell // 2)
    h, w = (g.shape[0] // c) * c, (g.shape[1] // c) * c
    if h == 0 or w == 0:
        return g.astype(np.int16)
    return g[:h, :w].reshape(h // c, c, w // c, c).mean(axis=(1, 3)).astype(np.int16)


def changed(a: np.ndarray | None, b: np.ndarray | None, threshold: float = 0.0005) -> bool:
    """Есть заметно изменившиеся клетки миниатюры (от 0,05 % клеток — новая строка в журнале боя)."""
    if a is None or b is None or a.shape != b.shape:
        return True
    diff = np.abs(a - b) > 6
    return float(diff.mean()) > threshold


def changed_cells(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Маска изменившихся клеток (для проверки, остался ли текст под старой плашкой)."""
    if a.shape != b.shape:
        return np.ones(b.shape, bool)
    return np.abs(a - b) > 6


def _mss():
    import mss
    return mss.MSS() if hasattr(mss, "MSS") else mss.mss()
