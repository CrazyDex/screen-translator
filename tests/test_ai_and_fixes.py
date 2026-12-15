"""1.1.0: ИИ-переводчик (без настоящей модели), профили, отсев русского текста, маска окон программы."""

import time

import numpy as np

from screen_translator import config
from screen_translator.core import llm as L
from screen_translator.core.capture import Frame, Monitor
from screen_translator.core.engine import Result, needs_llm
from screen_translator.core.glossary import Glossary, GlossaryFile
from screen_translator.core.layout import Block, Line
from screen_translator.core.ocr import is_russian, suspicious
from screen_translator.core.worker import CaptureSpec, Worker, mask_rects
from tests.test_worker import FakeGrabber, wait


# ---------- русский текст на экране ----------
def test_russian_lines_detected():
    assert is_russian("Вы знаете об этом изображении?")
    # Русская фраза с английскими словами (справка программы) — тоже русская.
    assert is_russian("Bключитe в Batle Brothers peжим «Borderless Windowed» (Options → Video → Window Mode).")
    assert not is_russian("While marching along, a lone merchant offers you a fine Kite Shield.")
    assert not is_russian("Melee Defense + 15")


def test_suspicious_lines():
    assert suspicious(Line("Bκote B Battle Brothers pexk", (0, 0, 400, 20), 0.98))   # греческая буква
    assert suspicious(Line("   ?", (0, 0, 300, 20), 0.99))                            # пусто в длинной рамке
    assert suspicious(Line("Some text", (0, 0, 90, 20), 0.7))                          # неуверенно
    assert not suspicious(Line("Melee Defense + 15", (0, 0, 170, 20), 0.99))


def test_mask_rects_hides_own_windows():
    f = Frame(np.zeros((100, 200, 3), np.uint8), 1000, 500, Monitor(2, 1000, 500, 200, 100))
    mask_rects(f, [(1010, 510, 1050, 540), (0, 0, 10, 10)])  # вторая рамка — на другом мониторе
    assert (f.bgr[10:40, 10:50] == 128).all()
    assert f.bgr[50:, 60:].max() == 0


# ---------- профили ----------
def test_profiles_remember_own_values():
    s = config.Settings()
    assert s.profile == "games" and s.mode == "auto" and not s.ai
    s.interval_ms = 1000
    config.switch_profile(s, "reading")
    assert s.profile == "reading" and s.mode == "manual" and s.ai
    assert s.glossaries["games"] is False
    s.display = "subs"
    config.switch_profile(s, "games")
    assert s.mode == "auto" and s.interval_ms == 1000 and not s.ai and s.display == "over"
    config.switch_profile(s, "reading")
    assert s.display == "subs"  # своя правка профиля сохранилась


def test_profile_survives_save_load(tmp_path):
    s = config.Settings()
    config.switch_profile(s, "reading")
    p = tmp_path / "settings.json"
    config.save(s, p)
    s2 = config.load(p)
    assert s2.profile == "reading" and s2.ai and "games" in s2.profiles


# ---------- подсказки словаря для ИИ ----------
def _gl():
    f = GlossaryFile(id="t", name="t", terms={"Melee Defense": "Защита в ближнем бою"},
                     inline={"Kite Shield": "Каплевидный щит"}, inline_cs={"Knock Out": "«Оглушить»"},
                     rewrite={"Melee Defense": "defense in close combat"}, hints={"packhorse": "вьючная лошадь"},
                     proper=["Davkul"])
    return Glossary([f])


def test_glossary_hints():
    g = _gl()
    h = dict(g.hints("He offers a fine Kite Shield, a packhorse and Knock Out. Your Melee Defense grows."))
    assert h == {"Kite Shield": "Каплевидный щит", "Knock Out": "«Оглушить»", "Melee Defense": "Защита в ближнем бою",
                 "packhorse": "вьючная лошадь"}
    assert g.hints("nothing here") == []


class FakeServer:
    device, device_name = "cpu", "процессор"

    def __init__(self, answer="Он предлагает вам каплевидный щит."):
        self.answer, self.prompts = answer, []

    def complete(self, prompt, n_predict, timeout=120):
        self.prompts.append(prompt)
        return self.answer

    def alive(self):
        return True

    def stop(self):
        pass


