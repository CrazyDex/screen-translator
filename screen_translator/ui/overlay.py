"""Прозрачное окно поверх всего экрана, которое пропускает клики: на нём рисуется перевод.

Два вида показа:
- «поверх оригинала» — на месте каждой надписи плашка цвета фона и русский текст цвета оригинала;
- «субтитры» — переводы полосой внизу (или вверху) экрана.

Координаты результата — физические пиксели рабочего стола (как у снимка экрана). Окно Qt
живёт в логических пикселях, поэтому делим на масштаб экрана (devicePixelRatio).
"""
from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QTextOption
from PySide6.QtWidgets import QWidget

from screen_translator.core.capture import Monitor
from screen_translator.core.engine import Result
from screen_translator.core.layout import Block
from screen_translator.ui import winutil

log = logging.getLogger(__name__)

FONT_FAMILY = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"


def screen_for_monitor(mon: Monitor | None):
    """QScreen, соответствующий монитору mss (по физическому размеру и положению)."""
    screens = QGuiApplication.screens()
    if not screens:
        return None
    if mon is None:
        return QGuiApplication.primaryScreen()
    best, best_d = None, None
    for s in screens:
        g, r = s.geometry(), s.devicePixelRatio()
        w, h = round(g.width() * r), round(g.height() * r)
        # Положение в Qt на Windows с разным масштабом мониторов не совпадает с физическим —
        # главным считаем размер, положение — вторым признаком.
        d = abs(w - mon.width) + abs(h - mon.height)
        d2 = abs(round(g.x() * r) - mon.left) + abs(round(g.y() * r) - mon.top)
        key = (d, d2)
        if best_d is None or key < best_d:
            best, best_d = s, key
    return best


def is_short_label(b: Block) -> bool:
    """Короткая подпись (кнопка, характеристика) — в субтитрах её обычно не показываем."""
    t = b.text.strip()
    return len(b.lines) == 1 and (len(t.split()) <= 3 or not any(c in t for c in ".!?"))


