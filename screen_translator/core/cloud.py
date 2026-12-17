"""Облачный перевод: текст, распознанный на этом компьютере, переводит внешний сервис по интернету.

Зачем: ИИ-переводчику на компьютере нужно ≈3–4 ГБ видеопамяти или много времени процессора. В облаке
перевод того же уровня (а у больших ИИ — лучше) идёт за 0,5–1,5 с и не нагружает компьютер вовсе.
Распознавание остаётся на компьютере, на сервис уходит только текст, без снимков экрана.

Облачный переводчик подставляется туда же, где работает ИИ на компьютере (engine.llm): быстрый
офлайн-перевод (Opus-MT) по-прежнему считается сразу и остаётся запасным. Нет интернета, ключ не подошёл,
кончился лимит, программа в списке исключений — показываем офлайн-перевод, облако пробуем снова позже.

Сервисы:
- Яндекс Переводчик (Yandex Cloud, ключ API сервисного аккаунта) — работает из России, оплата картой РФ;
- Свой сервер (server/st_translate): тот же Opus-MT или TranslateGemma, только на процессоре сервера;
  сервер запускается по первому запросу и сам выгружается после простоя.
- Gemini (Google), OpenAI и любой сервис, совместимый с OpenAI (OpenRouter, российские посредники,
  свой сервер подписки) — один и тот же протокол /chat/completions: весь экран уходит одним запросом,
  ИИ видит фразы вместе и переводит их в общем контексте, со словарём терминов.

Ключ хранится в настройках зашифрованным средствами Windows (DPAPI): расшифровать его можно только под
той же учётной записью Windows на этом компьютере.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from screen_translator.core.glossary import keep_signs
from screen_translator.core.llm import _hint_case, _plausible, is_label

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- сервисы
@dataclass(frozen=True)
class Provider:
    id: str
    title: str
    kind: str                 # yandex | chat
    url: str = ""             # адрес API (для chat — до /chat/completions)
    model: str = ""           # модель по умолчанию
    rub_per_m: float = 0.0    # примерно рублей за 1 млн знаков оригинала (для счётчика расходов)
    key_help: str = ""        # где взять ключ
    key_url: str = ""


PROVIDERS: dict[str, Provider] = {p.id: p for p in (
    Provider("yandex", "Яндекс Переводчик", "yandex",
             url="https://translate.api.cloud.yandex.net/translate/v2/translate", rub_per_m=400,
             key_help="Yandex Cloud → сервисный аккаунт с ролью ai.translate.user → «Создать API-ключ».\n"
                      "Работает из России без VPN, оплата российской картой. ≈400 ₽ за 1 млн знаков.",
             key_url="https://yandex.cloud/ru/docs/translate/operations/sa-api-key"),
    Provider("gemini", "Google Gemini", "chat",
             url="https://generativelanguage.googleapis.com/v1beta/openai", model="gemini-2.5-flash-lite",
             rub_per_m=25,
             key_help="Google AI Studio → «Get API key». Есть бесплатный уровень. Из России нужен VPN.\n"
                      "≈25 ₽ за 1 млн знаков на платном уровне.",
             key_url="https://aistudio.google.com/apikey"),
    Provider("openai", "OpenAI (ChatGPT)", "chat", url="https://api.openai.com/v1", model="gpt-6-luna",
             rub_per_m=30,
             key_help="platform.openai.com → API keys. Из России нужен VPN и зарубежная карта.\n"
                      "≈30 ₽ за 1 млн знаков.",
             key_url="https://platform.openai.com/api-keys"),
    Provider("custom", "Другой сервис, совместимый с OpenAI", "chat", url="", model="",
             key_help="Любой сервис с API как у OpenAI: OpenRouter, российские посредники (оплата в рублях),\n"
                      "свой сервер. Укажите адрес API (обычно оканчивается на /v1), модель и ключ.",
             key_url="https://openrouter.ai/keys"),
    # Свой сервер перевода (server/st_translate) на сервере Дениса: Opus-MT и TranslateGemma на процессоре.
    # Модель: ai — TranslateGemma (качественнее, 1–5 с на абзац), fast — Opus-MT (быстро).
    Provider("server", "Свой сервер (HOSTKEY)", "st", url="", model="ai",
             key_help="Свой сервер перевода. Адрес вида https://адрес-сервера:8091, ключ — токен из\n"
                      "/etc/st-translate.env на сервере. Сертификат сервера запоминается при первом подключении.",
             key_url="https://github.com/CrazyDex/screen-translator/tree/main/server"),
)}
DEFAULT_PROVIDER = "yandex"
# Программы, текст из которых никогда не уходит в облако: менеджеры паролей и мессенджеры.
DEFAULT_EXCLUDE = ["KeePass.exe", "KeePassXC.exe", "1Password.exe", "Bitwarden.exe", "Telegram.exe",
                   "WhatsApp.exe", "Signal.exe"]


class CloudError(Exception):
    """kind: auth (ключ не подошёл) | quota (лимит или деньги на счёте) | net (нет связи) | bad (ответ не разобрать)."""

    def __init__(self, kind: str, text: str):
        super().__init__(text)
        self.kind = kind


# ---------------------------------------------------------------- ключ
_DPAPI = "dpapi:"
_PLAIN = "b64:"   # не Windows (разработка, тесты): шифровать нечем — только чтобы ключ не лежал как есть


def protect(secret: str) -> str:
    secret = (secret or "").strip()
    if not secret:
        return ""
    if sys.platform == "win32":
        try:
            return _DPAPI + base64.b64encode(_dpapi(secret.encode("utf-8"), True)).decode("ascii")
        except OSError as e:
            log.warning("Ключ не зашифровался средствами Windows: %s", e)
    return _PLAIN + base64.b64encode(secret.encode("utf-8")).decode("ascii")


def unprotect(stored: str) -> str:
    stored = stored or ""
    try:
        if stored.startswith(_DPAPI):
            return _dpapi(base64.b64decode(stored[len(_DPAPI):]), False).decode("utf-8")
        if stored.startswith(_PLAIN):
            return base64.b64decode(stored[len(_PLAIN):]).decode("utf-8")
    except (OSError, ValueError) as e:
        # Настройки перенесли на другой компьютер или в другую учётную запись — ключ придётся ввести заново.
        log.warning("Сохранённый ключ облака не расшифровался: %s", e)
    return ""


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    entropy_raw = b"ScreenTranslator.cloud"
    ebuf = ctypes.create_string_buffer(entropy_raw, len(entropy_raw))
    entropy = Blob(len(entropy_raw), ctypes.cast(ebuf, ctypes.POINTER(ctypes.c_char)))
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    # 0x1 — CRYPTPROTECT_UI_FORBIDDEN: никаких окон Windows
    if not fn(ctypes.byref(src), None, ctypes.byref(entropy), None, None, 0x1, ctypes.byref(out)):
        raise OSError(ctypes.GetLastError(), "DPAPI")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


# ---------------------------------------------------------------- расход за месяц
class Usage:
    """Сколько знаков ушло в облако в этом месяце. Файл в папке данных, чтобы лимит пережил перезапуск."""

    def __init__(self, path: Path | None):
        self.path = path
        self.month = time.strftime("%Y-%m")
        self.chars = 0
        self._lock = threading.Lock()
        if path and path.exists():
            try:
                raw = json.loads(path.read_text("utf-8"))
                if raw.get("month") == self.month:
                    self.chars = int(raw.get("chars", 0))
            except (OSError, ValueError, TypeError):
                pass

    def _roll(self) -> None:
        m = time.strftime("%Y-%m")
        if m != self.month:
            self.month, self.chars = m, 0

    def used(self) -> int:
        with self._lock:
            self._roll()
            return self.chars

    def add(self, n: int) -> None:
        with self._lock:
            self._roll()
            self.chars += n
            if self.path:
                try:
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text(json.dumps({"month": self.month, "chars": self.chars}), "utf-8")
                    os.replace(tmp, self.path)
                except OSError:
                    pass


# ---------------------------------------------------------------- запросы
def _ssl_ctx():
    from screen_translator.updater import _ctx
    return _ctx()


def _post(url: str, body: dict, headers: dict, timeout: float) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "ScreenTranslator",
                                          **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx() if url.startswith("https") else None) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:600]
        except Exception:  # noqa: BLE001
            detail = ""
        raise _http_error(e.code, detail) from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise CloudError("net", f"нет связи с сервисом ({getattr(e, 'reason', e)})") from None
    except ValueError:
        raise CloudError("bad", "сервис ответил не JSON") from None


def _http_error(code: int, detail: str) -> CloudError:
    low = detail.lower()
    if code in (401, 403):
        if "location" in low or "region" in low or "country" in low:
            return CloudError("geo", "сервис недоступен из вашей страны — нужен VPN или другой сервис")
        return CloudError("auth", "ключ не подошёл")
    if code == 402 or "insufficient" in low or "billing" in low or "balance" in low:
        return CloudError("quota", "на счёте сервиса закончились деньги")
    if code == 429:
        return CloudError("quota", "сервис просит подождать: слишком много запросов или кончилась квота")
    if code == 400 and ("api key" in low or "api_key" in low):
        return CloudError("auth", "ключ не подошёл")
    if code >= 500:
        return CloudError("net", f"сервис временно не отвечает (ошибка {code})")
    return CloudError("bad", f"сервис отказал (ошибка {code}): {detail[:200]}")


SYSTEM = (
    "You translate text captured from a computer screen (a game, a website or a program) from English into "
    "Russian. The user message is a JSON object of numbered fragments from one screen; they share context. "
    "Reply with a JSON object with exactly the same keys, each value being the Russian translation of that "
    "fragment.\n"
    "Rules:\n"
    "- Translate naturally, the way a professional Russian localizer of games and software would.\n"
    "- Short labels (menu items, buttons, table cells, stats) stay short labels: no added words, no final period.\n"
    "- Keep numbers, hotkeys, placeholders, URLs, file names and symbols exactly as they are.\n"
    "- A proper name or a fragment that cannot be translated is returned unchanged.\n"
    "- Never add comments, explanations or quotes.")


def _parse_json_obj(text: str) -> dict:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t)
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b < a:
        raise CloudError("bad", "ответ ИИ не похож на JSON")
    try:
        obj = json.loads(t[a:b + 1])
    except ValueError:
        raise CloudError("bad", "ответ ИИ не разобрать") from None
    if not isinstance(obj, dict):
        raise CloudError("bad", "ответ ИИ не похож на JSON")
    return obj


class Client:
    """Один запрос к сервису: список фраз → список переводов (тот же порядок, None — нет перевода)."""

    def __init__(self, provider: str, key: str, url: str = "", model: str = "", timeout: float = 12.0,
                 pin: str = "", on_pin: Callable[[str], None] | None = None):
        self.p = PROVIDERS.get(provider) or PROVIDERS[DEFAULT_PROVIDER]
        self.key = (key or "").strip()
        self.url = (url or self.p.url).strip().rstrip("/")
        self.model = (model or self.p.model).strip()
        self.timeout = timeout
        self._json_mode = True
        # Свой сервер: самоподписанный сертификат. Запоминаем его отпечаток при первом подключении
        # (как ssh) и дальше разговариваем только с ним.
        self.pin = (pin or "").strip().lower()
        self.on_pin = on_pin

    @property
    def title(self) -> str:
        if self.p.kind == "chat" and self.model:
            return f"{self.p.title}, {self.model}" if self.p.id != "custom" else self.model
        return self.p.title

    def check_config(self) -> str | None:
        """Чего не хватает, чтобы переводить, — человеческим языком, или None."""
        if not self.key:
            return "не указан ключ"
        if self.p.kind == "chat" and not self.url.startswith(("http://", "https://")):
            return "не указан адрес сервиса"
        if self.p.kind == "chat" and not self.model:
            return "не указана модель"
        if self.p.kind == "st":
            if not self.url.startswith("https://"):
                return "не указан адрес сервера (https://…)"
            if self.model not in ("ai", "fast"):
                return "модель — ai или fast"
        return None

    def translate(self, texts: list[str], hints: list[tuple[str, str]] = ()) -> list[str | None]:
        miss = self.check_config()
        if miss:
            raise CloudError("auth", miss)
        if self.p.kind == "yandex":
            return self._yandex(texts, hints)
        if self.p.kind == "st":
            return self._st(texts)
        return self._chat(texts, hints)

    def _st(self, texts) -> list[str | None]:
        """Свой сервер: POST /v1/translate по HTTPS с проверкой отпечатка сертификата."""
        import http.client
        import ssl
        from urllib.parse import urlsplit
        u = urlsplit(self.url)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE   # вместо цепочки сертификатов — сверка отпечатка ниже
        # ИИ на процессоре сервера — 1–5 с на абзац, плюс запуск модели после простоя.
        timeout = self.timeout if self.model == "fast" else min(120.0, self.timeout + 4 * len(texts))
        conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout, context=ctx)
        try:
            try:
                conn.connect()
            except (OSError, ssl.SSLError) as e:
                raise CloudError("net", f"нет связи с сервером ({e})") from None
            fp = hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()
            if self.pin and fp != self.pin:
                raise CloudError("auth", "сертификат сервера изменился — если сервер переустанавливали, "
                                         "очистите адрес и введите его снова")
            body = json.dumps({"texts": list(texts), "engine": self.model}, ensure_ascii=False).encode("utf-8")
            try:
                conn.request("POST", (u.path.rstrip("/") or "") + "/v1/translate", body=body,
                             headers={"Content-Type": "application/json", "User-Agent": "ScreenTranslator",
                                      "Authorization": f"Bearer {self.key}"})
                r = conn.getresponse()
                raw = r.read().decode("utf-8", "replace")
            except (OSError, http.client.HTTPException) as e:
                raise CloudError("net", f"сервер не ответил ({e})") from None
            if r.status != 200:
                if r.status == 503:
                    try:
                        why = json.loads(raw).get("error") or ""
                    except (ValueError, AttributeError):
                        why = ""
                    raise CloudError("net", f"сервер не смог перевести: {why}" if why
                                     else "на сервере не готова модель или он занят")
                raise _http_error(r.status, raw[:600])
            if not self.pin:
                self.pin = fp
                if self.on_pin:
                    self.on_pin(fp)
            try:
                tr = json.loads(raw).get("translations")
            except (ValueError, AttributeError):
                raise CloudError("bad", "сервер ответил не JSON") from None
            if not isinstance(tr, list):
                raise CloudError("bad", "в ответе сервера нет перевода")
            tr = [x if isinstance(x, str) else None for x in tr]
            return tr + [None] * (len(texts) - len(tr))
        finally:
            conn.close()

    def _yandex(self, texts, hints) -> list[str | None]:
        out: list[str | None] = []
        # Яндекс принимает до 10 000 знаков за запрос — длинный экран делим на части.
        part, size = [], 0
        for t in list(texts) + [None]:
            if t is None or (part and size + len(t) > 9000):
                body = {"sourceLanguageCode": "en", "targetLanguageCode": "ru", "texts": part}
                pairs = [{"sourceText": en, "translatedText": ru} for en, ru in hints][:50]
                if pairs:
                    body["glossaryConfig"] = {"glossaryData": {"glossaryPairs": pairs}}
                r = _post(self.url, body, {"Authorization": f"Api-Key {self.key}"}, self.timeout)
                tr = r.get("translations") or []
                out += [(x.get("text") if isinstance(x, dict) else None) for x in tr]
                out += [None] * (len(part) - len(tr))
                part, size = [], 0
            if t is not None:
                part.append(t)
                size += len(t)
        return out

    def _chat(self, texts, hints) -> list[str | None]:
        system = SYSTEM
        if hints:
            system += "\nUse these Russian translations of terms:\n" + "".join(f"- {en} = {ru}\n" for en, ru in hints)
        payload = {str(i + 1): t for i, t in enumerate(texts)}
        body = {"model": self.model, "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]}
        if self._json_mode:
            body["response_format"] = {"type": "json_object"}
        url = self.url + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.key}"}
        try:
            r = _post(url, body, headers, self.timeout)
        except CloudError as e:
            if e.kind != "bad" or not self._json_mode or "response_format" not in str(e):
                raise
            self._json_mode = False  # сервис не знает режим JSON — просим JSON словами
            body.pop("response_format")
            r = _post(url, body, headers, self.timeout)
        try:
            content = r["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise CloudError("bad", "в ответе ИИ нет перевода") from None
        if isinstance(content, list):  # некоторые сервисы отдают список частей
            content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
        obj = _parse_json_obj(content)
        return [obj.get(str(i + 1)) if isinstance(obj.get(str(i + 1)), str) else None for i in range(len(texts))]


# ---------------------------------------------------------------- переводчик для потока перевода
class _Link:
    """Заглушка «сервера» для потока перевода: облаку нечего запускать и останавливать."""
    device = "cloud"

    def __init__(self, name: str):
        self.device_name = name

    def alive(self) -> bool:
        return True

    def stop(self) -> None:
        pass

    def cancel(self) -> None:
        pass


BACKOFF_S = (30, 60, 120, 300)


class CloudTranslator:
    """Тот же вид, что у ИИ на компьютере (LlmTranslator): cached / translate / prefetch / save_cache.

    Никогда не бросает исключений в поток перевода: при любой беде translate() возвращает None, и на экране
    остаётся быстрый офлайн-перевод. Про беду сообщает on_status (один раз), облако пробует снова позже."""

    def __init__(self, client: Client, glossary=None, cache_file: Path | None = None, usage: Usage | None = None,
                 limit_chars: int = 0, blocked: Callable[[], bool] | None = None):
        self.client = client
        self.server = _Link(client.title)
        self.glossary = glossary
        self.cache_file = cache_file
        self.usage = usage or Usage(None)
        self.limit_chars = max(0, int(limit_chars))
        self.blocked = blocked
        self.on_status: Callable[[str, str], None] | None = None
        self.ready_text = f"Облачный перевод готов: {client.title}"
        self.cache: dict[str, str] = {}
        if cache_file and cache_file.exists():
            try:
                self.cache = json.loads(cache_file.read_text("utf-8"))
            except Exception:  # noqa: BLE001
                self.cache = {}
        self._dirty = False
        self._lock = threading.Lock()
        self._fails = 0
        self._pause_until = 0.0
        self._stopped: str | None = None   # ключ не подошёл и т. п.: ждём новых настроек, не долбим сервис
        self._limit_told = False
        self._down_told = False
        self._salt = hashlib.sha1(f"{client.p.id}|{client.url}|{client.model}".encode()).hexdigest()[:8]

    # --- вид как у LlmTranslator ---
    def set_glossary(self, glossary) -> None:
        self.glossary = glossary

    def _key(self, text: str) -> str:
        v = getattr(self.glossary, "version", "") if self.glossary else ""
        return f"{self._salt}|{v}|{text}"

    def cached(self, text: str) -> str | None:
        return self.cache.get(self._key(text))

    def wants(self, text: str) -> bool:
        """Облако переводит всё, где есть слова: короткие кнопки и пункты меню оно переводит по смыслу экрана,
        а не дословно, как быстрый переводчик."""
        return any(c.isalpha() for c in text)

    def cancel(self) -> None:
        pass  # начатый запрос всё равно дойдёт и попадёт в память переводов — пригодится

    def translate(self, text: str) -> str | None:
        hit = self.cache.get(self._key(text))
        if hit is not None:
            return hit
        if self.glossary:
            g = self.glossary.lookup(text)
            if g is not None:
                return g
        done = self.prefetch([text])
        return done.get(text)

    def prefetch(self, texts: list[str]) -> dict[str, str]:
        """Перевести сразу все абзацы экрана одним запросом. Возвращает то, что перевелось (и кладёт в память)."""
        got: dict[str, str] = {}
        todo = []
        for t in dict.fromkeys(texts):  # без повторов, порядок как на экране
            hit = self.cache.get(self._key(t))
            if hit is not None:
                got[t] = hit
            elif self.glossary and self.glossary.lookup(t) is not None:
                got[t] = self.glossary.lookup(t)
            else:
                todo.append(t)
        if not todo or not self._may_send(sum(len(t) for t in todo)):
            return got
        try:
            outs = self.client.translate(todo, self._hints(todo))
        except CloudError as e:
            self._failed(e)
            return got
        except Exception as e:  # noqa: BLE001 — облако не должно ронять перевод
            log.exception("Облачный перевод: неожиданная ошибка")
            self._failed(CloudError("bad", str(e)))
            return got
        self.usage.add(sum(len(t) for t in todo))
        self._ok()
        with self._lock:
            for src, out in zip(todo, outs):
                fixed = self._post(src, out)
                if fixed:
                    self.cache[self._key(src)] = fixed
                    got[src] = fixed
                    self._dirty = True
        return got

    def save_cache(self, limit: int = 20000) -> None:
        if not (self.cache_file and self._dirty):
            return
        with self._lock:
            items = list(self.cache.items())[-limit:]
            self._dirty = False
        try:
            tmp = self.cache_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(items), ensure_ascii=False), "utf-8")
            os.replace(tmp, self.cache_file)
        except OSError as e:
            log.warning("Память облачных переводов не сохранилась: %s", e)

    # --- внутреннее ---
    def _hints(self, texts: list[str]) -> list[tuple[str, str]]:
        if not self.glossary:
            return []
        seen: dict[str, str] = {}
        for t in texts:
            try:
                for en, ru in self.glossary.hints(t):
                    seen.setdefault(en, _hint_case(ru, self.glossary, en))
            except Exception:  # noqa: BLE001
                pass
        return list(seen.items())[:60]

    def _post(self, src: str, out) -> str | None:
        if not isinstance(out, str):
            return None
        out = out.strip()
        if len(out) >= 2 and out[0] == out[-1] == '"':
            out = out[1:-1].strip()
        if out == src.strip():
            return out  # имя, число — как есть (плашку движок всё равно не покажет)
        if is_label(src) and out.endswith(".") and not out.endswith(".."):
            out = out[:-1].rstrip()
        if not _plausible(src, out):
            log.debug("облачный перевод отброшен: %r → %r", src, out)
            return None
        if self.glossary:
            out = self.glossary.fix(out)
        return keep_signs(src, out)

    def _status(self, code: str, text: str) -> None:
        if self.on_status:
            try:
                self.on_status(code, text)
            except Exception:  # noqa: BLE001
                pass

    def _may_send(self, n: int) -> bool:
        if self._stopped:
            return False
        if self.blocked is not None:
            try:
                if self.blocked():
                    return False
            except Exception:  # noqa: BLE001
                pass
        if time.monotonic() < self._pause_until:
            return False
        if self.limit_chars and self.usage.used() + n > self.limit_chars:
            if not self._limit_told:
                self._limit_told = True
                self._status("warning", "Лимит облачного перевода на этот месяц исчерпан — перевожу на компьютере. "
                                        "Лимит можно поднять в настройках.")
            return False
        self._limit_told = False
        return True

    def _failed(self, e: CloudError) -> None:
        log.warning("Облачный перевод: %s (%s)", e, e.kind)
        if e.kind in ("auth", "geo"):
            self._stopped = str(e)
            what = ("Ключ облачного сервиса не подошёл" if e.kind == "auth" else "Облачный сервис недоступен из вашей сети")
            self._status("error", f"{what} — перевожу на компьютере. Проверьте настройки облака ({e}).")
            return
        delay = BACKOFF_S[min(self._fails, len(BACKOFF_S) - 1)]
        if e.kind == "bad" and self._fails == 0:
            delay = 5  # один кривой ответ — не повод отключаться надолго (и не повод слать каждый абзац отдельно)
        self._fails += 1
        self._pause_until = time.monotonic() + delay
        if delay > 5 and not self._down_told:
            self._down_told = True
            self._status("warning", f"Облако недоступно: {e}. Перевожу на компьютере, попробую снова через "
                                    f"{delay} с.")

    def _ok(self) -> None:
        if self._down_told:
            self._status("ready", f"Облачный перевод снова работает: {self.client.title}")
        self._fails, self._pause_until, self._down_told = 0, 0.0, False


def check_key(provider: str, key: str, url: str = "", model: str = "", pin: str = "",
              on_pin: Callable[[str], None] | None = None) -> tuple[bool, str]:
    """Пробный перевод одной фразы для кнопки «Проверить»: (получилось, что сказать человеку)."""
    c = Client(provider, key, url, model, timeout=15, pin=pin, on_pin=on_pin)
    miss = c.check_config()
    if miss:
        return False, f"Не получится: {miss}."
    t0 = time.perf_counter()
    try:
        out = c.translate(["Save game", "The caravan reached the old fortress at dawn."])
    except CloudError as e:
        tips = {"auth": "Проверьте, что ключ скопирован целиком и относится к этому сервису.",
                "geo": "Включите VPN или выберите Яндекс Переводчик.",
                "quota": "Пополните счёт сервиса или подождите.",
                "net": "Проверьте интернет (и VPN, если сервис зарубежный)." if provider != "server"
                       else "Проверьте адрес и что порт сервера открыт."}
        return False, f"Не получилось: {e}. {tips.get(e.kind, '')}".strip()
    ms = round((time.perf_counter() - t0) * 1000)
    if not out or not all(isinstance(x, str) and x.strip() for x in out):
        return False, "Сервис ответил, но без перевода. Проверьте модель."
    return True, f"Ключ работает: «{out[0]}», «{out[1]}» ({ms} мс)."


def provider_url(s, provider: str) -> str:
    """Адрес сервиса из настроек: у «другого сервиса» и своего сервера он свой, у остальных — встроенный."""
    return {"custom": s.cloud_url, "server": s.cloud_server_url}.get(provider, "")


def foreground_exe() -> str:
    """Имя программы на переднем плане (Telegram.exe) или пустая строка."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        kernel32.OpenProcess.restype = wintypes.HANDLE
        h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        pass
    return ""


def make_blocked(exclude: list[str]) -> Callable[[], bool] | None:
    names = {x.strip().lower() for x in exclude or () if x.strip()}
    if not names or sys.platform != "win32":
        return None
    return lambda: foreground_exe().lower() in names
