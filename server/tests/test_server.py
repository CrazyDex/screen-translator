"""Сервер подписки: вход по коду, пробный период, лимит, пересылка в ИИ, ошибки — и вся цепочка с программой."""
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

httpx = pytest.importorskip("httpx")
pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from st_server.app import Config, create_app  # noqa: E402


class Upstream:
    def __init__(self):
        self.calls = []
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.calls.append((request.headers.get("authorization"), body))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "key sk-upstream-secret is bad"}})
        frags = json.loads(body["messages"][1]["content"])
        out = {k: "Перевод: " + v for k, v in frags.items()}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(out, ensure_ascii=False)}}]})


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = Config()
    cfg.db = str(tmp_path / "st.db")
    cfg.upstream_url, cfg.upstream_key, cfg.upstream_model = "https://ai.example/v1", "sk-upstream-secret", "m-up"
    cfg.admin_token, cfg.trial_chars, cfg.month_chars, cfg.rpm = "adm", 50, 1000, 100
    up, codes = Upstream(), {}
    app = create_app(cfg, transport=httpx.MockTransport(up.handler), send_code=lambda e, c: codes.__setitem__(e, c))
    return TestClient(app), up, codes, cfg, app


def login(c, codes, email="a@b.ru"):
    assert c.post("/auth/start", json={"email": email}).status_code == 200
    r = c.post("/auth/finish", json={"email": email, "code": codes[email]})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


def ask(text):
    return {"model": "whatever", "messages": [{"role": "system", "content": "sys"},
                                             {"role": "user", "content": json.dumps({"1": text})}]}


def test_login_trial_and_translate(env):
    c, up, codes, cfg, _ = env
    assert c.post("/auth/start", json={"email": "nope"}).status_code == 400
    h = login(c, codes)
    assert c.post("/auth/start", json={"email": "z@b.ru"}).status_code == 200
    assert c.post("/auth/start", json={"email": "z@b.ru"}).status_code == 429  # код не чаще раза в минуту
    acc = c.get("/account", headers=h).json()
    assert acc["plan"] == "trial" and acc["active"] and acc["limit"] == 50
    r = c.post("/v1/chat/completions", headers=h, json=ask("Save"))
    assert r.status_code == 200 and "Перевод: Save" in r.json()["choices"][0]["message"]["content"]
    auth, body = up.calls[0]
    assert auth == "Bearer sk-upstream-secret" and body["model"] == "m-up"  # ключ и модель — серверные
    assert c.get("/account", headers=h).json()["used"] == len(json.dumps({"1": "Save"}))


def test_wrong_code_and_token(env):
    c, up, codes, cfg, _ = env
    c.post("/auth/start", json={"email": "x@y.ru"})
    assert c.post("/auth/finish", json={"email": "x@y.ru", "code": "000000" if codes["x@y.ru"] != "000000" else "111111"}).status_code == 400
    assert c.post("/v1/chat/completions", headers={"Authorization": "Bearer st_fake"}, json=ask("a")).status_code == 401


def test_trial_limit_then_subscription(env):
    c, up, codes, cfg, _ = env
    h = login(c, codes)
    long = "x" * 60
    r = c.post("/v1/chat/completions", headers=h, json=ask(long))
    assert r.status_code == 429 and r.json()["error"]["type"] == "quota"
    assert c.post("/admin/grant", json={"email": "a@b.ru", "days": 30}).status_code == 403
    g = c.post("/admin/grant", headers={"Authorization": "Bearer adm"}, json={"email": "a@b.ru", "days": 30}).json()
    assert g["plan"] == "subscription" and g["limit"] == 1000
    assert c.post("/v1/chat/completions", headers=h, json=ask(long)).status_code == 200


def test_expired_and_upstream_errors_do_not_leak(env):
    c, up, codes, cfg, app = env
    h = login(c, codes)
    up.status = 401
    r = c.post("/v1/chat/completions", headers=h, json=ask("a"))
    assert r.status_code == 502 and "sk-upstream-secret" not in r.text
    assert c.get("/account", headers=h).json()["used"] == 0, "неудачный запрос не списывается"
    app.state.store._run("UPDATE accounts SET trial_until=0")
    r = c.post("/v1/chat/completions", headers=h, json=ask("a"))
    assert r.status_code == 402 and r.json()["error"]["type"] == "subscription"


def test_rate_limit(env):
    c, up, codes, cfg, _ = env
    cfg.rpm = 2
    h = login(c, codes)
    assert c.post("/v1/chat/completions", headers=h, json=ask("a")).status_code == 200
    assert c.post("/v1/chat/completions", headers=h, json=ask("b")).status_code == 200
    assert c.post("/v1/chat/completions", headers=h, json=ask("c")).status_code == 429


def test_program_translates_through_the_server(env):
    """Вся цепочка: облачный модуль программы («другой сервис, совместимый с OpenAI») → сервер → ИИ."""
    uvicorn = pytest.importorskip("uvicorn")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from screen_translator.core import cloud as C

    c, up, codes, cfg, app = env
    h = login(c, codes)
    token = h["Authorization"].split()[1]
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    t0 = time.time()
    while not server.started and time.time() - t0 < 10:
        time.sleep(0.05)
    try:
        tr = C.CloudTranslator(C.Client("custom", token, url=f"http://127.0.0.1:{port}/v1", model="any"))
        got = tr.prefetch(["Save game", "Load"])
        assert got == {"Save game": "Перевод: Save game", "Load": "Перевод: Load"}
        ok, text = C.check_key("custom", "st_wrong", f"http://127.0.0.1:{port}/v1", "any")
        assert not ok and "ключ" in text
    finally:
        server.should_exit = True
