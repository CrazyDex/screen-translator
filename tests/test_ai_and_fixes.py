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
    assert s.glossaries["battle_brothers"] is False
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
