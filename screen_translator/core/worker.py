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

import numpy as np
from dataclasses import dataclass
from typing import Callable

from screen_translator.core.capture import changed, changed_cells, looks_black, thumbnail
from screen_translator.core.engine import (Engine, Result, plan_crop, shift_blocks, small_gray, stale_blocks,
                                           steady_blocks, box_iou)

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
        # «Только ИИ», а текст меняется быстрее, чем ИИ успевает (субтитры видео, реплики в игре): сколько раз
        # подряд перевод ИИ бросили. С двух — показываем быстрый перевод сразу, ИИ уточняет, когда успевает.
        self._ai_aborts = 0
        self._calm = 0               # шагов подряд без новой картинки (видео встало, ролик кончился)
        self._skip_recall = False    # перевести экран заново через ИИ, а не брать быстрый перевод из памяти
        self._llm_restarts = 0        # перезапусков ИИ за сеанс
        # Сторож экрана (см. _watch_loop): можно ли снимать экран из второго потока (окно перевода
        # исключено из снимков, не игра) и как часто.
        self.can_watch: Callable[[], bool] | None = None
        self.watch_s = 0.3
        self._shown_lock = threading.RLock()  # _last_* меняют основной поток и сторож
        self._screen_changed = False  # сторож увидел новую картинку, пока шло распознавание или ИИ
        self._refine_blocks: list = []  # абзацы, которые сейчас переводит ИИ
        self._retranslate = False     # перевести экран заново, даже если миниатюра не менялась
        self._band_partial = False    # последний кадр распознан только по полосе субтитров
        self._base_thumb = None       # миниатюра кадра, распознанного последним (для частичного распознавания)
        self._base_result = None      # его перевод — до подгонок сторожа (убранные плашки в нём есть)
        self._base_area = None
        self._refine_frame = None     # (миниатюра, серый кадр, область) кадра, который уточняет ИИ
        self._watch_seen = None       # (миниатюра, серый кадр, область) — что видел сторож последним
        # Переводы нескольких последних экранов: подсказка закрылась, меню свернулось — экран стал как был,
        # и его перевод показывается сразу, без нового распознавания.
        self._memory: list[tuple] = []
        # Лупа: (x0, y0, x1, y1) на экране или None. Пока она включена, распознаём только место под ней —
        # кусок в несколько раз меньше экрана, и субтитры видео успевают перевестись, пока они видны.
        self.focus: Callable[[], tuple | None] | None = None
        # Идёт видео (картинка меняется каждый кадр): где оно на экране и полоса субтитров в нём. Пока полоса
        # известна, распознаём только её — строка переводится за доли секунды, а не за время всего кадра.
        self._moving = False
        self._video = None
        self._band = None
        self._band_steps = 0     # шагов по одной полосе подряд (раз в несколько шагов смотрим всё видео)
        self._band_misses = 0    # шагов подряд, когда в полосе не нашлось текста
        self._band_scan = True   # этот шаг распознаёт всё видео, а не полосу
        self._seen: list[tuple] = []  # (рамка экрана, миниатюра, область): что уже распознано и с какой картинки
        # Надписи, которые меняются на экране, а текст тот же («Waiting.» → «Waiting..» → «Waiting...», мигающая
        # подсказка, анимированный фон в игре под текстом): их рамки. Смена картинки под ними не прерывает ИИ —
        # иначе ИИ бросал перевод главного текста каждые полсекунды и не переводил его никогда.
        self._steady_boxes: list[tuple] = []
        self._ocr_last: Result | None = None  # последнее распознанное (даже если не показано: ИИ прервали)
        self._fresh = False  # сменили переводчик, словарь, область: прежние переводы не брать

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
        threading.Thread(target=self._watch_loop, name="screen-watch", daemon=True).start()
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
        if hasattr(llm, "on_status"):
            llm.on_status = self.on_status  # облако само скажет, если пропала связь или не подошёл ключ
        self.engine.llm = llm
        where = "видеокарта" if llm.server.device == "gpu" else "процессор"
        note = getattr(llm, "note", "")
        if note:
            self.on_status("warning", note)
        else:
            self.on_status("ready", getattr(llm, "ready_text", None)
                           or f"ИИ-переводчик готов ({where}: {llm.server.device_name})")
        if llm.server.device == "gpu" and getattr(llm.server, "card", None) is not None:
            threading.Thread(target=self._vram_watch, args=(llm,), name="vram-watch", daemon=True).start()
        self._q.put(("reset", None))
        if self.auto:
            self._q.put(("now", None))

    VRAM_RESERVE_MB = 300  # свободной видеопамяти меньше — игре тесно, ИИ уходит на процессор

    def _vram_watch(self, llm) -> None:
        """ИИ на видеокарте, а игра забирает видеопамять: пока не стало тормозов и сброса драйвера,
        переносим ИИ на процессор и говорим об этом."""
        from screen_translator import gpus
        card = llm.server.card
        low = 0
        while self._running and getattr(self.engine, "llm", None) is llm:
            time.sleep(5)
            try:
                used = gpus.vram_used_mb(card)
            except Exception:  # noqa: BLE001
                used = None
            if used is None:
                continue
            free = card.vram_mb - used
            low = low + 1 if free < self.VRAM_RESERVE_MB else 0
            if low < 2:
                continue
            log.warning("видеопамяти осталось %d МБ из %d — переношу ИИ на процессор", free, card.vram_mb)
            self.on_status("warning", f"Видеопамяти почти не осталось ({max(free, 0)} МБ свободно): игре нужна "
                                      "память, поэтому ИИ переношу на процессор. Перевод ИИ станет медленнее.")
            try:
                new = self.make_llm(self.engine, "off")
            except Exception as e:  # noqa: BLE001
                log.error("ИИ на процессоре не запустился: %s", e)
                new = None
            old = getattr(self.engine, "llm", None)
            self.engine.llm = new
            if old is not None:
                try:
                    old.save_cache()
                except Exception:
                    pass
                old.server.stop()
            if new is not None:
                self.on_status("warning", "ИИ перенесён на процессор: видеопамять нужна игре.")
            return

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
        self._refine_blocks = blocks
        checked = started = time.monotonic()
        shown_early = False

        def show_now() -> None:
            # ИИ медленный (процессор, длинный текст, занятая видеокарта): не держим экран без перевода —
            # показываем быстрый перевод, а ИИ уточняет абзацы на глазах.
            nonlocal quiet, shown_early
            if not quiet or self._screen_changed:
                return
            quiet = False
            part = Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [], holes=list(res.holes))
            if self._refine_frame:
                part = self._settle(part, *self._refine_frame)
            else:
                self._last_result = part
            self.on_result(part, "full")
            shown_early = True

        prefetch = getattr(llm, "prefetch", None)
        if prefetch is not None:
            # Облако: весь экран одним запросом — быстрее, дешевле, и ИИ видит фразы вместе. Дальше абзацы
            # берутся из памяти переводов; если облако не ответило, остаётся быстрый перевод.
            got = self._ask_llm(llm, [blocks[i].text for i in res.pending],
                                on_slow=show_now if quiet else None,
                                slow_at=started + self.ai_wait_s, fn=prefetch)
            if got is _GAVE_UP:
                return None
        for i in res.pending:
            if not self._running or not self._q.empty() or self.engine.llm is not llm:
                return None
            if self._screen_changed:
                return None  # сторож увидел новую картинку — сначала переведём её
            if self.auto and time.monotonic() - checked > self.spec.interval_ms / 1000:
                checked = time.monotonic()
                ref = self._refine_frame if self._refine_frame else (self._last_thumb, self._last_gray)
                fr = self._grab(grabber).bgr
                if self._touches_text(self._live(blocks), res.area, ref[0], thumbnail(fr), ref[1], small_gray(fr),
                                      everything=blocks):
                    return None  # текст на экране сменился — сначала новый кадр
            b = blocks[i]
            try:
                t = self._ask_llm(llm, b.text, on_slow=show_now if quiet else None,
                                  slow_at=started + self.ai_wait_s)
                if t is _GAVE_UP:
                    return None  # картинка сменилась, пока ИИ думал, — сначала переводим новый экран
                self._llm_errors = 0
            except TimeoutError:
                if llm.server.alive():
                    # Видеокарта занята (распознавание, игра), длинный абзац не успел за отведённое время.
                    # Это не сбой: оставляем быстрый перевод абзаца и идём дальше. Перезапуск ИИ здесь только
                    # отнял бы ещё полминуты.
                    log.warning("ИИ не успел перевести абзац (%d знаков) — остаётся быстрый перевод", len(b.text))
                    continue
                log.error("ИИ-переводчик не отвечает")
                self._restart_llm(llm, "не отвечает")
                return Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [], holes=list(res.holes))
            except Exception as e:
                log.error("ИИ-переводчик ответил ошибкой:\n%s", traceback.format_exc())
                self._llm_errors += 1
                if not llm.server.alive() or self._llm_errors >= 2:
                    self._restart_llm(llm, e)
                return Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [], holes=list(res.holes))
            if t and t != b.translation:
                nb = copy.copy(b)
                nb.translation = t
                blocks[i] = nb
                if not quiet:
                    with self._shown_lock:
                        if self._screen_changed:
                            return None  # картинка сменилась, пока ИИ думал: этот перевод уже не к месту
                        res = Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [], holes=list(res.holes))
                        self._last_result = res
                        if self._refine_frame:
                            self._remember(*self._refine_frame, res)
                        self.on_result(res, "refine")
            if quiet and time.monotonic() - started > self.ai_wait_s:
                if self._screen_changed:
                    return None
                show_now()
        final = Result(list(blocks), res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [], holes=list(res.holes))
        if shown_early:
            final.shown = True  # уже показан по частям — второй раз целиком не нужен
        return final

    def _ask_llm(self, llm, text, on_slow=None, slow_at: float = 0.0, fn=None):
        """Один абзац ИИ на слабой видеокарте думает до 30 секунд. Ждём ответ, но бросаем ожидание, как только
        сменилась картинка или пришла команда: быстрый перевод новой подсказки не должен ждать ИИ. Брошенный
        запрос отменяем, чтобы ИИ не занимал видеокарту, пока распознаётся новый экран."""
        box: dict = {}

        def job():
            try:
                box["t"] = (fn or llm.translate)(text)
            except Exception as e:  # noqa: BLE001
                box["e"] = e
        th = threading.Thread(target=job, name="llm-ask", daemon=True)
        th.start()
        while th.is_alive():
            th.join(0.1)
            if th.is_alive() and (self._screen_changed or not self._running or not self._q.empty()):
                cancel = getattr(llm, "cancel", None)
                if cancel is not None:
                    try:
                        cancel()  # иначе брошенный ответ ещё до 30 с занимает видеокарту и тормозит распознавание
                    except Exception:  # noqa: BLE001
                        pass
                return _GAVE_UP
            if on_slow is not None and th.is_alive() and time.monotonic() > slow_at:
                on_slow()  # ответ ещё не готов, а ждать дольше нельзя — показать быстрый перевод
                on_slow = None
        if "e" in box:
            raise box["e"]
        return box.get("t", "")

    def replace_llm(self, make_llm) -> None:
        """Сменить ИИ-переводчик на ходу (выбрали облако, ввели новый ключ), не перезагружая распознавание."""
        def swap(_engine) -> None:
            self._stop_llm()
            self.make_llm = make_llm
            self._llm_restarts = 0
            self._llm_errors = 0
            if make_llm and self._running:
                threading.Thread(target=self._start_llm, name="llm-start", daemon=True).start()
            else:
                self._q.put(("reset", None))
        self.call(swap)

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
            active = self.auto or self._focus_raw() is not None
            timeout = max(0.0, next_tick - time.monotonic()) if active else None
            force = False
            try:
                cmd, arg = self._q.get(timeout=timeout)
            except queue.Empty:
                cmd, arg = "tick", None
            if cmd == "stop":
                return
            if cmd == "auto":
                self._fresh = True
                self._ocr_last = None
                self.auto = arg
                self._seen = []
                self._last_thumb = self._base_thumb = None
                self._memory.clear()
                next_tick = time.monotonic()
                continue
            if cmd == "spec":
                self._fresh = True
                self._ocr_last = None
                self.spec = arg
                self._seen = []
                self._last_thumb = self._base_thumb = None
                self._memory.clear()
                continue
            if cmd == "reset":
                self._fresh = True
                self._ocr_last = None
                self._seen = []
                self._last_thumb = self._base_thumb = None
                self._memory.clear()
                continue
            if cmd == "call":
                self._fresh = True
                self._ocr_last = None
                try:
                    arg(self.engine)
                except Exception:
                    log.error("Ошибка команды:\n%s", traceback.format_exc())
                self._last_thumb = self._base_thumb = None
                self._memory.clear()
                if self.auto:
                    next_tick = time.monotonic()
                continue
            if cmd == "now":
                force = True
            elif not (self.auto or self._focus_raw() is not None):
                continue
            next_tick = time.monotonic() + self.spec.interval_ms / 1000
            try:
                unstable = self._step(grabber, force, unstable)
                if unstable >= 3:  # идёт видео: следующий кадр сразу, субтитр держится секунды
                    next_tick = min(next_tick, time.monotonic() + 0.15)
            except Exception as e:
                log.error("Ошибка в цикле перевода:\n%s", traceback.format_exc())
                self.on_status("error", f"Ошибка при переводе: {e}")
                time.sleep(1.0)

    # --- сторож: пока идёт долгое распознавание или ИИ, следит, не сменилась ли картинка ---
    def _watch_loop(self) -> None:
        """Распознавание целого экрана занимает секунды, ИИ — ещё дольше. Всё это время основной поток
        не смотрит на экран, и плашки старого перевода висели бы поверх всплывающей подсказки, меню
        или прокрученной страницы (в лупе — тоже). Сторож снимает экран и сразу двигает или убирает
        устаревшие плашки, а долгий ИИ прерывает, чтобы новый кадр перевёлся без ожидания."""
        grabber = None
        try:
            while self._running:
                time.sleep(self.watch_s)
                if not (self.busy and self.auto and self.can_watch and self.can_watch()):
                    continue
                if grabber is None:
                    grabber = self._make_grabber() if self._make_grabber else _default_grabber()
                try:
                    frame = self._grab(grabber, hooks=False)
                    self._watch_once(frame)
                except Exception as e:  # сторож — только ускорение, перевод идёт и без него
                    log.debug("сторож экрана: %s", e)
        finally:
            if grabber is not None:
                try:
                    grabber.close()
                except Exception:
                    pass

    def _watch_once(self, frame) -> None:
        thumb = thumbnail(frame.bgr)
        area = (frame.left, frame.top, frame.bgr.shape[1], frame.bgr.shape[0])
        with self._shown_lock:
            res, last_thumb, last_gray = self._last_result, self._last_thumb, self._last_gray
            if area != self._last_area or last_thumb is None:
                return
            if not changed(last_thumb, thumb):
                return
            gray = small_gray(frame.bgr)
            self._watch_seen = (thumb, gray, area)
            self._retranslate = True
            # Мигающий значок, часы, анимация в стороне от текста не должны прерывать ИИ: иначе на живом
            # экране (вкладки браузера, игра) он не успевает перевести ничего. Прерываем, только если
            # сменилась картинка под переводимыми абзацами.
            rb, rf = self._refine_blocks, self._refine_frame
            if self._touches_text(self._live(res.blocks) if res else [], area, last_thumb, thumb, last_gray, gray,
                                  everything=res.blocks if res else None) or (
                    rb and rf and rf[2] == area and self._touches_text(self._live(rb), area, rf[0], thumb, rf[1], gray,
                                                                       everything=rb)):
                self._screen_changed = True
            mem = self._recall(thumb, area)
            if mem is not None:  # экран стал как был (подсказка закрылась) — сразу его перевод
                log.debug("сторож: экран как раньше, перевод из памяти (%d абзацев)", len(mem[3].blocks))
                self._last_thumb, self._last_gray, self._last_result = mem[0], mem[1], mem[3]
                self.on_result(mem[3], "full")
                return
            if not res or not res.blocks:
                self._last_thumb = thumb
                return
            new = self._hold_subs(res, self._follow(res, area, last_thumb, thumb, last_gray, gray))
            self._last_thumb, self._last_gray = thumb, gray
            if new is not None:
                log.debug("сторож: экран сменился, осталось абзацев %d из %d", len(new.blocks), len(res.blocks))
                self._last_result = new
                self.on_result(new, "partial")

    def _live(self, blocks):
        """Абзацы без «мигающих» (см. _steady_boxes)."""
        sb = self._steady_boxes
        if not sb:
            return list(blocks)
        # сдвинутая копия (камера «сдвинулась») — та же надпись
        return [b for b in blocks if not any(box_iou(b.box, s) > 0.5 for s in sb)]

    @staticmethod
    def _touches_text(blocks, area, old_thumb, thumb, old_gray=None, gray=None, everything=None) -> bool:
        """Сменилась картинка под абзацами или почти весь экран (другая страница, прокрутка).
        С серыми кадрами абзац с теми же буквами (субтитр поверх идущего видео) не считается сменившимся.
        everything — все абзацы, если blocks — только их часть (без мигающих надписей): пустой blocks
        тогда не значит «текста на экране нет»."""
        if old_thumb is None or thumb is None or old_thumb.shape != thumb.shape:
            return True
        if not blocks and everything:
            return float(changed_cells(old_thumb, thumb).mean()) > 0.3
        if not blocks:
            return float(changed_cells(old_thumb, thumb).mean()) > 0.3
        if old_gray is None and float(changed_cells(old_thumb, thumb).mean()) > 0.3:
            return True
        return bool(stale_blocks(blocks, area, old_thumb, thumb, old_gray=old_gray, new_gray=gray))

    def _hold_subs(self, res: Result, new: Result | None) -> Result | None:
        """Идёт видео: перевод субтитра держим, пока не готов перевод следующего. Автосубтитры YouTube
        дописываются по слову — под плашкой текст меняется каждые полсекунды, и плашка снималась почти
        сразу после показа: перевод мелькал и его не успевали прочесть. Пропал субтитр совсем — плашку
        уберёт следующее распознавание полосы (через доли секунды)."""
        band = self._band
        if new is None or not self._moving or band is None or new.hidden is None:
            return new
        ids = {id(b) for b in new.blocks}
        # Сдвинутая копия абзаца (камера в игре «сдвинулась») — тот же абзац: держать ещё и старый нельзя,
        # иначе плашки удваивались каждый шаг (2, 4, 8, 16 одинаковых) и прыгали друг по другу.
        texts = {b.text for b in new.blocks}
        held = [b for b in res.blocks if id(b) not in ids and b.text not in texts and b.box[1] >= band[1] - 2 and b.box[3] <= band[3] + 2]
        if not held:
            return new
        blocks = list(new.blocks) + held
        if len(blocks) == len(res.blocks):
            return None
        hb = {tuple(b.box) for b in held}
        return Result(blocks, new.monitor, new.area, new.ocr_ms, new.mt_ms, new.stats, [], holes=list(new.holes),
                      hidden=[h for h in new.hidden if tuple(h) not in hb])

    @staticmethod
    def _follow(res: Result, area, old_thumb, thumb, old_gray, gray) -> Result | None:
        """Подогнать готовый перевод к новой картинке: сдвинуть при прокрутке, иначе убрать плашки,
        под которыми текст сменился. None — менять нечего."""
        sh = None
        if old_gray is not None:
            try:
                sh = shift_blocks(res.blocks, area, old_gray, gray)
            except Exception as e:  # noqa: BLE001
                log.debug("поиск сдвига: %s", e)
        if sh is not None:
            return Result(sh[0], res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, list(res.pending))
        gone = set(stale_blocks(res.blocks, area, old_thumb, thumb, old_gray=old_gray, new_gray=gray))
        if not gone:
            return None
        keep = [b for i, b in enumerate(res.blocks) if i not in gone]
        hidden = list(res.hidden) + [tuple(b.box) for i, b in enumerate(res.blocks) if i in gone]
        # pending — номера абзацев для ИИ; после удаления они бы съехали, ИИ уточнит их на новом кадре
        return Result(keep, res.monitor, res.area, res.ocr_ms, res.mt_ms, res.stats, [], holes=list(res.holes),
                      hidden=hidden)

    def _grab(self, grabber, hooks: bool = True):
        if hooks and self.before_capture:
            self.before_capture()
        try:
            frame = grabber.grab(self.spec.monitor, self.spec.region)
        finally:
            if hooks and self.after_capture:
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
        self._prev_thumb = self._last_thumb  # кадр шага назад: по разнице видно, где идёт видео
        lens = self._focus_box(area)
        need_lens = lens is not None and not self._covered(lens, area, thumb)
        moving = unstable >= 3  # картинка меняется всё время (видео, игра): ждать, пока устоится, бесполезно
        still = area == self._last_area and not changed(self._last_thumb, thumb)
        finish = still and self._band_partial and not need_lens  # видео встало, а распознана была только полоса
        if finish:
            moving = False
        if not force:
            if still and not self._retranslate and not need_lens and not finish:
                self._calm_tick()
                return 0
            # Прокрутка страницы или сдвиг камеры: сразу двигаем готовый перевод вместе с текстом.
            # Экран меняется: сразу убираем плашки, под которыми текст исчез или сменился.
            with self._shown_lock:
                res0 = self._last_result
                if res0 and res0.blocks and area == self._last_area and self._last_thumb is not None \
                        and changed(self._last_thumb, thumb):
                    gray = small_gray(frame.bgr)
                    new = self._hold_subs(res0, self._follow(res0, area, self._last_thumb, thumb, self._last_gray, gray))
                    self._last_thumb, self._last_gray = thumb, gray
                    self._retranslate = True  # миниатюра уже новая, но сам кадр ещё не переведён
                    if new is not None:
                        log.debug("экран сменился, осталось абзацев %d из %d", len(new.blocks), len(res0.blocks))
                        self._last_result = new
                        self.on_result(new, "partial")
            # Ждём, пока картинка устоится (анимация, прокрутка, подсказка, которая всплывает с задержкой
            # после наведения): переснимаем через 350 мс. Иначе секунды распознавания уйдут на кадр без неё.
            if unstable < 3 and not (lens is not None and not need_lens):
                time.sleep(0.35)
                frame2 = self._grab(grabber)
                thumb2 = thumbnail(frame2.bgr)
                if changed(thumb, thumb2):
                    return unstable + 1
                frame, thumb = frame2, thumb2
            if lens is not None and self._covered(lens, area, thumb) and not self._skip_recall:
                # Под лупой всё как было (менялось где-то в стороне), а видно только её — распознавать нечего.
                with self._shown_lock:
                    self._retranslate = False
                self._calm_tick()
                return 3 if moving else 0
        if not force and not need_lens and not self._skip_recall and not finish:
            mem = self._recall(thumb, area)
            if mem is not None:  # этот экран переводили только что — показываем готовое
                log.debug("экран как раньше, перевод из памяти (%d абзацев)", len(mem[3].blocks))
                with self._shown_lock:
                    self._last_thumb, self._last_gray, self._last_area, self._last_result = mem[0], mem[1], area, mem[3]
                    self._base_thumb, self._base_area, self._base_result = mem[0], area, mem[3]
                    self._retranslate = False
                self.on_result(mem[3], "full")
                return 0
        with self._shown_lock:
            self._screen_changed = False
            self._retranslate = False
            self._watch_seen = None
            self._refine_blocks = []
        self._calm = 0
        self._skip_recall = False
        self._moving = moving
        self.busy = True
        try:
            self._process(frame, thumb, area, grabber)
            return 3 if moving else 0
        finally:
            self.busy = False

    def _calm_tick(self) -> None:
        """Видео встало (пауза, конец ролика, обычный экран игры): «только ИИ» снова в силе — переводим
        текущий текст через ИИ, а не оставляем быстрый перевод."""
        if not (self.ai_only and self._ai_aborts >= 2):
            return
        self._calm += 1
        if self._calm >= 2:
            log.debug("текст успокоился: снова перевожу через ИИ")
            self._ai_aborts = self._calm = 0
            with self._shown_lock:
                self._retranslate = True
            self._skip_recall = True

    # --- видео: только полоса субтитров ---
    def _video_plan(self, plan, area, frame, thumb=None):
        """Идёт видео: вместо всего видео (или экрана) распознаём полосу, где были субтитры. Раз в несколько
        шагов и когда полоса пустеет, смотрим всё видео целиком — вдруг текст появился в другом месте."""
        if not self._moving:
            self._video = self._band = None
            self._band_steps = self._band_misses = 0
            self._band_scan = True
            if self._band_partial:
                # Пока шло видео, смотрели только полосу субтитров. Движение кончилось (видео встало или
                # открылась другая страница) — один раз распознаём всё, иначе остальной текст не переведётся.
                self._band_partial = False
                return None
            return plan
        fl, ft = frame.left, frame.top
        w, h = area[2], area[3]
        crops = list(plan[0]) if plan else []
        big = max(crops, key=lambda c: (c[2] - c[0]) * (c[3] - c[1])) if crops else (0, 0, w, h)
        band = self._band
        if band is None or self._band_steps >= 5 or self._video is None:
            # Смотрим всё, что меняется: там видео; полосу ищем по его нижней части.
            vid = self._moving_rect(area, thumb)
            self._video = vid if vid is not None else (big[0] + fl, big[1] + ft, big[2] + fl, big[3] + ft)
            log.debug("видео на экране: %s (по движению: %s)", self._video, vid)
            self._band_steps = 0
            self._band_scan = True
            if vid is None:
                return plan
            # Субтитры ищем только в нижней части видео: распознавать всё видео (или весь экран) на процессоре —
            # 6–15 с, за это время проходило несколько субтитров. Нижняя часть — за 0,5–2 с.
            vh = vid[3] - vid[1]
            band = (vid[0], int(vid[1] + 0.55 * vh), vid[2], vid[3])
        else:
            self._band_steps += 1
            self._band_scan = False
        vid = self._video
        self._band_partial = True
        others = [c for c in crops if c is not big]
        bc = (band[0] - fl, band[1] - ft, band[2] - fl, band[3] - ft)
        final = [bc] + others

        def under(box):  # абзац попадает в распознаваемый кусок — его заменит новый перевод
            return any(box[0] - fl < c[2] and box[2] - fl > c[0] and box[1] - ft < c[3] and box[3] - ft > c[1]
                       for c in final)
        keep = [b for b in (plan[1] if plan else []) if not under(b.box)]
        with self._shown_lock:
            base = self._base_result
            if base is not None and self._base_area == area:
                ids = {id(b) for b in keep}
                # под которыми картинка сменилась (видео сменило план) — убрать, иначе старая надпись висит
                gone = set(stale_blocks(base.blocks, area, self._base_thumb, thumb)) \
                    if thumb is not None and self._base_thumb is not None else set()
                for i, b in enumerate(base.blocks):  # текст на самом видео вне полосы (слайд, надпись) остаётся как был
                    x0, y0, x1, y1 = b.box
                    if i not in gone and id(b) not in ids and vid[0] <= x0 and vid[1] <= y0 and x1 <= vid[2] and y1 <= vid[3] \
                            and not under(b.box):
                        keep.append(b)
        return final, keep, list(plan[2]) if plan else []

    def _moving_rect(self, area, thumb):
        """Рамка видео на экране: самое большое место, которое меняется от кадра к кадру. Сравниваем с тем,
        что видел сторож или прошлый шаг, — это доли секунды назад."""
        import cv2

        old = getattr(self, "_prev_thumb", None)
        if thumb is None or old is None or old.shape != thumb.shape:
            return None
        m = changed_cells(old, thumb).astype(np.uint8)
        if not m.any():
            return None
        m = cv2.dilate(m, np.ones((3, 3), np.uint8))
        n, _, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
        if n < 2:
            return None
        i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        x, y, cw, ch = (int(v) for v in stats[i, :4])
        left, top, w, h = area
        r = (left + x * 10, top + y * 10, left + min(w, (x + cw) * 10), top + min(h, (y + ch) * 10))
        if (r[2] - r[0]) < 200 or (r[3] - r[1]) < 120:
            return None  # мелкая анимация, а не видео
        return r

    def _calm_video_text(self, res) -> None:
        """Идёт видео с субтитрами: надпись на самой картинке вне полосы субтитров (подсказка YouTube,
        значок, мелькнувшая вывеска) показываем, только если она видна второй кадр подряд. Иначе такие
        плашки вспыхивали и гасли поверх видео. Субтитры и всё вне видео — без задержки."""
        v, band = self._video, self._band
        if not self._moving or v is None or band is None:
            self._vid_seen = set()
            return
        seen = getattr(self, "_vid_seen", set())
        now, out = set(), []
        for b in res.blocks:
            x0, y0, x1, y1 = b.box
            inside = v[0] <= x0 and v[1] <= y0 and x1 <= v[2] and y1 <= v[3]
            in_band = y0 >= band[1] - 2 and y1 <= band[3] + 2
            if inside and not in_band:
                now.add(b.text)
                if b.text not in seen:
                    continue
            out.append(b)
        self._vid_seen = now
        # Строка субтитра прокручивается (автосубтитры YouTube уезжают вверх) — на этом кадре полоса не
        # прочиталась. Один такой кадр держим прошлый перевод, иначе плашка гасла и вспыхивала каждую секунду.
        def in_band(b):
            return b.box[1] >= band[1] - 2 and b.box[3] <= band[3] + 2
        if any(in_band(b) for b in out):
            self._sub_miss = 0
        else:
            prev = self._last_result
            held = [b for b in (prev.blocks if prev else []) if in_band(b)]
            if held and getattr(self, "_sub_miss", 0) < 1:
                self._sub_miss = getattr(self, "_sub_miss", 0) + 1
                out += held
            else:
                self._sub_miss = 0
        if len(out) != len(res.blocks) or any(a is not b for a, b in zip(out, res.blocks)):
            res.blocks[:] = out

    def _learn_band(self, res) -> None:
        if not self._moving or self._video is None:
            return
        v = self._video
        vh = v[3] - v[1]
        # только что распознанное (а не оставленное с прошлых кадров) — в нижней части видео
        zone = v if self._band_scan or self._band is None else self._band
        subs = [b for b in res.blocks if v[0] <= b.box[0] and b.box[2] <= v[2] and b.box[3] <= v[3] + 2
                and b.box[1] >= v[1] + 0.55 * vh and zone[1] <= b.box[1] and b.box[3] <= zone[3] + 2]
        # Субтитры — одна-две строки внизу. Если «внизу видео» оказалась половина страницы текста (за видео
        # принят весь экран: страница грузилась, в углу мини-плеер), это не субтитры: иначе «полоса» во весь
        # экран распознавалась по 7–8 с снова и снова.
        if subs and (len(subs) > 3 or max(b.box[3] for b in subs) - min(b.box[1] for b in subs) > 0.3 * vh):
            subs = []
        if subs:
            y0, y1 = min(b.box[1] for b in subs), max(b.box[3] for b in subs)
            pad = max(40, (y1 - y0) * 0.8)
            band = (int(v[0]), int(max(v[1], y0 - pad)), int(v[2]), int(min(v[3], y1 + pad)))
            if band != self._band:
                log.debug("полоса субтитров: %s", band)
            self._band = band
            self._band_misses = 0
        elif not self._band_scan:
            self._band_misses += 1
            if self._band_misses >= 2:
                self._band = None  # субтитров нет — следующим шагом смотрим всё видео
                self._band_misses = 0

    # --- лупа ---
    def _focus_raw(self):
        if self.focus is None:
            return None
        try:
            return self.focus()
        except Exception:  # noqa: BLE001
            return None

    def _focus_box(self, area):
        """Рамка лупы внутри снимаемой области или None (лупа выключена, вне области или почти во весь экран)."""
        f = self._focus_raw()
        if not f:
            return None
        left, top, w, h = area
        x0, y0, x1, y1 = max(left, f[0]), max(top, f[1]), min(left + w, f[2]), min(top + h, f[3])
        if x1 - x0 < 16 or y1 - y0 < 16 or (x1 - x0) * (y1 - y0) > 0.5 * w * h:
            return None
        return int(x0), int(y0), int(x1), int(y1)

    @staticmethod
    def _lens_crop(box, area):
        """Распознаём с запасом вокруг лупы: строка, которую она задела краем, нужна целиком, а при
        небольшом сдвиге мыши распознавать заново не придётся."""
        left, top, w, h = area
        mx, my = (box[2] - box[0]) * 0.1, (box[3] - box[1]) * 0.2
        return (int(max(left, box[0] - mx)), int(max(top, box[1] - my)),
                int(min(left + w, box[2] + mx)), int(min(top + h, box[3] + my)))

    def _covered(self, box, area, thumb) -> bool:
        """Место под лупой уже распознано, и картинка там с тех пор не менялась."""
        left, top = area[0], area[1]
        for r, th, ar in reversed(self._seen):
            if ar != area or th is None or th.shape != thumb.shape:
                continue
            if r[0] <= box[0] and r[1] <= box[1] and r[2] >= box[2] and r[3] >= box[3]:
                mask = changed_cells(th, thumb)
                sub = mask[max(0, (box[1] - top) // 10):(box[3] - top) // 10 + 1,
                           max(0, (box[0] - left) // 10):(box[2] - left) // 10 + 1]
                return not sub.any()
        return False

    def _remember(self, thumb, gray, area, res: Result) -> None:
        with self._shown_lock:
            self._memory = [m for m in self._memory if m[2] != area or changed(m[0], thumb)][-5:]
            self._memory.append((thumb, gray, area, res))

    def _recall(self, thumb, area):
        with self._shown_lock:
            for m in reversed(self._memory):
                if m[2] == area and not changed(m[0], thumb):
                    return m
        return None

    def _settle(self, res: Result, thumb, gray, area) -> Result:
        """Готовый перевод кадра стал виден на экране: запомнить его. Если, пока шло распознавание,
        сторож увидел новую картинку, сразу подогнать перевод к ней (и перевести её следующим шагом)."""
        with self._shown_lock:
            self._base_thumb, self._base_area, self._base_result = thumb, area, res
            seen = self._watch_seen if self._screen_changed else None
            if seen is not None and seen[2] == area:
                new = self._hold_subs(res, self._follow(res, area, thumb, seen[0], gray, seen[1]))
                if new is not None:
                    res = new
                thumb, gray = seen[0], seen[1]
                self._retranslate = True
            else:
                self._remember(thumb, gray, area, res)
            self._last_thumb, self._last_area, self._last_result, self._last_gray = thumb, area, res, gray
            return res

    def _process(self, frame, thumb, area, grabber) -> int:
        dump = os.environ.get("ST_FRAME_DUMP")
        if dump:  # для разбора на живом экране: какой кадр ушёл в распознавание
            try:
                from PIL import Image
                Image.fromarray(frame.bgr[:, :, ::-1]).save(dump)
            except Exception as e:  # noqa: BLE001
                log.debug("кадр не сохранился: %s", e)
        # Сменилось одно место (подсказка, меню, всплывающее окно) — распознаём только его, остальной
        # перевод оставляем: целый экран распознаётся секунды, а кусок — доли секунды.
        plan = None
        with self._shown_lock:
            # Сравниваем с последним распознанным кадром и берём его перевод целиком: плашки, которые
            # сторож убирал (их закрывала подсказка), вернутся, если под ними снова та же картинка.
            base = self._base_result
            if self._base_thumb is not None and self._base_area == area and base is not None:
                try:
                    plan = plan_crop(base.blocks, area, self._base_thumb, thumb, holes=base.holes)
                except Exception as e:  # noqa: BLE001
                    log.debug("частичное распознавание: %s", e)
        lens = self._focus_box(area)
        if lens is not None:
            ex = self._lens_crop(lens, area)
            keep = []
            with self._shown_lock:
                base = self._base_result
                if base is not None and self._base_area == area and self._base_thumb is not None:
                    gone = set(stale_blocks(base.blocks, area, self._base_thumb, thumb))
                    keep = [b for i, b in enumerate(base.blocks) if i not in gone and not (
                        b.box[0] < ex[2] and b.box[2] > ex[0] and b.box[1] < ex[3] and b.box[3] > ex[1])]
            fl, ft = frame.left, frame.top
            plan = ([(ex[0] - fl, ex[1] - ft, ex[2] - fl, ex[3] - ft)], keep, [])
            seen = ex
        else:
            seen = (area[0], area[1], area[0] + area[2], area[1] + area[3])
            plan = self._video_plan(plan, area, frame, thumb)
        self._seen = self._seen[-11:] + [(seen, thumb, area)]
        with self._shown_lock:  # что уже показано: тот же текст, прочитанный чуть иначе, переводить заново не надо
            prev, ids = [], set()
            fresh_start, self._fresh = self._fresh, False
            last_ocr = self._ocr_last
            for r, ar in ((self._base_result, self._base_area), (self._last_result, self._last_area),
                          (last_ocr, last_ocr.area if last_ocr else None)):
                if r is not None and ar == area and not fresh_start:
                    for b in r.blocks:
                        if id(b) not in ids:
                            ids.add(id(b))
                            prev.append(b)
        kept = set()
        if plan is not None:
            crops, keep, holes = plan
            kept = {id(b) for b in keep}
            res = self.engine.process(frame, self.spec.min_score, crops=crops, keep=keep)
            res.holes = holes
            log.debug("распознаны куски %s, оставлено абзацев %d", crops, len(keep))
        else:
            res = self.engine.process(frame, self.spec.min_score)
        if not prev:
            self._steady_boxes = []
        if prev and res.blocks:
            try:
                fresh = [id(b) not in kept for b in res.blocks]  # распознаны сейчас, а не оставлены как были
                same = steady_blocks(res.blocks, prev)
                now = [tuple(b.box) for b in res.blocks]
                # мигает: распознали заново (картинка под ним менялась), а текст тот же
                self._steady_boxes = [bx for bx in self._steady_boxes if bx in now] + [
                    now[i] for i in same if fresh[i] and now[i] not in self._steady_boxes]
                if same:
                    log.debug("тот же текст, что уже показан: оставлен прежний перевод у %d абзацев", len(same))
                    llm = getattr(self.engine, "llm", None)
                    if llm is not None and res.pending:  # прежний перевод уже от ИИ — ждать ИИ незачем
                        done = {i for i in same if llm.cached(res.blocks[i].text) == res.blocks[i].translation}
                        res.pending = [i for i in res.pending if i not in done]
            except Exception as e:  # noqa: BLE001
                log.debug("сверка с показанным: %s", e)
        self._ocr_last = res
        if lens is None:
            self._learn_band(res)
            self._calm_video_text(res)
        gray = small_gray(frame.bgr)
        self._refine_frame = (thumb, gray, area)  # кадр, который сейчас уточняет ИИ
        if time.monotonic() - self._saved_at > 300:  # память переводов — на диск раз в 5 минут
            self._saved_at = time.monotonic()
            self.engine.translator.save_cache()
        log.debug("кадр: OCR %d мс, перевод %d мс, абзацев %d", res.ocr_ms, res.mt_ms, len(res.blocks))
        has_llm = getattr(self.engine, "llm", None) is not None
        fast_first = self.ai_only and self._ai_aborts >= 2
        if res.pending and self.ai_only and has_llm and not self._screen_changed and not fast_first:
            # Только ИИ: быстрый перевод не показываем, ждём перевод ИИ для всех абзацев.
            # На экране пока старый перевод — его и стережёт сторож.
            done = self._refine(res, grabber, quiet=True)
            if done is None:
                with self._shown_lock:
                    self._retranslate = True  # прервали — переведём экран заново на следующем шаге
                if self._screen_changed:
                    self._ai_aborts += 1
                    if self._ai_aborts == 2:
                        log.debug("текст меняется быстрее, чем успевает ИИ: показываю быстрый перевод сразу")
                return 0
            self._ai_aborts = 0
            if not done.shown:
                done = self._settle(done, thumb, gray, area)
                self.on_result(done, "full")
        else:
            res = self._settle(res, thumb, gray, area)
            self.on_result(res, "full")
            # Текст меняется быстрее, чем успевает ИИ (видео): ИИ не запускаем вовсе — он занял бы видеокарту,
            # и распознавание следующей строки шло бы в разы дольше. Встанет картинка — переведём через ИИ.
            if res.pending and not self._screen_changed and not fast_first:
                self._refine(res, grabber)
        if res.pending:
            if getattr(self.engine, "llm", None) is not None and time.monotonic() - self._llm_saved_at > 120:
                self._llm_saved_at = time.monotonic()
                self.engine.llm.save_cache()
        return 0


_GAVE_UP = object()  # ответ ИИ больше не нужен: экран сменился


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
