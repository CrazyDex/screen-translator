"""Где лежат программа, модели и данные пользователя."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from screen_translator import APP_ID

MT_MODEL_NAME = "opus-mt-tc-big-en-ru"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """Папка программы: рядом с exe в собранной версии, корень репозитория при запуске из исходников."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    """Настройки, кэш переводов, свой словарь, журнал. Переживают обновление и переустановку."""
    env = os.environ.get("ST_DATA_DIR")
    if env:
        p = Path(env)
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_ID
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "screen-translator"
    p.mkdir(parents=True, exist_ok=True)
    return p


def local_data_dir() -> Path:
    """Большие файлы, которые не нужно синхронизировать (скачанные обновления, библиотеки видеокарты)."""
    env = os.environ.get("ST_LOCAL_DIR")
    if env:
        p = Path(env)
    elif sys.platform == "win32":
        p = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_ID
    else:
        p = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "screen-translator"
    p.mkdir(parents=True, exist_ok=True)
    return p


def mt_model_dir() -> Path | None:
    """Папка модели перевода или None, если её нигде нет."""
    candidates = []
    if os.environ.get("ST_MODEL_DIR"):
        candidates.append(Path(os.environ["ST_MODEL_DIR"]))
    candidates += [app_root() / "models" / MT_MODEL_NAME, local_data_dir() / "models" / MT_MODEL_NAME]
    for c in candidates:
        if (c / "model.bin").exists():
            return c
    return None


def extension_dir() -> Path:
    """Расширение браузера: в установленной программе — папка browser-extension рядом с exe."""
    for c in (app_root() / "browser-extension", app_root() / "browser_extension"):
        if (c / "manifest.json").exists():
            return c
    return app_root() / "browser-extension"


def builtin_glossaries_dir() -> Path:
    return package_dir() / "glossaries"


def user_glossary_file() -> Path:
    return data_dir() / "мой-словарь.json"


def settings_file() -> Path:
    return data_dir() / "settings.json"


def cache_file() -> Path:
    return data_dir() / "translation-cache.json"


def log_file() -> Path:
    return data_dir() / "screen-translator.log"


def cuda_dir() -> Path:
    return local_data_dir() / "cuda"
