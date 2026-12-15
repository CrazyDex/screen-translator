"""Режим «лупа»: перевод виден только внутри эллипса у курсора."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _render(ov, w=800, h=400):
    from PySide6.QtGui import QImage, QPainter
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    ov._paint_all(p, ov.result.blocks)
    p.end()
    return img


def _overlay(qapp, display):
    from screen_translator.core.engine import Result
    from screen_translator.core.layout import Block, Line
    from screen_translator.ui.overlay import Overlay
    ov = Overlay()
    ov.resize(800, 400)
    ov._origin, ov._dpr = (0, 0), 1.0
    ov.display = display
    blocks = [Block([Line("Left text here", (20, 50, 220, 80))], translation="Текст слева"),
              Block([Line("Right text here", (560, 50, 760, 80))], translation="Текст справа")]
    ov.result = Result(blocks, None, (0, 0, 800, 400))
    return ov


def test_lens_mode_hides_translation_until_lens_on(qapp):
    ov = _overlay(qapp, "lens")
    img = _render(ov)
    assert img.pixelColor(100, 65).alpha() == 0  # перевод не виден


def test_lens_shows_only_inside_ellipse(qapp, monkeypatch):
    from PySide6.QtCore import QPointF
    ov = _overlay(qapp, "lens")
    ov.lens_cm = 5
    monkeypatch.setattr(ov, "_cursor_local", lambda: QPointF(110, 65))
    ov.set_lens(True)
    img = _render(ov)
    assert img.pixelColor(110, 65).alpha() > 0       # под курсором перевод есть
    assert img.pixelColor(650, 65).alpha() == 0      # далеко от лупы — оригинал
    w, h = ov.lens_size()
    assert abs(w / h - 2) < 0.01 and w >= 120
    ov.set_lens(False)
    assert _render(ov).pixelColor(110, 65).alpha() == 0


def test_lens_size_and_display_settings():
    from screen_translator.config import Settings
    s = Settings(display="lens", lens_cm=100).normalized()
    assert s.display == "lens" and s.lens_cm == 30
    assert Settings(hk_lens=5).normalized().hk_lens == "Ctrl+Alt+L"
