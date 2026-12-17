"""Главное окно: включение перевода и все настройки. Всё на русском, у каждого элемента подсказка."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QKeySequenceEdit, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QPushButton, QRadioButton, QScrollArea, QSlider, QSpinBox,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from screen_translator import APP_NAME, __version__, paths
from screen_translator.ui import theme as themes
from screen_translator.ui.hotkeys import key_title

HOTKEYS = [
    ("hk_translate", "Перевести сейчас",
     "В ручном режиме — перевести то, что сейчас на экране (повторное нажатие прячет перевод).\n"
     "В автоматическом — сразу обновить перевод, не дожидаясь следующей проверки."),
    ("hk_toggle_auto", "Включить / выключить перевод", "Запускает или останавливает перевод."),
    ("hk_region", "Выбрать область", "Выделить мышью часть экрана, которую нужно переводить (например, окно диалога)."),
    ("hk_hide", "Спрятать / показать перевод", "Временно убрать перевод с экрана, не выключая программу."),
    ("hk_display", "Сменить вид показа", "Переключить вид перевода по кругу: поверх оригинала → субтитры → только в лупе."),
]


def tip(w, text: str):
    w.setToolTip(text)
    return w


def muted(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setProperty("muted", True)
    lb.setWordWrap(True)
    return lb


class SettingsWindow(QWidget):
    def __init__(self, ctl):
        super().__init__(None)
        self.ctl = ctl
        self.s = ctl.settings
        self._loading = True
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(QIcon(str(paths.package_dir() / "assets" / "icon.png")))
        self.resize(760, 640)
        self.setMinimumSize(620, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        root.addLayout(self._header())
        self.tabs = QTabWidget()
        self.tabs.addTab(self._scroll(self._tab_translate()), "Перевод")
        self.tabs.addTab(self._scroll(self._tab_view()), "Вид")
        self.tabs.addTab(self._scroll(self._tab_hotkeys()), "Горячие клавиши")
        self.tabs.addTab(self._tab_glossary(), "Словари")
        self.tabs.addTab(self._scroll(self._tab_app()), "Программа")
        root.addWidget(self.tabs, 1)
        # Колесо мыши над ползунком, числом или списком не меняет настройку, а прокручивает страницу:
        # иначе, листая настройки, легко случайно сбить значение.
        from PySide6.QtWidgets import QAbstractSpinBox
        for cls in (QSlider, QAbstractSpinBox, QComboBox):
            for wdg in self.findChildren(cls):
                wdg.installEventFilter(self)
                wdg.setFocusPolicy(Qt.StrongFocus)
        self._loading = False
        self.refresh_running(ctl.running)
        ctl.status_changed.connect(self.on_status)
        ctl.running_changed.connect(self.refresh_running)
        ctl.update_state.connect(self.on_update_state)
        ctl.settings_replaced.connect(self.reload_from_settings)
        ctl.cuda_state.connect(self.on_cuda_state)
        if ctl.last_status:
            self.on_status(*ctl.last_status)
        # Привычные клавиши: Ctrl+W / Esc — спрятать окно, F1 — справка, Ctrl+1…5 — вкладки.
        QShortcut(QKeySequence("Ctrl+W"), self, self.close)
        QShortcut(QKeySequence("Esc"), self, self.close)
        QShortcut(QKeySequence("F1"), self, ctl.show_help)
        for i in range(self.tabs.count()):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, lambda i=i: self.tabs.setCurrentIndex(i))

    def eventFilter(self, obj, ev):  # noqa: N802
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QAbstractScrollArea, QApplication
        if ev.type() == QEvent.Wheel:
            p = obj.parentWidget()
            while p is not None and not isinstance(p, QAbstractScrollArea):
                p = p.parentWidget()
            if p is not None:
                QApplication.sendEvent(p.verticalScrollBar(), ev)
            return True
        return super().eventFilter(obj, ev)

    # ---------- общий вид ----------
    def _scroll(self, w: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setWidget(w)
        return sa

    def _header(self) -> QHBoxLayout:
        h = QHBoxLayout()
        col = QVBoxLayout()
        t = QLabel(APP_NAME)
        t.setObjectName("title")
        col.addWidget(t)
        self.status = QLabel("Запускаюсь…")
        self.status.setWordWrap(True)
        self.status.setProperty("muted", True)
        col.addWidget(self.status)
        h.addLayout(col, 1)
        self.theme_btn = tip(QPushButton(), "Переключить светлую / тёмную тему")
        self.theme_btn.setObjectName("flat")
        self.theme_btn.clicked.connect(self._toggle_theme)
        self._update_theme_btn()
        h.addWidget(self.theme_btn)
        hb = tip(QPushButton("Справка"), "Как пользоваться программой")
        hb.clicked.connect(self.ctl.show_help)
        h.addWidget(hb)
        self.run_btn = QPushButton()
        self.run_btn.setObjectName("primary")
        self.run_btn.setMinimumWidth(190)
        self.run_btn.clicked.connect(self.ctl.toggle_running)
        h.addWidget(self.run_btn)
        return h

    def refresh_running(self, on: bool) -> None:
        manual = self.s.mode == "manual"
        if on:
            self.run_btn.setText("⏸  Выключить перевод")
            self.run_btn.setToolTip("Остановить перевод и убрать его с экрана")
        else:
            self.run_btn.setText("▶  Включить перевод")
            self.run_btn.setToolTip("Начать переводить экран" + (" по горячей клавише" if manual else " автоматически"))
        self.run_btn.setProperty("active", on)
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)

    def on_status(self, code: str, text: str) -> None:
        c = themes.colors(self.s.theme)
        color = {"error": c["err"], "warning": c["warn"], "ready": c["ok"], "working": c["ok"]}.get(code, c["muted"])
        self.status.setText(f'<span style="color:{color}">●</span> {text}')

    def _toggle_theme(self) -> None:
        cur = themes.resolve(self.s.theme)
        self.s.theme = "light" if cur == "dark" else "dark"
        if hasattr(self, "theme_combo"):
            self.theme_combo.setCurrentIndex(["system", "dark", "light"].index(self.s.theme))
        self.changed("theme")

    def _update_theme_btn(self) -> None:
        dark = themes.resolve(self.s.theme) == "dark"
        self.theme_btn.setText("☀  Светлая" if dark else "🌙  Тёмная")

    def changed(self, *keys: str) -> None:
        if self._loading:
            return
        self.ctl.apply_settings(set(keys))
        if "theme" in keys:
            self._update_theme_btn()
        if "mode" in keys:
            self.refresh_running(self.ctl.running)

    # ---------- вкладка «Перевод» ----------
    def _tab_translate(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        g = QGroupBox("Профиль")
        gl = QVBoxLayout(g)
        row = QHBoxLayout()
        self.prof_games = tip(QRadioButton("Игры"),
                              "Быстро: программа сама следит за экраном, игровой словарь включён.\n"
                              "Для мощного компьютера с видеокартой.")
        self.prof_reading = tip(QRadioButton("Сайты и программы"),
                                "Перевод по горячей клавише и ИИ-переводчик: медленнее, но качественнее.\n"
                                "Подходит и для слабых компьютеров: пока ИИ думает, виден быстрый перевод.")
        bgp = QButtonGroup(w)
        bgp.addButton(self.prof_games)
        bgp.addButton(self.prof_reading)
        (self.prof_games if self.s.profile == "games" else self.prof_reading).setChecked(True)
        self.prof_games.toggled.connect(lambda on: None if self._loading else self.ctl.set_profile(
            "games" if on else "reading"))
        row.addWidget(self.prof_games)
        row.addWidget(self.prof_reading)
        row.addStretch(1)
        gl.addLayout(row)
        gl.addWidget(muted("Каждый профиль запоминает свои настройки: режим, показ, словари, ИИ. "
                           "Переключать можно и из меню значка в трее."))
        v.addWidget(g)

        g = QGroupBox("ИИ-переводчик")
        gl = QVBoxLayout(g)
        row = QHBoxLayout()
        row.addWidget(QLabel("Какой перевод показывать:"))
        self.ai_check = tip(QComboBox(),
                            "Быстрый — появляется сразу, но переводит дословнее.\n"
                            "ИИ (TranslateGemma от Google) — связнее и естественнее, работает без интернета,\n"
                            "но на 1–2 секунды дольше (на видеокарте; на процессоре — 3–20 секунд).\n"
                            "«Сначала быстрый, потом ИИ» — быстрый перевод сразу, затем его заменяет перевод ИИ.\n"
                            "«Только ИИ» — ждём перевод ИИ и показываем один раз, без подмены на глазах.")
        self.ai_check.addItems(["Только быстрый", "Сначала быстрый, потом ИИ", "Только ИИ (дольше, но лучше)"])
        self.ai_check.setCurrentIndex(self._ai_index())
        self.ai_check.currentIndexChanged.connect(self._on_ai_mode)
        row.addWidget(self.ai_check)
        row.addStretch(1)
        gl.addLayout(row)
        from screen_translator.ui.cloud_box import CloudBox
        self.cloud = CloudBox(self)
        gl.addLayout(self.cloud.engine_row)
        self.ai_local = QWidget()  # всё про ИИ на компьютере: прячется, когда ИИ в облаке
        local = QVBoxLayout(self.ai_local)
        local.setContentsMargins(0, 0, 0, 0)
        gl.addWidget(self.ai_local)
        gl = local
        row = QHBoxLayout()
        row.addWidget(QLabel("ИИ работает на:"))
        self.ai_gpu = tip(QComboBox(), "Видеокарта — быстро, но занимает ≈3 ГБ видеопамяти (игре остаётся меньше).\n"
                                       "Процессор — медленно, зато видеокарта свободна.\n"
                                       "Какая видеокарта — выбирается в «Скорость → Видеокарта».")
        self.ai_gpu.addItems(["Той же видеокарте, что и распознавание", "Процессоре"])
        self.ai_gpu.setCurrentIndex(1 if self.s.ai_gpu == "off" else 0)
        self.ai_gpu.currentIndexChanged.connect(lambda i: self._set("ai_gpu", ["auto", "off"][i]))
        row.addWidget(self.ai_gpu)
        row.addStretch(1)
        gl.addLayout(row)
        # Видеокарта не потянет ИИ (мало видеопамяти, встроенная) — пункт недоступен и сказано почему.
        self.ai_gpu_lbl = muted("")
        self.ai_gpu_lbl.setWordWrap(True)
        gl.addWidget(self.ai_gpu_lbl)
        row = QHBoxLayout()
        self.ai_btn = tip(QPushButton("Скачать модель ИИ (≈2,5 ГБ)"),
                          "Модель скачивается один раз с Hugging Face и проверяется по контрольной сумме.\n"
                          "Если интернет оборвётся, загрузка продолжится с того же места.")
        self.ai_btn.clicked.connect(self.ctl.install_ai)
        self.ai_file_btn = tip(QPushButton("Указать файл модели…"),
                               "Если скачать не получается, скачайте файл translategemma-4b-it.Q4_K_M.gguf\n"
                               "сами (например, с другого компьютера) и укажите его здесь.")
        self.ai_file_btn.clicked.connect(self._pick_ai_file)
        self.ai_lbl = muted("")
        row.addWidget(self.ai_btn)
        row.addWidget(self.ai_file_btn)
        row.addWidget(self.ai_lbl, 1)
        gl.addLayout(row)
        self.ai_bar = QProgressBar()
        self.ai_bar.hide()
        gl.addWidget(self.ai_bar)
        v.addWidget(g)
        v.addWidget(self.cloud.group)
        self.ctl.ai_state.connect(self.on_ai_state)
        self.on_ai_state(*self.ctl.ai_state_now())

        g = QGroupBox("Когда переводить")
        gl = QVBoxLayout(g)
        self.mode_auto = tip(QRadioButton("Автоматически — программа сама следит за экраном"),
                             "Каждые полсекунды–секунду программа смотрит на экран. Если текст изменился — переводит.\n"
                             "Удобно для игр: перевод появляется сам.")
        self.mode_manual = tip(QRadioButton("По горячей клавише — только когда я нажму"),
                               "Перевод появляется только после нажатия горячей клавиши «Перевести сейчас» "
                               f"({self.s.hk_translate}).\nПовторное нажатие прячет перевод. Меньше нагрузка на компьютер.")
        bg = QButtonGroup(w)
        bg.addButton(self.mode_auto)
        bg.addButton(self.mode_manual)
        (self.mode_auto if self.s.mode == "auto" else self.mode_manual).setChecked(True)
        self.mode_auto.toggled.connect(lambda on: self._set("mode", "auto" if on else "manual"))
        gl.addWidget(self.mode_auto)
        gl.addWidget(self.mode_manual)
        self.browser_auto = tip(QCheckBox("Переводить сайты в браузере автоматически"),
                                "Выключите, если сайты переводите встроенным переводчиком браузера (он подставляет\n"
                                "перевод прямо в страницу). Тогда в окне Chrome, Edge, Firefox, Яндекс Браузера и других\n"
                                "программа сама ничего не переводит, но клавиша «Перевести сейчас» и лупа работают.")
        self.browser_auto.setChecked(self.s.browser_auto)
        self.browser_auto.toggled.connect(lambda on: self._set("browser_auto", on))
        gl.addWidget(self.browser_auto)

        row = QHBoxLayout()
        row.addWidget(QLabel("Проверять экран:"))
        self.interval = tip(QSlider(Qt.Horizontal), "Как часто смотреть на экран в автоматическом режиме.\n"
                                                    "Чаще — перевод появляется быстрее, но больше нагрузка.")
        self.interval.setRange(3, 20)  # ×100 мс
        self.interval.setValue(round(self.s.interval_ms / 100))
        self.interval_lbl = QLabel()
        self.interval.valueChanged.connect(self._on_interval)
        self._on_interval(self.interval.value(), save=False)
        row.addWidget(self.interval, 1)
        row.addWidget(self.interval_lbl)
        gl.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("В ручном режиме прятать перевод через"))
        self.hide_s = tip(QSpinBox(), "0 — перевод висит, пока не нажмёте клавишу ещё раз")
        self.hide_s.setRange(0, 120)
        self.hide_s.setSuffix(" с")
        self.hide_s.setSpecialValueText("никогда")
        self.hide_s.setValue(self.s.manual_hide_s)
        self.hide_s.valueChanged.connect(lambda val: self._set("manual_hide_s", int(val)))
        row.addWidget(self.hide_s)
        row.addStretch(1)
        gl.addLayout(row)
        self.on_start = tip(QCheckBox("Включать перевод сразу после запуска программы"),
                            "Не нужно нажимать «Включить перевод» каждый раз")
        self.on_start.setChecked(self.s.translate_on_start)
        self.on_start.toggled.connect(lambda on: self._set("translate_on_start", on))
        gl.addWidget(self.on_start)
        v.addWidget(g)

        g = QGroupBox("Что переводить")
        gl = QVBoxLayout(g)
        self.area_screen = tip(QRadioButton("Весь экран"), "Переводить весь текст на выбранном мониторе")
        self.area_region = tip(QRadioButton("Только выбранную область"),
                               "Переводить только прямоугольник, который вы выделите мышью.\n"
                               "Быстрее и без лишнего: например, только окно диалогов.")
        bg2 = QButtonGroup(w)
        bg2.addButton(self.area_screen)
        bg2.addButton(self.area_region)
        (self.area_region if self.s.area == "region" and self.s.region else self.area_screen).setChecked(True)
        self.area_region.toggled.connect(self._on_area)
        gl.addWidget(self.area_screen)
        row = QHBoxLayout()
        row.addWidget(self.area_region)
        self.region_btn = tip(QPushButton("Выделить область…"),
                              f"Выделите мышью нужную часть экрана. Горячая клавиша: {self.s.hk_region}")
        self.region_btn.clicked.connect(self.ctl.select_region)
        row.addWidget(self.region_btn)
        self.region_lbl = muted("")
        row.addWidget(self.region_lbl, 1)
        gl.addLayout(row)
        self._update_region_lbl()

        row = QHBoxLayout()
        row.addWidget(QLabel("Монитор:"))
        self.monitor = tip(QComboBox(), "На каком мониторе игра")
        self._fill_monitors()
        self.monitor.currentIndexChanged.connect(lambda i: self._set("monitor", self.monitor.itemData(i) or 1))
        row.addWidget(self.monitor)
        row.addStretch(1)
        gl.addLayout(row)
        v.addWidget(g)

        g = QGroupBox("Сайты в браузере")
        gl = QVBoxLayout(g)
        self.sites_ext = tip(QRadioButton("Через расширение браузера: перевод прямо в тексте страницы, как в Chrome"),
                             "Расширение заменяет текст сайта русским: ссылки работают, вёрстка не ломается,\n"
                             "текст можно выделять и копировать. Переводит эта программа, без интернета.\n"
                             "Переводит и с других языков, если включён ИИ-переводчик.\n"
                             "Пока расширение работает, окна браузера с экрана не переводятся\n"
                             "(кроме браузера во весь экран: видео с вшитыми субтитрами).")
        self.sites_screen = tip(QRadioButton("С экрана, как игры и программы"),
                                "Браузер переводится с экрана плашками поверх текста, расширение ничего не делает.")
        bg3 = QButtonGroup(w)
        bg3.addButton(self.sites_ext)
        bg3.addButton(self.sites_screen)
        (self.sites_screen if self.s.sites_mode == "screen" else self.sites_ext).setChecked(True)
        self.sites_ext.toggled.connect(lambda on: self._set("sites_mode", "extension" if on else "screen"))
        gl.addWidget(self.sites_ext)
        gl.addWidget(self.sites_screen)
        row = QHBoxLayout()
        self.ext_btn = tip(QPushButton("Установить расширение…"),
                           "Chrome, Edge, Яндекс Браузер, Opera, Brave и другие браузеры на Chromium")
        self.ext_btn.clicked.connect(self.ctl.install_extension)
        row.addWidget(self.ext_btn)
        self.ext_lbl = muted("")
        row.addWidget(self.ext_lbl, 1)
        gl.addLayout(row)
        self.refresh_extension()
        v.addWidget(g)

        g = QGroupBox("Полноэкранные игры")
        gl = QVBoxLayout(g)
        self.ingame = tip(QCheckBox("Показывать перевод внутри игры (работает и в полноэкранном режиме)"),
                          "Программа подключается к игре из списка и рисует перевод прямо в её кадре —\n"
                          "так же, как оверлеи Steam и Discord. Нужно для игр, поверх которых обычные окна\n"
                          "не видны (Battle Brothers в полноэкранном режиме и «без рамки»).\n"
                          "Не добавляйте сюда сетевые игры с античитом: он может принять это за чит.")
        self.ingame.setChecked(self.s.ingame)
        self.ingame.toggled.connect(lambda on: self._set("ingame", on))
        gl.addWidget(self.ingame)
        row = QHBoxLayout()
        row.addWidget(QLabel("Игры (имя exe):"))
        self.ingame_games = tip(QLineEdit(", ".join(self.s.ingame_games)),
                                "Имена файлов игр через запятую, например: BattleBrothers.exe, Game.exe\n"
                                "Имя видно в Диспетчере задач → Подробности.")
        self.ingame_games.editingFinished.connect(
            lambda: self._set("ingame_games", [x.strip() for x in self.ingame_games.text().split(",") if x.strip()]))
        row.addWidget(self.ingame_games, 1)
        gl.addLayout(row)
        gl.addWidget(muted("Для остальных игр включите режим «Оконный без рамки» (Borderless): в обычном "
                           "полноэкранном режиме окна поверх игры не видны."))
        v.addWidget(g)
        v.addStretch(1)
        return w

    def refresh_extension(self) -> None:
        from screen_translator.core.pageserver import PageServer

        ps = getattr(self.ctl, "page_server", None)
        if not isinstance(ps, PageServer) or not ps.port:
            self.ext_lbl.setText("Связь с расширением не запустилась (порт занят другой программой)")
        elif ps.extension_active(within_s=24 * 3600):
            self.ext_lbl.setText("Расширение на связи")
        else:
            self.ext_lbl.setText("Расширение ещё не подключалось")

    def _fill_monitors(self) -> None:
        self.monitor.blockSignals(True)
        self.monitor.clear()
        try:
            from screen_translator.core.capture import list_monitors
            mons = list_monitors()
        except Exception:
            mons = []
        for m in mons:
            self.monitor.addItem(f"Монитор {m.index}  ({m.width}×{m.height})" + ("  — основной" if m.index == 1 else ""),
                                 m.index)
        if not mons:
            self.monitor.addItem("Монитор 1", 1)
        i = self.monitor.findData(self.s.monitor)
        self.monitor.setCurrentIndex(max(0, i))
        self.monitor.blockSignals(False)

    def _on_interval(self, val: int, save: bool = True) -> None:
        self.interval_lbl.setText(f"каждые {val / 10:.1f} с".replace(".", ","))
        if save:
            self._set("interval_ms", val * 100)

    def _on_area(self, region_on: bool) -> None:
        if region_on and not self.s.region:
            self.ctl.select_region()
            return
        self._set("area", "region" if region_on else "screen")

    def _update_region_lbl(self) -> None:
        r = self.s.region
        self.region_lbl.setText(f"{r[2]}×{r[3]} с точки ({r[0]}, {r[1]})" if r else "область ещё не выбрана")

    # ---------- вкладка «Вид» ----------
    def _tab_view(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Как показывать перевод")
        gl = QVBoxLayout(g)
        self.disp_over = tip(QRadioButton("Поверх оригинала — русский текст на месте английского"),
                             "Каждая надпись закрывается плашкой цвета фона с русским текстом.\n"
                             "Похоже на русскую версию игры.")
        self.disp_subs = tip(QRadioButton("Субтитрами — переводы полосой внизу экрана"),
                             "Оригинал остаётся виден, перевод — отдельной полосой, как субтитры в кино.\n"
                             "Удобно для диалогов и событий.")
        self.disp_lens = tip(QRadioButton("Только в лупе — перевод виден там, куда наведёте лупу"),
                             "Перевод готовится в фоне и не мешает читать оригинал.\n"
                             f"Лупа появляется у курсора по клавише {key_title(self.s.hk_lens)} (или пока зажата клавиша удержания);\n"
                             "внутри неё — русский текст на месте английского.")
        bg = QButtonGroup(w)
        for b, d in ((self.disp_over, "over"), (self.disp_subs, "subs"), (self.disp_lens, "lens")):
            bg.addButton(b)
            b.toggled.connect(lambda on, d=d: on and self._set("display", d))
            gl.addWidget(b)
        self._disp_buttons().setChecked(True)
        demo = tip(QPushButton("Показать пример на экране"), "Нарисовать пример перевода на 5 секунд, чтобы оценить вид")
        demo.clicked.connect(self.ctl.show_demo)
        gl.addWidget(demo, 0, Qt.AlignLeft)
        v.addWidget(g)

        g = QGroupBox("Поверх оригинала")
        f = QFormLayout(g)
        self.font_scale = tip(QSlider(Qt.Horizontal), "Размер русского текста относительно английского")
        self.font_scale.setRange(50, 250)
        self.font_scale.setValue(round(self.s.font_scale * 100))
        self.font_scale_lbl = QLabel()
        self.font_scale.valueChanged.connect(lambda val: (self.font_scale_lbl.setText(f"{val} %"),
                                                          self._set("font_scale", val / 100)))
        self.font_scale_lbl.setText(f"{self.font_scale.value()} %")
        f.addRow("Размер шрифта:", self._pair(self.font_scale, self.font_scale_lbl))
        self.opacity = tip(QSlider(Qt.Horizontal), "Насколько плашка под переводом закрывает оригинал")
        self.opacity.setRange(30, 100)
        self.opacity.setValue(round(self.s.plate_opacity * 100))
        self.opacity_lbl = QLabel()
        self.opacity.valueChanged.connect(lambda val: (self.opacity_lbl.setText(f"{val} %"),
                                                       self._set("plate_opacity", val / 100)))
        self.opacity_lbl.setText(f"{self.opacity.value()} %")
        f.addRow("Непрозрачность плашки:", self._pair(self.opacity, self.opacity_lbl))
        v.addWidget(g)

        g = QGroupBox("Субтитры")
        f = QFormLayout(g)
        self.subs_pos = tip(QComboBox(), "Где на экране показывать полосу субтитров")
        self.subs_pos.addItem("Внизу экрана", "bottom")
        self.subs_pos.addItem("Вверху экрана", "top")
        self.subs_pos.setCurrentIndex(0 if self.s.subs_position == "bottom" else 1)
        self.subs_pos.currentIndexChanged.connect(lambda i: self._set("subs_position", self.subs_pos.itemData(i)))
        f.addRow("Положение:", self.subs_pos)
        self.subs_size = tip(QSpinBox(), "Размер шрифта субтитров в пикселях")
        self.subs_size.setRange(10, 60)
        self.subs_size.setValue(self.s.subs_font_size)
        self.subs_size.valueChanged.connect(lambda val: self._set("subs_font_size", int(val)))
        f.addRow("Размер шрифта:", self.subs_size)
        self.subs_lines = tip(QSpinBox(), "Сколько строк субтитров показывать максимум")
        self.subs_lines.setRange(1, 20)
        self.subs_lines.setValue(self.s.subs_max_lines)
        self.subs_lines.valueChanged.connect(lambda val: self._set("subs_max_lines", int(val)))
        f.addRow("Строк не больше:", self.subs_lines)
        self.subs_short = tip(QCheckBox("Показывать и короткие подписи (кнопки, характеристики)"),
                              "Обычно в субтитрах только фразы и предложения, чтобы не мешал мелкий текст интерфейса")
        self.subs_short.setChecked(self.s.subs_short_labels)
        self.subs_short.toggled.connect(lambda on: self._set("subs_short_labels", on))
        f.addRow(self.subs_short)
        v.addWidget(g)

        g = QGroupBox("Лупа")
        f = QFormLayout(g)
        self.lens_cm = tip(QSpinBox(), "Ширина лупы на экране; высота — вдвое меньше (текст идёт строками вширь)")
        self.lens_cm.setRange(3, 30)
        self.lens_cm.setSuffix(" см")
        self.lens_cm.setValue(round(self.s.lens_cm))
        self.lens_cm.valueChanged.connect(lambda val: self._set("lens_cm", float(val)))
        f.addRow("Ширина лупы:", self.lens_cm)
        v.addWidget(g)

        g = QGroupBox("Дополнительно")
        gl = QVBoxLayout(g)
        self.excl = tip(QCheckBox("Не показывать перевод на скриншотах и в записи экрана"),
                        "Программа сама снимает экран, и свой перевод ей видеть не нужно.\n"
                        "Если выключить, перевод будет попадать в скриншоты и запись (OBS),\n"
                        "но на время каждого снимка будет на мгновение пропадать.")
        self.excl.setChecked(self.s.exclude_from_capture)
        self.excl.toggled.connect(lambda on: self._set("exclude_from_capture", on))
        gl.addWidget(self.excl)
        v.addWidget(g)
        v.addStretch(1)
        return w

    @staticmethod
    def _pair(a, b) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(a, 1)
        b.setMinimumWidth(48)
        h.addWidget(b)
        return w

    # ---------- вкладка «Горячие клавиши» ----------
    def _tab_hotkeys(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Сочетания клавиш (работают и в игре)")
        f = QFormLayout(g)
        self.hk_edits = {}
        for key, label, help_text in HOTKEYS:
            ed = tip(QKeySequenceEdit(QKeySequence(getattr(self.s, key))), help_text + "\n\nЩёлкните и нажмите новое сочетание.")
            if hasattr(ed, "setMaximumSequenceLength"):
                ed.setMaximumSequenceLength(1)
            ed.editingFinished.connect(lambda k=key, e=ed: self._on_hotkey(k, e))
            clr = tip(QPushButton("✕"), "Убрать сочетание")
            clr.setObjectName("flat")
            clr.clicked.connect(lambda _=False, k=key, e=ed: (e.clear(), self._on_hotkey(k, e)))
            f.addRow(label + ":", self._pair(ed, clr))
            self.hk_edits[key] = ed
        from screen_translator.ui.hotkeys import HOLD_KEYS, LENS_KEYS, key_title
        self.key_checks = {}

        def key_row(attr, keys, label, help_text):
            combo = QComboBox()
            items = list(keys)
            if getattr(self.s, attr) not in items:  # своё сочетание из старых настроек
                items.append(getattr(self.s, attr))
            for k in items:
                combo.addItem(key_title(k), k)
            combo.setCurrentIndex(max(0, combo.findData(getattr(self.s, attr))))
            tip(combo, help_text)
            combo.currentIndexChanged.connect(lambda _i, a=attr, c=combo: self._on_single_key(a, c))
            check = tip(muted("нажмите для проверки"), "Нажмите выбранную клавишу: если она работает, здесь появится "
                                                       "«✓ работает». Если ничего не меняется — клавишу заняла другая "
                                                       "программа, выберите другую.")
            check.setMinimumWidth(170)
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(combo, 1)
            h.addWidget(check)
            f.addRow(label, row)
            self.key_checks[attr] = check
            return combo

        self.lens_combo = key_row("hk_lens", LENS_KEYS, "Лупа (нажать — показать, ещё раз — убрать):",
                                  "Лупа у курсора мыши: внутри неё виден перевод, снаружи — оригинал.\n"
                                  "Водите мышью, чтобы перевести нужное место. Клавиша не доходит до игры\n"
                                  "(Caps Lock при этом не включается).")
        self.hold_combo = key_row("hk_hold", HOLD_KEYS, "Перевод, пока клавиша зажата:",
                                  "Зажмите клавишу — экран переведётся, и перевод виден, пока клавиша зажата.\n"
                                  "Отпустили — перевод исчез. Удобно в играх: глянуть перевод и вернуться к игре.\n"
                                  "Клавиша не доходит до игры.")
        v.addWidget(g)
        self.hk_note = muted("")
        v.addWidget(self.hk_note)
        if sys.platform != "win32":
            self.hk_note.setText("Глобальные горячие клавиши работают только в Windows. Здесь используйте меню в трее.")
        reset = tip(QPushButton("Вернуть стандартные"), "Ctrl+Alt+T, Ctrl+Alt+A, Ctrl+Alt+R, Ctrl+Alt+H, Ctrl+Alt+M, "
                                                        "лупа — Caps Lock, удержание — Ё")
        reset.clicked.connect(self._reset_hotkeys)
        v.addWidget(reset, 0, Qt.AlignLeft)
        v.addWidget(muted("Совет: выбирайте сочетания с Ctrl+Alt или Ctrl+Shift — их почти не используют игры."))
        v.addStretch(1)
        return w

    def _on_single_key(self, attr: str, combo: QComboBox) -> None:
        val = combo.currentData()
        other = "hk_hold" if attr == "hk_lens" else "hk_lens"
        if val and val == getattr(self.s, other):
            from screen_translator.ui.hotkeys import key_title
            self.hk_note.setText(f"«{key_title(val)}» уже занята: на одной клавише не могут быть и лупа, и удержание.")
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(getattr(self.s, attr))))
            combo.blockSignals(False)
            return
        self.hk_note.setText("")
        self.key_checks[attr].setText("нажмите для проверки")
        self._set(attr, val)

    def on_key_fired(self, name: str) -> None:
        """Сработала горячая клавиша — показать «работает» рядом с ней (проверка в настройках)."""
        attr = {"lens": "hk_lens", "hold": "hk_hold"}.get(name)
        lb = getattr(self, "key_checks", {}).get(attr)
        if lb is None:
            return
        lb.setText("✓ работает")
        from PySide6.QtCore import QTimer
        t = getattr(self, "_check_timers", {}).get(attr)
        if t is None:
            self._check_timers = getattr(self, "_check_timers", {})
            t = self._check_timers[attr] = QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(lambda l=lb: l.setText("нажмите для проверки"))
        t.start(2500)

    def _on_hotkey(self, key: str, ed: QKeySequenceEdit) -> None:
        seq = ed.keySequence().toString(QKeySequence.PortableText).split(",")[0].strip()
        if seq:
            from screen_translator.ui.hotkeys import parse
            if parse(seq) is None:
                self.hk_note.setText(f"Сочетание «{seq}» не подходит: нужна обычная клавиша (буква, цифра, F1–F12) "
                                     "вместе с Ctrl, Alt или Shift.")
                ed.setKeySequence(QKeySequence(getattr(self.s, key)))
                return
            for other, e in self.hk_edits.items():
                if other != key and getattr(self.s, other) == seq:
                    self.hk_note.setText(f"«{seq}» уже назначено на другое действие.")
                    ed.setKeySequence(QKeySequence(getattr(self.s, key)))
                    return
        self.hk_note.setText("")
        self._set(key, seq)

    def _reset_hotkeys(self) -> None:
        from screen_translator.config import Settings
        d = Settings()
        for key, ed in self.hk_edits.items():
            setattr(self.s, key, getattr(d, key))
            ed.setKeySequence(QKeySequence(getattr(d, key)))
        for attr, combo in (("hk_lens", self.lens_combo), ("hk_hold", self.hold_combo)):
            setattr(self.s, attr, getattr(d, attr))
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(getattr(d, attr))))
            combo.blockSignals(False)
        self.changed(*self.hk_edits.keys(), "hk_hold", "hk_lens")

    def on_hotkey_error(self, text: str) -> None:
        self.hk_note.setText(text)

    # ---------- вкладка «Словари» ----------
    def _tab_glossary(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Словари терминов")
        gl = QVBoxLayout(g)
        gl.addWidget(muted("Словарь подставляет правильный перевод игровых терминов, кнопок и названий "
                           "(Melee Defense → «Защита в ближнем бою»). Свои слова для конкретной игры добавьте в личный словарь."))
        self.gl_checks = {}
        for f in self.ctl.glossary_files:
            if f.id == "user":
                continue
            cb = tip(QCheckBox(f"{f.name}  ({len(f.terms)} терминов)"), f.description or f.name)
            cb.setChecked(self.s.glossaries.get(f.id, True))
            cb.toggled.connect(lambda on, gid=f.id: self._on_glossary(gid, on))
            gl.addWidget(cb)
            self.gl_checks[f.id] = cb
        v.addWidget(g)

        g = QGroupBox("Мой словарь (важнее встроенных)")
        gl = QVBoxLayout(g)
        self.user_table = QTableWidget(0, 2)
        self.user_table.setHorizontalHeaderLabels(["По-английски", "По-русски"])
        self.user_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.user_table.verticalHeader().setVisible(False)
        self.user_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.user_table.setToolTip("Свои термины: английский текст и как его переводить.\n"
                                   "Надпись целиком или термин из 2+ слов внутри фразы заменится вашим переводом.")
        self._load_user_glossary()
        gl.addWidget(self.user_table, 1)
        row = QHBoxLayout()
        add = tip(QPushButton("Добавить"), "Добавить строку")
        add.clicked.connect(self._user_add)
        rm = tip(QPushButton("Удалить"), "Удалить выделенные строки")
        rm.clicked.connect(self._user_remove)
        save = tip(QPushButton("Сохранить"), "Сохранить словарь и сразу применить")
        save.setObjectName("primary")
        save.clicked.connect(self._user_save)
        row.addWidget(add)
        row.addWidget(rm)
        row.addStretch(1)
        row.addWidget(save)
        gl.addLayout(row)
        v.addWidget(g, 1)

        g = QGroupBox("Проверить перевод")
        gl = QHBoxLayout(g)
        self.test_in = tip(QLineEdit(), "Напишите английский текст и нажмите «Перевести» — так видно, как сработает словарь")
        self.test_in.setPlaceholderText("Например: Melee Defense + 15")
        self.test_in.returnPressed.connect(self._test)
        b = QPushButton("Перевести")
        b.clicked.connect(self._test)
        gl.addWidget(self.test_in, 1)
        gl.addWidget(b)
        v.addWidget(g)
        self.test_out = QLabel("")
        self.test_out.setWordWrap(True)
        self.test_out.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.test_out)
        row = QHBoxLayout()
        clear = tip(QPushButton("Очистить память переводов"),
                    "Программа запоминает уже переведённые фразы, чтобы не переводить их снова.\n"
                    "Очистите, если поменяли словарь вручную в файле.")
        clear.clicked.connect(self.ctl.clear_cache)
        row.addWidget(clear)
        openf = tip(QPushButton("Открыть папку словарей"), "Файлы словарей в формате JSON — можно править в блокноте")
        openf.clicked.connect(lambda: _open_folder(paths.data_dir()))
        row.addWidget(openf)
        row.addStretch(1)
        v.addLayout(row)
        return w

    def _on_glossary(self, gid: str, on: bool) -> None:
        self.s.glossaries[gid] = on
        self.changed("glossaries")

    def _load_user_glossary(self) -> None:
        f = next((f for f in self.ctl.glossary_files if f.id == "user"), None)
        items = sorted((f.terms if f else {}).items(), key=lambda kv: kv[0].casefold())
        self.user_table.setRowCount(0)
        for k, val in items:
            r = self.user_table.rowCount()
            self.user_table.insertRow(r)
            self.user_table.setItem(r, 0, QTableWidgetItem(k))
            self.user_table.setItem(r, 1, QTableWidgetItem(val))

    def _user_add(self) -> None:
        r = self.user_table.rowCount()
        self.user_table.insertRow(r)
        self.user_table.setItem(r, 0, QTableWidgetItem(""))
        self.user_table.setItem(r, 1, QTableWidgetItem(""))
        self.user_table.editItem(self.user_table.item(r, 0))

    def _user_remove(self) -> None:
        for r in sorted({i.row() for i in self.user_table.selectedIndexes()}, reverse=True):
            self.user_table.removeRow(r)

    def _user_save(self) -> None:
        terms = {}
        for r in range(self.user_table.rowCount()):
            a, b = self.user_table.item(r, 0), self.user_table.item(r, 1)
            k, val = (a.text().strip() if a else ""), (b.text().strip() if b else "")
            if k and val:
                terms[k] = val
        try:
            self.ctl.save_user_glossary(terms)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Не удалось сохранить словарь: {e}")
            return
        self.test_out.setText(f"Мой словарь сохранён: {len(terms)} терминов.")

    def _test(self) -> None:
        text = self.test_in.text().strip()
        if not text:
            return
        self.test_out.setText("Перевожу…")
        self.ctl.test_translate(text, lambda res: self.test_out.setText(f"→ {res}"))

    # ---------- вкладка «Программа» ----------
    def _tab_app(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Внешний вид")
        f = QFormLayout(g)
        self.theme_combo = tip(QComboBox(), "Тема окна настроек")
        for label, val in (("Как в Windows", "system"), ("Тёмная", "dark"), ("Светлая", "light")):
            self.theme_combo.addItem(label, val)
        self.theme_combo.setCurrentIndex(["system", "dark", "light"].index(self.s.theme))
        self.theme_combo.currentIndexChanged.connect(lambda i: self._set("theme", self.theme_combo.itemData(i)))
        f.addRow("Тема:", self.theme_combo)
        v.addWidget(g)

        g = QGroupBox("Запуск и обновления")
        gl = QVBoxLayout(g)
        self.autostart = tip(QCheckBox("Запускать вместе с Windows"), "Программа будет стартовать свёрнутой в трей")
        self.autostart.setChecked(self.s.autostart)
        self.autostart.toggled.connect(lambda on: self._set("autostart", on))
        gl.addWidget(self.autostart)
        self.upd = tip(QCheckBox("Проверять обновления автоматически"),
                       "Раз в несколько часов программа проверяет, нет ли новой версии, и предлагает обновиться")
        self.upd.setChecked(self.s.check_updates)
        self.upd.toggled.connect(lambda on: self._set("check_updates", on))
        gl.addWidget(self.upd)
        row = QHBoxLayout()
        self.upd_btn = tip(QPushButton("Проверить обновления"), "Проверить новую версию прямо сейчас")
        self.upd_btn.clicked.connect(lambda: self.ctl.check_updates(manual=True))
        row.addWidget(self.upd_btn)
        self.upd_install = tip(QPushButton("Обновить"), "Скачать и установить новую версию. Настройки и словари сохранятся.")
        self.upd_install.setObjectName("primary")
        self.upd_install.hide()
        self.upd_install.clicked.connect(self.ctl.install_update)
        row.addWidget(self.upd_install)
        self.upd_lbl = muted(f"Версия {__version__}")
        row.addWidget(self.upd_lbl, 1)
        gl.addLayout(row)
        self.upd_bar = QProgressBar()
        self.upd_bar.hide()
        gl.addWidget(self.upd_bar)
        v.addWidget(g)

        g = QGroupBox("Скорость")
        f = QFormLayout(g)
        self.gpu = tip(QComboBox(), "На чём считать распознавание и ИИ-перевод. Видеокарта быстрее в несколько раз.\n"
                                    "«Автоматически» — самая мощная видеокарта компьютера (игровая, если есть).\n"
                                    "Быстрый перевод ускоряется только на NVIDIA, на других видеокартах он идёт на процессоре.")
        self._fill_gpu()
        self._ai_gpu_fit()
        self.gpu.currentIndexChanged.connect(lambda i: self._set("gpu", self.gpu.itemData(i)))
        f.addRow("Видеокарта:", self.gpu)
        self.threads = tip(QSpinBox(), "Сколько ядер процессора отдать переводчику.\n"
                                       "«Авто» — половина ядер, чтобы игре хватило остальных.")
        self.threads.setRange(0, os.cpu_count() or 8)
        self.threads.setSpecialValueText("Авто")
        self.threads.setValue(self.s.cpu_threads)
        self.threads.valueChanged.connect(lambda val: self._set("cpu_threads", int(val)))
        f.addRow("Ядер процессора:", self.threads)
        self.conf = tip(QSlider(Qt.Horizontal), "Строки, в которых программа не уверена, что прочитала верно, не переводятся.\n"
                                                "Выше — меньше мусора, ниже — переводится больше мелкого текста.")
        self.conf.setRange(30, 95)
        self.conf.setValue(round(self.s.min_confidence * 100))
        self.conf_lbl = QLabel(f"{self.conf.value()} %")
        self.conf.valueChanged.connect(lambda val: (self.conf_lbl.setText(f"{val} %"),
                                                    self._set("min_confidence", val / 100)))
        f.addRow("Уверенность распознавания:", self._pair(self.conf, self.conf_lbl))
        self.dev_lbl = muted("")
        f.addRow(self.dev_lbl)
        row = QHBoxLayout()
        self.cuda_btn = tip(QPushButton("Скачать ускорение для NVIDIA (≈415 МБ)"),
                            "Перевод на видеокарте NVIDIA в несколько раз быстрее, но для него нужна библиотека\n"
                            "NVIDIA cuBLAS. Её скачают один раз с официального сервера пакетов и проверят.")
        self.cuda_btn.clicked.connect(self.ctl.install_cuda)
        self.cuda_lbl = muted("")
        row.addWidget(self.cuda_btn)
        row.addWidget(self.cuda_lbl, 1)
        f.addRow(row)
        self.cuda_bar = QProgressBar()
        self.cuda_bar.hide()
        f.addRow(self.cuda_bar)
        self.on_cuda_state(*self.ctl.cuda_state_now())
        v.addWidget(g)

        g = QGroupBox("Если что-то не так")
        gl = QHBoxLayout(g)
        lb = tip(QPushButton("Открыть журнал"), "Файл с записями о работе программы — пригодится, чтобы разобраться в ошибке")
        lb.clicked.connect(lambda: _open_folder(paths.log_file().parent))
        gl.addWidget(lb)
        rb = tip(QPushButton("Сбросить настройки"), "Вернуть все настройки как после установки (словари не трогаются)")
        rb.clicked.connect(self._reset_all)
        gl.addWidget(rb)
        gl.addStretch(1)
        v.addWidget(g)
        v.addStretch(1)
        return w

    def _reset_all(self) -> None:
        if QMessageBox.question(self, APP_NAME, "Вернуть все настройки как после установки?") == QMessageBox.Yes:
            self.ctl.reset_settings()

    def on_update_state(self, state: str, text: str, progress: int) -> None:
        self.upd_lbl.setText(text)
        self.upd_bar.setVisible(state == "downloading")
        if state == "downloading":
            self.upd_bar.setValue(progress)
        self.upd_install.setVisible(state == "available")
        self.upd_install.setEnabled(state == "available")
        self.upd_btn.setEnabled(state not in ("checking", "downloading", "installing"))

    def _pick_ai_file(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Файл модели ИИ", "", "Модель (*.gguf)")
        if path:
            self.ctl.install_ai_file(path)

    def on_ai_state(self, state: str, text: str, progress: int = 0) -> None:
        self.ai_btn.setVisible(state in ("available", "error"))
        self.ai_file_btn.setVisible(state in ("available", "error"))
        self.ai_lbl.setText(text)
        self.ai_bar.setVisible(state == "downloading")
        if state == "downloading":
            self.ai_bar.setValue(progress)
        cloud = self.s.ai_engine == "cloud"
        ok = state != "unsupported" or cloud
        self.ai_check.setEnabled(ok)
        self.ai_gpu.setEnabled(ok)
        if hasattr(self, "ai_local"):
            self.ai_local.setVisible(not cloud)

    def sync_ai_mode(self) -> None:
        self.ai_check.blockSignals(True)
        self.ai_check.setCurrentIndex(self._ai_index())
        self.ai_check.blockSignals(False)

    def _ai_index(self) -> int:
        return 0 if not self.s.ai else (1 if self.s.ai_show == "both" else 2)

    def _on_ai_mode(self, i: int) -> None:
        if self._loading:
            return
        self.s.ai = i > 0
        if i > 0:
            self.s.ai_show = "both" if i == 1 else "ai"
        self.changed("ai", "ai_show")

    def on_cuda_state(self, state: str, text: str, progress: int = 0) -> None:
        """state: hidden (нет NVIDIA) / available / downloading / installed / error."""
        self.cuda_btn.setVisible(state in ("available", "error"))
        self.cuda_btn.setEnabled(state in ("available", "error"))
        self.cuda_lbl.setText(text)
        self.cuda_lbl.setVisible(state != "hidden")
        self.cuda_bar.setVisible(state == "downloading")
        if state == "downloading":
            self.cuda_bar.setValue(progress)

    def _ai_gpu_fit(self) -> None:
        """Пункт «ИИ на видеокарте» доступен, только если на выбранной видеокарте хватает видеопамяти."""
        from screen_translator import gpus
        ok, why = gpus.ai_fit(gpus.resolve(self.s.gpu))
        item = self.ai_gpu.model().item(0)
        if item is not None:
            item.setEnabled(ok)
        if not ok and self.ai_gpu.currentIndex() == 0:
            self.ai_gpu.blockSignals(True)
            self.ai_gpu.setCurrentIndex(1)
            self.ai_gpu.blockSignals(False)
        self.ai_gpu_lbl.setText(why if self.s.gpu != "off" else "")
        self.ai_gpu_lbl.setVisible(bool(self.ai_gpu_lbl.text()))

    def _fill_gpu(self) -> None:
        """Список видеокарт этого компьютера: «Автоматически», каждая найденная и «Только процессор»."""
        from screen_translator import gpus
        ads = gpus.list_adapters()
        b = gpus.best(ads)
        cur = gpus.normalize(self.s.gpu)
        self.gpu.blockSignals(True)
        self.gpu.clear()
        self.gpu.addItem(f"Автоматически ({b.name})" if b else "Автоматически", "auto")
        for a in ads:
            self.gpu.addItem(a.label, f"gpu:{a.name}")
        if cur.startswith("gpu:") and self.gpu.findData(cur) < 0:
            self.gpu.addItem(f"{cur[4:]} — не найдена, работает процессор", cur)
        self.gpu.addItem("Только процессор", "off")
        self.gpu.setCurrentIndex(max(0, self.gpu.findData(cur)))
        self.gpu.blockSignals(False)

    def set_devices_text(self, text: str) -> None:
        self.dev_lbl.setText(text)

    # ---------- общее ----------
    def _set(self, key: str, value) -> None:
        if self._loading:
            return
        setattr(self.s, key, value)
        if key == "area":
            self._update_region_lbl()
        if key == "gpu":
            self._ai_gpu_fit()
        self.changed(key)

    def region_changed(self) -> None:
        self._loading = True
        self.area_region.setChecked(self.s.area == "region" and bool(self.s.region))
        self.area_screen.setChecked(not (self.s.area == "region" and self.s.region))
        self._update_region_lbl()
        self._loading = False

    def _disp_buttons(self) -> QRadioButton:
        return {"subs": self.disp_subs, "lens": self.disp_lens}.get(self.s.display, self.disp_over)

    def reload_from_settings(self) -> None:
        """Настройки заменили целиком (сброс) — пересобрать окно проще всего."""
        self.s = self.ctl.settings
        self._loading = True
        (self.mode_auto if self.s.mode == "auto" else self.mode_manual).setChecked(True)
        self.interval.setValue(round(self.s.interval_ms / 100))
        self.hide_s.setValue(self.s.manual_hide_s)
        self.on_start.setChecked(self.s.translate_on_start)
        self._disp_buttons().setChecked(True)
        self.lens_cm.setValue(round(self.s.lens_cm))
        self.font_scale.setValue(round(self.s.font_scale * 100))
        self.opacity.setValue(round(self.s.plate_opacity * 100))
        self.subs_pos.setCurrentIndex(0 if self.s.subs_position == "bottom" else 1)
        self.subs_size.setValue(self.s.subs_font_size)
        self.subs_lines.setValue(self.s.subs_max_lines)
        self.subs_short.setChecked(self.s.subs_short_labels)
        self.excl.setChecked(self.s.exclude_from_capture)
        for key, ed in self.hk_edits.items():
            ed.setKeySequence(QKeySequence(getattr(self.s, key)))
        for gid, cb in self.gl_checks.items():
            cb.setChecked(self.s.glossaries.get(gid, True))
        self.theme_combo.setCurrentIndex(["system", "dark", "light"].index(self.s.theme))
        self.autostart.setChecked(self.s.autostart)
        self.upd.setChecked(self.s.check_updates)
        self._fill_gpu()
        self.threads.setValue(self.s.cpu_threads)
        self.conf.setValue(round(self.s.min_confidence * 100))
        (self.prof_games if self.s.profile == "games" else self.prof_reading).setChecked(True)
        self.ingame.setChecked(self.s.ingame)
        (self.sites_screen if self.s.sites_mode == "screen" else self.sites_ext).setChecked(True)
        self.browser_auto.setChecked(self.s.browser_auto)
        self.ingame_games.setText(", ".join(self.s.ingame_games))
        self.ai_check.setCurrentIndex(self._ai_index())
        self.ai_gpu.setCurrentIndex(1 if self.s.ai_gpu == "off" else 0)
        self._ai_gpu_fit()
        self.cloud.reload()
        self.on_ai_state(*self.ctl.ai_state_now())
        (self.area_region if self.s.area == "region" and self.s.region else self.area_screen).setChecked(True)
        i = self.monitor.findData(self.s.monitor)
        self.monitor.setCurrentIndex(max(0, i))
        self._loading = False
        self.region_changed()
        self._update_theme_btn()
        self.refresh_running(self.ctl.running)

    def closeEvent(self, e):  # noqa: N802
        # Закрытие окна не выключает программу — она остаётся в трее.
        e.ignore()
        self.hide()
        self.ctl.notify_hidden_to_tray()


def _open_folder(p) -> None:
    p = str(p)
    if sys.platform == "win32":
        os.startfile(p)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(p))

