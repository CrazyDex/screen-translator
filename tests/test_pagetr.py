"""Перевод страниц для расширения браузера: метки ссылок, перенос ссылок на перевод ИИ, сервер на 127.0.0.1."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from screen_translator.core.pageserver import PageServer
from screen_translator.core.pagetr import (PageTranslator, drop_stray_brackets, norm_lang, peel, project_tags,
                                           repair_tags, split_tagged, strip_tags, well_formed)


def test_well_formed():
    src = "is a <a1>U.S. state</a1> in <a2>North America</a2>.<x3/>"
    assert well_formed(src, "это <a1>штат США</a1> в <a2>Северной Америке</a2>.<x3/>")
    assert well_formed(src, "<a2>Северная Америка</a2>: <a1>штат</a1><x3/>")  # порядок может поменяться
    assert not well_formed(src, "это <a1>штат США в <a2>Северной Америке</a2>.<x3/>")
    assert not well_formed(src, "это <a1>штат США</a1> в Северной Америке.<x3/>")
    assert not well_formed(src, "это <a1>штат <a2>США</a1> в</a2>.<x3/>")


def test_repair_and_brackets():
    assert repair_tags("моря.<x25/ x26/ x27/>") == "моря.<x25/><x26/><x27/>"
    assert repair_tags("</a2 x4/ a5 x6/ /a5>") == "</a2><x4/><a5><x6/></a5>"
    assert drop_stray_brackets("<a1><-LASS-k></a1>") == "<a1>-LASS-k</a1>"


def test_peel_and_split():
    assert peel("<x1/> Text here.<x2/><x3/>") == ("<x1/> ", "Text here.", "<x2/><x3/>")
    parts = split_tagged("It is in the U.S. Alaska is big. <a1>Juneau</a1> is the capital.<x2/> The end")
    assert parts == ["It is in the U.S. Alaska is big.", "<a1>Juneau</a1> is the capital.<x2/>", "The end"]
    # ссылка через два предложения не режется
    assert split_tagged("See <a1>this. And that</a1> too. Next one.") == ["See <a1>this. And that</a1> too.",
                                                                          "Next one."]


def test_project_tags():
    fast = ("Аляска является неприлегающим <a1>штатом США</a1> на северо-западной оконечности "
            "<a2>Северной Америки</a2>.<x3/> Она граничит с <a4>Британской Колумбией</a4> и <a5>Юконом</a5> на востоке.")
    plain = ("Аляска – это штат США, расположенный на северо-западном краю Северной Америки. "
             "Граничит с Британской Колумбией и Юконом на востоке.")
    out = project_tags(fast, plain)
    assert out == ("Аляска – это <a1>штат США</a1>, расположенный на северо-западном краю <a2>Северной Америки</a2>."
                   "<x3/> Граничит с <a4>Британской Колумбией</a4> и <a5>Юконом</a5> на востоке.")
    assert strip_tags(out) == plain


def test_project_tags_by_place():
    # Быстрый переводчик перевёл Anchorage как «Якорь», ИИ — «Анкоридж»: ссылку ставим по месту,
    # но не на «Аляски» (это перевод слова вне ссылки).
    fast = "Самый густонаселенный город Аляски <a1>Якорь</a1>, и половина жителей живёт в <a2>его агломерации</a2>."
    plain = "Самый густонаселенный город Аляски - Анкоридж, и половина жителей живёт в его агломерации."
    assert project_tags(fast, plain) == ("Самый густонаселенный город Аляски - <a1>Анкоридж</a1>, и половина жителей "
                                         "живёт в <a2>его агломерации</a2>.")


def test_norm_lang():
    assert norm_lang("en-US") == "en" and norm_lang("zh-Hant") == "zh" and norm_lang("und") == ""


class FakeFast:
    def translate(self, texts, keep_names=True):
        table = {"Hello <a1>world</a1>.": "Привет, <a1>мир</a1>.", "Hello world.": "Привет, мир.",
                 "Hello": "Привет", "world": "мир", "Bad <a1>tags</a1> here.": "Плохие метки тут.",
                 "Bad tags here.": "Плохие метки тут.", "Bad": "Плохие", "tags": "метки", "here.": "тут."}
        return [table.get(t, t) for t in texts]


class FakeLlm:
    def __init__(self):
        self.calls = []

    def translate(self, text, src_lang="en", tags=False):
        self.calls.append((text, src_lang, tags))
        return {"Hola <a1>mundo</a1>.": "Привет, <a1>мир</a1>.", "Hola mundo.": "Привет, мир!"}.get(text, "Привет")


def test_page_translator_routes_languages():
    pt = PageTranslator(FakeFast())
    out = pt.translate([{"text": "Hello <a1>world</a1>.", "lang": "en"}, {"text": "Привет всем", "lang": "ru"},
                        {"text": "Hola <a1>mundo</a1>.", "lang": "es"}, {"text": "12 345", "lang": "en"}])
    assert out[0] == {"text": "Привет, <a1>мир</a1>.", "engine": "fast"}
    assert out[1]["text"] is None                      # русский не трогаем
    assert out[2].get("error") == "need_ai"            # испанский без ИИ не переводится
    assert out[3]["text"] is None                      # переводить нечего
    # метки потерялись — ссылки ставятся по переводу кусков
    assert pt.translate([{"text": "Bad <a1>tags</a1> here.", "lang": "en"}])[0]["text"] == "Плохие <a1>метки</a1> тут."


def test_page_translator_ai_other_language():
    llm = FakeLlm()
    pt = PageTranslator(FakeFast(), llm)
    out = pt.translate([{"text": "Hola <a1>mundo</a1>.", "lang": "es"}], quality="fast")
    # текст — из перевода без меток, ссылка — по переводу с метками
    assert out[0] == {"text": "Привет, <a1>мир</a1>!", "engine": "ai"}
    assert ("Hola mundo.", "es", False) in llm.calls


@pytest.fixture()
def server():
    calls = []

    def translate(items, quality):
        calls.append((items, quality))
        return [{"text": "перевод", "engine": "fast"} for _ in items]
    srv = PageServer(lambda: {"ready": True, "sites_mode": "extension", "ai": False}, translate, "9.9.9")
    assert srv.start(ports=(0,))
    srv.port = srv._httpd.server_address[1]
    yield srv, calls
    srv.stop()


def _req(srv, path, origin=None, body=None, host=None):
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    if host:
        headers["Host"] = host
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None


def test_server_status_and_translate(server):
    srv, calls = server
    code, st = _req(srv, "/v1/status", origin="chrome-extension://abc")
    assert code == 200 and st["app"] == "ScreenTranslator" and st["version"] == "9.9.9"
    assert srv.extension_active()
    code, res = _req(srv, "/v1/translate", origin="chrome-extension://abc",
                     body={"items": [{"text": "Hi", "lang": "en"}], "quality": "ai"})
    assert code == 200 and res["items"][0]["text"] == "перевод"
    assert calls[-1][1] == "ai"


def test_server_rejects_websites(server):
    srv, calls = server
    body = {"items": [{"text": "Hi", "lang": "en"}]}
    assert _req(srv, "/v1/translate", origin="https://evil.example", body=body)[0] == 403
    assert _req(srv, "/v1/status", host="evil.example:80")[0] == 403  # подмена адреса в DNS
    assert _req(srv, "/v1/translate", origin="chrome-extension://abc", body={"items": "x"})[0] == 400
    assert not calls


class FakeCloud:
    """Как cloud.CloudTranslator: translate(text), только английский, без меток."""
    def translate(self, text):
        return {"Hello world.": "Привет, весь мир."}.get(text)


def test_page_translator_with_cloud_translator():
    pt = PageTranslator(FakeFast(), FakeCloud())
    out = pt.translate([{"text": "Hello <a1>world</a1>.", "lang": "en"}, {"text": "Hola mundo.", "lang": "es"}],
                       quality="ai")
    assert out[0] == {"text": "Привет, весь <a1>мир</a1>.", "engine": "ai"}  # ссылка встала по месту
    assert out[1].get("error") == "need_ai"                              # облако пока только с английского
