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

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QRegion, QTextOption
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
        self.plate_opacity = 1.0
        # Окна на экране (физические пиксели): чужие сверху вниз и окна самой программы. Перевод не вылезает
        # за окно, в котором стоит его текст, и не закрывает другие окна и настройки переводчика.
        self.windows: list[tuple[int, int, int, int]] = []
        self.own_rects: list[tuple[int, int, int, int]] = []
        # Лупа: перевод идёт в фоне невидимо, а виден только внутри эллипса у курсора.
        self.lens_on = False
        self.lens_cm = 10.0             # ширина лупы в сантиметрах (высота — половина)
        self._lens_pos: QPointF | None = None
        self._lens_rect = QRectF()
        self.lens_phys: tuple | None = None    # рамка лупы в пикселях экрана — её место распознаёт переводчик
        self._lens_cache: tuple | None = None   # (ключ, картинка перевода целиком) — чтобы не раскладывать каждый кадр
        self._lens_timer = QTimer(self)
        self._lens_timer.timeout.connect(self._lens_follow)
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
            if self._sink_hidden or self.user_hidden or not res or not res.blocks or self._lens_hides():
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
            self._paint_all(p, res.blocks)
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
            self._paint_all(p, res.blocks)
        p.end()

    def _paint_all(self, p: QPainter, blocks: list[Block]) -> None:
        if self.lens_on:
            self._paint_lens(p, blocks)
        elif self.display == "lens":
            return  # режим «лупа»: пока лупа не включена, перевод не виден
        elif self.display == "subs":
            self._paint_subs(p, blocks)
        else:
            self._paint_over(p, blocks)

    # --- лупа ---
    def _lens_hides(self) -> bool:
        return self.display == "lens" and not self.lens_on

    def lens_size(self) -> tuple[float, float]:
        """Размер лупы в пикселях окна: ширина из сантиметров по настоящему DPI экрана, высота — половина."""
        scr = self._screen or QGuiApplication.primaryScreen()
        dpi = 96.0
        if scr is not None:
            phys = scr.physicalDotsPerInch()
            dpi = phys / (self._dpr or 1.0) if 50 <= phys <= 600 else scr.logicalDotsPerInch()
        if self.sink is not None:
            dpi = dpi * (self._dpr or 1.0)
        w = self.lens_cm / 2.54 * dpi
        b = self._bounds()
        w = max(120.0, min(w, b.width() * 0.9))
        return w, max(60.0, min(w / 2, b.height() * 0.9))

    def set_lens(self, on: bool) -> None:
        self.lens_on = on
        self._lens_pos = None
        if on:
            self._lens_follow()
            self._lens_timer.start(33 if self.sink is not None else 16)
        else:
            self._lens_timer.stop()
            self._lens_cache = None
            self.lens_phys = None
        if on and not self.user_hidden and self.result and self.result.blocks and not self.isVisible():
            self.show()
        self.update()

    def _cursor_local(self) -> QPointF:
        phys = winutil.cursor_pos()
        if phys is not None:
            ox, oy = self._origin
            r = self._dpr or 1.0
            return QPointF((phys[0] - ox) / r, (phys[1] - oy) / r)
        return QPointF(self.mapFromGlobal(QCursor.pos()))

    def _lens_follow(self) -> None:
        if not self.lens_on:
            return
        pos = self._cursor_local()
        if self._lens_pos is not None and abs(pos.x() - self._lens_pos.x()) < 1 and abs(pos.y() - self._lens_pos.y()) < 1:
            return
        old = QRectF(self._lens_rect)
        self._lens_pos = pos
        w, h = self.lens_size()
        self._lens_rect = QRectF(pos.x() - w / 2, pos.y() - h / 2, w, h)
        k = 1.0 if self.sink is not None else (self._dpr or 1.0)
        phys = winutil.cursor_pos()
        if phys is None:
            ox, oy = self._origin
            phys = (ox + pos.x() * (self._dpr or 1.0), oy + pos.y() * (self._dpr or 1.0))
        pw, ph = w * k, h * k
        self.lens_phys = (int(phys[0] - pw / 2), int(phys[1] - ph / 2), int(phys[0] + pw / 2), int(phys[1] + ph / 2))
        if self.sink is not None:
            self._push()
        elif self.isVisible():
            QWidget.update(self, (old | self._lens_rect).adjusted(-4, -4, 4, 4).toAlignedRect())

    def _lens_layer(self, blocks: list[Block]) -> QImage:
        """Перевод целиком, как в режиме «поверх», — картинкой; лупа показывает её кусок."""
        b = self._bounds()
        key = (id(self.result), len(blocks), b.width(), b.height(), self._origin, self._dpr, self.font_scale,
               self.plate_opacity, tuple(self.windows), tuple(self.own_rects))
        if self._lens_cache is not None and self._lens_cache[0] == key:
            return self._lens_cache[1]
        k = 1.0 if self.sink is not None else (self.devicePixelRatioF() or 1.0)
        img = QImage(max(1, round(b.width() * k)), max(1, round(b.height() * k)), QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(k)
        img.fill(0)
        q = QPainter(img)
        q.setRenderHint(QPainter.Antialiasing)
        q.setRenderHint(QPainter.TextAntialiasing)
        self._paint_over(q, blocks)
        q.end()
        self._lens_cache = (key, img)
        return img

    def _paint_lens(self, p: QPainter, blocks: list[Block]) -> None:
        if self._lens_pos is None:
            self._lens_follow()
        r = self._lens_rect
        if r.isEmpty():
            return
        layer = self._lens_layer(blocks)
        p.save()
        path = QPainterPath()
        path.addEllipse(r)
        p.setClipPath(path)
        p.drawImage(QPointF(0, 0), layer)
        p.restore()
        # Тонкая рамка, чтобы было видно, где лупа, даже над пустым местом.
        p.setPen(QPen(QColor(0, 0, 0, 110), 3))
        p.drawEllipse(r)
        p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
        p.drawEllipse(r)

    def _paint_over(self, p: QPainter, blocks: list[Block]) -> None:
        bounds = self._bounds()
        orig = [self.to_local(b.box) for b in blocks]
        rects = make_room(orig, [[self.to_local(ln.box) for ln in b.lines] for b in blocks])
        sizes = even_sizes([source_px([(ln.text, (ln.box[2] - ln.box[0]) / self._dpr) for ln in b.lines],
                                      b.line_h / self._dpr) for b in blocks],
                           [len(b.text) for b in blocks])
        plans = []
        for i, (b, rect, px) in enumerate(zip(blocks, rects, sizes)):
            line_h = b.line_h / self._dpr
            area, clip = self._window_of(rect, bounds)
            plan = fit_block(b.translation, rect, line_h, self.font_scale, area,
                             single=len(b.lines) == 1, px=px, right=right_neighbour(rects, i))
            if b.centered:
                plan.align = Qt.AlignHCenter | Qt.AlignTop
            if not plan.wrap:  # строка выше рамки — раздвигаем плашку, чтобы буквы не вылезали
                fh = QFontMetricsF(plan.font).height()
                if fh > plan.rect.height():
                    plan.rect.adjust(0, -(fh - plan.rect.height()) / 2, 0, (fh - plan.rect.height()) / 2)
            # Рамку сузили из-за всплывшего окна: строки абзаца ниже (выше) окна всё равно закрываем целиком,
            # иначе их хвосты торчат по-английски справа от перевода.
            rest = None
            if orig[i] != rects[i]:
                rest = QPainterPath()
                rest.addRect(orig[i])
                for j, o in enumerate(orig):
                    if j != i and len(blocks[j].lines) >= 2 and o.intersects(orig[i]):
                        cut = QPainterPath()
                        cut.addRect(o.adjusted(-8, -8, 8, 8))
                        rest = rest.subtracted(cut)
            plans.append((b, plan, line_h, clip, rest))
        # Сначала все плашки, потом весь текст: иначе плашка соседней надписи срезает буквы.
        for b, plan, line_h, clip, rest in plans:
            if clip is not None:
                p.setClipRegion(clip)
            else:
                p.setClipping(False)
            bg = QColor(*b.bg)
            bg.setAlphaF(self.plate_opacity)
            path = QPainterPath()
            pad = max(2.0, line_h * 0.14)  # плашка чуть больше рамки OCR: хвосты букв и сглаживание
            path.addRoundedRect(plan.rect.adjusted(-pad - 1, -pad, pad + 1, pad), 4, 4)
            if rest is not None:
                path = path.united(rest)
            p.fillPath(path, bg)
        for b, plan, _, clip, _ in plans:
            if clip is not None:
                p.setClipRegion(clip)
            else:
                p.setClipping(False)
            p.setFont(plan.font)
            p.setPen(QPen(QColor(*b.fg)))
            opt = QTextOption()
            opt.setWrapMode(QTextOption.WordWrap if plan.wrap else QTextOption.NoWrap)
            opt.setAlignment(plan.align)
            p.drawText(plan.rect, b.translation, opt)
        p.setClipping(False)

    def _window_of(self, rect: QRectF, bounds: QRectF) -> tuple[QRectF, QRegion | None]:
        """Окно, в котором стоит текст (рамка для раскладки), и область, где можно рисовать:
        внутри этого окна, но не поверх окон, лежащих выше него, и не поверх окон переводчика."""
        if self.sink is not None or not (self.windows or self.own_rects):
            return bounds, None
        pt = (rect.left() + min(6.0, rect.width() / 2), rect.center().y())
        local = [self.to_local(w) for w in self.windows]
        area, above = bounds, []
        for r in local:
            if r.contains(pt[0], pt[1]):
                area = r & bounds
                break
            above.append(r)
        if area.isEmpty():
            area = bounds
        region = QRegion(area.toAlignedRect())
        for r in above + [self.to_local(o) for o in self.own_rects]:
            if r.intersects(area):
                region = region.subtracted(QRegion(r.toAlignedRect()))
        return area, region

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
    """Расширить рамку вправо до ширины need (текст остаётся там же, где начинался оригинал)
    и не вылезти за экран."""
    r = QRectF(r)
    if need > r.width():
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


def source_px(lines: list[tuple[str, float]], line_h: float) -> float:
    """Кегль оригинала в пикселях. lines — (текст строки, ширина её рамки).
    Высота рамки OCR неточна (поля, индексы [4], хвосты букв), поэтому сверяем её с шириной:
    каким кеглем нашего шрифта английская строка заняла бы ширину рамки. Берём меньшее —
    так перевод не выходит крупнее оригинала."""
    by_h = line_h * 0.62
    f = QFont(FONT_FAMILY)
    f.setPixelSize(100)
    fm = QFontMetricsF(f)
    long_ws, short_ws = [], []
    for t, w in lines:
        t = t.strip()
        w100 = fm.horizontalAdvance(t) if len(t) >= 4 else 0
        est = w / w100 * 100 * 0.97 if w100 > 0 else 0
        # Оценка по ширине правдоподобна, только если близка к высоте рамки (иначе OCR склеил
        # или обрезал строку, или шрифт в системе не нашёлся) — тогда верим высоте.
        if 0.35 * line_h <= est <= 1.2 * line_h:
            (long_ws if len(t) >= 12 else short_ws).append(est)
    if long_ws:
        # Длинная строка: ширина надёжна, а рамка OCR бывает и тесной (python.org), и с полями (Википедия).
        long_ws.sort()
        return max(8.0, min(line_h * 0.9, long_ws[len(long_ws) // 2]))
    if short_ws:
        short_ws.sort()
        return max(8.0, min(by_h, short_ws[len(short_ws) // 2]))
    return max(8.0, by_h)


def make_room(rects: list[QRectF], lines: list[list[QRectF]], gap: float = 6.0) -> list[QRectF]:
    """Всплывшее окно (подсказка по ссылке, карточка) закрыло часть абзаца: распознанные строки абзаца
    обрезаны краем окна, но рамка абзаца — по самой длинной строке и заходит под окно. Плашка абзаца
    ложилась поверх перевода окна. Сужаем рамку абзаца до края окна: перевод абзаца переносится уже
    и не закрывает окно. Абзац «под» окном узнаём по строкам: все его строки на высоте окна обрываются
    у края окна."""
    out = [QRectF(r) for r in rects]
    for i, r in enumerate(rects):
        if len(lines[i]) < 2:
            continue
        for j, o in enumerate(rects):
            if j == i or len(lines[j]) < 2 or not r.intersects(o):
                continue
            beside = [ln for ln in lines[i] if min(ln.bottom(), o.bottom()) - max(ln.top(), o.top()) > 0.5 * ln.height()]
            if not beside:
                continue
            if o.left() > r.left() and all(ln.right() <= o.left() + gap for ln in beside):
                out[i].setRight(min(out[i].right(), o.left() - gap))
            elif o.right() < r.right() and all(ln.left() >= o.right() - gap for ln in beside):
                out[i].setLeft(max(out[i].left(), o.right() + gap))
    return out


def right_neighbour(rects: list[QRectF], i: int) -> float | None:
    """Левый край ближайшей надписи справа на той же высоте (или None)."""
    r = rects[i]
    best = None
    for j, o in enumerate(rects):
        if j == i or o.left() < r.left() + r.width() * 0.5:
            continue
        overlap = min(r.bottom(), o.bottom()) - max(r.top(), o.top())
        if overlap > 0.4 * min(r.height(), o.height()) and (best is None or o.left() < best):
            best = o.left()
    return best


def even_sizes(sizes: list[float], lengths: list[int] | None = None) -> list[float]:
    """Подписи одного размера на экране распознаются с разной высотой рамки («Type» выше
    «Owner» из-за хвоста y). Выравниваем: размер = медиана близких по размеру надписей.
    У коротких подписей (до 8 знаков) оценка ненадёжна — для них берём размер длинных
    надписей рядом по величине, если такие есть."""
    lengths = lengths or [20] * len(sizes)
    sure = [v for v, n in zip(sizes, lengths) if n >= 12]
    out = []
    for v, n in zip(sizes, lengths):
        near = []
        if n < 8:
            near = sorted(x for x in sure if 0.6 * v <= x <= 1.25 * v)
        if not near:
            near = sorted(x for x in sizes if 0.85 * v <= x <= 1.18 * v)
        out.append(near[len(near) // 2] if near else v)
    return out


def fit_block(text: str, rect: QRectF, line_h: float, scale: float, bounds: QRectF, single: bool,
              px: float | None = None, right: float | None = None) -> FitPlan:
    """Подбирает шрифт и рамку, чтобы русский текст (он длиннее английского на 10–30 %) поместился
    на месте оригинала: сначала немного уменьшаем шрифт, потом расширяем рамку вправо
    (для одной строки) или вниз — но не за край экрана. Текст начинается там же, где оригинал."""
    base = max(9.0, (px if px else line_h * 0.62) * scale)
    if single:  # одна строка не выше своей рамки, иначе её режет плашка соседней строки
        base = min(base, max(9.0, rect.height() * 0.8 * scale))
    font = QFont(FONT_FAMILY)
    r = QRectF(rect)
    align = Qt.AlignLeft | Qt.AlignTop
    # Абзац растягивать вниз — значит залезть на следующий абзац (его плашка закроет низ этого), поэтому
    # длинный перевод (ИИ пишет полнее) сначала уменьшаем сильнее.
    steps = (1.0, 0.92, 0.85) if single else (1.0, 0.92, 0.85, 0.78, 0.72, 0.66)
    room = r.width() * 1.1
    if single and right is not None:
        # Справа на той же высоте стоит другая надпись (меню, таблица): занимаем место до неё,
        # а если не хватает — уменьшаем шрифт сильнее, чтобы не залезть на соседа.
        # Далёкий «сосед» (соседняя колонка, боковая панель) — не повод вытягивать строку через полэкрана.
        room = max(room, min(right - r.left() - 4, max(r.width() * 1.3, r.width() + 100)))
        steps = (1.0, 0.92, 0.85, 0.78, 0.7)
    elif single:
        # Справа соседей нет, но там может быть картинка: немного места берём, дальше уменьшаем.
        # Длинной строке (фраза в окне) — только чуть-чуть, иначе она вылезет за край окна.
        room = r.width() * (1.08 if r.width() >= 250 else 1.3)
        steps = (1.0, 0.92, 0.85)
    for k in steps:
        font.setPixelSize(max(9, round(base * k)))
        fm = QFontMetricsF(font)
        if single:
            need = fm.horizontalAdvance(text) + 4
            if need <= room:
                return FitPlan(_widen(r, need, bounds), QFont(font), Qt.AlignLeft | Qt.AlignVCenter, wrap=False)
        else:
            lines = wrap_lines(text, fm, r.width())
            if len(lines) * fm.lineSpacing() <= r.height() * 1.05:
                return FitPlan(r, QFont(font), align)
    # Не влезло: оставляем последний размер и растягиваем рамку (одну строку — вправо, абзац — вниз).
    fm = QFontMetricsF(font)
    if single:
        # Сколько места справа: до соседа или чуть шире оригинала, но не за край окна.
        width = max(r.width(), min(room, bounds.right() - r.left() - 2))
        need = fm.horizontalAdvance(text) + 4
        if right is not None:
            # Сосед вплотную (меню): ужимаем строку ровно до свободного места, но не мельче 60 %.
            k = max(0.6 / steps[-1], min(1.0, width / need))
            font.setPixelSize(max(9, round(font.pixelSize() * k)))
            fm = QFontMetricsF(font)
            need = fm.horizontalAdvance(text) + 4
            if need <= width + 1:
                return FitPlan(_widen(r, need, bounds), QFont(font), Qt.AlignLeft | Qt.AlignVCenter, wrap=False)
        elif r.width() < 250 and need <= min(max(r.width() * 1.3, r.width() + 100), bounds.right() - r.left() - 2):
            # Короткая надпись (характеристика в игре): чуть вправо, если там есть место в том же окне.
            return FitPlan(_widen(r, need, bounds), QFont(font), Qt.AlignLeft | Qt.AlignVCenter, wrap=False)
        # Длинный перевод короткой надписи: переносим на вторую-третью строку в той же колонке и чуть
        # уменьшаем шрифт — не вылезаем вправо на соседнее окно или колонку.
        for k in (1.0, 0.92, 0.85):
            f2 = QFont(font)
            f2.setPixelSize(max(9, round(font.pixelSize() * k)))
            fm2 = QFontMetricsF(f2)
            if len(wrap_lines(text, fm2, width)) <= 2:
                break
        font, fm = f2, fm2
        r.setWidth(width)
    lines = wrap_lines(text, fm, r.width())
    r.setHeight(max(r.height(), len(lines) * fm.lineSpacing() + 2))
    if r.bottom() > bounds.bottom():
        r.moveBottom(bounds.bottom())
    if r.right() > bounds.right():
        r.moveRight(bounds.right())
    if r.left() < bounds.left():
        r.moveLeft(bounds.left())
    return FitPlan(r, QFont(font), align)