class Overlay(QWidget):
    def __init__(self):
        super().__init__(None)
        self.setWindowTitle("Экранный переводчик — перевод")
        flags = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput
                 | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.result: Result | None = None
        self.display = "over"
        self.font_scale = 1.0
        self.plate_opacity = 0.96
        self.subs_position = "bottom"
        self.subs_font_size = 24
        self.subs_max_lines = 10
        self.subs_short_labels = False
        self.exclude_capture = True
        self.capture_excluded = False   # удалось ли исключить окно из снимков
        self.user_hidden = False
        self._screen = None
        self._dpr = 1.0
        self._origin = (0, 0)           # физические координаты левого верхнего угла экрана
        self.sink = None                # связь с игрой: перевод рисуется внутри игры, а не в этом окне
        self._sink_hidden = True
        self._topmost = QTimer(self)
        self._topmost.timeout.connect(self._keep_on_top)
        self._topmost.start(300)  # игры в режиме «без рамки» часто сами встают поверх всех — возвращаемся наверх

    # --- окно ---
    def place_on(self, mon: Monitor | None) -> None:
        scr = screen_for_monitor(mon)
        if scr is None:
            return
        if scr is not self._screen:
            self._screen = scr
            self.setScreen(scr)
            self.setGeometry(scr.geometry())
        self._dpr = scr.devicePixelRatio() or 1.0
        if mon is not None:
            self._origin = (mon.left, mon.top)
        else:
            g = scr.geometry()
            self._origin = (round(g.x() * self._dpr), round(g.y() * self._dpr))

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self._apply_native()

    def _apply_native(self) -> None:
        hwnd = int(self.winId())
        winutil.make_click_through(hwnd)
        self.capture_excluded = winutil.exclude_from_capture(hwnd, self.exclude_capture) if self.exclude_capture else False
        winutil.raise_topmost(hwnd)

    def set_exclude_capture(self, on: bool) -> None:
        self.exclude_capture = on
        if self.isVisible():
            self._apply_native()

    # --- показ внутри игры ---
    def set_sink(self, link) -> None:
        """link — GameLink: дальше перевод рисуется внутри игры; None — снова обычным окном поверх."""
        if link is self.sink:
            return
        old_visible = self.isVisible()
        if self.sink is not None:
            try:
                self.sink.hide()
            except Exception:
                pass
        self.sink = link
        if link is not None:
            QWidget.hide(self)
            self._sink_hidden = not old_visible
            self._dpr = 1.0
        else:
            self._screen = None
            if old_visible and self.result and self.result.blocks and not self.user_hidden:
                QWidget.show(self)
        self._push()

    def _bounds(self) -> QRectF:
        if self.sink is not None:
            w, h = self.sink.size
            return QRectF(0, 0, max(1, w), max(1, h))
        return QRectF(self.rect())

    def _push(self) -> None:
        link = self.sink
        if link is None:
            return
        res = self.result
        try:
            if self._sink_hidden or self.user_hidden or not res or not res.blocks:
                link.hide()
                return
            w, h = link.size
            if w <= 0 or h <= 0:
                return
            self._origin = link.origin
            self._dpr = 1.0
            img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing)
            p.setRenderHint(QPainter.TextAntialiasing)
            if self.display == "subs":
                self._paint_subs(p, res.blocks)
            else:
                self._paint_over(p, res.blocks)
            p.end()
            link.show(img.constBits(), w, h)
        except Exception:
            log.exception("перевод внутри игры")

    def isVisible(self) -> bool:  # noqa: N802
        if self.sink is not None:
            return not self._sink_hidden
        return super().isVisible()

    def show(self) -> None:
        if self.sink is not None:
            self._sink_hidden = False
            self._push()
            return
        super().show()

    def hide(self) -> None:
        if self.sink is not None:
            self._sink_hidden = True
            self._push()
            return
        super().hide()

    def update(self) -> None:
        if self.sink is not None:
            self._push()
            return
        super().update()

    def _keep_on_top(self) -> None:
        if self.sink is None and self.isVisible():
            winutil.raise_topmost(int(self.winId()))

    # --- данные ---
    def show_result(self, res: Result | None) -> None:
        self.result = res
        if res is not None and self.sink is None:
            self.place_on(res.monitor)
        if res and res.blocks and not self.user_hidden:
            if not self.isVisible():
                self.show()
            elif self.sink is None:
                winutil.raise_topmost(int(self.winId()))
        self.update()

    def clear(self) -> None:
        self.result = None
        self.update()

    def set_user_hidden(self, hidden: bool) -> None:
        self.user_hidden = hidden
        if hidden:
            self.hide()
        elif self.result and self.result.blocks:
            self.show()
            self.update()

    # --- координаты ---
    def to_local(self, box) -> QRectF:
        ox, oy = self._origin
        r = self._dpr
        x0, y0, x1, y1 = box
        return QRectF((x0 - ox) / r, (y0 - oy) / r, (x1 - x0) / r, (y1 - y0) / r)

    # --- рисование ---
    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        res = self.result
        if res and res.blocks:
            if self.display == "subs":
                self._paint_subs(p, res.blocks)
            else:
                self._paint_over(p, res.blocks)
        p.end()

    def _paint_over(self, p: QPainter, blocks: list[Block]) -> None:
        bounds = self._bounds()
        for b in blocks:
            rect = self.to_local(b.box)
            line_h = b.line_h / self._dpr
            plan = fit_block(b.translation, rect, line_h, self.font_scale, bounds, single=len(b.lines) == 1)
            bg = QColor(*b.bg)
            bg.setAlphaF(self.plate_opacity)
            path = QPainterPath()
            pad = max(2.0, line_h * 0.14)  # плашка чуть больше рамки OCR: хвосты букв и сглаживание
            path.addRoundedRect(plan.rect.adjusted(-pad - 1, -pad, pad + 1, pad), 4, 4)
            p.fillPath(path, bg)
            p.setFont(plan.font)
            p.setPen(QPen(QColor(*b.fg)))
            opt = QTextOption()
            opt.setWrapMode(QTextOption.WordWrap if plan.wrap else QTextOption.NoWrap)
            opt.setAlignment(plan.align)
            p.drawText(plan.rect, b.translation, opt)

    def _paint_subs(self, p: QPainter, blocks: list[Block]) -> None:
        items = [b for b in blocks if self.subs_short_labels or not is_short_label(b)]
        if not items:
            items = [b for b in blocks if len(b.translation) >= 12][:3]
        if not items:
            return
        items.sort(key=lambda b: (b.box[1], b.box[0]))
        text = "\n".join(b.translation for b in items)
        W, H = self._bounds().width(), self._bounds().height()
        box_w = min(W * 0.84, 1500)
        font = QFont(FONT_FAMILY)
        # Длинный текст (событие на полэкрана): сначала уменьшаем шрифт до 70 %, потом обрезаем.
        for k in (1.0, 0.9, 0.8, 0.7):
            font.setPixelSize(max(10, round(self.subs_font_size * k)))
            fm = QFontMetricsF(font)
            lines = wrap_lines(text, fm, box_w - 32)
            if len(lines) <= self.subs_max_lines:
                break
        if len(lines) > self.subs_max_lines:
            lines = lines[: self.subs_max_lines]
            lines[-1] = lines[-1].rstrip() + " …"
        rect_h = fm.lineSpacing() * len(lines) + 24
        # Полоса не должна закрывать сам текст: из «снизу» и «сверху» берём место, где меньше пересечений.
        text_rects = [self.to_local(b.box) for b in blocks]
        cands = [H - rect_h - H * 0.05, H * 0.04]
        if self.subs_position == "top":
            cands.reverse()

        def overlap(top: float) -> float:
            bar = QRectF((W - box_w) / 2, top, box_w, rect_h)
            return sum((bar & r).width() * (bar & r).height() for r in text_rects)
        top = min(cands, key=lambda t: (overlap(t), cands.index(t)))
        plate = QRectF((W - box_w) / 2, top, box_w, rect_h)
        path = QPainterPath()
        path.addRoundedRect(plate, 10, 10)
        bg = QColor(12, 12, 14)
        bg.setAlphaF(min(1.0, self.plate_opacity * 0.85))
        p.fillPath(path, bg)
        p.setFont(font)
        y = plate.top() + 12
        for ln in lines:
            r = QRectF(plate.left() + 16, y, box_w - 32, fm.lineSpacing())
            p.setPen(QPen(QColor(0, 0, 0, 200)))
            p.drawText(r.translated(1.5, 1.5), Qt.AlignHCenter | Qt.AlignTop, ln)
            p.setPen(QPen(QColor(250, 250, 245)))
            p.drawText(r, Qt.AlignHCenter | Qt.AlignTop, ln)
            y += fm.lineSpacing()


