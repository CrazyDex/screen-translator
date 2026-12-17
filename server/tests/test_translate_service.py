"""Сервис перевода без моделей: токен, проверка запроса, выход по простою, откат ИИ на быстрый перевод."""
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from server.st_translate import service


class FakeFast:
    def translate(self, texts):
        return [f"быстро:{t}" for t in texts]


class FakeAi:
    def translate(self, text):
        return None if text == "bad" else f"ии:{text}"


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setenv("ST_TOKEN", "tok")
    monkeypatch.setenv("ST_LISTEN", "127.0.0.1:0")
    monkeypatch.setenv("ST_IDLE", "2")
    monkeypatch.setattr(service.Engines, "get_fast", lambda self: FakeFast())
    monkeypatch.setattr(service.Engines, "get_ai", lambda self: FakeAi())
    monkeypatch.setattr(service.Engines, "ai_available", lambda self: True)
    ports = []
    real = service.listening_socket

    def grab(cfg):
        s = real(cfg)
        ports.append(s.getsockname()[1])
        return s

    monkeypatch.setattr(service, "listening_socket", grab)
    t = threading.Thread(target=service.serve, daemon=True)
    t.start()
    while not ports:
        time.sleep(0.05)
    return t, f"http://127.0.0.1:{ports[0]}"


def post(url, body, token="tok"):
    req = urllib.request.Request(url + "/v1/translate", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_translate_and_idle_exit(run):
    t, url = run
    assert post(url, {"texts": ["a"]}, token="bad")[0] == 401
    assert post(url, {"texts": "a"})[0] == 400
    assert post(url, {"texts": ["a"], "engine": "x"})[0] == 400
    code, r = post(url, {"texts": ["a", "b"]})
    assert code == 200 and r["translations"] == ["быстро:a", "быстро:b"]
    code, r = post(url, {"texts": ["a", "bad"], "engine": "ai"})
    assert r["translations"] == ["ии:a", "быстро:bad"]
    t.join(15)
    assert not t.is_alive(), "после простоя процесс должен завершиться"