def test_llm_prompt_has_lowercase_hints_and_cache(tmp_path):
    srv = FakeServer()
    lt = L.LlmTranslator(srv, _gl(), tmp_path / "ai.json")
    assert lt.translate("He offers you a fine Kite Shield.") == "Он предлагает вам каплевидный щит."
    assert "- Kite Shield = каплевидный щит" in srv.prompts[0]
    assert srv.prompts[0].startswith("<start_of_turn>user\n") and srv.prompts[0].endswith("<start_of_turn>model\n")
    lt.translate("He offers you a fine Kite Shield.")
    assert len(srv.prompts) == 1  # второй раз — из памяти
    lt.save_cache()
    lt2 = L.LlmTranslator(FakeServer(), _gl(), tmp_path / "ai.json")
    assert lt2.cached("He offers you a fine Kite Shield.")


def test_llm_rejects_garbage_and_uses_glossary_labels():
    lt = L.LlmTranslator(FakeServer("Sure! Here is the translation: ..."), _gl())
    assert lt.translate("He offers you a fine Kite Shield.") is None
    assert lt.translate("Melee Defense + 15") == "Защита в ближнем бою + 15"  # надпись целиком — из словаря


def test_pick_device_prefers_discrete_gpu():
    devs = [("Vulkan0", "Intel(R) UHD Graphics", 8000), ("Vulkan1", "NVIDIA GeForce RTX 4060 Laptop GPU", 8188)]
    assert L.pick_device(devs) == ("Vulkan1", "NVIDIA GeForce RTX 4060 Laptop GPU")
    assert L.pick_device([("Vulkan0", "Tiny GPU", 1024)]) is None
    out = "Available devices:\n  Vulkan0: NVIDIA GeForce RTX 4060 Laptop GPU (8188 MiB, 7600 MiB free)\n"
    assert [(m.group(1), int(m.group(3))) for m in L._DEV_RE.finditer(out)] == [("Vulkan0", 8188)]


def test_needs_llm():
    assert needs_llm("While marching along, a lone merchant emerges.")
    assert needs_llm("Not interested.")
    assert not needs_llm("Melee Defense + 15")
    assert not needs_llm("Settings")


# ---------- уточнение перевода в потоке ----------
class RefineEngine:
    devices = ("cpu", "cpu")

    def __init__(self, llm):
        self.llm = llm
        self.translator = type("T", (), {"save_cache": lambda self: None, "glossary": None})()

    def process(self, frame, min_score=0.6):
        b = Block([Line("While marching along, a merchant emerges.", (10, 10, 200, 30))], "быстрый перевод")
        return Result([b], frame.monitor, (0, 0, 300, 200), 1, 1, {}, [0])


class FakeLlm:
    def __init__(self):
        self.server = FakeServer()
        self.calls = 0

    def translate(self, text):
        self.calls += 1
        return "перевод ИИ"

    def save_cache(self):
        pass


def test_worker_refines_with_llm():
    llm = FakeLlm()
    got = []
    w = Worker(lambda: RefineEngine(llm), CaptureSpec(interval_ms=300),
               on_result=lambda r, k: got.append((k, [b.translation for b in r.blocks])),
               on_status=lambda c, t: None, make_grabber=FakeGrabber)
    w.start()
    try:
        w.translate_now()
        assert wait(lambda: any(k == "refine" for k, _ in got))
        assert got[0] == ("full", ["быстрый перевод"])
        assert ("refine", ["перевод ИИ"]) in got
    finally:
        w.stop()
        w.join(3)


def test_worker_starts_llm_in_background():
    statuses = []

    class E(RefineEngine):
        pass

    eng = E(None)
    llm = FakeLlm()

    def make_llm(engine):
        time.sleep(0.2)
        return llm

    w = Worker(lambda: eng, CaptureSpec(interval_ms=300), on_result=lambda r, k: None,
               on_status=lambda c, t: statuses.append(t), make_grabber=FakeGrabber, make_llm=make_llm)
    w.start()
    try:
        assert wait(lambda: eng.llm is llm)
        assert any("ИИ-переводчик готов" in t for t in statuses)
    finally:
        w.stop()
        w.join(3)


