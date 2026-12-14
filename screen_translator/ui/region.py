"""Выбор области экрана мышью: затемнение, рамка, Esc — отмена."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from screen_translator.core.capture import Monitor
from screen_translator.ui.overlay import FONT_FAMILY, screen_for_monitor


class RegionSelector(QWidget):
    """selected(x, y, w, h) — в физических пикселях относительно монитора; cancelled() — Esc или щелчок без рамки."""

    selected = Signal(int, int, int, int)
    cancelled = Signal()

    def __init__(self, mon: Monitor | None):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setCursor(Qt.CrossCursor)
        self.mon = mon
        scr = screen_for_monitor(mon)
        self._dpr = 1.0
        if scr is not None:
            self.setScreen(scr)
            self.setGeometry(scr.geometry())
            self._dpr = scr.devicePixelRatio() or 1.0
        self._a: QPoint | None = None
        self._b: QPoint | None = None

    def start(self) -> None:
        self.showFullScreen() if self.geometry().isEmpty() else self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def _rect(self) -> QRect | None:
        if self._a is None or self._b is None:
            return None
        return QRect(self._a, self._b).normalized()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 110))
        r = self._rect()
        if r:
            p.setCompositionMode(QPainter.CompositionMode_Clear)
            p.fillRect(r, Qt.transparent)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.setPen(QPen(QColor(80, 170, 255), 2))
            p.drawRect(r)
        f = QFont(FONT_FAMILY)
        f.setPixelSize(20)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255))
        p.drawText(self.rect().adjusted(0, 40, 0, 0), Qt.AlignHCenter | Qt.AlignTop,
                   "Выделите мышью область, которую нужно переводить.\nEsc или правая кнопка мыши — переводить весь экран")
        p.end()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.RightButton:
            self._cancel()
            return
        self._a = self._b = e.position().toPoint()
        self.update()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._a is not None:
            self._b = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        r = self._rect()
        if not r or r.width() < 10 or r.height() < 10:
            self._cancel()
            return
        d = self._dpr
        self.selected.emit(round(r.x() * d), round(r.y() * d), round(r.width() * d), round(r.height() * d))
        self.close()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_Escape:
            self._cancel()

    def _cancel(self) -> None:
        self.cancelled.emit()
        self.close()
