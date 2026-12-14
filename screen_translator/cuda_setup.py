"""Ускорение перевода на видеокарте NVIDIA: докачка библиотеки cuBLAS (≈415 МБ) по желанию.

CTranslate2 умеет переводить на видеокарте NVIDIA, но ему нужна библиотека cuBLAS от NVIDIA.
Класть её в установщик всем — лишние 400+ МБ, поэтому она скачивается из официального пакета
nvidia-cublas-cu12 (PyPI) по кнопке в настройках, проверяется по SHA-256 и распаковывается в
%LOCALAPPDATA%\\ScreenTranslator\\cuda. После перезапуска движка перевод идёт на видеокарте.
"""
from __future__ import annotations

import hashlib
import logging
import shutil
import zipfile
from pathlib import Path
from typing import Callable

from screen_translator import paths
from screen_translator.updater import UpdateError, _open

log = logging.getLogger(__name__)

WHEEL_URL = ("https://files.pythonhosted.org/packages/84/f7/985e9bdbe3e0ac9298fcc8cfa51a392862a46a0ffaccbbd56939b62a9c83/"
             "nvidia_cublas_cu12-12.6.4.1-py3-none-win_amd64.whl")
WHEEL_SHA256 = "9e4fa264f4d8a4eb0cdbd34beadc029f453b3bafae02401e999cf3d5a5af75f8"
WHEEL_SIZE = 434535301
NEEDED = ("cublas64_12.dll", "cublasLt64_12.dll")


def installed() -> bool:
    d = paths.cuda_dir()
    return all((d / n).exists() for n in NEEDED)


def nvidia_present() -> bool:
    """Есть ли видеокарта NVIDIA с драйвером (CTranslate2 видит её и без cuBLAS)."""
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def install(progress: Callable[[int], None] | None = None, url: str = WHEEL_URL, sha256: str = WHEEL_SHA256) -> Path:
    dst = paths.cuda_dir()
    tmp = paths.local_data_dir() / "cublas.whl.part"
    h = hashlib.sha256()
    try:
        with _open(url, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or WHEEL_SIZE)
            done = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(min(99, done * 100 // max(1, total)))
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise UpdateError("Скачивание прервалось. Проверьте интернет и попробуйте ещё раз.") from e
    if h.hexdigest() != sha256:
        tmp.unlink(missing_ok=True)
        raise UpdateError("Скачанный файл повреждён (не совпала контрольная сумма). Попробуйте ещё раз.")
    staging = dst.with_name("cuda.new")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        with zipfile.ZipFile(tmp) as z:
            for name in z.namelist():
                if name.lower().endswith(".dll") and "/bin/" in name.replace("\\", "/"):
                    target = staging / Path(name).name
                    with z.open(name) as src, open(target, "wb") as out:
                        shutil.copyfileobj(src, out, 1 << 20)
    finally:
        tmp.unlink(missing_ok=True)
    if not all((staging / n).exists() for n in NEEDED):
        shutil.rmtree(staging, ignore_errors=True)
        raise UpdateError("В скачанном пакете нет нужных библиотек NVIDIA.")
    shutil.rmtree(dst, ignore_errors=True)
    staging.rename(dst)
    if progress:
        progress(100)
    log.info("cuBLAS установлен в %s", dst)
    return dst