# ---------- скачивание модели ИИ (локальный сервер с докачкой) ----------
def _range_server(files, fail_first=None):
    import http.server
    import threading

    fails = {"n": 0}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            name = self.path.lstrip("/")
            if name not in files:
                self.send_error(404)
                return
            data = files[name]
            start = 0
            rng = self.headers.get("Range")
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
            body = data[start:]
            cut = fail_first is not None and fails["n"] == 0 and name == fail_first
            if cut:
                fails["n"] += 1
                body = body[: len(body) // 2]
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(len(body) if not cut else len(data) - start))
            self.end_headers()
            self.wfile.write(body)
            if cut:
                self.wfile.flush()
                self.connection.close()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/"


def test_download_model_from_parts_with_resume_and_fallback(tmp_path, monkeypatch):
    import hashlib

    monkeypatch.setenv("ST_LOCAL_DIR", str(tmp_path))
    data = bytes(range(256)) * 4000  # ~1 МБ
    sha = hashlib.sha256(data).hexdigest()
    srv, base = _range_server({"m.001": data[:600000], "m.002": data[600000:]}, fail_first="m.002")
    try:
        seen = []
        p = L.download_model(seen.append, sources=[("broken", [base + "nope"]), ("GitHub", [base + "m.001", base + "m.002"])],
                             sha256=sha, size=len(data), part_sizes=(600000, len(data) - 600000))
        assert p.read_bytes() == data and seen[-1] == 100
        assert not list(tmp_path.glob("llm/*.part"))
    finally:
        srv.shutdown()


def test_install_model_file_checks_size(tmp_path, monkeypatch):
    import pytest

    from screen_translator.updater import UpdateError

    monkeypatch.setenv("ST_LOCAL_DIR", str(tmp_path))
    f = tmp_path / "x.gguf"
    f.write_bytes(b"123")
    with pytest.raises(UpdateError):
        L.install_model_file(f)


def test_hold_key_setting():
    from screen_translator import config
    from screen_translator.ui.hotkeys import HOLD_KEYS, _vk
    s = config.Settings()
    assert s.hk_hold == "`" and s.hk_lens == "CapsLock" and _vk("CAPSLOCK") == 0x14 and _vk("`") == 0xC0
    s.hk_hold = "Ctrl+Q"
    assert s.normalized().hk_hold == "`"  # только одна клавиша из списка
    for k in HOLD_KEYS:
        assert k == "" or _vk(k.upper()) is not None


def test_worker_ai_only_shows_single_result():
    llm = FakeLlm()
    got = []
    w = Worker(lambda: RefineEngine(llm), CaptureSpec(interval_ms=300),
               on_result=lambda r, k: got.append((k, [b.translation for b in r.blocks])),
               on_status=lambda c, t: None, make_grabber=FakeGrabber)
    w.ai_only = True
    w.start()
    try:
        w.translate_now()
        assert wait(lambda: got)
        time.sleep(0.3)
        assert got == [("full", ["перевод ИИ"])]  # быстрый перевод не мелькает
    finally:
        w.stop()
        w.join(3)


def test_ai_show_setting():
    from screen_translator import config
    s = config.Settings()
    assert s.ai_show == "ai"
    s.ai_show = "nonsense"
    assert s.normalized().ai_show == "ai"


def test_worker_restarts_crashed_llm():
    class Broken(FakeLlm):
        def translate(self, text):
            self.server.dead = True
            raise OSError("сервер упал")

    broken, good = Broken(), FakeLlm()
    broken.server.alive = lambda: not getattr(broken.server, "dead", False)
    eng = RefineEngine(None)
    made = []

    def make_llm(e):
        made.append(1)
        return broken if len(made) == 1 else good

    statuses, got = [], []
    w = Worker(lambda: eng, CaptureSpec(interval_ms=300),
               on_result=lambda r, k: got.append((k, [b.translation for b in r.blocks])),
               on_status=lambda c, t: statuses.append(t), make_grabber=FakeGrabber, make_llm=make_llm)
    w.ai_only = True
    w.start()
    try:
        assert wait(lambda: eng.llm is broken)
        w.translate_now()
        assert wait(lambda: eng.llm is good)          # запустился заново
        assert any("перезапускаю" in t for t in statuses)
        assert ("full", ["быстрый перевод"]) in got   # пока ИИ сбился — показали быстрый перевод
    finally:
        w.stop()
        w.join(3)


