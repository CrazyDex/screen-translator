"""Автообновление через GitHub Releases (репозиторий публичный, ключ не нужен).

1. GET https://api.github.com/repos/<repo>/releases/latest → тег vX.Y.Z и файлы.
2. Если версия новее — скачать установщик обновления (без моделей, небольшой) в %LOCALAPPDATA%,
   сверить SHA-256 (файл <имя>.sha256 рядом в релизе).
3. Запустить установщик с /SILENT (окно с прогрессом видно), программа закрывается; установщик
   ставит новую версию поверх и запускает её снова. Настройки и словари в %APPDATA% не трогаются.

Для проверки без GitHub: переменная ST_UPDATE_URL — адрес JSON в формате ответа releases/latest.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from screen_translator import APP_ID, GITHUB_REPO, __version__, paths

log = logging.getLogger(__name__)
API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
UA = f"{APP_ID}/{__version__}"


def parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v.split("-")[0].split("+")[0])
    return tuple(int(x) for x in nums[:4]) or (0,)


def is_newer(remote: str, local: str = __version__) -> bool:
    a, b = parse_version(remote), parse_version(local)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


@dataclass
class UpdateInfo:
    version: str
    notes: str
    url: str
    name: str
    size: int
    sha256_url: str | None


class UpdateError(Exception):
    """Ошибка с понятным человеку текстом."""


def _ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:  # в собранной программе берём сертификаты из certifi, если системные недоступны
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


def _open(url: str, timeout: float = 20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout, context=_ctx() if url.startswith("https") else None)


def check(url: str | None = None) -> UpdateInfo | None:
    """None — новой версии нет. Исключение UpdateError — не получилось проверить."""
    url = url or os.environ.get("ST_UPDATE_URL") or API_URL
    try:
        with _open(url) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None  # релизов ещё нет
        if e.code in (403, 429):
            raise UpdateError("GitHub временно ограничил проверки. Попробуйте через час.") from e
        raise UpdateError(f"Сервер обновлений ответил ошибкой {e.code}.") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError("Нет связи с сервером обновлений. Проверьте интернет.") from e
    except ValueError as e:
        raise UpdateError("Сервер обновлений прислал непонятный ответ.") from e
    tag = str(data.get("tag_name") or "")
    if not tag.startswith("v") or not is_newer(tag[1:]):
        return None
    version = tag[1:]
    assets = {a.get("name"): a for a in data.get("assets") or []}
    pick = None
    for name in (f"{APP_ID}-Update-{version}.exe", f"{APP_ID}-Setup-{version}.exe"):
        if name in assets:
            pick = assets[name]
            break
    if not pick:
        log.info("В релизе %s нет установщика для Windows", tag)
        return None
    sha = assets.get(pick["name"] + ".sha256")
    return UpdateInfo(version, str(data.get("body") or ""), pick["browser_download_url"], pick["name"],
                      int(pick.get("size") or 0), sha["browser_download_url"] if sha else None)


def download(info: UpdateInfo, progress: Callable[[int], None] | None = None,
             cancelled: Callable[[], bool] | None = None) -> Path:
    folder = paths.local_data_dir() / "updates"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.exe"):
        if old.name != info.name:
            try:
                old.unlink()
            except OSError:
                pass
    dst = folder / info.name
    expected = None
    if info.sha256_url:
        try:
            with _open(info.sha256_url) as r:
                expected = r.read().decode("ascii", "ignore").split()[0].lower()
        except Exception as e:
            raise UpdateError("Не удалось скачать контрольную сумму обновления.") from e
    if dst.exists() and expected and _sha256(dst) == expected:
        return dst
    tmp = dst.with_suffix(".part")
    h = hashlib.sha256()
    try:
        with _open(info.url, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or info.size or 0)
            done = 0
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                if cancelled and cancelled():
                    raise UpdateError("Скачивание отменено.")
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress and total:
                    progress(min(100, done * 100 // total))
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError("Скачивание прервалось. Проверьте интернет и попробуйте ещё раз.") from e
    if expected and h.hexdigest() != expected:
        tmp.unlink(missing_ok=True)
        raise UpdateError("Скачанный файл повреждён (не совпала контрольная сумма). Попробуйте ещё раз.")
    tmp.replace(dst)
    return dst


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def launch_installer(path: Path, silent: bool = True) -> None:
    """Запускает установщик отдельно от программы. Программа после этого должна сразу выйти:
    установщик ждёт, пока она закроется (мьютекс ScreenTranslatorRunning)."""
    if sys.platform != "win32":
        raise UpdateError("Обновление ставится только в Windows.")
    args = [str(path)]
    if silent:
        args += ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL", f"/LOG={path.with_suffix('.log')}"]
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, creationflags=flags, close_fds=True, cwd=str(path.parent))
