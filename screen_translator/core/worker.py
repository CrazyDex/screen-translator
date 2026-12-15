"""Фоновый поток: снимок экрана → проверка, изменился ли он → распознавание и перевод.

Интерфейс общается с потоком командами (очередь) и получает результаты через колбэки.
Колбэки вызываются из этого потока — интерфейс сам переносит их в свой поток (сигналы Qt).
"""
from __future__ import annotations

import logging
import copy
import os
import queue
import threading
import time
import traceback
from dataclasses import dataclass
from typing import Callable

from screen_translator.core.capture import changed, looks_black, thumbnail
from screen_translator.core.engine import Engine, Result, shift_blocks, small_gray, stale_blocks

log = logging.getLogger(__name__)


@dataclass
class CaptureSpec:
    monitor: int = 1
    region: list[int] | None = None  # [x, y, w, h] относительно монитора
    interval_ms: int = 700
    min_score: float = 0.6


class Worker(threading.Thread):
    """Команды: translate_now(), set_auto(bool), set_spec(CaptureSpec), reset(), stop()."""

    def __init__(self, make_engine: Callable[[], Engine], spec: CaptureSpec,
                 on_result: Callable[[Result, str], None], on_status: Callable[[str, str], None],
                 make_grabber: Callable | None = None, before_capture: Callable[[], None] | None = None,
                 after_capture: Callable[[], None] | None = None,
                 own_windows: Callable[[], list] | None = None,
                 make_llm: Callable[[Engine], object] | None = None):
        super().__init__(name="translator-worker", daemon=True)
        self._make_engine = make_engine
        self._make_grabber = make_grabber
        self.spec = spec
        self.on_result = on_result      # (result, kind): kind = "full" | "partial" (убраны устаревшие плашки)
        self.on_status = on_status      # (code, text): loading / ready / working / warning / error
        self.before_capture = before_capture
        self.after_capture = after_capture
        self.make_llm = make_llm      # запуск ИИ-переводчика (долго) — в отдельном потоке
        self.own_windows = own_windows  # рамки окон самой программы (справка, настройки) — их не переводим
        self.engine: Engine | None = None
        self.auto = False
        self._q: queue.Queue = queue.Queue()
        self._running = True
        self._last_thumb = None       # миниатюра последнего переведённого кадра
        self._last_result: Result | None = None
        self._last_gray = None        # серый полукадр, которому соответствуют рамки _last_result (для прокрутки)
        self._last_area = None
        self._black_warned = False
        self._saved_at = time.monotonic()
        self._llm_saved_at = time.monotonic()
        self.busy = False
        self.ai_only = False          # ИИ включён: ждать его перевод и показать один раз (без быстрого)
        self.ai_wait_s = 4.0          # …но не дольше: потом показываем, что есть, и уточняем дальше на глазах
        self._llm_errors = 0          # ошибок ИИ подряд
        self._llm_restarts = 0        # перезапусков ИИ за сеанс

    # --- команды из интерфейса ---
    def translate_now(self) -> None:
        self._q.put(("now", None))

    def set_auto(self, on: bool) -> None:
        self._q.put(("auto", bool(on)))

    def set_spec(self, spec: CaptureSpec) -> None:
        self._q.put(("spec", spec))

    def reset(self) -> None:
        """Забыть последний кадр: следующий снимок переведётся заново (например, после смены словаря)."""
        self._q.put(("reset", None))

    def call(self, fn: Callable[[Engine], None]) -> None:
        """Выполнить функцию с движком в этом потоке (смена словаря, очистка кэша)."""
        self._q.put(("call", fn))

    def stop(self) -> None:
        self._running = False
        self._q.put(("stop", None))

    # --- поток ---
    def run(self) -> None:
        self.on_status("loading", "Загружаю модели распознавания и перевода…")
        try:
            self.engine = self._make_engine()
        except Exception as e:
            log.error("Модели не загрузились:\n%s", traceback.format_exc())
            self.on_status("error", f"Не удалось загрузить модели: {e}")
            return
        ocr_dev, mt_dev = self.engine.devices
        dev = {"gpu": "видеокарта", "cuda": "видеокарта", "cpu": "процессор"}
        self.on_status("ready", f"Готов. Распознавание: {dev.get(ocr_dev, ocr_dev)}, перевод: {dev.get(mt_dev, mt_dev)}")
        if self.make_llm:
            threading.Thread(target=self._start_llm, name="llm-start", daemon=True).start()
        try:
            grabber = self._make_grabber() if self._make_grabber else _default_grabber()
        except Exception as e:
            log.error("Захват экрана не запустился:\n%s", traceback.format_exc())
            self.on_status("error", f"Не получается снимать экран: {e}")
            return
        try:
            self._loop(grabber)
        finally:
            try:
                grabber.close()
            except Exception:
                pass
            try:
                self.engine.translator.save_cache()
            except Exception:
                pass
            self._stop_llm()

    def _start_llm(self) -> None:
        self.on_status("loading", "Загружаю ИИ-переводчик…")
        try:
            llm = self.make_llm(self.engine)
        except Exception as e:
            log.error("ИИ-переводчик не запустился:\n%s", traceback.format_exc())
            self.on_status("warning", f"ИИ-переводчик не запустился, перевожу быстрым переводчиком. {e}")
            return
        if llm is None:
            return
        if not self._running:
            llm.server.stop()
            return
        self.engine.llm = llm
        where = "видеокарта" if llm.server.device == "gpu" else "процессор"
        self.on_status("ready", f"ИИ-переводчик готов ({where}: {llm.server.device_name})")
        self._q.put(("reset", None))
        if self.auto:
            self._q.put(("now", None))

    def _stop_llm(self) -> None:
        llm = getattr(self.engine, "llm", None)
        if llm is not None:
            self.engine.llm = None
            try:
                llm.save_cache()
            except Exception:
                pass
            llm.server.stop()

    def _refine(self, res: Result, grabber, quiet: bool = False) -> Result | None:
        """Заменить быстрый перевод переводом ИИ — абзац за абзацем, пока картинка на экране та же.
        quiet — ничего не показывать по ходу, вернуть готовый результат (None — прервано: экран
        сменился или пришла команда). При ошибке ИИ возвращает то, что успели (остальное — быстрый перевод)."""
        llm = getattr(self.engine, "llm", None)
        if llm is None or not res.pending:
            return res
        blocks = list(res.blocks)
        checked = started = time.monotonic()
        shown_early = False
        for i in res.pending:
            if not self._running or not self._q.empty() or self.engine.llm is not llm:
                return None
            if self.auto and time.monotonic() - checked > self.spec.interval_ms / 1000:
                checked = time.monotonic()
                if changed(self._last_thumb, thumbnail(self._grab(grabber).bgr)):
                    return None  # экран сменился — сначала новый кадр
            b = blocks[i]
            try:
                t = llm.translate(b.text)
                self._llm_errors = 0
            except Exception as e:
                log.error("ИИ-переводчик ответил ошибкой:\n%s", traceback.format_exc())
                self._llm_errors += 1
                if not llm.server.alive() or self._llm_errors >= 2:
                    self._restart_llm(llm, e)
                return Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [])
            if t and t != b.translation:
                nb = copy.copy(b)
                nb.translation = t
                blocks[i] = nb
                if not quiet:
                    res = Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [])
                    self._last_result = res
                    self.on_result(res, "refine")
            if quiet and time.monotonic() - started > self.ai_wait_s:
                # ИИ медленный (процессор, длинный текст): не держим экран пустым — показываем то,
                # что есть, а остальные абзацы уточняем на глазах.
                quiet = False
                part = Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [])
                self._last_result = part
                self.on_result(part, "full")
                shown_early = True
        final = Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [])
        if shown_early:
            final.shown = True  # уже показан по частям — второй раз целиком не нужен
        return final

    def _restart_llm(self, llm, err) -> None:
        """ИИ-переводчик упал или завис: остановить и запустить заново (не больше 3 раз за сеанс)."""
        self.engine.llm = None
        try:
            llm.save_cache()
        except Exception:
            pass
        llm.server.stop()
        self._llm_errors = 0
        if self._llm_restarts < 3 and self.make_llm and self._running:
            self._llm_restarts += 1
            log.warning("Перезапускаю ИИ-переводчик (%d-й раз): %s", self._llm_restarts, err)
            self.on_status("warning", "ИИ-переводчик сбился — перезапускаю, пока перевожу быстрым переводчиком")
            threading.Thread(target=self._start_llm, name="llm-restart", daemon=True).start()
        else:
            self.on_status("warning", f"ИИ-переводчик остановился, перевожу быстрым переводчиком ({err})")

    def _loop(self, grabber) -> None:
        next_tick = time.monotonic()
        unstable = 0
        while self._running:
            timeout = max(0.0, next_tick - time.monotonic()) if self.auto else None
            force = False
            try:
                cmd, arg = self._q.get(timeout=timeout)
            except queue.Empty:
                cmd, arg = "tick", None
            if cmd == "stop":
                return
            if cmd == "auto":
                self.auto = arg
                self._last_thumb = None
                next_tick = time.monotonic()
                continue
            if cmd == "spec":
                self.spec = arg
                self._last_thumb = None
                continue
            if cmd == "reset":
                self._last_thumb = None
                continue
            if cmd == "call":
                try:
                    arg(self.engine)
                except Exception:
                    log.error("Ошибка команды:\n%s", traceback.format_exc())
                self._last_thumb = None
                if self.auto:
                    next_tick = time.monotonic()
                continue
            if cmd == "now":
                force = True
            elif not self.auto:
                continue
            next_tick = time.monotonic() + self.spec.interval_ms / 1000
            try:
                unstable = self._step(grabber, force, unstable)
            except Exception as e:
                log.error("Ошибка в цикле перевода:\n%s", traceback.format_exc())
                self.on_status("error", f"Ошибка при переводе: {e}")
                time.sleep(1.0)

    def _grab(self, grabber):
        if self.before_capture:
            self.before_capture()
        try:
            frame = grabber.grab(self.spec.monitor, self.spec.region)
        finally:
            if self.after_capture:
                self.after_capture()
        if self.own_windows and frame.source == "screen":
            try:
                mask_rects(frame, self.own_windows())
            except Exception as e:  # маска — не повод останавливать перевод
                log.debug("маска окон программы: %s", e)
        return frame

    def _step(self, grabber, force: bool, unstable: int) -> int:
        frame = self._grab(grabber)
        if looks_black(frame.bgr):
            if not self._black_warned:
                self._black_warned = True
                self.on_status("warning", "Снимок экрана чёрный. Переключите игру в режим «Оконный без рамки» "
                                          "(Borderless) — в полноэкранном режиме Windows не даёт снимать игру.")
            return 0
        if self._black_warned:
            self._black_warned = False
            self.on_status("ready", "Экран снова виден")
        thumb = thumbnail(frame.bgr)
        area = (frame.left, frame.top, frame.bgr.shape[1], frame.bgr.shape[0])
        if not force:
            if area == self._last_area and not changed(self._last_thumb, thumb):
                return 0
            # Прокрутка страницы или сдвиг камеры: сразу двигаем готовый перевод вместе с текстом.
            moved = False
            if self._last_result and self._last_result.blocks and area == self._last_area \
                    and self._last_gray is not None:
                gray = small_gray(frame.bgr)
                try:
                    sh = shift_blocks(self._last_result.blocks, area, self._last_gray, gray)
                except Exception as e:  # сдвиг — только ускорение, ошибка не мешает переводу
                    log.debug("поиск сдвига: %s", e)
                    sh = None
                if sh is not None:
                    blocks, (dx, dy) = sh
                    log.debug("сдвиг картинки %.0f, %.0f: передвинуто %d из %d", dx, dy, len(blocks),
                              len(self._last_result.blocks))
                    self._last_result = Result(blocks, self._last_result.monitor, self._last_result.area)
                    self._last_gray = gray
                    self.on_result(self._last_result, "partial")
                    moved = True
            # Экран меняется: сразу убираем плашки, под которыми текст исчез или сменился.
            if not moved and self._last_result and self._last_result.blocks and area == self._last_area \
                    and self._last_thumb is not None:
                gone = set(stale_blocks(self._last_result.blocks, area, self._last_thumb, thumb))
                if gone:
                    keep = [b for i, b in enumerate(self._last_result.blocks) if i not in gone]
                    self._last_result = Result(keep, self._last_result.monitor, self._last_result.area)
                    self.on_result(self._last_result, "partial")
            # Ждём, пока картинка устоится (анимация, прокрутка): переснимаем через 150 мс.
            if unstable < 3:
                time.sleep(0.15)
                frame2 = self._grab(grabber)
                thumb2 = thumbnail(frame2.bgr)
                if changed(thumb, thumb2):
                    return unstable + 1
                frame, thumb = frame2, thumb2
        self.busy = True
        dump = os.environ.get("ST_FRAME_DUMP")
        if dump:  # для разбора на живом экране: какой кадр ушёл в распознавание
            try:
                from PIL import Image
                Image.fromarray(frame.bgr[:, :, ::-1]).save(dump)
            except Exception as e:  # noqa: BLE001
                log.debug("кадр не сохранился: %s", e)
        try:
            res = self.engine.process(frame, self.spec.min_score)
        finally:
            self.busy = False
        self._last_thumb, self._last_area, self._last_result = thumb, area, res
        self._last_gray = small_gray(frame.bgr)
        if time.monotonic() - self._saved_at > 300:  # память переводов — на диск раз в 5 минут
            self._saved_at = time.monotonic()
            self.engine.translator.save_cache()
        log.debug("кадр: OCR %d мс, перевод %d мс, абзацев %d", res.ocr_ms, res.mt_ms, len(res.blocks))
        if res.pending and self.ai_only and getattr(self.engine, "llm", None) is not None:
            # Только ИИ: быстрый перевод не показываем, ждём перевод ИИ для всех абзацев.
            done = self._refine(res, grabber, quiet=True)
            if done is None:
                self._last_thumb = None  # прервали — переведём этот экран заново на следующем шаге
                return 0
            self._last_result = done
            if not done.shown:
                self.on_result(done, "full")
        else:
            self.on_result(res, "full")
            if res.pending:
                self._refine(res, grabber)
        if res.pending:
            if getattr(self.engine, "llm", None) is not None and time.monotonic() - self._llm_saved_at > 120:
                self._llm_saved_at = time.monotonic()
                self.engine.llm.save_cache()
        return 0


def mask_rects(frame, rects) -> None:
    """Закрасить в кадре области (x0, y0, x1, y1) в координатах рабочего стола ровным серым:
    там не найдётся текст, и программа не станет переводить свои же окна."""
    h, w = frame.bgr.shape[:2]
    for x0, y0, x1, y1 in rects or ():
        a, b = max(0, int(x0) - frame.left), max(0, int(y0) - frame.top)
        c, d = min(w, int(x1) - frame.left), min(h, int(y1) - frame.top)
        if c > a and d > b:
            frame.bgr[b:d, a:c] = 128


def _default_grabber():
    from screen_translator.core.capture import Grabber
    return Grabber()