def test_ai_only_shows_partial_result_when_llm_is_slow():
    class TwoBlocks(RefineEngine):
        def process(self, frame, min_score=0.6):
            bs = [Block([Line(f"Paragraph number {i} is here.", (10, 10 + 40 * i, 200, 30 + 40 * i))], f"быстрый {i}")
                  for i in range(2)]
            return Result(bs, frame.monitor, (0, 0, 300, 200), 1, 1, {}, [0, 1])

    class Slow(FakeLlm):
        def translate(self, text):
            time.sleep(0.3)
            return "ИИ " + next(c for c in text if c.isdigit())

    got = []
    w = Worker(lambda: TwoBlocks(Slow()), CaptureSpec(interval_ms=300),
               on_result=lambda r, k: got.append((k, [b.translation for b in r.blocks])),
               on_status=lambda c, t: None, make_grabber=FakeGrabber)
    w.ai_only, w.ai_wait_s = True, 0.1
    w.start()
    try:
        w.translate_now()
        assert wait(lambda: any(k == "refine" for k, _ in got))
        # ИИ думает дольше, чем можно ждать, — сразу быстрый перевод, ИИ уточняет на глазах
        assert got[0] == ("full", ["быстрый 0", "быстрый 1"])
        assert wait(lambda: got[-1] == ("refine", ["ИИ 0", "ИИ 1"]))
    finally:
        w.stop()
        w.join(3)


def test_keys_migration(tmp_path):
    """Старые настройки (лупа Ctrl+Alt+L, удержание Caps Lock) переходят на новую раскладку,
    а свои сочетания пользователя остаются."""
    import json
    from screen_translator import config
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"hk_lens": "Ctrl+Alt+L", "hk_hold": "CapsLock"}), "utf-8")
    s = config.load(p)
    assert (s.hk_lens, s.hk_hold) == ("CapsLock", "`")
    p.write_text(json.dumps({"hk_lens": "Ctrl+Shift+Z", "hk_hold": "F8"}), "utf-8")
    s = config.load(p)
    assert (s.hk_lens, s.hk_hold) == ("Ctrl+Shift+Z", "F8")
    config.save(s, p)
    p2 = json.loads(p.read_text("utf-8"))
    assert p2["keys_v"] == 2
    s = config.Settings(hk_lens="F8", hk_hold="F8").normalized()
    assert s.hk_hold != s.hk_lens


def test_slow_ai_does_not_hold_up_new_screen():
    """ИИ думает над абзацем долго; всплыла подсказка — ожидание бросаем сразу, а не через 30 секунд."""
    import threading

    class SlowLlm(FakeLlm):
        def translate(self, text):
            time.sleep(3)
            return "перевод ИИ"

    llm = SlowLlm()
    w = Worker(lambda: RefineEngine(llm), CaptureSpec(interval_ms=300), on_result=lambda r, k: None,
               on_status=lambda c, t: None, make_grabber=FakeGrabber)
    w.engine = RefineEngine(llm)
    w._running = True
    w.auto = False
    res = w.engine.process(type("F", (), {"monitor": None})())
    threading.Timer(0.2, lambda: setattr(w, "_screen_changed", True)).start()
    t0 = time.monotonic()
    assert w._refine(res, None) is None
    assert time.monotonic() - t0 < 1.5


def test_video_in_ai_only_mode_shows_fast_translation_and_leaves_gpu_to_recognition():
    """Строки видео сменяются быстрее, чем думает ИИ: показываем быстрый перевод и ИИ не запускаем
    (он занял бы видеокарту). Картинка встала — текст переводится через ИИ."""
    llm = FakeLlm()
    got = []
    w = Worker(lambda: RefineEngine(llm), CaptureSpec(interval_ms=300),
               on_result=lambda r, k: got.append((k, [b.translation for b in r.blocks])),
               on_status=lambda c, t: None, make_grabber=FakeGrabber)
    w.ai_only = True
    w._ai_aborts = 2  # два перевода ИИ подряд бросили: текст меняется быстрее
    w.start()
    try:
        w.translate_now()
        assert wait(lambda: ("full", ["быстрый перевод"]) in got)
        assert llm.calls == 0
        w.set_auto(True)  # картинка стоит — через пару шагов перевод ИИ
        assert wait(lambda: ("full", ["перевод ИИ"]) in got or ("refine", ["перевод ИИ"]) in got)
        assert w._ai_aborts == 0
    finally:
        w.stop()
        w.join(3)