class FitPlan:
    def __init__(self, rect: QRectF, font: QFont, align, wrap: bool = True):
        self.rect, self.font, self.align, self.wrap = rect, font, align, wrap


def _widen(r: QRectF, need: float, bounds: QRectF) -> QRectF:
    """Расширить рамку до ширины need, сохранив центр, и не вылезти за экран."""
    r = QRectF(r)
    if need > r.width():
        c = r.center().x()
        r.setLeft(c - need / 2)
        r.setWidth(need)
        if r.left() < bounds.left():
            r.moveLeft(bounds.left())
        if r.right() > bounds.right():
            r.moveRight(bounds.right())
    return r


def wrap_lines(text: str, fm: QFontMetricsF, width: float) -> list[str]:
    out: list[str] = []
    for para in text.split("\n"):
        row = ""
        for w in para.split():
            cand = f"{row} {w}" if row else w
            if row and fm.horizontalAdvance(cand) > width:
                out.append(row)
                row = w
            else:
                row = cand
        out.append(row)
    return out


def fit_block(text: str, rect: QRectF, line_h: float, scale: float, bounds: QRectF, single: bool) -> FitPlan:
    """Подбирает шрифт и рамку, чтобы русский текст (он длиннее английского на 10–30 %) поместился
    примерно на месте оригинала: сначала уменьшаем шрифт до 70 %, потом расширяем рамку вправо
    (для одной строки) и вниз — но не за край экрана."""
    base = max(9.0, line_h * 0.74 * scale)
    font = QFont(FONT_FAMILY)
    r = QRectF(rect)
    align = Qt.AlignLeft | Qt.AlignTop
    for k in (1.0, 0.92, 0.85, 0.78, 0.7):
        font.setPixelSize(max(9, round(base * k)))
        fm = QFontMetricsF(font)
        if single:
            need = fm.horizontalAdvance(text) + 4
            if need <= r.width() * 1.08:
                return FitPlan(_widen(r, need, bounds), QFont(font), Qt.AlignHCenter | Qt.AlignVCenter, wrap=False)
        else:
            lines = wrap_lines(text, fm, r.width())
            if len(lines) * fm.lineSpacing() <= r.height() * 1.05:
                return FitPlan(r, QFont(font), align)
    # Не влезло даже мельче: оставляем 85 % размера и растягиваем рамку.
    font.setPixelSize(max(9, round(base * 0.85)))
    fm = QFontMetricsF(font)
    if single:
        need = fm.horizontalAdvance(text) + 4
        if need <= bounds.width() * 0.6:
            return FitPlan(_widen(r, need, bounds), QFont(font), Qt.AlignHCenter | Qt.AlignVCenter, wrap=False)
        r.setWidth(max(r.width(), min(bounds.width() * 0.4, need)))
    lines = wrap_lines(text, fm, r.width())
    r.setHeight(max(r.height(), len(lines) * fm.lineSpacing() + 2))
    if r.bottom() > bounds.bottom():
        r.moveBottom(bounds.bottom())
    if r.right() > bounds.right():
        r.moveRight(bounds.right())
    return FitPlan(r, QFont(font), align)
