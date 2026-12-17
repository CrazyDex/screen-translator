"""Сервис перевода EN→RU на процессоре сервера: Opus-MT (быстро) и TranslateGemma (ИИ, качественнее).

Главное правило: ресурсы заняты, только пока переводчиком пользуются.
- Процесс запускает systemd по первому запросу (socket activation, см. deploy/st-translate.socket).
  До этого не работает ничего — слушает только сам systemd, без потоков и памяти.
- Модели грузятся при первом запросе к ним (Opus-MT ≈0,5 с, TranslateGemma ≈2–5 с).
- ИИ (llama-server) выгружается через ST_AI_IDLE секунд без запросов к ИИ (по умолчанию 5 минут).
- Весь процесс завершается через ST_IDLE секунд без запросов (по умолчанию 10 минут) и освобождает всё.
  Следующий запрос снова разбудит его через systemd.
- Сколько ядер можно брать — задаёт systemd (AllowedCPUs, CPUQuota); число потоков — ST_THREADS.

Тексты не пишутся ни в журнал, ни на диск: в журнале только время, число строк и знаков, длительность.

API (заголовок Authorization: Bearer <ST_TOKEN>):
  POST /v1/translate  {"texts": ["...", ...], "engine": "fast" | "ai"}
                      → {"translations": [...], "engine": "fast" | "ai", "ms": 123}
       engine "ai": строки, которые ИИ не перевёл (ответ негодный), возвращаются быстрым переводом.
  GET  /health        → {"ok": true, "fast_loaded": bool, "ai_loaded": bool}  (без токена, не продлевает работу)

Настройки (переменные окружения):
  ST_TOKEN          обязательный токен доступа
  ST_MODEL_DIR      папка Opus-MT CT2 (model.bin, source.spm, target.spm, meta.json)
  ST_GGUF           файл TranslateGemma .gguf (без него engine "ai" отвечает 503)
  ST_LLAMA_SERVER   путь к llama-server
  ST_THREADS        потоков на перевод (6)
  ST_IDLE           секунд простоя до выхода процесса (600)
  ST_AI_IDLE        секунд простоя ИИ до его выгрузки (300)
  ST_LISTEN         адрес, если запуск не через systemd (127.0.0.1:8091)
  ST_TLS_CERT / ST_TLS_KEY   включить HTTPS прямо в сервисе (например, самоподписанный сертификат)
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

log = logging.getLogger("st_translate")

MAX_BODY = 256 * 1024
MAX_TEXTS = 300


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


class Config:
    def __init__(self):
        self.token = os.environ.get("ST_TOKEN", "")
        self.model_dir = Path(os.environ.get("ST_MODEL_DIR", "/srv/models/opus-mt-tc-big-en-ru"))
        self.gguf = Path(os.environ.get("ST_GGUF", "/srv/models/translategemma-4b-it.Q4_K_M.gguf"))
        self.llama_server = Path(os.environ.get("ST_LLAMA_SERVER", "/opt/llama.cpp/build/bin/llama-server"))
        self.threads = env_int("ST_THREADS", 6)
        self.idle = env_int("ST_IDLE", 600)
        self.ai_idle = env_int("ST_AI_IDLE", 300)
        self.listen = os.environ.get("ST_LISTEN", "127.0.0.1:8091")
        self.tls_cert = os.environ.get("ST_TLS_CERT", "")
        self.tls_key = os.environ.get("ST_TLS_KEY", "")


# ---------------------------------------------------------------- модели

def _glossary():
    from screen_translator.core import glossary
    files = glossary.available(ROOT / "screen_translator" / "glossaries")
    return glossary.build(files, {})


class LlamaProcess:
    """llama-server только на процессоре, слушает 127.0.0.1. Подходит как server для llm.LlmTranslator."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self.port = 0

    def start(self, timeout: float = 120) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        args = [str(self.cfg.llama_server), "-m", str(self.cfg.gguf), "--host", "127.0.0.1", "--port", str(self.port),
                "-c", "4096", "-np", "2", "-t", str(self.cfg.threads), "--no-webui", "-ngl", "0", "--device", "none"]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     stdin=subprocess.DEVNULL)
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self.proc.poll() is not None:
                raise RuntimeError("llama-server завершился при запуске")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=2) as r:
                    if r.status == 200:
                        return
            except OSError:
                pass
            time.sleep(0.3)
        self.stop()
        raise RuntimeError("llama-server не запустился вовремя")

    def complete(self, prompt: str, n_predict: int, timeout: float | None = None) -> str:
        body = json.dumps({"prompt": prompt, "n_predict": n_predict, "temperature": 0, "top_k": 1,
                           "stop": ["<end_of_turn>"], "cache_prompt": True}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/completion", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout or 120) as r:
            return json.loads(r.read()).get("content", "")

    def cancel(self) -> None:
        pass

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


class Engines:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._glossary = None
        self.fast = None           # screen_translator.core.translator.Translator
        self.ai = None             # screen_translator.core.llm.LlmTranslator
        self.llama: LlamaProcess | None = None
        self.ai_used = 0.0
        self.ai_sem = threading.Semaphore(2)   # столько же, сколько слотов -np у llama-server

    def glossary(self):
        if self._glossary is None:
            self._glossary = _glossary()
        return self._glossary

    def get_fast(self):
        with self._lock:
            if self.fast is None:
                from screen_translator.core.translator import Translator
                t0 = time.monotonic()
                # Один перевод идёт в 2 потока (так быстрее всего для одной строки), остальные ядра —
                # параллельным запросам. Translator сам ставит intra_threads; inter_threads у него 1.
                self.fast = Translator(self.cfg.model_dir, device="cpu", threads=min(self.cfg.threads, 4),
                                       glossary=self.glossary())
                log.info("Opus-MT загружен за %.1f с", time.monotonic() - t0)
            return self.fast

    def ai_available(self) -> bool:
        return self.cfg.gguf.exists() and self.cfg.llama_server.exists()

    def get_ai(self):
        with self._lock:
            self.ai_used = time.monotonic()
            if self.llama is None or not self.llama.alive():
                from screen_translator.core.llm import LlmTranslator
                t0 = time.monotonic()
                self.llama = LlamaProcess(self.cfg)
                self.llama.start()
                self.ai = LlmTranslator(self.llama, glossary=self.glossary())   # кэш только в памяти
                log.info("TranslateGemma запущен за %.1f с", time.monotonic() - t0)
            return self.ai

    def unload_ai_if_idle(self) -> None:
        with self._lock:
            if self.llama and time.monotonic() - self.ai_used > self.cfg.ai_idle:
                self.llama.stop()
                self.llama = self.ai = None
                log.info("TranslateGemma выгружен после простоя")

    def shutdown(self) -> None:
        with self._lock:
            if self.llama:
                self.llama.stop()
                self.llama = None


# ---------------------------------------------------------------- HTTP

class State:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.engines = Engines(cfg)
        self.last = time.monotonic()
        self.inflight = 0
        self.lock = threading.Lock()

    def begin(self):
        with self.lock:
            self.inflight += 1
            self.last = time.monotonic()

    def end(self):
        with self.lock:
            self.inflight -= 1
            self.last = time.monotonic()


def make_handler(state: State):
    cfg = state.cfg

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "st-translate"

        def log_message(self, fmt, *args):  # стандартный журнал пишет путь и адрес — не нужно
            pass

        def _send(self, code: int, obj: dict):
            data = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/health":
                e = state.engines
                self._send(200, {"ok": True, "fast_loaded": e.fast is not None,
                                 "ai_loaded": bool(e.llama and e.llama.alive()), "ai_available": e.ai_available()})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/v1/translate":
                return self._send(404, {"error": "not found"})
            auth = self.headers.get("Authorization", "")
            if not cfg.token or not hmac.compare_digest(auth.removeprefix("Bearer ").strip(), cfg.token):
                return self._send(401, {"error": "bad token"})
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                return self._send(413, {"error": "body too large"})
            try:
                body = json.loads(self.rfile.read(n))
                texts = body["texts"]
                engine = body.get("engine", "fast")
                if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts) or len(texts) > MAX_TEXTS:
                    raise ValueError
                if engine not in ("fast", "ai"):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self._send(400, {"error": "expected {texts: [str], engine: fast|ai}"})
            state.begin()
            t0 = time.monotonic()
            try:
                out = self._translate(texts, engine)
            except RuntimeError as e:
                log.warning("перевод не удался: %s", e)
                return self._send(503, {"error": str(e)})
            finally:
                state.end()
            ms = round((time.monotonic() - t0) * 1000)
            log.info("%s: %d строк, %d знаков, %d мс", engine, len(texts), sum(map(len, texts)), ms)
            self._send(200, {"translations": out, "engine": engine, "ms": ms})

        def _translate(self, texts: list[str], engine: str) -> list[str]:
            eng = state.engines
            fast = eng.get_fast().translate(texts)
            if engine == "fast":
                return fast
            if not eng.ai_available():
                raise RuntimeError("ИИ-модель на сервере не установлена")
            ai = eng.get_ai()

            def one(pair):
                src, f = pair
                with eng.ai_sem:   # не больше двух абзацев сразу — по числу слотов llama-server
                    r = ai.translate(src) if src.strip() else src
                    eng.ai_used = time.monotonic()
                return r if r else f

            with ThreadPoolExecutor(2) as ex:
                return list(ex.map(one, zip(texts, fast)))

    return Handler


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Оборванные соединения и чужие TLS-рукопожатия (сканеры портов) — не ошибки сервиса.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ssl.SSLError, ConnectionError, TimeoutError)):
            log.debug("соединение оборвано: %s", type(exc).__name__)
            return
        log.exception("ошибка обработки запроса")


