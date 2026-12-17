"""ИИ-перевод: TranslateGemma 4B (Google, 2026) через llama.cpp (llama-server) на этом же компьютере.

Зачем: обычный переводчик (Opus-MT) быстрый, но переводит по одному предложению и иногда
спотыкается на сложных фразах. TranslateGemma — языковая модель, обученная именно переводу:
переводит абзац целиком, связнее и естественнее, слушается словаря терминов. Цена — скорость:
на видеокарте ≈0,5–1 с на абзац, на процессоре 3–20 с. Поэтому программа сначала показывает
быстрый перевод, а затем заменяет его переводом ИИ, когда он готов.

Модель (≈2,5 ГБ, квантованная Q4_K_M) скачивается по кнопке в настройках в
%LOCALAPPDATA%\\ScreenTranslator\\llm. Сервер llama.cpp лежит в папке программы (llm\\llama-server.exe,
сборка Vulkan: работает на видеокартах NVIDIA, AMD и Intel, а без них — на процессоре).
Всё работает без интернета; сервер слушает только 127.0.0.1.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from screen_translator import paths
from screen_translator.core.glossary import keep_signs

log = logging.getLogger(__name__)

MODEL_FILE = "translategemma-4b-it.Q4_K_M.gguf"
MODEL_URL = "https://huggingface.co/mradermacher/translategemma-4b-it-GGUF/resolve/main/translategemma-4b-it.Q4_K_M.gguf"
MODEL_SHA256 = "81200d03e843d2ec1ece6eeafe7d13cb6e5211e1fcd336ade55790b683a08330"
MODEL_SIZE = 2489909760

PROMPT = ("You are a professional {src} ({code}) to Russian (ru) translator. Your goal is to accurately convey the "
          "meaning and nuances of the original {src} text while adhering to Russian grammar, vocabulary, and "
          "cultural sensitivities.\n{hints}Produce only the Russian translation, without any additional "
          "explanations or commentary.{short}{tags}Please translate the following {src} text into Russian:\n\n\n{text}")
# Абзац веб-страницы: ссылки и выделения отмечены метками, их надо сохранить вокруг переведённых слов.
TAGS_NOTE = ("The text contains markup tags such as <a1>...</a1> and <x2/>. Keep every tag exactly as written, "
             "placing each pair of tags around the Russian words that translate the tagged words. ")
# Короткая надпись (пункт меню, ячейка таблицы, кнопка): перевод должен уместиться на её месте.
SHORT_NOTE = (" This is a short label from a user interface, menu or table, not a sentence: translate it as a "
              "label just as short, without adding words or a final period. ")


class LlmError(Exception):
    pass


# ---------------------------------------------------------------- файлы
def llm_dir() -> Path:
    return paths.local_data_dir() / "llm"


def model_path() -> Path | None:
    env = os.environ.get("ST_LLM_MODEL")
    if env and Path(env).is_file():
        return Path(env)
    p = llm_dir() / MODEL_FILE
    return p if p.is_file() else None


def server_exe() -> Path | None:
    env = os.environ.get("ST_LLAMA_SERVER")
    if env and Path(env).is_file():
        return Path(env)
    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    for d in (paths.app_root() / "llm", llm_dir() / "bin"):
        if (d / name).is_file():
            return d / name
    return None


def available() -> bool:
    return model_path() is not None and server_exe() is not None


# Откуда качать. Первым — наш выпуск на GitHub (файл разрезан на 2 части: GitHub не берёт файлы больше 2 ГБ);
# GitHub доступен там же, откуда приходят обновления программы. Дальше — зеркало Hugging Face и сам Hugging Face
# (из России он бывает недоступен).
_GH = "https://github.com/CrazyDex/screen-translator/releases/download/ai-model-1/" + MODEL_FILE
PART_SIZES = (1_300_000_000, MODEL_SIZE - 1_300_000_000)
SOURCES = [
    ("GitHub", [f"{_GH}.001", f"{_GH}.002"]),
    ("hf-mirror.com", [MODEL_URL.replace("https://huggingface.co/", "https://hf-mirror.com/")]),
    ("Hugging Face", [MODEL_URL]),
]


def _get(url: str, start: int = 0, timeout: float = 30):
    from screen_translator.updater import UA, _ctx

    headers = {"User-Agent": UA}
    if start:
        headers["Range"] = f"bytes={start}-"
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(req, timeout=timeout, context=_ctx() if url.startswith("https") else None)


def _fetch(url: str, dst: Path, size: int, on_bytes: Callable[[int], None], cancel) -> None:
    """Скачать url в dst (докачка, если dst уже есть). Исключение — если не вышло."""
    from screen_translator.updater import UpdateError

    have = dst.stat().st_size if dst.exists() else 0
    if have > size:
        dst.unlink()
        have = 0
    if have == size:
        on_bytes(0)
        return
    with _get(url, have) as r:
        resumed = have and r.status == 206
        if not resumed:
            have = 0
        with open(dst, "ab" if resumed else "wb") as f:
            while True:
                if cancel is not None and cancel.is_set():
                    raise UpdateError("Скачивание остановлено.")
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                have += len(chunk)
                on_bytes(len(chunk))
    if have != size:
        raise OSError(f"получено {have} байт из {size}")


def download_model(progress: Callable[[int], None] | None = None, cancel: threading.Event | None = None,
                   sources: list | None = None, sha256: str = MODEL_SHA256, size: int = MODEL_SIZE,
                   part_sizes: tuple[int, ...] = PART_SIZES) -> Path:
    """Скачать модель: по очереди пробуем источники, обрыв — докачка с того же места."""
    from screen_translator.updater import UpdateError

    dst = llm_dir() / MODEL_FILE
    dst.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    for name, urls in (sources or SOURCES):
        sizes = part_sizes if len(urls) > 1 else (size,)
        parts = [dst.with_name(f"{MODEL_FILE}.{name.replace(' ', '_').replace('.', '_')}.{i + 1}.part")
                 for i in range(len(urls))]
        done = [sum(p.stat().st_size for p in parts if p.exists())]

        def on_bytes(n):
            done[0] += n
            if progress:
                progress(min(99, done[0] * 100 // max(1, size)))
        ok = False
        for attempt in range(4):
            try:
                done[0] = sum(min(p.stat().st_size, sz) for p, sz in zip(parts, sizes) if p.exists())
                for url, part, sz in zip(urls, parts, sizes):
                    _fetch(url, part, sz, on_bytes, cancel)
                ok = True
                break
            except UpdateError:
                raise
            except Exception as e:
                log.warning("модель ИИ: %s, попытка %d: %s", name, attempt + 1, e)
                errors.append(f"{name}: {e}")
                if isinstance(e, urllib.error.HTTPError) and e.code in (403, 404, 451):
                    break  # источник недоступен — сразу следующий
                if done[0] == 0 and attempt >= 1:
                    break  # ни байта за две попытки — источник не отвечает
                time.sleep(min(20, 3 * (attempt + 1)))
        if not ok:
            continue
        if progress:
            progress(99)
        h = hashlib.sha256()
        tmp = dst.with_suffix(".gguf.tmp")
        with open(tmp, "wb") as out:
            for part in parts:
                with open(part, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 22), b""):
                        h.update(chunk)
                        out.write(chunk)
        if h.hexdigest() != sha256:
            tmp.unlink(missing_ok=True)
            for part in parts:
                part.unlink(missing_ok=True)
            errors.append(f"{name}: не совпала контрольная сумма")
            log.warning("модель ИИ из %s повреждена", name)
            continue
        os.replace(tmp, dst)
        for part in parts:
            part.unlink(missing_ok=True)
        if progress:
            progress(100)
        log.info("Модель ИИ-перевода скачана (%s): %s", name, dst)
        return dst
    log.error("модель ИИ не скачалась: %s", "; ".join(errors))
    raise UpdateError("Не получилось скачать модель ИИ ни с GitHub, ни с Hugging Face. Проверьте интернет и нажмите "
                      "кнопку ещё раз — загрузка продолжится с того же места. Можно скачать файл "
                      f"{MODEL_FILE} самому и указать его кнопкой «Указать файл модели…».")


def install_model_file(src: Path, progress: Callable[[int], None] | None = None) -> Path:
    """Модель, скачанная вручную: проверяем контрольную сумму и копируем в папку программы."""
    from screen_translator.updater import UpdateError

    src = Path(src)
    if src.stat().st_size != MODEL_SIZE:
        raise UpdateError(f"Это не тот файл: нужен {MODEL_FILE} размером {MODEL_SIZE:,} байт.".replace(",", " "))
    dst = llm_dir() / MODEL_FILE
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".gguf.tmp")
    h, done = hashlib.sha256(), 0
    with open(src, "rb") as f, open(tmp, "wb") as out:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
            out.write(chunk)
            done += len(chunk)
            if progress:
                progress(min(99, done * 100 // MODEL_SIZE))
    if h.hexdigest() != MODEL_SHA256:
        tmp.unlink(missing_ok=True)
        raise UpdateError("Файл повреждён или это другая модель (не совпала контрольная сумма).")
    os.replace(tmp, dst)
    if progress:
        progress(100)
    return dst


# ---------------------------------------------------------------- сервер llama.cpp
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _no_window() -> dict:
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW: без чёрного окна консоли
    return {}


_DEV_RE = re.compile(r"^\s*(\w+\d+):\s*(.+?)\s*\((\d+)\s*MiB", re.M)


def list_devices(exe: Path) -> list[tuple[str, str, int]]:
    """Видеокарты, которые видит llama.cpp: (имя для --device, название, память МиБ)."""
    try:
        out = subprocess.run([str(exe), "--list-devices"], capture_output=True, text=True, timeout=60,
                             **_no_window())
        return [(m.group(1), m.group(2), int(m.group(3))) for m in _DEV_RE.finditer(out.stdout + out.stderr)]
    except Exception as e:
        log.warning("не удалось получить список видеокарт llama.cpp: %s", e)
        return []


def pick_device(devs: list[tuple[str, str, int]]) -> tuple[str, str] | None:
    """Самая «большая» видеокарта: на ноутбуке с NVIDIA и Intel — NVIDIA, а не встроенная."""
    good = [d for d in devs if d[2] >= 3000]
    if not good:
        return None
    best = max(good, key=lambda d: (("nvidia" in d[1].lower() or "radeon" in d[1].lower()), d[2]))
    return best[0], best[1]


_JOB = None


def _kill_with_parent(proc: subprocess.Popen) -> None:
    """Windows: сервер ИИ закроется вместе с программой, даже если её закрыли через диспетчер задач."""
    global _JOB
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rt", "wt", "ot")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if _JOB is None:
            job = k32.CreateJobObjectW(None, None)
            info = EXT()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                return
            _JOB = job
        k32.AssignProcessToJobObject(_JOB, wintypes.HANDLE(int(proc._handle)))
    except Exception as e:  # не критично
        log.debug("job object: %s", e)


class LlmServer:
    def __init__(self, exe: Path, model: Path, gpu: str = "auto", threads: int = 0, ctx: int = 2048):
        self.exe, self.model, self.gpu, self.threads, self.ctx = exe, model, gpu, threads, ctx
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.device = "cpu"
        self.device_name = "процессор"
        self.card = None  # видеокарта (gpus.Adapter), на которой работает ИИ
        self._lock = threading.Lock()

    def _device(self) -> tuple[str, str] | None:
        """Видеокарта для llama.cpp (Vulkan) по настройке: та же, что выбрана в списке, или None — процессор."""
        from screen_translator import gpus
        card = gpus.resolve(self.gpu)
        if card is None:
            return None
        ok, why = gpus.ai_fit(card)
        if not ok:
            log.warning("ИИ на процессоре: %s", why)
            return None
        devs = list_devices(self.exe)
        self.card = card
        for d in devs:
            if gpus.same_card(card.name, d[1]):
                return d[0], d[1]
        if gpus.normalize(self.gpu) == "auto":
            return pick_device(devs)
        log.warning("ИИ не нашёл видеокарту «%s» — работаю на процессоре", card.name)
        return None

    def start(self, timeout: float = 180) -> None:
        args = [str(self.exe), "-m", str(self.model), "--host", "127.0.0.1", "-c", str(self.ctx), "-np", "1",
                "--no-webui", "-t", str(self.threads or max(2, (os.cpu_count() or 4) // 2))]
        dev = self._device()
        if dev:
            args += ["--device", dev[0], "-ngl", "99"]
            self.device, self.device_name = "gpu", dev[1]
        else:
            # «На процессоре» — совсем без видеокарты: иначе llama.cpp всё равно поднимает Vulkan и считает
            # часть на ней (на ноутбуке с перегревающейся видеокартой это выключало компьютер).
            args += ["-ngl", "0", "--device", "none"]
        self.port = _free_port()
        args += ["--port", str(self.port)]
        paths.data_dir().mkdir(parents=True, exist_ok=True)
        logf = open(paths.data_dir() / "llm-server.log", "w", encoding="utf-8", errors="replace")
        log.info("Запускаю ИИ-переводчик: %s", " ".join(args[1:]))
        self.proc = subprocess.Popen(args, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     **_no_window())
        _kill_with_parent(self.proc)
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self.proc.poll() is not None:
                raise LlmError(f"ИИ-переводчик не запустился (код {self.proc.returncode}), "
                               f"подробности в {paths.data_dir() / 'llm-server.log'}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=2) as r:
                    if r.status == 200:
                        log.info("ИИ-переводчик готов за %.1f с (%s)", time.monotonic() - t0, self.device_name)
                        return
            except Exception:
                pass
            time.sleep(0.3)
        self.stop()
        raise LlmError("ИИ-переводчик слишком долго загружался")

    def complete(self, prompt: str, n_predict: int, timeout: float | None = None) -> str:
        # Зависший ИИ не должен держать перевод минутами: на видеокарте абзац — секунды.
        if timeout is None:
            # Длинному абзацу — больше времени: на занятой видеокарте сотни слов не успевают за полминуты.
            timeout = max(30.0, 20 + 0.1 * n_predict) if self.device == "gpu" else max(90.0, 60 + 0.3 * n_predict)
        body = json.dumps({"prompt": prompt, "n_predict": n_predict, "temperature": 0, "top_k": 1,
                           "stop": ["<end_of_turn>"], "cache_prompt": True}).encode()
        import http.client

        with self._lock:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
            self._conn = conn
            try:
                conn.request("POST", "/completion", body, {"Content-Type": "application/json"})
                r = conn.getresponse()
                data = r.read()
                if r.status != 200:
                    raise LlmError(f"ИИ-переводчик ответил {r.status}")
                return json.loads(data.decode("utf-8")).get("content", "")
            finally:
                self._conn = None
                conn.close()

    def cancel(self) -> None:
        """Бросить текущий запрос: сервер, заметив закрытое соединение, перестаёт писать ответ
        и освобождает видеокарту для распознавания."""
        import socket

        conn = getattr(self, "_conn", None)
        sock = getattr(conn, "sock", None) if conn is not None else None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except Exception:
                self.proc.kill()
        self.proc = None


# ---------------------------------------------------------------- перевод
class LlmTranslator:
    """Перевод абзацев целиком, со словарём терминов в подсказке. Свой кэш на диске."""

    def __init__(self, server: LlmServer, glossary=None, cache_file: Path | None = None):
        self.server = server
        self.glossary = glossary
        self.cache_file = cache_file
        self.cache: dict[str, str] = {}
        if cache_file and cache_file.exists():
            try:
                self.cache = json.loads(cache_file.read_text("utf-8"))
            except Exception:
                self.cache = {}
        self._dirty = False

    def set_glossary(self, glossary) -> None:
        self.glossary = glossary

    def _key(self, text: str, src_lang: str = "en") -> str:
        v = getattr(self.glossary, "version", "") if self.glossary else ""
        if is_label(text):  # подсказка «коротко» появилась в 1.3.2 — старые длинные ответы не берём
            v = f"L|{v}"
        if src_lang != "en":
            v = f"{src_lang}|{v}"
        return f"{v}|{text}"

    def cached(self, text: str) -> str | None:
        return self.cache.get(self._key(text))

    def prompt(self, text: str, src_lang: str = "en", tags: bool = False) -> str:
        from screen_translator.core.pagetr import lang_name

        hints = ""
        name = lang_name(src_lang) if src_lang != "en" else "English"
        code = src_lang
        if not name:  # язык не определился: модель узнает его сама
            name, code = "source language", "auto"
        if self.glossary and src_lang == "en":
            pairs = self.glossary.hints(text)
            if pairs:
                hints = "Use these Russian translations of terms:\n" + "".join(
                    f"- {en} = {_hint_case(ru, self.glossary, en)}\n" for en, ru in pairs)
        body = PROMPT.format(hints=hints, text=text, short=SHORT_NOTE if is_label(text) else " ",
                             tags=TAGS_NOTE if tags else "", src=name, code=code)
        return f"<start_of_turn>user\n{body}<end_of_turn>\n<start_of_turn>model\n"

    def translate(self, text: str, src_lang: str = "en", tags: bool = False) -> str | None:
        """Перевод абзаца или None, если ИИ ответил что-то негодное (тогда остаётся быстрый перевод).
        src_lang — язык оригинала (код ISO), tags — в тексте есть метки разметки страницы (<a1>…</a1>)."""
        key = self._key(text, src_lang)
        if key in self.cache:
            return self.cache[key]
        en = src_lang == "en"
        if self.glossary and en:
            hit = self.glossary.lookup(text)
            if hit is not None:
                return hit
        # Иероглифы и слоговые письменности в токенах «длиннее» латиницы: перевод может быть длиннее оригинала.
        n_predict = min(1024, (len(text) // 2 if en else len(text) * 2) + 64)
        out = self.server.complete(self.prompt(text, src_lang, tags), n_predict=n_predict).strip()
        out = _clean(out)
        if is_label(text) and out.endswith(".") and not out.endswith(".."):
            out = out[:-1].rstrip()
        if not _plausible(text, out, en):
            log.debug("ИИ-перевод отброшен: %r → %r", text, out)
            return None
        if self.glossary and en:
            out = self.glossary.fix(out)
        out = keep_signs(text, out)
        self.cache[key] = out
        self._dirty = True
        return out

    def cancel(self) -> None:
        self.server.cancel()

    def save_cache(self, limit: int = 20000) -> None:
        if not (self.cache_file and self._dirty):
            return
        items = list(self.cache.items())[-limit:]
        try:
            tmp = self.cache_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(items), ensure_ascii=False), "utf-8")
            os.replace(tmp, self.cache_file)
        except OSError as e:  # диск полон, файл занят антивирусом — не повод останавливать перевод
            log.warning("Кэш ИИ-переводов не сохранился: %s", e)
            return
        self._dirty = False


def _hint_case(ru: str, glossary, en: str) -> str:
    """Подсказку даём со строчной буквы (если это не имя), иначе модель пишет «прекрасный Каплевидный щит»."""
    from screen_translator.core.glossary import norm

    if norm(en) in glossary.proper or ru[:1] in "«\"" or ru[1:2].isupper():
        return ru
    return ru[:1].lower() + ru[1:]


def _clean(s: str) -> str:
    s = s.replace("<end_of_turn>", "").strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        s = s[1:-1].strip()
    return s


_CYR = re.compile(r"[А-Яа-яЁё]")


def is_label(text: str) -> bool:
    """Короткая надпись без точки в конце: «Freight and passenger railroad», «Save game»."""
    t = text.strip()
    return 0 < len(t) <= 48 and len(t.split()) <= 6 and t[-1:] not in ".!?:;"


def _plausible(src: str, out: str, en: bool = True) -> bool:
    if not out or not _CYR.search(out):
        return False
    if not en:
        # Китайский, японский, корейский: в русском переводе букв в разы больше, чем знаков в оригинале.
        return len(out) <= 6 * len(src) + 60
    if is_label(src):
        # Надпись в меню или таблице: длинное «объяснение» вместо перевода не влезет на место оригинала —
        # тогда лучше оставить быстрый перевод.
        return len(out) <= 1.7 * len(src) + 10
    # Модель не должна «болтать»: перевод не длиннее оригинала в 2,5 раза (+запас для коротких надписей).
    return len(out) <= 2.5 * len(src) + 40
