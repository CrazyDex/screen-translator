"""Локальный сервер для расширения браузера: расширение присылает абзацы страницы, программа переводит.

Слушает только 127.0.0.1 — с других компьютеров к нему не подключиться. Переводить просят только
расширения браузера (заголовок Origin «chrome-extension://…»): обычный сайт, открытый в браузере, сервером
воспользоваться не может — браузер всегда указывает его адрес в Origin, и такой запрос отклоняется.
Заголовок Host проверяется, чтобы чужой сайт не обошёл защиту подменой адреса в DNS.

    GET  /v1/status     — программа запущена? есть ли ИИ, какой режим сайтов
    POST /v1/translate  — {"items": [{"text": "...", "lang": "en"}], "quality": "fast"|"ai"}
                          → {"items": [{"text": "...", "engine": "fast"}]}
"""
from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

log = logging.getLogger(__name__)

PORTS = (47615, 47616, 47617)   # расширение пробует их по очереди (вдруг первый занят другой программой)
MAX_BODY = 2_000_000
MAX_ITEMS = 64
EXT_ORIGINS = ("chrome-extension://", "extension://", "moz-extension://")


class PageServer:
    """status() → dict для /v1/status; translate(items, quality) → list[dict] (вызывается из потоков сервера)."""

    def __init__(self, status: Callable[[], dict], translate: Callable[[list, str], list], version: str = ""):
        self.status = status
        self.translate = translate
        self.version = version
        self.port = 0
        self.last_seen = 0.0        # когда расширение обращалось последний раз (time.monotonic)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        # Очередь: быстрые переводы не ждут медленный ИИ (на процессоре абзац — до 20 секунд).
        self._busy = {"fast": threading.Semaphore(2), "ai": threading.Semaphore(1)}

    def start(self, ports=PORTS) -> bool:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "ScreenTranslator"

            def log_message(self, fmt, *args):  # noqa: N802 — журнал http.server не нужен
                pass

            def _host_ok(self) -> bool:
                host = (self.headers.get("Host") or "").strip().lower()
                return host in (f"127.0.0.1:{server.port}", f"localhost:{server.port}")

            def _origin(self) -> str:
                return (self.headers.get("Origin") or "").strip()

            def _origin_ok(self) -> bool:
                o = self._origin()
                # Без Origin приходят запросы не из браузера (программы на этом же компьютере, проверки).
                return not o or o.startswith(EXT_ORIGINS)

            def _send(self, code: int, obj) -> None:
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                o = self._origin()
                if o.startswith(EXT_ORIGINS):
                    self.send_header("Access-Control-Allow-Origin", o)
                    self.send_header("Vary", "Origin")
                self.end_headers()
                self.wfile.write(data)

            def do_OPTIONS(self):  # noqa: N802
                if not (self._host_ok() and self._origin().startswith(EXT_ORIGINS)):
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", self._origin())
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Access-Control-Max-Age", "600")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):  # noqa: N802
                if not (self._host_ok() and self._origin_ok()):
                    return self._send(403, {"error": "forbidden"})
                if self.path.split("?")[0] != "/v1/status":
                    return self._send(404, {"error": "not found"})
                if self._origin():
                    server.last_seen = time.monotonic()
                try:
                    st = dict(server.status())
                except Exception as e:  # noqa: BLE001
                    log.exception("статус для расширения")
                    st = {"ready": False, "message": str(e)}
                st.update({"app": "ScreenTranslator", "version": server.version, "api": 1})
                self._send(200, st)

            def do_POST(self):  # noqa: N802
                if not (self._host_ok() and self._origin_ok()):
                    return self._send(403, {"error": "forbidden"})
                if self.path.split("?")[0] != "/v1/translate":
                    return self._send(404, {"error": "not found"})
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if n < 0 or n > MAX_BODY:
                    return self._send(413, {"error": "too large"})
                try:
                    req = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                    items = req.get("items")
                    if not isinstance(items, list) or len(items) > MAX_ITEMS:
                        raise ValueError("items")
                    items = [i if isinstance(i, dict) else {} for i in items]
                    quality = req.get("quality") if req.get("quality") in ("fast", "ai") else "fast"
                except (ValueError, AttributeError, UnicodeDecodeError):
                    return self._send(400, {"error": "bad request"})
                if self._origin():
                    server.last_seen = time.monotonic()
                with server._busy[quality]:
                    t0 = time.monotonic()
                    try:
                        out = server.translate(items, quality)
                        log.debug("страница: %d абзацев (%s) за %.1f с", len(items), quality, time.monotonic() - t0)
                    except Exception as e:  # noqa: BLE001
                        log.exception("перевод для расширения")
                        return self._send(503, {"error": "not ready", "message": str(e)})
                self._send(200, {"items": out})

        for port in ports:
            try:
                httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            except OSError as e:
                log.info("порт %d для расширения занят: %s", port, e)
                continue
            httpd.daemon_threads = True
            self._httpd, self.port = httpd, port
            self._thread = threading.Thread(target=httpd.serve_forever, name="page-server", daemon=True)
            self._thread.start()
            log.info("Сервер для расширения браузера: http://127.0.0.1:%d", port)
            return True
        log.warning("Сервер для расширения браузера не запустился: все порты заняты")
        return False

    def extension_active(self, within_s: float = 90.0) -> bool:
        return self.last_seen > 0 and time.monotonic() - self.last_seen < within_s

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
