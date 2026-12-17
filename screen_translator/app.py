"""Точка входа: трей, оверлей, фоновый поток перевода, горячие клавиши, обновления.

    ScreenTranslator.exe                 обычный запуск
    ScreenTranslator.exe --minimized     запуск свёрнутым в трей (автозапуск с Windows)
    ScreenTranslator.exe --selftest КАРТИНКА [--out результат.json]   проверка распознавания и перевода без окон
    ScreenTranslator.exe --smoke 6 --shot окно.png    открыть окна, показать пример, сохранить снимок, выйти
    ScreenTranslator.exe --update-now    проверить, скачать и поставить обновление без вопросов (для проверки)
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from screen_translator import APP_ID, APP_NAME, __version__, config, paths

log = logging.getLogger("screen_translator")


# ---------------------------------------------------------------- журнал
_crash_file = None


def setup_logging(verbose: bool = False) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        fh = logging.handlers.RotatingFileHandler(paths.log_file(), maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError:
        pass
    if sys.stderr:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        root.addHandler(sh)

    # Падение внутри библиотек (распознавание, видеокарта, перехват клавиатуры) Python не ловит —
    # faulthandler пишет, где это случилось, в crash.log рядом с журналом.
    global _crash_file
    try:
        import faulthandler
        paths.data_dir().mkdir(parents=True, exist_ok=True)
        _crash_file = open(paths.data_dir() / "crash.log", "a", encoding="utf-8")
        # Только текущий поток. На Windows faulthandler срабатывает и на безобидные исключения, которые
        # система сама обрабатывает (COM: 0x8001010D при показе уведомления в трее). Обход стеков ВСЕХ потоков
        # в этот момент читает кадры, которые другие потоки как раз меняют, — и сам ронял программу
        # через 2–3 секунды после запуска (как раз когда показывается уведомление).
        faulthandler.enable(_crash_file, all_threads=False)
    except Exception:
        pass

    def hook(t, v, tb):
        log.critical("Необработанная ошибка:\n%s", "".join(traceback.format_exception(t, v, tb)))
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


# ---------------------------------------------------------------- движок
def make_engine(s: config.Settings):
    from screen_translator.core import glossary as G
    from screen_translator.core.engine import Engine

    model = paths.mt_model_dir()
    if model is None:
        raise FileNotFoundError("Модель перевода не найдена. Переустановите программу полным установщиком "
                                f"({APP_ID}-Setup-….exe).")
    files = G.available(paths.builtin_glossaries_dir(), paths.user_glossary_file())
    gl = G.build(files, s.glossaries)
    return Engine(model, gpu=s.gpu, threads=s.cpu_threads, glossary=gl, cache_file=paths.cache_file(),
                  cuda_dirs=[paths.app_root(), paths.cuda_dir()])


def make_llm(s: config.Settings):
    """Фабрика ИИ-переводчика для потока перевода, или None, если ИИ выключен или не скачан."""
    from screen_translator.core import llm as L

    if s.ai and s.ai_engine == "cloud":
        return make_cloud(s)
    if not s.ai or not L.available():
        return None

    def build(engine, gpu: str | None = None):
        server = L.LlmServer(L.server_exe(), L.model_path(), gpu=config.ai_device(s) if gpu is None else gpu,
                             threads=s.cpu_threads)
        note = ""
        try:
            server.start()
        except L.LlmError:
            if server.device != "gpu":
                raise
            # На видеокарте не поднялся (не хватило памяти, драйвер сбросил карту) — тот же ИИ на процессоре.
            log.warning("ИИ не запустился на видеокарте %s — запускаю на процессоре", server.device_name)
            note = f"ИИ не запустился на видеокарте {server.device_name} и работает на процессоре."
            server = L.LlmServer(L.server_exe(), L.model_path(), gpu="off", threads=s.cpu_threads)
            server.start()
        lt = L.LlmTranslator(server, engine.translator.glossary, paths.data_dir() / "ai-cache.json")
        lt.note = note
        return lt
    return build


def make_cloud(s: config.Settings):
    """Фабрика облачного переводчика: тот же вид, что у ИИ на компьютере (см. core/cloud.py)."""
    from screen_translator.core import cloud as C

    provider = s.cloud_provider

    def remember_pin(fp: str) -> None:  # свой сервер: отпечаток сертификата при первом подключении
        s.cloud_server_pin = fp
        try:
            config.save(s)
        except OSError as e:
            log.warning("Отпечаток сертификата сервера не сохранился: %s", e)

    client = C.Client(provider, C.unprotect(s.cloud_keys.get(provider, "")), url=C.provider_url(s, provider),
                      model=s.cloud_models.get(provider, ""),
                      timeout=15 if provider == "server" else 12,
                      pin=s.cloud_server_pin if provider == "server" else "",
                      on_pin=remember_pin if provider == "server" else None)
    usage = C.Usage(paths.data_dir() / "cloud-usage.json")
    # Свой сервер ничего не стоит за знак — месячный лимит к нему не применяем.
    limit = 0 if provider == "server" else s.cloud_limit_k * 1000
    blocked = C.make_blocked(s.cloud_exclude)

    def build(engine, gpu: str | None = None):  # gpu — для вида как у ИИ на компьютере, облаку не нужен
        miss = client.check_config()
        if miss:
            raise RuntimeError(f"Облачный перевод не настроен: {miss}. Откройте настройки → «ИИ-переводчик».")
        return C.CloudTranslator(client, engine.translator.glossary, paths.data_dir() / "cloud-cache.json",
                                 usage=usage, limit_chars=limit, blocked=blocked)
    return build


CLOUD_KEYS = {"ai_engine", "cloud_provider", "cloud_keys", "cloud_url", "cloud_models", "cloud_limit_k",
              "cloud_exclude", "cloud_server_url"}


def selftest(image: str, out: str | None, ai: bool = False) -> int:
    """Распознать и перевести картинку без интерфейса. Код возврата 0 — нашёлся и перевёлся текст."""
    import numpy as np
    from PIL import Image

    from screen_translator.core.capture import Frame, Monitor

    s = config.load()
    t0 = time.perf_counter()
    eng = make_engine(s)
    load_s = time.perf_counter() - t0
    img = np.array(Image.open(image).convert("RGB"))[:, :, ::-1].copy()
    mon = Monitor(1, 0, 0, img.shape[1], img.shape[0])
    res = eng.process(Frame(img, 0, 0, mon), s.min_confidence)
    res2 = eng.process(Frame(img, 0, 0, mon), s.min_confidence)  # второй раз — из кэша
    # Перевод страницы для расширения браузера: ссылки (метки) должны остаться на месте.
    from screen_translator.core.pagetr import PageTranslator
    page_src = [{"text": "Alaska is a <a1>U.S. state</a1> on the northwest extremity of <a2>North America</a2>.<x3/>",
                 "lang": "en"}, {"text": "Demographics", "lang": "en"}]
    page = PageTranslator(eng.translator).translate(page_src)
    ai_report = None
    if ai:
        from screen_translator.core import llm as L
        if not L.available():
            print("ИИ-переводчик не найден (llama-server или модель)", file=sys.stderr)
            return 4
        t1 = time.perf_counter()
        server = L.LlmServer(L.server_exe(), L.model_path(), gpu=config.ai_device(s), threads=s.cpu_threads)
        server.start()
        try:
            lt = L.LlmTranslator(server, eng.translator.glossary)
            start_s = time.perf_counter() - t1
            t2 = time.perf_counter()
            ai_report = {"start_s": round(start_s, 1), "device": server.device_name,
                         "blocks": [{"en": b.text, "ru": lt.translate(b.text)} for b in res.blocks
                                    if b.text and len(b.text.split()) >= 2]}
            ai_report["ms"] = round((time.perf_counter() - t2) * 1000)
            t3 = time.perf_counter()
            ai_report["page"] = PageTranslator(eng.translator, lt).translate(
                page_src[:1] + [{"text": "Limita al este con <a1>Canadá</a1> y al sur con el océano Pacífico.",
                                 "lang": "es"}], quality="ai")
            ai_report["page_ms"] = round((time.perf_counter() - t3) * 1000)
        finally:
            server.stop()
    report = {
        "version": __version__, "load_s": round(load_s, 2), "ocr_device": eng.devices[0], "mt_device": eng.devices[1],
        "ocr_ms": res.ocr_ms, "mt_ms": res.mt_ms, "mt_ms_cached": res2.mt_ms,
        "blocks": [{"en": b.text, "ru": b.translation, "box": [round(v) for v in b.box]} for b in res.blocks],
        "page": page,
        "ai": ai_report,
    }
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if out:
        Path(out).write_text(text, "utf-8")
    else:
        sys.stdout.buffer.write(text.encode("utf-8") + b"\n")
    ok = any(any("а" <= c.lower() <= "я" for c in b["ru"]) for b in report["blocks"])
    return 0 if ok else 2


# ---------------------------------------------------------------- интерфейс
def run_gui(args) -> int:
    from PySide6.QtCore import QObject, Qt, QTimer, Signal
    from PySide6.QtGui import QActionGroup, QGuiApplication, QIcon
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    from screen_translator import updater
    from screen_translator.core import glossary as G
    from screen_translator.core.capture import Monitor
    from screen_translator.core.engine import Result
    from screen_translator.core.layout import Block, Line
    from screen_translator.core.worker import CaptureSpec, Worker
    from screen_translator.ui import theme, winutil
    from screen_translator.ui.help import HelpDialog
    from screen_translator.ui.hotkeys import HotkeyManager, key_title
    from screen_translator.ui.overlay import Overlay
    from screen_translator.ui.region import RegionSelector
    from screen_translator.ui.settings_window import SettingsWindow

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    icon = QIcon(str(paths.package_dir() / "assets" / "icon.png"))
    app.setWindowIcon(icon)

    # Одна копия программы: вторая просит первую показать окно и выходит.
    server_name = f"{APP_ID}-{os.environ.get('USERNAME') or os.environ.get('USER') or 'user'}"
    if not args.smoke:
        sock = QLocalSocket()
        sock.connectToServer(server_name)
        if sock.waitForConnected(300):
            sock.write(b"show")
            sock.flush()
            sock.waitForBytesWritten(300)
            # Работающая копия отвечает «ok». Нет ответа — она как раз закрывается (или зависла): запускаемся
            # сами, иначе запуск сразу после выхода молча ничего не делал.
            if sock.waitForReadyRead(2000) and bytes(sock.readAll().data()).startswith(b"ok"):
                return 0
            log.warning("Прошлая копия программы не отвечает — запускаюсь заново")
            sock.abort()
    mutex = _win_mutex("ScreenTranslatorRunning")  # установщик обновления ждёт, пока он не исчезнет

    class Bridge(QObject):
        result = Signal(object, str)
        status = Signal(str, str)
        hotkey = Signal(str)
        hotkey_error = Signal(str)
        capture_hide = Signal(bool, object)
        call_done = Signal(object, object)
        update = Signal(str, str, int)
        cuda = Signal(str, str, int)
        ai = Signal(str, str, int)

    class SwitchGrabber:
        """Снимок экрана — или кадр изнутри игры, если программа к ней подключена (полноэкранный режим)."""

        def __init__(self, ctl):
            from screen_translator.core.capture import Grabber
            self.ctl = ctl
            self.screen = Grabber()

        def grab(self, monitor_index, region=None):
            link = self.ctl.link
            if link is not None:
                import numpy as np
                try:
                    img = link.grab()
                    if img is None:
                        img = link.last_frame
                except Exception:  # игру только что закрыли
                    img = None
                if img is not None:
                    from screen_translator.core.capture import Frame
                    ox, oy = link.origin
                    h, w = img.shape[:2]
                    left, top = ox, oy
                    if region:
                        mon = self.screen.monitor(monitor_index)
                        x0, y0 = max(0, mon.left + region[0] - ox), max(0, mon.top + region[1] - oy)
                        x1, y1 = min(w, x0 + region[2]), min(h, y0 + region[3])
                        if x1 - x0 >= 8 and y1 - y0 >= 8:
                            img = img[y0:y1, x0:x1]
                            left, top = ox + x0, oy + y0
                    return Frame(np.ascontiguousarray(img), left, top, Monitor(0, ox, oy, w, h), "game")
            return self.screen.grab(monitor_index, region)

        def monitor(self, i):
            return self.screen.monitor(i)

        def close(self):
            self.screen.close()

    class Controller(QObject):
        status_changed = Signal(str, str)
        running_changed = Signal(bool)
        update_state = Signal(str, str, int)
        settings_replaced = Signal()
        cuda_state = Signal(str, str, int)
        ai_state = Signal(str, str, int)

        def __init__(self):
            super().__init__()
            self.settings = config.load()
            self.running = False
            self.last_status: tuple[str, str] | None = None
            self.bridge = Bridge()
            self.bridge.result.connect(self._on_result)
            self.bridge.status.connect(self._on_status)
            self.bridge.hotkey.connect(self._on_hotkey)
            self.bridge.hotkey_error.connect(self._on_hotkey_error)
            self.bridge.capture_hide.connect(self._on_capture_hide)
            self.bridge.call_done.connect(lambda cb, val: cb(val))
            self.bridge.update.connect(self._on_update)
            self.bridge.cuda.connect(self._on_cuda)
            self.bridge.ai.connect(self._on_ai)
            self._ai_busy = False
            self._ai_pct = 0
            self._ai_cancel = None
            self._cuda_busy = False
            self._nvidia = None
            self.glossary_files = G.available(paths.builtin_glossaries_dir(), paths.user_glossary_file())
            self.overlay = Overlay()
            self._apply_overlay_settings()
            self._hidden_for_capture = False
            self._manual_shown = False
            self._holding = self._hold_shown = self._hold_lens = False
            self._manual_timer = QTimer(self)
            self._manual_timer.setSingleShot(True)
            self._manual_timer.timeout.connect(self._manual_hide)
            self.worker: Worker | None = None
            self.window: SettingsWindow | None = None
            self.update_info = None
            self._update_busy = False
            self._tray_hint_shown = False
            self._last_notice = (0.0, "")
            self._own_rects: list = []
            self._own_timer = QTimer(self)
            self._own_timer.timeout.connect(self._update_own_rects)
            self._own_timer.start(200)
            snap = os.environ.get("ST_OVERLAY_SNAPSHOT")
            if snap:
                # Для проверки на живом экране: окно перевода исключено из снимков экрана, поэтому
                # раз в секунду сохраняем его картинку (с прозрачностью) — её накладывают на скриншот.
                def _snapshot():
                    try:
                        img = self.overlay.grab().toImage()
                        if not self.overlay.isVisible():
                            img.fill(0)  # окно скрыто — на скриншоте не должно остаться старого перевода
                        img.save(snap + ".tmp.png")
                        os.replace(snap + ".tmp.png", snap)
                        res = self.overlay.result
                        blocks = [{"en": b.text, "ru": b.translation, "box": [round(v) for v in b.box],
                                   "lines": len(b.lines)} for b in (res.blocks if res else [])]
                        Path(snap + ".json").write_text(json.dumps({"own": self._own_rects, "blocks": blocks},
                                                                   ensure_ascii=False, indent=1), "utf-8")
                    except Exception as e:  # файл как раз читают — пропустим секунду
                        log.debug("снимок окна перевода: %s", e)
                self._snap_timer = QTimer(self)
                self._snap_timer.timeout.connect(_snapshot)
                self._snap_timer.start(int(os.environ.get("ST_SNAPSHOT_MS", "1000")))
            self._fg_last = None
            self._fg_timer = QTimer(self)
            self._fg_timer.timeout.connect(self._log_foreground)
            self._fg_timer.start(1000)
            # «В браузере не переводить автоматически»: следим, не браузер ли впереди
            self._browser_paused = False
            self._br_timer = QTimer(self)
            self._br_timer.timeout.connect(self._check_browser)
            self._br_timer.start(500)
            self.link = None                 # связь с игрой (перевод внутри игры)
            self._injected: dict[int, float] = {}
            self._ingame_timer = QTimer(self)
            self._ingame_timer.timeout.connect(self._ingame_tick)
            self._ingame_timer.start(1000)
            self._build_tray()
            self.hotkeys = HotkeyManager(lambda name: self.bridge.hotkey.emit(name),
                                         lambda msg: self.bridge.hotkey_error.emit(msg))
            self.hotkeys.start()
            self._register_hotkeys()
            self.start_worker()
            self._start_page_server()
            theme.apply(app, self.settings.theme)
            self._upd_timer = QTimer(self)
            self._upd_timer.timeout.connect(lambda: self.check_updates(manual=False))
            self._upd_timer.start(4 * 3600 * 1000)
            QTimer.singleShot(int(os.environ.get("ST_UPDATE_DELAY_MS", "10000")),
                              lambda: self.check_updates(manual=False))
            if paths.is_frozen():
                winutil.set_autostart(self.settings.autostart, _autostart_cmd())

        # ----- поток перевода -----
        def _spec(self) -> CaptureSpec:
            s = self.settings
            return CaptureSpec(monitor=s.monitor, region=s.region if s.area == "region" else None,
                               interval_ms=s.interval_ms, min_score=s.min_confidence)

        def start_worker(self) -> None:
            if self.worker:
                self.worker.stop()
                self.worker.join(timeout=5)
            s = self.settings
            self.worker = Worker(lambda: make_engine(s), self._spec(), make_grabber=lambda: SwitchGrabber(self),
                                 on_result=lambda r, k: self.bridge.result.emit(r, k),
                                 on_status=lambda c, t: self.bridge.status.emit(c, t),
                                 before_capture=self._before_capture, after_capture=self._after_capture,
                                 own_windows=lambda: list(self._own_rects),
                                 make_llm=make_llm(s))
            self.worker.ai_only = s.ai_show == "ai"
            self.worker.focus = lambda: self.overlay.lens_phys if self.overlay.lens_on else None
            # Сторож экрана снимает экран из второго потока: только когда окно перевода не попадает в снимок
            # (иначе пришлось бы прятать его по три раза в секунду) и кадр берётся не из игры.
            self.worker.can_watch = lambda: (getattr(self, "link", None) is None and self.overlay.sink is None
                                             and bool(self.overlay.capture_excluded))
            self.worker.start()
            if self._want_auto():
                self.worker.set_auto(True)

        # ----- расширение браузера -----
        def _start_page_server(self) -> None:
            """Сервер на 127.0.0.1 для расширения «Экранный переводчик: перевод сайтов»."""
            from screen_translator.core.pageserver import PageServer

            self.page_server = PageServer(self._page_status, self._page_translate, __version__)
            try:
                self.page_server.start()
            except Exception:  # noqa: BLE001 — без расширения программа работает как раньше
                log.exception("сервер для расширения браузера")

        def install_extension(self) -> None:
            """Открыть страницу расширений браузера и папку расширения, путь — в буфер обмена."""
            from PySide6.QtWidgets import QMessageBox

            ext = paths.extension_dir()
            QGuiApplication.clipboard().setText(str(ext))
            browser = winutil.default_chromium() if winutil.IS_WIN else None
            if browser:
                exe, page = browser
                try:
                    import subprocess
                    subprocess.Popen([exe, page])
                except OSError as e:
                    log.warning("не открылась страница расширений: %s", e)
                    browser = None
            QMessageBox.information(
                self.window, "Расширение для браузера",
                "Расширение ставится один раз, дальше работает само.\n\n"
                + ("1. В браузере откройте страницу расширений: chrome://extensions (в Edge — edge://extensions, "
                   "в Яндекс Браузере — browser://extensions).\n" if not browser else
                   "1. В браузере открылась страница расширений.\n")
                + "2. Включите «Режим разработчика» (переключатель вверху справа или слева внизу).\n"
                "3. Нажмите «Загрузить распакованное расширение» и выберите папку:\n"
                f"{ext}\n"
                "Путь уже скопирован: вставьте его в строку адреса окна выбора папки (Ctrl+V) и нажмите «Выбор папки».\n"
                "4. Закрепите значок «АЯ» на панели браузера.\n\n"
                "Страницы не на русском будут переводиться сами. Перевести или вернуть оригинал: "
                "Alt+Shift+T, значок «АЯ» или правая кнопка мыши.")

        def _page_status(self) -> dict:
            from screen_translator.core import llm as L

            eng = self.worker.engine if self.worker else None
            llm = getattr(eng, "llm", None)
            return {"ready": eng is not None, "sites_mode": self.settings.sites_mode, "ai": llm is not None,
                    "ai_device": getattr(llm.server, "device_name", "") if llm else "",
                    "ai_loading": bool(self.settings.ai and llm is None and L.available())}

        def _page_translate(self, items: list, quality: str) -> list:
            from screen_translator.core.pagetr import PageTranslator

            if self.settings.sites_mode != "extension":
                raise RuntimeError("в программе выбран перевод сайтов с экрана")
            eng = self.worker.engine if self.worker else None
            if eng is None:
                raise RuntimeError("модели перевода ещё загружаются")
            return PageTranslator(eng.translator, eng.llm).translate(items, quality)

        def _update_own_rects(self) -> None:
            """Где на экране открыты окна самой программы (справка, настройки, меню): их не переводим."""
            rects = []
            for w in app.topLevelWidgets():
                if w is self.overlay or not w.isVisible() or w.isMinimized():
                    continue
                r = winutil.window_rect(int(w.winId())) if winutil.IS_WIN else None
                if r is None:
                    g, k = w.frameGeometry(), w.devicePixelRatioF()
                    r = (int(g.left() * k), int(g.top() * k), int((g.right() + 1) * k), int((g.bottom() + 1) * k))
                    rects.append(r)
                else:
                    # Только видимая часть: окно настроек позади браузера или игры не вырезает дыру
                    # в распознавании (абзацы читались узкой полоской слева) и в переводе.
                    rects += winutil.uncovered_parts(int(w.winId()), r)
            if winutil.IS_WIN:
                try:
                    rects += winutil.taskbar_parts()
                except Exception as e:  # noqa: BLE001
                    log.debug("панель задач: %s", e)
                # Сайты переводит расширение: окна браузеров с экрана не переводим (кроме браузера во весь
                # экран — это видео). Пока расширение не на связи, браузер переводится с экрана, как раньше.
                ps = getattr(self, "page_server", None)
                if self.settings.sites_mode == "extension" and ps is not None and ps.extension_active():
                    try:
                        rects += winutil.browser_windows()
                    except Exception as e:  # noqa: BLE001
                        log.debug("окна браузеров: %s", e)
            wins = winutil.visible_windows() if winutil.IS_WIN else []
            if rects != self._own_rects or wins != self.overlay.windows:
                self.overlay.own_rects = list(rects)
                self.overlay.windows = wins
                if self.overlay.isVisible():
                    self.overlay.update()  # окно сдвинули или открыли настройки — перерисовать по новым рамкам
            self._own_rects = rects

        def _ingame_tick(self) -> None:
            try:
                self._ingame_step()
            except Exception:  # игра закрылась посреди шага и т. п. — не роняем таймер
                log.exception("связь с игрой")
                try:
                    self._set_link(None)
                except Exception:
                    pass

        def _ingame_step(self) -> None:
            """Раз в секунду: подключиться к игре из списка, держать «пульс», заметить, что игра закрылась."""
            from screen_translator import ingame
            link = self.link
            if link is not None:
                if not self.settings.ingame or not ingame.link_alive(link):
                    self._set_link(None)
                    return
                link.beat()
                return
            if not self.settings.ingame or not ingame.supported():
                return
            for pid, exe in ingame.find_processes(self.settings.ingame_games):
                new = ingame.GameLink.open(pid, exe)
                if new is None:
                    if pid in self._injected:
                        continue  # уже пробовали: библиотека не поднялась — не долбим игру
                    self._injected[pid] = time.monotonic()
                    try:
                        ingame.inject(pid)
                    except Exception as e:  # noqa: BLE001
                        log.warning("Не удалось подключиться к %s: %s", exe, e)
                        self.notify(f"Не удалось подключиться к игре {exe}: {e}. Перевод будет обычным окном "
                                    "поверх (виден в режиме «Оконный»).")
                        continue
                    for _ in range(40):
                        time.sleep(0.05)
                        new = ingame.GameLink.open(pid, exe)
                        if new:
                            break
                if new is not None:
                    self._set_link(new)
                    return

        def _set_link(self, link) -> None:
            old = self.link
            self.link = link
            self.overlay.set_sink(link)
            if link is not None:
                link.beat()
                log.info("Перевод рисуется внутри игры %s (pid %d, перехват %d)", link.exe, link.pid,
                         link.get("hook_mode"))
                self.notify(f"Подключился к игре {link.exe}: перевод будет виден и в полноэкранном режиме.",
                            info=True)
                if self.worker:
                    self.worker.reset()
                    if self.running:
                        self.worker.translate_now()
            elif old is not None:
                log.info("Игра %s закрылась или отключена: перевод снова обычным окном", old.exe)
                old.close()
            if self.worker:
                self.worker.reset()

        def _want_auto(self) -> bool:
            return self.running and self.settings.mode == "auto" and not getattr(self, "_browser_paused", False)

        def _check_browser(self) -> None:
            """Сайты лучше переводит сам браузер: если так выбрано, в его окне автоматический перевод стоит,
            а клавиша «Перевести сейчас» и лупа работают как обычно."""
            paused = (not self.settings.browser_auto and winutil.IS_WIN
                      and winutil.foreground_exe() in winutil.BROWSERS)
            if paused == self._browser_paused:
                return
            self._browser_paused = paused
            log.info("браузер впереди: автоматический перевод %s", "на паузе" if paused else "снова работает")
            if self.worker:
                self.worker.set_auto(self._want_auto())
            if paused and not self._manual_shown:
                self.overlay.clear()

        def _log_foreground(self) -> None:
            """Журнал для разбора «перевод пропадает, когда активна игра»: какое окно впереди и выше ли перевод."""
            if not winutil.IS_WIN or not self.overlay.isVisible():
                return
            info = winutil.foreground_info(int(self.overlay.winId()))
            if not info:
                return
            key = (info.get("hwnd"), info.get("topmost"), info.get("overlay_above"))
            if key != self._fg_last:
                self._fg_last = key
                log.info("передний план: %s", info)

        def _before_capture(self) -> None:
            # Если окно перевода нельзя исключить из снимка (старая Windows или выключено в настройках),
            # прячем его на время снимка, иначе программа прочитает свой же перевод.
            if self.overlay.isVisible() and not self.overlay.capture_excluded:
                ev = threading.Event()
                self.bridge.capture_hide.emit(True, ev)
                ev.wait(0.5)
                time.sleep(0.04)  # дать Windows перерисовать экран
                self._hidden_for_capture = True

        def _after_capture(self) -> None:
            if self._hidden_for_capture:
                self._hidden_for_capture = False
                self.bridge.capture_hide.emit(False, None)

        def _on_capture_hide(self, hide: bool, ev) -> None:
            if hide:
                self.overlay.setWindowOpacity(0.0)
                app.processEvents()
                ev.set()
            else:
                self.overlay.setWindowOpacity(1.0)

        def _on_result(self, res: Result, kind: str) -> None:
            if (not self.running or self.settings.mode == "manual") and not self._manual_shown:
                return  # перевод выключен, ручной режим и перевод уже спрятан (клавишу удержания отпустили)
            self.overlay.show_result(res)
            if kind == "full":
                self._set_status("working", f"Перевожу: {len(res.blocks)} надписей "
                                            f"(распознавание {res.ocr_ms} мс, перевод {res.mt_ms} мс)")
                if self._manual_shown and (self.settings.mode == "manual" or not self.running) \
                        and self.settings.manual_hide_s and not self._hold_shown:
                    self._manual_timer.start(self.settings.manual_hide_s * 1000)

        def _on_status(self, code: str, text: str) -> None:
            self._set_status(code, text)
            if code in ("error", "warning"):
                self.notify(text, error=code == "error")
            if code == "ready" and self.worker and self.worker.engine and self.window:
                o, m = self.worker.engine.devices
                self.window.set_devices_text(f"Сейчас: распознавание — {'видеокарта' if o == 'gpu' else 'процессор'}, "
                                             f"перевод — {'видеокарта' if m == 'cuda' else 'процессор'}.")

        def _set_status(self, code: str, text: str) -> None:
            self.last_status = (code, text)
            self.status_changed.emit(code, text)
            self.tray.setToolTip(f"{APP_NAME}\n{text}"[:120])

        def notify(self, text: str, error: bool = False, info: bool = False) -> None:
            now = time.monotonic()
            if self._last_notice[1] == text and now - self._last_notice[0] < 60:
                return
            self._last_notice = (now, text)
            kind = QSystemTrayIcon.Critical if error else QSystemTrayIcon.Information if info else QSystemTrayIcon.Warning
            self.tray.showMessage(APP_NAME, text, kind, 8000)

        # ----- действия -----
        def toggle_running(self) -> None:
            self.set_running(not self.running)

        def set_running(self, on: bool) -> None:
            self.running = on
            if self.worker:
                self.worker.set_auto(on and self.settings.mode == "auto" and not getattr(self, "_browser_paused", False))
            if not on:
                self._manual_shown = False
                self.overlay.clear()
                self.overlay.hide()
                self._set_status("ready", "Перевод выключен")
            else:
                self.overlay.set_user_hidden(False)
                self.act_hide.setChecked(False)
                if self.settings.mode == "manual":
                    self._set_status("ready", f"Ручной режим: нажмите {self.settings.hk_translate}, чтобы перевести экран")
                else:
                    self._set_status("working", "Перевод включён: слежу за экраном")
            self.act_run.setChecked(on)
            self.running_changed.emit(on)

        def translate_now(self) -> None:
            """Перевести экран один раз. Если перевод выключен или режим ручной — перевод показывается,
            пока не нажать клавишу ещё раз (или не истечёт таймер); слежение за экраном не включается."""
            if not self.worker:
                return
            if self.settings.mode == "manual" or not self.running:
                if self._manual_shown and self.overlay.isVisible():
                    self._manual_hide()
                    return
                self._manual_shown = True
                self.overlay.set_user_hidden(False)
            self._set_status("working", "Распознаю и перевожу…")
            self.worker.translate_now()

        def _manual_hide(self) -> None:
            self._manual_shown = False
            self.overlay.clear()
            self.overlay.hide()

        def toggle_hidden(self) -> None:
            hidden = not self.overlay.user_hidden
            self.overlay.set_user_hidden(hidden)
            self.act_hide.setChecked(hidden)

        def toggle_display(self) -> None:
            order = ("over", "subs", "lens")
            self.settings.display = order[(order.index(self.settings.display) + 1) % len(order)]
            self.apply_settings({"display"})
            if self.window:
                self.window.reload_from_settings()

        def select_region(self) -> None:
            mon = self._current_monitor()
            self._region_sel = RegionSelector(mon)
            self._region_sel.selected.connect(self._on_region)
            self._region_sel.cancelled.connect(self._on_region_cancel)
            self.overlay.hide()
            self._region_sel.start()

        def _on_region(self, x: int, y: int, w: int, h: int) -> None:
            self.settings.region = [x, y, w, h]
            self.settings.area = "region"
            self.apply_settings({"region", "area"})
            if self.window:
                self.window.region_changed()
            self.notify(f"Перевожу только выделенную область. Чтобы снова переводить весь экран, нажмите "
                        f"{self.settings.hk_region} и затем Esc (или «Весь экран» в меню).", info=True)
            if self.running and self.settings.mode == "auto":
                self.worker and self.worker.translate_now()
            else:
                self._manual_shown = False
                self.translate_now()

        def _on_region_cancel(self) -> None:
            if self.settings.area == "region":
                self.whole_screen()
                self.notify("Снова перевожу весь экран.", info=True)
            elif self.window:
                self.window.region_changed()
            if self.running or self._manual_shown:
                self.overlay.show()

        def whole_screen(self) -> None:
            self.settings.area = "screen"
            self.apply_settings({"area"})
            if self.window:
                self.window.region_changed()

        def _current_monitor(self) -> Monitor | None:
            try:
                from screen_translator.core.capture import list_monitors
                mons = list_monitors()
                return next((m for m in mons if m.index == self.settings.monitor), mons[0] if mons else None)
            except Exception:
                return None

        def show_demo(self) -> None:
            mon = self._current_monitor() or Monitor(1, 0, 0, 1920, 1080)
            cx, cy = mon.left + mon.width // 2, mon.top + mon.height // 3
            b1 = Block([Line("KITE SHIELD", (cx - 160, cy, cx + 160, cy + 34))], "КАПЛЕВИДНЫЙ ЩИТ", (52, 38, 28), (235, 205, 140))
            b2 = Block([Line("An elongated wooden shield covered in leather that offers good protection.",
                             (cx - 260, cy + 50, cx + 260, cy + 74)),
                        Line("Somewhat bulky to handle in close combat.", (cx - 260, cy + 76, cx + 140, cy + 100))],
                       "Удлинённый деревянный щит, обтянутый кожей, хорошо защищает. "
                       "Немного громоздок в ближнем бою.", (40, 30, 24), (225, 220, 205))
            b3 = Block([Line("Melee Defense + 15", (cx - 160, cy + 120, cx + 60, cy + 144))],
                       "Защита в ближнем бою + 15", (34, 30, 28), (120, 200, 120))
            res = Result([b1, b2, b3], mon, (mon.left, mon.top, mon.width, mon.height))
            self._demo_prev = (self.overlay.result, self.overlay.user_hidden)
            self.overlay.set_user_hidden(False)
            self.overlay.show_result(res)
            self.overlay.show()
            QTimer.singleShot(5000, self._end_demo)

        def _end_demo(self) -> None:
            prev, hidden = getattr(self, "_demo_prev", (None, False))
            self.overlay.show_result(prev if self.running else None)
            if not self.running or not (prev and prev.blocks):
                self.overlay.hide()
            if self.running:
                self.overlay.set_user_hidden(hidden)

        # ----- настройки -----
        def _apply_overlay_settings(self) -> None:
            s, o = self.settings, self.overlay
            o.display, o.font_scale, o.plate_opacity = s.display, s.font_scale, s.plate_opacity
            o.subs_position, o.subs_font_size, o.subs_max_lines = s.subs_position, s.subs_font_size, s.subs_max_lines
            o.subs_short_labels = s.subs_short_labels
            o.lens_cm = s.lens_cm
            o.set_exclude_capture(s.exclude_from_capture)
            o.update()

        def apply_settings(self, keys: set[str]) -> None:
            s = self.settings.normalized()
            try:
                config.save(s)
            except OSError as e:
                self.notify(f"Настройки не сохранились: {e}", error=True)
            self._apply_overlay_settings()
            if keys & {"monitor", "region", "area", "interval_ms", "min_confidence"} and self.worker:
                self.worker.set_spec(self._spec())
                if keys & {"monitor", "region", "area"}:
                    self.overlay.clear()
            if "mode" in keys:
                self._manual_shown = False
                if self.worker:
                    self.worker.set_auto(self._want_auto())
                if self.running:
                    self.set_running(True)
                self.act_mode_auto.setChecked(s.mode == "auto")
                self.act_mode_manual.setChecked(s.mode == "manual")
            if "display" in keys:
                self.act_disp_over.setChecked(s.display == "over")
                self.act_disp_subs.setChecked(s.display == "subs")
                self.act_disp_lens.setChecked(s.display == "lens")
            if any(k.startswith("hk_") for k in keys):
                self._register_hotkeys()
                self._update_tray_labels()
            if "glossaries" in keys:
                self.reload_glossaries()
            if "ingame" in keys and not s.ingame and self.link is not None:
                self._set_link(None)
            if "ai_show" in keys and self.worker:
                self.worker.ai_only = s.ai_show == "ai"
            if keys & {"gpu", "cpu_threads"} or (keys & {"ai", "ai_gpu"} and s.ai_engine == "local"):
                self.start_worker()
            elif keys & (CLOUD_KEYS | {"ai", "ai_gpu"}) and self.worker:
                # ИИ включили/выключили или поменяли облако — распознавание перезагружать незачем
                self.worker.replace_llm(make_llm(s))
            if "profile" in keys:
                self._update_profile_menu()
            if "theme" in keys:
                theme.apply(app, s.theme)
                if self.window:
                    self.window.on_status(*(self.last_status or ("ready", "")))
            if "autostart" in keys and paths.is_frozen():
                if not winutil.set_autostart(s.autostart, _autostart_cmd()):
                    self.notify("Не удалось настроить автозапуск с Windows", error=True)

        def reset_settings(self) -> None:
            keep_first = self.settings.first_run_done
            self.settings = config.Settings(first_run_done=keep_first)
            if self.window:
                self.window.s = self.settings
            self.apply_settings({"mode", "display", "monitor", "area", "region", "interval_ms", "glossaries",
                                 "theme", "hk_translate", "autostart", "gpu"})
            self.settings_replaced.emit()

        def reload_glossaries(self) -> None:
            self.glossary_files = G.available(paths.builtin_glossaries_dir(), paths.user_glossary_file())
            gl = G.build(self.glossary_files, self.settings.glossaries)
            if self.worker:
                def setg(eng):
                    eng.translator.set_glossary(gl)
                    if eng.llm is not None:
                        eng.llm.set_glossary(gl)
                self.worker.call(setg)
            self.overlay.clear()

        # ----- профили -----
        def set_profile(self, name: str) -> None:
            if name == self.settings.profile:
                self._update_profile_menu()
                return
            old = {k: getattr(self.settings, k) for k in config.PROFILE_KEYS}
            config.switch_profile(self.settings, name)
            changed = {k for k in config.PROFILE_KEYS if getattr(self.settings, k) != old[k]} | {"profile"}
            self.apply_settings(changed)
            if self.window:
                self.window.reload_from_settings()
            from screen_translator.core import llm as L
            extra = ""
            if self.settings.ai and not L.available():
                extra = " ИИ-перевод включится, когда вы скачаете модель (Настройки → Перевод)."
            self.notify(f"Профиль «{config.PROFILE_NAMES[name]}».{extra}", info=True)

        def _update_profile_menu(self) -> None:
            for k, a in self.act_profiles.items():
                a.setChecked(k == self.settings.profile)

        # ----- ИИ-перевод -----
        def ai_state_now(self) -> tuple[str, str, int]:
            from screen_translator.core import llm as L
            if self._ai_busy:
                return "downloading", "Скачиваю модель ИИ…", self._ai_pct
            if L.server_exe() is None:
                return "unsupported", "В этой сборке нет ИИ-переводчика.", 0
            if L.model_path() is None:
                return "available", "Модель ИИ не скачана (≈2,5 ГБ).", 0
            return "installed", "Модель ИИ скачана.", 0

        def install_ai(self) -> None:
            from screen_translator.core import llm as L
            if self._ai_busy:
                return
            self._ai_busy = True
            self._ai_cancel = threading.Event()
            self.ai_state.emit("downloading", "Скачиваю модель ИИ…", 0)

            def job():
                try:
                    L.download_model(lambda pct: self.bridge.ai.emit(
                        "downloading", f"Скачиваю модель ИИ… {pct} % (≈2,5 ГБ)", pct), self._ai_cancel)
                except Exception as e:  # noqa: BLE001
                    log.exception("модель ИИ")
                    self.bridge.ai.emit("error", str(e), 0)
                    return
                self.bridge.ai.emit("installed", "Модель ИИ скачана.", 100)
            threading.Thread(target=job, daemon=True, name="ai-download").start()

        def install_ai_file(self, path: str) -> None:
            from screen_translator.core import llm as L
            if self._ai_busy or not path:
                return
            self._ai_busy = True
            self.ai_state.emit("downloading", "Проверяю файл модели…", 0)

            def job():
                try:
                    L.install_model_file(Path(path), lambda pct: self.bridge.ai.emit(
                        "downloading", f"Проверяю и копирую файл модели… {pct} %", pct))
                except Exception as e:  # noqa: BLE001
                    log.exception("файл модели ИИ")
                    self.bridge.ai.emit("error", str(e), 0)
                    return
                self.bridge.ai.emit("installed", "Модель ИИ установлена.", 100)
            threading.Thread(target=job, daemon=True, name="ai-file").start()

        def cancel_ai(self) -> None:
            if self._ai_busy and self._ai_cancel:
                self._ai_cancel.set()

        def _on_ai(self, state: str, text: str, pct: int) -> None:
            self._ai_pct = pct
            if state in ("installed", "error"):
                self._ai_busy = False
            if state == "installed":
                if not self.settings.ai:
                    self.settings.ai = True
                    self.apply_settings({"ai"})
                    if self.window:
                        self.window.reload_from_settings()
                else:
                    self.start_worker()
                self.notify("Модель ИИ скачана: перевод будет уточняться ИИ.", info=True)
            elif state == "error":
                self.notify(text, error=True)
            self.ai_state.emit(state, text, pct)

        def save_user_glossary(self, terms: dict[str, str]) -> None:
            f = next((f for f in self.glossary_files if f.id == "user"), None)
            if f is None:
                f = G.GlossaryFile(id="user", name="Мой словарь", path=paths.user_glossary_file())
            f.terms = terms
            f.save(paths.user_glossary_file())
            self.reload_glossaries()

        def clear_cache(self) -> None:
            if self.worker:
                self.worker.call(lambda eng: eng.translator.clear_cache())
            try:
                paths.cache_file().unlink(missing_ok=True)
            except OSError:
                pass
            self.overlay.clear()
            self._set_status("ready", "Память переводов очищена")

        def test_translate(self, text: str, cb) -> None:
            if not self.worker or not self.worker.is_alive():
                cb("модели не загружены — смотрите сообщение вверху окна")
                return
            self.worker.call(lambda eng: self.bridge.call_done.emit(cb, eng.translator.translate([text])[0]))

        # ----- горячие клавиши -----
        def _register_hotkeys(self) -> None:
            s = self.settings
            self.hotkeys.set({"translate": s.hk_translate, "toggle": s.hk_toggle_auto, "region": s.hk_region,
                              "hide": s.hk_hide, "display": s.hk_display, "hold": s.hk_hold, "lens": s.hk_lens})

        def _on_hotkey(self, name: str) -> None:
            log.debug("клавиша: %s", name)
            if self.window and hasattr(self.window, "on_key_fired"):
                try:
                    self.window.on_key_fired(name)  # проверка клавиши в настройках: «работает»
                except Exception:
                    log.exception("проверка клавиши")
            {"translate": self.translate_now, "toggle": self.toggle_running, "region": self.select_region,
             "hide": self.toggle_hidden, "display": self.toggle_display, "lens": self.toggle_lens,
             "hold": self.hold_start, "hold_up": self.hold_end}.get(name, lambda: None)()

        def toggle_lens(self) -> None:
            self.set_lens(not self.overlay.lens_on)

        def set_lens(self, on: bool) -> None:
            """Лупа у курсора: внутри неё виден перевод. Если перевода ещё нет — переводим экран."""
            if on:
                self.overlay.set_user_hidden(False)
                self.act_hide.setChecked(False)
                if self.worker and not (self.running and self.settings.mode == "auto"):
                    self._manual_timer.stop()
                    self._manual_shown = True
                    self._set_status("working", "Распознаю и перевожу…")
                    self.worker.translate_now()
            self.overlay.set_lens(on)
            if not on:
                self._after_lens()

        def _after_lens(self) -> None:
            # Лупа распознавала только место под собой — без неё переводим весь экран заново.
            if self.worker and self.running and self.settings.mode == "auto":
                self.worker.translate_now()

        def hold_start(self) -> None:
            """Клавиша удержания нажата: перевести экран и показывать перевод, пока её держат."""
            self._holding = True
            if self.settings.display == "lens":  # в режиме «лупа» клавиша удержания показывает лупу
                self._hold_lens = True
                self.set_lens(True)
                return
            if not self.worker:
                return
            if self.running and self.settings.mode == "auto":
                self.overlay.set_user_hidden(False)  # перевод и так идёт — просто показать
                self.act_hide.setChecked(False)
                return
            self._hold_shown = True
            self._manual_timer.stop()
            self._manual_shown = True
            self.overlay.set_user_hidden(False)
            self._set_status("working", "Распознаю и перевожу…")
            self.worker.translate_now()

        def hold_end(self) -> None:
            self._holding = False
            if getattr(self, "_hold_lens", False):
                self._hold_lens = False
                self.overlay.set_lens(False)
                self._after_lens()
                return
            if self._hold_shown:
                self._hold_shown = False
                self._manual_hide()

        def _on_hotkey_error(self, msg: str) -> None:
            self.notify(msg)
            if self.window:
                self.window.on_hotkey_error(msg)

        # ----- трей -----
        def _build_tray(self) -> None:
            self.tray = QSystemTrayIcon(icon)
            m = QMenu()
            self.act_open = m.addAction("Открыть настройки", self.show_window)
            m.addSeparator()
            self.act_run = m.addAction("Перевод включён", self.toggle_running)
            self.act_run.setCheckable(True)
            self.act_now = m.addAction("Перевести сейчас", self.translate_now)
            self.act_hide = m.addAction("Спрятать перевод", self.toggle_hidden)
            self.act_hide.setCheckable(True)
            m.addSeparator()
            prof = m.addMenu("Профиль")
            g0 = QActionGroup(m)
            self.act_profiles = {}
            for key in config.PROFILES:
                a = prof.addAction(config.PROFILE_NAMES[key], lambda k=key: self.set_profile(k))
                a.setCheckable(True)
                g0.addAction(a)
                self.act_profiles[key] = a
            self._update_profile_menu()
            mode = m.addMenu("Режим")
            g = QActionGroup(m)
            self.act_mode_auto = mode.addAction("Автоматически", lambda: self._set_mode("auto"))
            self.act_mode_manual = mode.addAction("По горячей клавише", lambda: self._set_mode("manual"))
            for a in (self.act_mode_auto, self.act_mode_manual):
                a.setCheckable(True)
                g.addAction(a)
            self.act_mode_auto.setChecked(self.settings.mode == "auto")
            self.act_mode_manual.setChecked(self.settings.mode == "manual")
            disp = m.addMenu("Показ")
            g2 = QActionGroup(m)
            self.act_disp_over = disp.addAction("Поверх оригинала", lambda: self._set_display("over"))
            self.act_disp_subs = disp.addAction("Субтитрами", lambda: self._set_display("subs"))
            self.act_disp_lens = disp.addAction("Только в лупе", lambda: self._set_display("lens"))
            for a in (self.act_disp_over, self.act_disp_subs, self.act_disp_lens):
                a.setCheckable(True)
                g2.addAction(a)
            self.act_disp_over.setChecked(self.settings.display == "over")
            self.act_disp_subs.setChecked(self.settings.display == "subs")
            self.act_disp_lens.setChecked(self.settings.display == "lens")
            self.act_lens = m.addAction("Лупа", self.toggle_lens)
            self.act_region = m.addAction("Выбрать область…", self.select_region)
            m.addAction("Весь экран", self.whole_screen)
            m.addSeparator()
            m.addAction("Справка", self.show_help)
            m.addAction("Проверить обновления", lambda: self.check_updates(manual=True))
            m.addSeparator()
            m.addAction("Выход", self.quit)
            self._menu = m
            self.tray.setContextMenu(m)
            self.tray.activated.connect(lambda r: self.show_window() if r in (QSystemTrayIcon.Trigger,
                                                                                QSystemTrayIcon.DoubleClick) else None)
            self.tray.messageClicked.connect(self._on_message_clicked)
            self.tray.setToolTip(APP_NAME)
            self._update_tray_labels()
            self.tray.show()

        def _update_tray_labels(self) -> None:
            s = self.settings
            self.act_run.setText(f"Перевод включён\t{s.hk_toggle_auto}")
            self.act_now.setText(f"Перевести сейчас\t{s.hk_translate}")
            self.act_hide.setText(f"Спрятать перевод\t{s.hk_hide}")
            self.act_region.setText(f"Выбрать область…\t{s.hk_region}")
            self.act_lens.setText(f"Лупа\t{key_title(s.hk_lens)}")

        def _set_mode(self, mode: str) -> None:
            self.settings.mode = mode
            self.apply_settings({"mode"})
            if self.window:
                self.window.reload_from_settings()

        def _set_display(self, d: str) -> None:
            self.settings.display = d
            self.apply_settings({"display"})
            if self.window:
                self.window.reload_from_settings()

        def _on_message_clicked(self) -> None:
            if self.update_info and not self._update_busy:
                self.show_window()
                self.window.tabs.setCurrentIndex(4)
            else:
                self.show_window()

        def notify_hidden_to_tray(self) -> None:
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(APP_NAME, "Программа работает в трее (значок у часов). "
                                                "Выход — правой кнопкой по значку → «Выход».",
                                      QSystemTrayIcon.Information, 5000)

        def show_window(self) -> None:
            if self.window is None:
                self.window = SettingsWindow(self)
                if self.worker and self.worker.engine:
                    o, m_ = self.worker.engine.devices
                    self.window.set_devices_text(
                        f"Сейчас: распознавание — {'видеокарта' if o == 'gpu' else 'процессор'}, "
                        f"перевод — {'видеокарта' if m_ == 'cuda' else 'процессор'}.")
            self.window.refresh_extension()
            self.window.show()
            self.window.setWindowState(self.window.windowState() & ~Qt.WindowMinimized)
            self.window.raise_()
            self.window.activateWindow()

        def show_help(self) -> None:
            # Не модальное окно: пока открыта справка, можно пользоваться и настройками, и меню.
            if getattr(self, "_help", None) is not None and self._help.isVisible():
                self._help.raise_()
                self._help.activateWindow()
                return
            self._help = HelpDialog(self.settings, None)
            self._help.setModal(False)
            self._help.show()

        # ----- обновления -----
        def check_updates(self, manual: bool) -> None:
            if not manual and not self.settings.check_updates:
                return
            if self._update_busy:
                return
            if not paths.is_frozen() and not os.environ.get("ST_UPDATE_URL"):
                if manual:
                    self.update_state.emit("none", "Обновления работают только в установленной программе", 0)
                return
            self._update_busy = True
            self.update_state.emit("checking", "Проверяю обновления…", 0)

            def job():
                try:
                    info = updater.check()
                except updater.UpdateError as e:
                    self.bridge.update.emit("error", str(e) if manual else "", 0)
                    return
                except Exception as e:  # noqa: BLE001
                    log.exception("Проверка обновлений")
                    self.bridge.update.emit("error", f"Не удалось проверить обновления: {e}" if manual else "", 0)
                    return
                self.update_info = info
                if info:
                    self.bridge.update.emit("available", f"Доступна версия {info.version}", 0)
                else:
                    self.bridge.update.emit("none", f"У вас последняя версия ({__version__})" if manual else "", 0)
            threading.Thread(target=job, daemon=True, name="update-check").start()

        def _on_update(self, state: str, text: str, progress: int) -> None:
            if state in ("none", "error", "available"):
                self._update_busy = False
            if state == "available":
                self.tray.showMessage(APP_NAME, f"{text}. Нажмите, чтобы обновить — настройки и словари сохранятся.",
                                      QSystemTrayIcon.Information, 10000)
            elif state == "error" and text:
                self.notify(text, error=True)
            elif state == "ready":
                self._launch_update(Path(text))
                return
            self.update_state.emit(state, text or f"Версия {__version__}", progress)

        def install_update(self, silent_ui: bool = False) -> None:
            info = self.update_info
            if not info or self._update_busy:
                return
            self._update_busy = True
            self.update_state.emit("downloading", f"Скачиваю версию {info.version}…", 0)

            def job():
                try:
                    p = updater.download(info, progress=lambda pct: self.bridge.update.emit(
                        "downloading", f"Скачиваю версию {info.version}… {pct} %", pct))
                except updater.UpdateError as e:
                    self.bridge.update.emit("error", str(e), 0)
                    return
                self.bridge.update.emit("ready", str(p), 100)
            threading.Thread(target=job, daemon=True, name="update-download").start()

        def _launch_update(self, path: Path) -> None:
            self.update_state.emit("installing", "Устанавливаю обновление, программа перезапустится…", 100)
            try:
                updater.launch_installer(path)
            except Exception as e:  # noqa: BLE001
                self._update_busy = False
                self.notify(f"Не удалось запустить установщик: {e}", error=True)
                return
            self.quit()

        # ----- ускорение NVIDIA -----
        def cuda_state_now(self) -> tuple[str, str, int]:
            from screen_translator import cuda_setup
            if sys.platform != "win32":
                return "hidden", "", 0
            if self._cuda_busy:
                return "downloading", "Скачиваю библиотеку NVIDIA…", 0
            if cuda_setup.installed():
                return "installed", "Библиотека NVIDIA установлена: перевод может идти на видеокарте.", 0
            if self._nvidia is None:
                self._nvidia = cuda_setup.nvidia_present()
            if not self._nvidia:
                return "hidden", "", 0
            return "available", "Найдена видеокарта NVIDIA: можно ускорить перевод.", 0

        def install_cuda(self) -> None:
            from screen_translator import cuda_setup
            if self._cuda_busy:
                return
            self._cuda_busy = True
            self.cuda_state.emit("downloading", "Скачиваю библиотеку NVIDIA…", 0)

            def job():
                try:
                    cuda_setup.install(lambda pct: self.bridge.cuda.emit("downloading", f"Скачиваю библиотеку NVIDIA… {pct} %", pct))
                except Exception as e:  # noqa: BLE001
                    log.exception("cuBLAS")
                    self.bridge.cuda.emit("error", str(e), 0)
                    return
                self.bridge.cuda.emit("installed", "Готово. Перезапускаю перевод на видеокарте…", 100)
            threading.Thread(target=job, daemon=True, name="cuda-download").start()

        def _on_cuda(self, state: str, text: str, pct: int) -> None:
            if state in ("installed", "error"):
                self._cuda_busy = False
            if state == "installed":
                self.start_worker()
            elif state == "error":
                self.notify(text, error=True)
            self.cuda_state.emit(state, text, pct)

        # ----- выход -----
        def quit(self) -> None:
            try:
                server.close()  # новый запуск во время выхода не должен «показывать окно» закрывающейся копии
            except Exception:  # noqa: BLE001
                pass
            try:
                if getattr(self, "page_server", None) is not None:
                    self.page_server.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                self.hotkeys.stop()
                if self.worker:
                    self.worker.stop()
                    self.worker.join(timeout=3)
            finally:
                self.tray.hide()
                app.quit()

    ctl = Controller()

    server = QLocalServer()
    QLocalServer.removeServer(server_name)
    server.listen(server_name)

    def on_conn():
        c = server.nextPendingConnection()
        if c:
            def reply():
                c.readAll()
                c.write(b"ok")
                c.flush()
                ctl.show_window()
            c.readyRead.connect(reply)
    server.newConnection.connect(on_conn)

    # Метка «программа работает»: если при запуске она уже есть, прошлый раз программа не закрылась
    # сама (вылет или зависание) — говорим, где искать журнал.
    marker = paths.data_dir() / "running.flag"
    if not args.smoke:
        if marker.exists():
            log.warning("Прошлый запуск завершился аварийно (нет чистого выхода)")
            QTimer.singleShot(3000, lambda: ctl.notify(
                "В прошлый раз программа закрылась с ошибкой. Если это повторяется — пришлите файлы из папки журнала "
                "(«Настройки» → «Программа» → «Открыть журнал»).", info=True))
        try:
            marker.write_text(str(os.getpid()), "utf-8")
        except OSError:
            pass
        app.aboutToQuit.connect(lambda: marker.unlink(missing_ok=True))

    first_run = not ctl.settings.first_run_done
    if not args.minimized or first_run:
        ctl.show_window()
    if first_run:
        ctl.settings.first_run_done = True
        config.save(ctl.settings)
        QTimer.singleShot(400, ctl.show_help)
    if ctl.settings.translate_on_start and not args.smoke:
        ctl.set_running(True)

    if args.update_now:
        ctl.settings.check_updates = True

        def upd_state(state, text, _p):
            log.info("обновление: %s %s", state, text)
            if state == "available":
                ctl.install_update()
            elif state in ("none", "error"):
                log.error("обновление не найдено или ошибка: %s", text)
                app.exit(3)
        ctl.update_state.connect(upd_state)
        QTimer.singleShot(500, lambda: ctl.check_updates(manual=True))

    if args.smoke:
        def shot():
            ctl.show_demo()
            QTimer.singleShot(1200, grab)

        def grab():
            if args.shot:
                try:
                    pix = ctl.window.grab()
                    pix.save(args.shot)
                    scr = QGuiApplication.primaryScreen().grabWindow(0)
                    scr.save(str(Path(args.shot).with_name(Path(args.shot).stem + "-screen.png")))
                except Exception:
                    log.exception("снимок для проверки")
            QTimer.singleShot(int(args.smoke * 1000), ctl.quit)
        QTimer.singleShot(800, shot)

    code = app.exec()
    _ = mutex
    return code


def _autostart_cmd() -> str:
    return f'"{sys.executable}" --minimized'


def _win_mutex(name: str):
    if sys.platform != "win32":
        return None
    import ctypes
    return ctypes.windll.kernel32.CreateMutexW(None, False, name)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=APP_ID, description=APP_NAME)
    ap.add_argument("--minimized", action="store_true", help="запуститься свёрнутым в трей")
    ap.add_argument("--selftest", metavar="IMAGE", help="распознать и перевести картинку без окон")
    ap.add_argument("--out", help="куда сохранить результат --selftest (JSON)")
    ap.add_argument("--ai", action="store_true", help="в --selftest проверить и ИИ-переводчик")
    ap.add_argument("--smoke", type=float, default=0, help="открыть окна, показать пример и выйти через N секунд")
    ap.add_argument("--shot", help="сохранить снимок окна при --smoke")
    ap.add_argument("--update-now", action="store_true", help="проверить и поставить обновление без вопросов")
    ap.add_argument("--version", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    if args.version:
        print(__version__)
        return 0
    setup_logging(args.verbose)
    log.info("%s %s запущен (%s)", APP_NAME, __version__, sys.platform)
    if args.selftest:
        return selftest(args.selftest, args.out, args.ai)
    return run_gui(args)
