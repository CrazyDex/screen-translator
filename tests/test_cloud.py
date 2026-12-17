"""Облачный перевод: запросы к сервисам (поддельный сервер), запасной офлайн, лимит, ключ, настройки."""
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest

from screen_translator import config
from screen_translator.core import cloud as C


class FakeService:
    """Сервер, который отвечает как OpenAI (/v1/chat/completions) и как Яндекс (/translate)."""

    def __init__(self):
        self.requests = []
        self.mode = "ok"          # ok | 401 | 500 | no_json_mode
        svc = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode())
                svc.requests.append((self.path, dict(self.headers), body))
                if svc.mode == "401":
                    return self._send(401, {"error": {"message": "Incorrect API key"}})
                if svc.mode == "500":
                    return self._send(500, {"error": "boom"})
                if svc.mode == "no_json_mode" and "response_format" in body:
                    return self._send(400, {"error": {"message": "Unknown field response_format"}})
                if self.path.endswith("/translate"):
                    return self._send(200, {"translations": [{"text": "РУ:" + t} for t in body["texts"]]})
                frags = json.loads(body["messages"][1]["content"])
                out = {k: svc.ru(v) for k, v in frags.items()}
                return self._send(200, {"choices": [{"message": {"content": "```json\n" + json.dumps(
                    out, ensure_ascii=False) + "\n```"}}]})

            def _send(self, code, obj):
                data = json.dumps(obj, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @staticmethod
    def ru(text):
        return {"Save game": "Сохранить игру", "Hello world": "Привет, мир",
                "The caravan reached the old fortress at dawn.": "На рассвете караван дошёл до старой крепости.",
                "Load": "Загрузить"}.get(text, "Перевод: " + text)

    def close(self):
        self.httpd.shutdown()


class FakeGlossary:
    version = "g1"
    proper = set()

    def hints(self, text):
        return [("caravan", "караван")] if "caravan" in text else []

    def lookup(self, text):
        return "Ок" if text == "OK" else None

    def fix(self, text):
        return text


@pytest.fixture
def svc():
    s = FakeService()
    yield s
    s.close()


def chat(svc, **kw):
    return C.CloudTranslator(C.Client("custom", "sk-test", url=svc.url + "/v1", model="m1"), FakeGlossary(), **kw)


def test_whole_screen_goes_in_one_request_with_glossary(svc):
    tr = chat(svc)
    texts = ["Save game", "The caravan reached the old fortress at dawn.", "OK"]
    got = tr.prefetch(texts)
    assert got["Save game"] == "Сохранить игру"
    assert got["OK"] == "Ок"  # из словаря, в облако не ушло
    assert len(svc.requests) == 1
    path, headers, body = svc.requests[0]
    assert path == "/v1/chat/completions" and headers["Authorization"] == "Bearer sk-test"
    assert body["model"] == "m1" and body["response_format"] == {"type": "json_object"}
    assert "caravan = караван" in body["messages"][0]["content"]
    assert json.loads(body["messages"][1]["content"]) == {"1": "Save game",
                                                         "2": "The caravan reached the old fortress at dawn."}
    # второй раз — из памяти переводов, без запроса
    assert tr.translate("Save game") == "Сохранить игру" and tr.cached("Save game") == "Сохранить игру"
    assert len(svc.requests) == 1


def test_yandex_request_shape(svc):
    tr = C.CloudTranslator(C.Client("yandex", "AQVN-key", url=svc.url + "/translate"), FakeGlossary())
    got = tr.prefetch(["Hello world", "The caravan reached the old fortress at dawn."])
    assert got["Hello world"] == "РУ:Hello world"
    path, headers, body = svc.requests[0]
    assert headers["Authorization"] == "Api-Key AQVN-key"
    assert body["sourceLanguageCode"] == "en" and body["targetLanguageCode"] == "ru"
    assert body["glossaryConfig"]["glossaryData"]["glossaryPairs"] == [
        {"sourceText": "caravan", "translatedText": "караван"}]


def test_bad_key_falls_back_and_stops_asking(svc):
    svc.mode = "401"
    st = []
    tr = chat(svc)
    tr.on_status = lambda c, t: st.append((c, t))
    assert tr.translate("Hello world") is None  # остаётся быстрый перевод
    assert st and st[0][0] == "error" and "Ключ" in st[0][1]
    tr.translate("Load")
    assert len(svc.requests) == 1, "с неподходящим ключом сервис больше не дёргаем"


def test_no_internet_falls_back_and_retries_later(svc, monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    dead = s.getsockname()[1]
    s.close()
    st = []
    tr = C.CloudTranslator(C.Client("custom", "k", url=f"http://127.0.0.1:{dead}/v1", model="m", timeout=2))
    tr.on_status = lambda c, t: st.append((c, t))
    assert tr.translate("Hello world") is None
    assert st[-1][0] == "warning" and "Облако недоступно" in st[-1][1]
    # связь вернулась, но пауза ещё идёт — не спрашиваем
    tr.client.url = svc.url + "/v1"
    assert tr.translate("Hello world") is None and not svc.requests
    tr._pause_until = 0  # пауза прошла
    assert tr.translate("Hello world") == "Привет, мир"
    assert st[-1][0] == "ready" and "снова работает" in st[-1][1]


def test_monthly_limit_and_usage_file(svc, tmp_path):
    usage = C.Usage(tmp_path / "u.json")
    st = []
    tr = chat(svc, usage=usage, limit_chars=20)
    tr.on_status = lambda c, t: st.append(c)
    assert tr.translate("Save game") == "Сохранить игру"
    assert C.Usage(tmp_path / "u.json").used() == len("Save game")
    assert tr.translate("The caravan reached the old fortress at dawn.") is None  # за лимитом
    assert len(svc.requests) == 1 and st == ["warning"]


def test_excluded_program_is_not_sent(svc):
    tr = chat(svc, blocked=lambda: True)
    assert tr.translate("Hello world") is None and not svc.requests


def test_service_without_json_mode(svc):
    svc.mode = "no_json_mode"
    tr = chat(svc)
    assert tr.translate("Hello world") == "Привет, мир"
    assert len(svc.requests) == 2 and "response_format" not in svc.requests[1][2]


def test_server_error_is_temporary(svc):
    svc.mode = "500"
    tr = chat(svc)
    assert tr.translate("Hello world") is None
    assert tr._pause_until > time.monotonic()
    assert tr._stopped is None


def test_label_loses_period_and_garbage_is_dropped(svc):
    tr = chat(svc)
    assert tr._post("Save game", "Сохранить игру.") == "Сохранить игру"
    assert tr._post("Save game", "I cannot help with that") is None
    assert tr._post("Save game", None) is None


def test_check_key(svc):
    ok, text = C.check_key("custom", "k", svc.url + "/v1", "m")
    assert ok and "Сохранить игру" in text
    svc.mode = "401"
    ok, text = C.check_key("custom", "k", svc.url + "/v1", "m")
    assert not ok and "ключ" in text.lower()
    ok, text = C.check_key("gemini", "", "", "")
    assert not ok and "ключ" in text


def test_key_is_not_stored_as_is():
    stored = C.protect("sk-secret-123")
    assert stored and "sk-secret-123" not in stored
    assert C.unprotect(stored) == "sk-secret-123"
    assert C.unprotect("garbage") == "" and C.protect("  ") == ""


def test_settings_normalize_cloud_fields():
    s = config.Settings(ai_engine="space", cloud_provider="nope", cloud_keys={"yandex": "b64:eA==", "x": "y", "gemini": 5},
                        cloud_limit_k=-5, cloud_exclude="Telegram.exe", cloud_models={"openai": " gpt-x ", "x": "y"})
    s.normalized()
    assert s.ai_engine == "local" and s.cloud_provider == "yandex"
    assert s.cloud_keys == {"yandex": "b64:eA=="} and s.cloud_limit_k == 0
    assert s.cloud_models == {"openai": "gpt-x"} and "Telegram.exe" in s.cloud_exclude
    assert "ai_engine" in config.PROFILE_KEYS


def test_engine_sends_short_labels_to_cloud_too():
    tr = C.CloudTranslator(C.Client("custom", "k", url="http://x/v1", model="m"))
    assert tr.wants("Save") and tr.wants("Load game") and not tr.wants("123 / 456")


def test_worker_shows_cloud_translation(svc):
    """Поток перевода с облаком вместо ИИ: в режиме «только ИИ» показывается перевод облака, одним запросом."""
    from screen_translator.core.capture import Frame, Monitor
    from screen_translator.core.engine import Result
    from screen_translator.core.layout import Block, Line
    from screen_translator.core.worker import CaptureSpec, Worker

    class Grabber:
        def grab(self, monitor, region=None):
            return Frame(np.full((200, 300, 3), 60, np.uint8), 0, 0, Monitor(1, 0, 0, 300, 200))

        def close(self):
            pass

    class Engine:
        devices = ("cpu", "cpu")
        llm = None
        translator = type("T", (), {"save_cache": lambda self: None, "glossary": None})()

        def process(self, frame, min_score=0.6, crops=None, keep=()):
            blocks = [Block([Line("Save game", (10, 10, 120, 30))], "Сохранение игры"),
                      Block([Line("Hello world", (10, 50, 120, 70))], "Здравствуй, мир")]
            pending = [i for i, b in enumerate(blocks) if self.llm is not None and not self.llm.cached(b.text)]
            return Result(blocks, frame.monitor, (0, 0, 300, 200), 1, 1, pending=pending)

    shown, statuses = [], []
    eng = Engine()
    w = Worker(lambda: eng, CaptureSpec(interval_ms=300), on_result=lambda r, k: shown.append((k, r)),
               on_status=lambda c, t: statuses.append((c, t)), make_grabber=Grabber,
               make_llm=lambda e: chat(svc))
    w.ai_only = True
    w.start()
    try:
        t0 = time.time()
        while time.time() - t0 < 5 and not any(t.startswith("Облачный перевод готов") for _, t in statuses):
            time.sleep(0.05)
        w.translate_now()
        t0 = time.time()
        while time.time() - t0 < 5 and not shown:
            time.sleep(0.05)
        assert shown, "перевод должен показаться"
        texts = [b.translation for b in shown[-1][1].blocks]
        assert texts == ["Сохранить игру", "Привет, мир"]
        assert len(svc.requests) == 1, "весь экран — одним запросом"
    finally:
        w.stop()
        w.join(3)


def test_settings_window_cloud_box(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QMessageBox

    from screen_translator import paths
    from screen_translator.core import glossary as G
    from screen_translator.ui.settings_window import SettingsWindow

    class Ctl(QObject):
        status_changed = Signal(str, str)
        running_changed = Signal(bool)
        update_state = Signal(str, str, int)
        settings_replaced = Signal()
        cuda_state = Signal(str, str, int)
        ai_state = Signal(str, str, int)

        def __init__(self):
            super().__init__()
            self.settings = config.Settings()
            self.running = False
            self.last_status = ("ready", "Готов")
            self.glossary_files = G.available(paths.builtin_glossaries_dir(), paths.user_glossary_file())
            self.applied = []

        def apply_settings(self, keys):
            self.applied.append(keys)

        def cuda_state_now(self):
            return "available", "", 0

        def ai_state_now(self):
            return "unsupported", "В этой сборке нет ИИ-переводчика.", 0

        def __getattr__(self, name):
            return lambda *a, **k: None

    ctl = Ctl()
    w = SettingsWindow(ctl)
    assert not w.cloud.group.isVisibleTo(w)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    w.cloud.engine.setCurrentIndex(1)
    assert ctl.settings.ai_engine == "local", "без согласия облако не включается"
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w.cloud.engine.setCurrentIndex(1)
    s = ctl.settings
    assert s.ai_engine == "cloud" and s.cloud_privacy_ok and s.ai and s.ai_show == "ai"
    assert w.cloud.group.isVisibleTo(w) and not w.ai_local.isVisibleTo(w)
    assert w.ai_check.isEnabled(), "в облаке ИИ работает и без llama-server"
    w.cloud.key.setText("AQVN-secret")
    w.cloud.key.editingFinished.emit()
    assert "AQVN-secret" not in s.cloud_keys["yandex"] and C.unprotect(s.cloud_keys["yandex"]) == "AQVN-secret"
    assert {"cloud_keys"} in ctl.applied
    w.cloud.provider.setCurrentIndex(list(C.PROVIDERS).index("custom"))
    assert s.cloud_provider == "custom" and w.cloud.key.text() == "" and w.cloud.url_row.isVisibleTo(w)
    w.cloud.url.setText("https://openrouter.ai/api/v1")
    w.cloud.url.editingFinished.emit()
    assert s.cloud_url == "https://openrouter.ai/api/v1"
    # свой сервер: свой адрес (не тот, что у «другого сервиса»), модель ai/fast, смена адреса сбрасывает отпечаток
    w.cloud.provider.setCurrentIndex(list(C.PROVIDERS).index("server"))
    assert w.cloud.url_row.isVisibleTo(w) and w.cloud.model_row.isVisibleTo(w) and w.cloud.url.text() == ""
    s.cloud_server_pin = "ab" * 32
    w.cloud.url.setText("https://10.0.0.1:8091")
    w.cloud.url.editingFinished.emit()
    assert s.cloud_server_url == "https://10.0.0.1:8091" and s.cloud_server_pin == ""
    assert s.cloud_url == "https://openrouter.ai/api/v1"
    w.cloud.provider.setCurrentIndex(list(C.PROVIDERS).index("custom"))
    assert w.cloud.url.text() == "https://openrouter.ai/api/v1"
    w.cloud.provider.setCurrentIndex(0)
    assert w.cloud.key.text() == "AQVN-secret"
    ctl.settings = config.Settings()
    w.reload_from_settings()
    assert w.cloud.engine.currentIndex() == 0 and not w.cloud.group.isVisibleTo(w)


def test_own_server_translates_and_pins_certificate(monkeypatch, tmp_path):
    """«Свой сервер»: настоящий server/st_translate по HTTPS (модели подменены), отпечаток запоминается."""
    import subprocess
    import threading
    import time as _t

    from server.st_translate import service

    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-days", "1", "-subj", "/CN=st", "-keyout", str(key), "-out", str(cert)],
                   check=True, capture_output=True)
    for k, v in {"ST_TOKEN": "tok", "ST_LISTEN": "127.0.0.1:0", "ST_IDLE": "30",
                 "ST_TLS_CERT": str(cert), "ST_TLS_KEY": str(key)}.items():
        monkeypatch.setenv(k, v)

    class Fast:
        def translate(self, texts):
            return [f"быстро:{t}" for t in texts]

    monkeypatch.setattr(service.Engines, "get_fast", lambda self: Fast())
    ports = []
    real = service.listening_socket

    def grab(cfg):
        sock = real(cfg)
        ports.append(sock.getsockname()[1])
        return sock

    monkeypatch.setattr(service, "listening_socket", grab)
    threading.Thread(target=service.serve, daemon=True).start()
    while not ports:
        _t.sleep(0.05)
    url = f"https://127.0.0.1:{ports[0]}"

    pins = []
    c = C.Client("server", "tok", url, "fast", on_pin=pins.append)
    assert c.check_config() is None
    assert c.translate(["Save game"]) == ["быстро:Save game"]
    assert len(pins) == 1 and len(pins[0]) == 64
    # тот же сертификат — работает; чужой отпечаток — отказ
    assert C.Client("server", "tok", url, "fast", pin=pins[0]).translate(["a"]) == ["быстро:a"]
    with pytest.raises(C.CloudError) as e:
        C.Client("server", "tok", url, "fast", pin="0" * 64).translate(["a"])
    assert e.value.kind == "auth"
    with pytest.raises(C.CloudError) as e:
        C.Client("server", "bad", url, "fast").translate(["a"])
    assert e.value.kind == "auth"
    assert C.Client("server", "tok", "http://x", "ai").check_config()
