"""Блок настроек «Облако»: где работает ИИ, сервис, ключ, проверка, лимит, исключения. Всё с подсказками."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from screen_translator import APP_NAME, paths

ENGINES = [("local", "На этом компьютере (без интернета)"), ("cloud", "В облаке (через интернет, быстрее)")]

PRIVACY = ("В облачном режиме текст, распознанный на экране, отправляется выбранному сервису перевода "
           "(Яндекс, Google, OpenAI или другому). Снимки экрана не отправляются — только текст.\n\n"
           "Не включайте облако, если на экране может быть личная переписка, пароли или банковские данные. "
           "Программы из списка исключений (менеджеры паролей, мессенджеры) переводятся только на компьютере.\n\n"
           "Что сервис делает с текстом, решает сервис: платные API Google, OpenAI и Anthropic по своим условиям "
           "не обучаются на ваших данных, бесплатный уровень Gemini — может. Программа сама нигде не хранит текст, "
           "кроме памяти переводов на этом компьютере.\n\nВключить облачный перевод?")


def _tip(w, text: str):
    w.setToolTip(text)
    return w


def _muted(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setProperty("muted", True)
    lb.setWordWrap(True)
    return lb


class _Bridge(QObject):
    checked = Signal(bool, str)


class CloudBox(QWidget):
    """engine_row — строка «Где работает ИИ» (кладётся в группу ИИ), group — группа «Облако»."""

    def __init__(self, win):
        super().__init__(win)
        self.win, self.ctl, self.s = win, win.ctl, win.s
        self._bridge = _Bridge()
        self._bridge.checked.connect(self._on_checked)
        from screen_translator.core import cloud as C
        self.C = C

        self.engine_row = QHBoxLayout()
        self.engine_row.addWidget(QLabel("Где работает ИИ:"))
        self.engine = _tip(QComboBox(),
                           "На этом компьютере — без интернета, но нужна видеокарта (≈3 ГБ видеопамяти) или время\n"
                           "процессора. В облаке — перевод делает сервис по интернету за 0,5–1,5 с, компьютер\n"
                           "не нагружается. Нужен ключ сервиса. Без интернета программа сама переводит на компьютере.")
        self.engine.addItems([t for _, t in ENGINES])
        self.engine.setCurrentIndex([k for k, _ in ENGINES].index(self.s.ai_engine))
        self.engine.currentIndexChanged.connect(self._on_engine)
        self.engine_row.addWidget(self.engine)
        self.engine_row.addStretch(1)

        g = self.group = QGroupBox("Облако")
        v = QVBoxLayout(g)
        row = QHBoxLayout()
        row.addWidget(QLabel("Сервис:"))
        self.provider = _tip(QComboBox(),
                             "Яндекс Переводчик — работает из России без VPN, оплата российской картой.\n"
                             "Gemini и OpenAI — ИИ: дешевле и лучше понимают игры и интерфейсы, но из России нужен VPN.\n"
                             "«Другой сервис» — любой сервис с API как у OpenAI (OpenRouter, российские посредники).\n"
                             "«Свой сервер» — сервер перевода на HOSTKEY: TranslateGemma или Opus-MT на его процессоре.")
        self._ids = list(C.PROVIDERS)
        self.provider.addItems([C.PROVIDERS[i].title for i in self._ids])
        self.provider.setCurrentIndex(self._ids.index(self.s.cloud_provider))
        self.provider.currentIndexChanged.connect(self._on_provider)
        row.addWidget(self.provider, 1)
        self.help_btn = _tip(QPushButton("Где взять ключ"), "Откроет страницу сервиса, где создаётся ключ API.")
        self.help_btn.clicked.connect(self._open_help)
        row.addWidget(self.help_btn)
        v.addLayout(row)
        self.help_lbl = _muted("")
        v.addWidget(self.help_lbl)

        row = QHBoxLayout()
        row.addWidget(QLabel("Ключ:"))
        self.key = _tip(QLineEdit(), "Ключ API сервиса. Хранится в настройках зашифрованным средствами Windows:\n"
                                     "прочитать его можно только под вашей учётной записью на этом компьютере.")
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("вставьте ключ API")
        self.key.editingFinished.connect(self._save_key)
        row.addWidget(self.key, 1)
        self.show_key = _tip(QCheckBox("Показать"), "Показать ключ, чтобы проверить, что он вставлен целиком.")
        self.show_key.toggled.connect(lambda on: self.key.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        row.addWidget(self.show_key)
        v.addLayout(row)

        self.url_row = QWidget()
        r = QHBoxLayout(self.url_row)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(QLabel("Адрес API:"))
        self.url = _tip(QLineEdit(self.s.cloud_url), "Адрес API сервиса, совместимого с OpenAI, обычно оканчивается на /v1.\n"
                                                      "Например: https://openrouter.ai/api/v1")
        self.url.setPlaceholderText("https://…/v1")
        self.url.editingFinished.connect(self._save_url)
        r.addWidget(self.url, 1)
        v.addWidget(self.url_row)

        self.model_row = QWidget()
        r = QHBoxLayout(self.model_row)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(QLabel("Модель:"))
        self.model = _tip(QLineEdit(), "Какой ИИ переводит. Оставьте пустым — возьмётся рекомендованная модель\n"
                                       "(дешёвая и быстрая). Свою укажите, если сервис предлагает другую.")
        self.model.editingFinished.connect(self._save_model)
        r.addWidget(self.model, 1)
        v.addWidget(self.model_row)

        row = QHBoxLayout()
        self.check_btn = _tip(QPushButton("Проверить"), "Переведёт две пробные фразы через сервис и покажет результат.\n"
                                                         "Это расходует пару десятков знаков из лимита сервиса.")
        self.check_btn.clicked.connect(self._check)
        row.addWidget(self.check_btn)
        self.check_lbl = _muted("")
        row.addWidget(self.check_lbl, 1)
        v.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Лимит в месяц, тысяч знаков:"))
        self.limit = _tip(QSpinBox(), "Когда за месяц в облако уйдёт столько знаков, программа сама перейдёт на перевод\n"
                                      "на компьютере до начала следующего месяца. 0 — без лимита.\n"
                                      "1000 тысяч знаков — это примерно 30 часов игры или чтения.")
        self.limit.setRange(0, 1_000_000)
        self.limit.setSingleStep(100)
        self.limit.setValue(self.s.cloud_limit_k)
        self.limit.valueChanged.connect(lambda n: self.win._set("cloud_limit_k", int(n)))
        row.addWidget(self.limit)
        self.usage_lbl = _muted("")
        row.addWidget(self.usage_lbl, 1)
        v.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Не отправлять из программ:"))
        self.exclude = _tip(QLineEdit(", ".join(self.s.cloud_exclude)),
                            "Когда на переднем плане одна из этих программ, текст переводится только на компьютере.\n"
                            "Имена файлов программ через запятую, например: Telegram.exe, KeePass.exe")
        self.exclude.setCursorPosition(0)
        self.exclude.editingFinished.connect(self._save_exclude)
        row.addWidget(self.exclude, 1)
        v.addLayout(row)

        self._load_provider()
        self.refresh()

    # ---------- состояние ----------
    def refresh(self) -> None:
        cloud = self.s.ai_engine == "cloud"
        self.group.setVisible(cloud)
        self.update_usage()

    def update_usage(self) -> None:
        used = self.C.Usage(paths.data_dir() / "cloud-usage.json").used()
        p = self.C.PROVIDERS[self.s.cloud_provider]
        cost = f", примерно {used * p.rub_per_m / 1e6:.0f} ₽" if p.rub_per_m and used else ""
        self.usage_lbl.setText(f"В этом месяце: {used:,} знаков{cost}".replace(",", " "))

    def _load_provider(self) -> None:
        pid = self.s.cloud_provider
        p = self.C.PROVIDERS[pid]
        self.help_lbl.setText(p.key_help)
        self.key.setText(self.C.unprotect(self.s.cloud_keys.get(pid, "")))
        self.url_row.setVisible(pid in ("custom", "server"))
        self.url.setText(self.C.provider_url(self.s, pid))
        self.url.setPlaceholderText("https://адрес-сервера:8091" if pid == "server" else "https://…/v1")
        self.model_row.setVisible(p.kind in ("chat", "st"))
        self.model.setPlaceholderText("ai — ИИ TranslateGemma; fast — быстрый Opus-MT" if pid == "server"
                                      else p.model or "название модели, например deepseek/deepseek-chat")
        self.model.setText(self.s.cloud_models.get(pid, ""))
        self.check_lbl.setText("")
        self.update_usage()

    # ---------- обработчики ----------
    def _on_engine(self, i: int) -> None:
        new = ENGINES[i][0]
        if new == "cloud" and not self.s.cloud_privacy_ok:
            if QMessageBox.question(self.win, APP_NAME, PRIVACY) != QMessageBox.Yes:
                self.engine.blockSignals(True)
                self.engine.setCurrentIndex(0)
                self.engine.blockSignals(False)
                return
            self.s.cloud_privacy_ok = True
        self.s.ai_engine = new
        keys = ["ai_engine"]
        if new == "cloud" and not self.s.ai:
            # облако — это ИИ-перевод: выбрали облако, значит, хотят переводить им
            self.s.ai, self.s.ai_show = True, "ai"
            keys += ["ai", "ai_show"]
            self.win.sync_ai_mode()
        self.refresh()
        self.win.on_ai_state(*self.ctl.ai_state_now())
        self.win.changed(*keys)

    def _on_provider(self, i: int) -> None:
        self._save_key()  # ключ, введённый для прошлого сервиса, не теряем
        self.s.cloud_provider = self._ids[i]
        self._load_provider()
        self.win.changed("cloud_provider")

    def _save_key(self) -> None:
        pid = self.s.cloud_provider
        new = self.key.text().strip()
        if new == self.C.unprotect(self.s.cloud_keys.get(pid, "")):
            return
        if new:
            self.s.cloud_keys[pid] = self.C.protect(new)
        else:
            self.s.cloud_keys.pop(pid, None)
        self.check_lbl.setText("")
        self.win.changed("cloud_keys")

    def _save_url(self) -> None:
        pid, new = self.s.cloud_provider, self.url.text().strip()
        if pid == "server":
            if new != self.s.cloud_server_url:
                self.s.cloud_server_url = new
                self.s.cloud_server_pin = ""   # другой сервер — другой сертификат, запомним заново
                self.win.changed("cloud_server_url", "cloud_server_pin")
        elif pid == "custom" and new != self.s.cloud_url:
            self.s.cloud_url = new
            self.win.changed("cloud_url")

    def _save_model(self) -> None:
        pid, m = self.s.cloud_provider, self.model.text().strip()
        if m == self.s.cloud_models.get(pid, ""):
            return
        if m:
            self.s.cloud_models[pid] = m
        else:
            self.s.cloud_models.pop(pid, None)
        self.win.changed("cloud_models")

    def _save_exclude(self) -> None:
        names = [x.strip() for x in self.exclude.text().replace(";", ",").split(",") if x.strip()]
        if names != self.s.cloud_exclude:
            self.s.cloud_exclude = names
            self.win.changed("cloud_exclude")

    def _open_help(self) -> None:
        QDesktopServices.openUrl(QUrl(self.C.PROVIDERS[self.s.cloud_provider].key_url))

    def _check(self) -> None:
        self._save_key()
        self._save_url()
        self._save_model()
        pid = self.s.cloud_provider
        args = (pid, self.key.text().strip(), self.C.provider_url(self.s, pid), self.s.cloud_models.get(pid, ""),
                self.s.cloud_server_pin if pid == "server" else "")
        self.check_btn.setEnabled(False)
        self.check_lbl.setText("Проверяю…")

        def job():
            try:
                ok, text = self.C.check_key(*args, on_pin=self._remember_pin if args[0] == "server" else None)
            except Exception as e:  # noqa: BLE001
                ok, text = False, f"Не получилось: {e}"
            self._bridge.checked.emit(ok, text)
        threading.Thread(target=job, name="cloud-check", daemon=True).start()

    def _remember_pin(self, fp: str) -> None:
        self.s.cloud_server_pin = fp   # сохранится вместе с остальными настройками
        self._pin_changed = True

    def _on_checked(self, ok: bool, text: str) -> None:
        if getattr(self, "_pin_changed", False):
            self._pin_changed = False
            self.win.changed("cloud_server_pin")
        self.check_btn.setEnabled(True)
        self.check_lbl.setText(("✓ " if ok else "✗ ") + text)
        self.check_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.update_usage()

    def reload(self) -> None:
        self.s = self.win.s
        for w in (self.engine, self.provider, self.limit):
            w.blockSignals(True)
        self.engine.setCurrentIndex([k for k, _ in ENGINES].index(self.s.ai_engine))
        self.provider.setCurrentIndex(self._ids.index(self.s.cloud_provider))
        self.limit.setValue(self.s.cloud_limit_k)
        for w in (self.engine, self.provider, self.limit):
            w.blockSignals(False)
        self.exclude.setText(", ".join(self.s.cloud_exclude))
        self._load_provider()
        self.refresh()
