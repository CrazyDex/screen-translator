"""Экранный переводчик: находит английский текст на экране и показывает русский перевод поверх."""
from __future__ import annotations

import sys
from pathlib import Path

APP_NAME = "Экранный переводчик"
APP_ID = "ScreenTranslator"  # латиницей: имя папок, exe и процесса
GITHUB_REPO = "CrazyDex/screen-translator"


def _read_version() -> str:
    # В собранной программе версия лежит в файле VERSION рядом с exe (его можно подменить
    # для проверки обновления), при запуске из исходников — в файле рядом с пакетом.
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "VERSION")
    candidates.append(Path(__file__).resolve().parent / "VERSION")
    for p in candidates:
        try:
            v = p.read_text("utf-8").strip()
            if v:
                return v
        except OSError:
            pass
    return "0.0.0"


__version__ = _read_version()
