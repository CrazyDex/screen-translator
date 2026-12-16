"""Окна и оверлей без экрана (Qt offscreen)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_fit_block_single_line_widens_without_wrap(qapp):
    from PySide6.QtCore import QRectF

    from PySide6.QtGui import QFont, QFontMetricsF

    from screen_translator.ui.overlay import FONT_FAMILY, fit_block
    text = "Защита в ближнем бою + 15"
    f = QFont(FONT_FAMILY)
    f.setPixelSize(12)
    w = max(60.0, QFontMetricsF(f).horizontalAdvance(text) - 70)  # перевод на ~70 px длиннее оригинала
    plan = fit_block(text, QRectF(100, 100, w, 22), 22, 1.0, QRectF(0, 0, 1920, 1080), True)
    assert not plan.wrap and plan.rect.width() >= w and plan.rect.left() >= 0


def test_fit_block_paragraph_grows_down_within_screen(qapp):
    from PySide6.QtCore import QRectF

    from screen_translator.ui.overlay import fit_block
    text = "Очень длинный русский текст, " * 20
    plan = fit_block(text, QRectF(10, 1000, 300, 40), 20, 1.0, QRectF(0, 0, 1920, 1080), False)
    assert plan.rect.bottom() <= 1080 and plan.rect.height() > 40


def test_overlay_paints_both_modes(qapp):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QImage

    from screen_translator.core.capture import Monitor
    from screen_translator.core.engine import Result
    from screen_translator.core.layout import Block, Line
    from screen_translator.ui.overlay import Overlay
    ov = Overlay()
    ov.resize(800, 600)
    b = Block([Line("Hello there, this is a long sentence.", (100, 100, 400, 120))], "Привет, это длинное предложение.",
              (30, 30, 30), (230, 230, 230))
    for mode in ("over", "subs"):
        ov.display = mode
        ov.result = Result([b], Monitor(1, 0, 0, 800, 600), (0, 0, 800, 600))
        img = QImage(800, 600, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        ov.render(img, QPoint(0, 0))
        painted = sum(1 for y in range(0, 600, 4) for x in range(0, 800, 4) if img.pixelColor(x, y).alpha() > 0)
        assert painted > 20, mode


def test_settings_window_builds(qapp, monkeypatch):
    from PySide6.QtCore import QObject, Signal

    from screen_translator import config, paths
    from screen_translator.core import glossary as G
    from screen_translator.ui.settings_window import SettingsWindow

    class Ctl(QObject):
        status_changed = Signal(str, str)
        running_changed = Signal(bool)
        update_state = Signal(str, str, int)
        settings_replaced = Signal()
        cuda_state = Signal(str, str, int)
        ai_state = Signal(str, str, int)

        def __init__(self):
            super().__init__()
            self.settings = config.Settings()
            self.running = False
            self.last_status = ("ready", "Готов")
            self.glossary_files = G.available(paths.builtin_glossaries_dir(), paths.user_glossary_file())
            self.applied = []

        def apply_settings(self, keys):
            self.applied.append(keys)

        def cuda_state_now(self):
            return "available", "Найдена видеокарта NVIDIA", 0

        def ai_state_now(self):
            return "available", "Модель ИИ не скачана (≈2,5 ГБ).", 0

        def __getattr__(self, name):  # остальные действия не нужны
            return lambda *a, **k: None

    ctl = Ctl()
    w = SettingsWindow(ctl)
    w.mode_manual.setChecked(True)
    assert ctl.settings.mode == "manual" and {"mode"} in ctl.applied
    w.disp_subs.setChecked(True)
    assert ctl.settings.display == "subs"
    w.gl_checks["games"].setChecked(False)
    assert ctl.settings.glossaries["games"] is False
    ctl.status_changed.emit("error", "Ошибка")
    assert "Ошибка" in w.status.text()
    ctl.settings = config.Settings()
    w.reload_from_settings()
    assert w.mode_auto.isChecked()
    ctl.cuda_state.emit("downloading", "Скачиваю… 40 %", 40)
    assert w.cuda_bar.value() == 40 and not w.cuda_btn.isVisibleTo(w)
    # Колесо мыши над ползунком не меняет настройку.
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QWheelEvent
    before = w.interval.value()
    ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                     Qt.NoScrollPhase, False)
    QApplication.sendEvent(w.interval, ev)
    assert w.interval.value() == before
    ctl.ai_state.emit("downloading", "Скачиваю модель ИИ… 10 %", 10)
    assert w.ai_bar.value() == 10 and not w.ai_btn.isVisibleTo(w)



def test_overlay_draws_into_game_sink(qapp):
    """Перевод внутри игры: окно не показывается, картинка уходит в игру; спрятать — ov_on=0."""
    from screen_translator.core.engine import Result
    from screen_translator.core.layout import Block, Line
    from screen_translator.ui.overlay import Overlay

    class Sink:
        size = (640, 360)
        origin = (100, 50)

        def __init__(self):
            self.shown, self.hidden = [], 0

        def show(self, bits, w, h):
            self.shown.append((bytes(bits), w, h))

        def hide(self):
            self.hidden += 1

    o = Overlay()
    sink = Sink()
    o.set_sink(sink)
    b = Block([Line("Hello there, traveller.", (150, 100, 400, 124))], "Привет, путник.", (20, 20, 20), (230, 230, 230))
    o.show_result(Result([b], None, (100, 50, 640, 360)))
    assert not super(Overlay, o).isVisible()       # настоящее окно не показано
    bits, w, h = sink.shown[-1]
    assert (w, h) == (640, 360) and len(bits) == 640 * 360 * 4
    import numpy as np
    a = np.frombuffer(bits, np.uint8).reshape(h, w, 4)
    assert a[50:74, 50:300, 3].max() > 200          # плашка там, где текст (с учётом начала клиентской области)
    assert a[300:, :, 3].max() == 0                 # внизу пусто
    o.hide()
    assert sink.hidden >= 1 and not o.isVisible()
    o.set_sink(None)


def test_paragraph_plate_does_not_cover_a_popup_over_it():
    """Подсказка по ссылке закрыла правую часть абзаца: плашка абзаца сужается до края подсказки,
    а не ложится поверх её перевода. Соседние колонки, которые не пересекаются, не трогаем."""
    from PySide6.QtCore import QRectF
    from screen_translator.ui.overlay import make_room
    para = QRectF(474, 451, 604, 249)       # рамка по самой длинной строке (под подсказкой)
    popup = QRectF(961, 479, 281, 135)
    infobox = QRectF(1105, 700, 300, 120)
    # строки абзаца: под подсказкой обрезаны её левым краем, ниже неё — во всю ширину
    pl = [QRectF(474, 451 + 26 * k, 487 if 1 <= k <= 6 else 604, 20) for k in range(9)]
    po = [QRectF(961, 479 + 20 * k, 270, 16) for k in range(7)]
    ib = [QRectF(1105, 700 + 40 * k, 300, 20) for k in range(3)]
    out = make_room([para, popup, infobox], [pl, po, ib])
    assert out[0].left() == 474 and out[0].right() <= 961 - 4
    assert out[1] == popup and out[2] == infobox