def listening_socket(cfg: Config) -> socket.socket:
    """Сокет от systemd (socket activation) или свой."""
    if os.environ.get("LISTEN_PID") == str(os.getpid()) and int(os.environ.get("LISTEN_FDS", "0")) >= 1:
        s = socket.socket(fileno=3)
        log.info("Сокет от systemd")
        return s
    host, _, port = cfg.listen.rpartition(":")
    s = socket.create_server((host or "127.0.0.1", int(port)))
    log.info("Слушаю %s", cfg.listen)
    return s


def serve(cfg: Config | None = None) -> None:
    cfg = cfg or Config()
    if not cfg.token:
        sys.exit("Нужен ST_TOKEN")
    state = State(cfg)
    srv = Server(("127.0.0.1", 0), make_handler(state), bind_and_activate=False)
    srv.socket.close()
    sock = listening_socket(cfg)
    if cfg.tls_cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cfg.tls_cert, cfg.tls_key or None)
        sock = ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
    srv.socket = sock
    srv.daemon_threads = True

    def watchdog():
        while True:
            time.sleep(5)
            state.engines.unload_ai_if_idle()
            with state.lock:
                idle = state.inflight == 0 and time.monotonic() - state.last > cfg.idle
            if idle:
                log.info("Простой %d с — выхожу и освобождаю ресурсы", cfg.idle)
                state.engines.shutdown()
                srv.shutdown()
                return

    def on_term(*_):
        state.engines.shutdown()
        os._exit(0)

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, on_term)
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        state.engines.shutdown()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    serve()
