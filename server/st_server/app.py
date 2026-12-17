"""Сервер подписки Screen Translator: посредник между программой и облачным ИИ.

Программа ходит сюда так же, как к любому сервису, совместимому с OpenAI (POST /v1/chat/completions),
только вместо ключа ИИ передаёт токен своего аккаунта. Сервер проверяет подписку и лимит, пересылает
запрос настоящему сервису своим ключом (ключ ИИ есть только на сервере) и считает знаки.

Тексты пользователей сервер не хранит и не пишет в журнал: только счётчик знаков и время запроса.

Настройки — переменные окружения (см. README.md):
  ST_DB              путь к базе SQLite (по умолчанию st.db)
  ST_UPSTREAM_URL    адрес ИИ до /chat/completions (по умолчанию Gemini, совместимый с OpenAI)
  ST_UPSTREAM_KEY    ключ ИИ
  ST_UPSTREAM_MODEL  модель (по умолчанию gemini-2.5-flash-lite); модель из запроса программы не берётся
  ST_ADMIN_TOKEN     токен для служебных команд (выдать подписку вручную)
  ST_TRIAL_DAYS      пробный период, дней (7)
  ST_TRIAL_CHARS     знаков на пробный период (100 000)
  ST_MONTH_CHARS     знаков в месяц по подписке (3 000 000)
  ST_RPM             запросов в минуту на аккаунт (60)
  ST_SMTP_*          отправка кодов входа на почту (без них код пишется в журнал — только для проверки)
"""
from __future__ import annotations

import json
import logging
import os
import time

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from st_server import mailer
from st_server.store import Store

log = logging.getLogger("st_server")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


class Config:
    def __init__(self):
        self.db = os.environ.get("ST_DB", "st.db")
        self.upstream_url = os.environ.get("ST_UPSTREAM_URL",
                                           "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
        self.upstream_key = os.environ.get("ST_UPSTREAM_KEY", "")
        self.upstream_model = os.environ.get("ST_UPSTREAM_MODEL", "gemini-2.5-flash-lite")
        self.admin_token = os.environ.get("ST_ADMIN_TOKEN", "")
        self.trial_days = _env_int("ST_TRIAL_DAYS", 7)
        self.trial_chars = _env_int("ST_TRIAL_CHARS", 100_000)
        self.month_chars = _env_int("ST_MONTH_CHARS", 3_000_000)
        self.rpm = _env_int("ST_RPM", 60)


class StartIn(BaseModel):
    email: str


class FinishIn(BaseModel):
    email: str
    code: str


class GrantIn(BaseModel):
    email: str
    days: int


def create_app(cfg: Config | None = None, transport: httpx.AsyncBaseTransport | None = None,
               send_code=None) -> FastAPI:
    cfg = cfg or Config()
    store = Store(cfg.db)
    send_code = send_code or mailer.send_code
    app = FastAPI(title="Screen Translator", docs_url=None, redoc_url=None)
    client = httpx.AsyncClient(timeout=30, transport=transport)
    hits: dict[int, list[float]] = {}

    def err(status: int, kind: str, text: str):
        # Ответ в виде ошибки OpenAI: программа покажет text человеку
        return JSONResponse({"error": {"type": kind, "message": text}}, status_code=status)

    def account(authorization: str = Header("")):
        token = authorization.removeprefix("Bearer ").strip()
        acc = store.account_by_token(token) if token else None
        if acc is None:
            raise HTTPException(401, "Войдите в аккаунт заново")
        return acc

    # ---------- вход по почте ----------
    @app.post("/auth/start")
    def auth_start(body: StartIn):
        email = body.email.strip().lower()
        if "@" not in email or len(email) > 200:
            raise HTTPException(400, "Неверный адрес почты")
        code = store.new_code(email)
        if code is None:
            raise HTTPException(429, "Код уже отправлен, подождите минуту")
        send_code(email, code)
        return {"ok": True}

    @app.post("/auth/finish")
    def auth_finish(body: FinishIn):
        email = body.email.strip().lower()
        if not store.check_code(email, body.code.strip()):
            raise HTTPException(400, "Код не подошёл или устарел")
        acc = store.get_or_create(email, trial_days=cfg.trial_days)
        return {"token": store.new_token(acc["id"])}

    @app.get("/account")
    def get_account(acc=Depends(account)):
        return _account_view(store, cfg, acc)

    # ---------- перевод ----------
    @app.post("/v1/chat/completions")
    async def chat(request: Request, acc=Depends(account)):
        view = _account_view(store, cfg, acc)
        if not view["active"]:
            return err(402, "subscription", "Подписка закончилась — продлите её в программе")
        now = time.monotonic()
        recent = [t for t in hits.get(acc["id"], []) if now - t < 60]
        if len(recent) >= cfg.rpm:
            return err(429, "rate_limit", "Слишком много запросов, подождите немного")
        recent.append(now)
        hits[acc["id"]] = recent
        try:
            body = await request.json()
        except (ValueError, json.JSONDecodeError):
            return err(400, "bad_request", "Запрос не JSON")
        chars = _user_chars(body)
        if view["used"] + chars > view["limit"]:
            return err(429, "quota", "Лимит знаков на этот месяц исчерпан")
        body["model"] = cfg.upstream_model
        body.pop("stream", None)
        try:
            r = await client.post(cfg.upstream_url + "/chat/completions", json=body,
                                  headers={"Authorization": f"Bearer {cfg.upstream_key}"})
        except httpx.HTTPError as e:
            log.warning("ИИ не ответил: %s", type(e).__name__)
            return err(502, "upstream", "Сервис перевода временно не отвечает")
        if r.status_code >= 400:
            # Подробности ошибки ИИ (там может быть наш ключ или текст пользователя) наружу не отдаём
            log.warning("ИИ ответил ошибкой %s", r.status_code)
            code = 502 if r.status_code >= 500 or r.status_code in (401, 403) else r.status_code
            return err(code, "upstream", f"Сервис перевода ответил ошибкой {r.status_code}")
        store.add_usage(acc["id"], chars)
        return JSONResponse(r.json())

    # ---------- служебное ----------
    @app.post("/admin/grant")
    def grant(body: GrantIn, authorization: str = Header("")):
        if not cfg.admin_token or authorization.removeprefix("Bearer ").strip() != cfg.admin_token:
            raise HTTPException(403, "Нет доступа")
        acc = store.get_or_create(body.email.strip().lower(), trial_days=cfg.trial_days)
        store.extend(acc["id"], body.days)
        return _account_view(store, cfg, store.account_by_id(acc["id"]))

    @app.get("/health")
    def health():
        return {"ok": True}

    app.state.store = store
    return app


def _user_chars(body: dict) -> int:
    n = 0
    for m in body.get("messages") or []:
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            n += len(c) if isinstance(c, str) else sum(len(p.get("text", "")) for p in c or [] if isinstance(p, dict))
    return n


def _account_view(store: Store, cfg: Config, acc: dict) -> dict:
    now = time.time()
    paid = acc["paid_until"] > now
    trial = not paid and acc["trial_until"] > now
    limit = cfg.month_chars if paid else (cfg.trial_chars if trial else 0)
    used = store.usage(acc["id"], trial=trial)
    return {"email": acc["email"], "plan": "subscription" if paid else ("trial" if trial else "none"),
            "active": paid or trial, "until": int(acc["paid_until"] if paid else acc["trial_until"]),
            "used": used, "limit": limit}
