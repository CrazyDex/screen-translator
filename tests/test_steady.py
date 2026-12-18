"""Тот же текст, прочитанный распознаванием чуть иначе, не переводится заново и не прыгает."""

import time

import numpy as np

from screen_translator.core.engine import Result, same_text, steady_blocks
from screen_translator.core.layout import Block, Line
from screen_translator.core.worker import CaptureSpec, Worker
from tests.test_worker import FakeEngine, FakeGrabber, wait


def _b(text, box, tr=""):
    return Block([Line(text, box)], tr)


def test_same_text_forgives_ocr_noise_but_not_new_text():
    assert same_text("Battle Brothers", "Battie Brothers")
    assert same_text("You have 3 new messages.", "You have 3 new messages,")
    assert same_text("Hire a mercenary", "Hire a mercenary.")
    assert not same_text("Health 45/60", "Health 44/60")  # другое число — новый текст
    assert not same_text("and then we went", "and then we went to")  # дописано слово
    assert not same_text("Open the gate", "Close the door")


def test_steady_blocks_keeps_shown_block():
    old = _b("Battle Brothers", (100, 100, 300, 130), "Боевые братья")
    other = _b("Gold 120", (10, 10, 80, 30), "Золото 120")
    new = [_b("Battie Brothers", (102, 99, 301, 131), "Боевые братишки"), _b("Gold 121", (10, 10, 80, 30), "Золото 121")]
    same = steady_blocks(new, [old, other])
    assert same == [0]
    assert new[0] is old  # тот же перевод и та же рамка
    assert new[1].translation == "Золото 121"
    far = [_b("Battle Brothers", (400, 300, 600, 330), "Боевые братья!")]
    assert steady_blocks(far, [old]) == []  # в другом месте — другой абзац


class NoisyEngine(FakeEngine):
    """Каждый раз читает строку под лупой чуть иначе, рамка гуляет на пару пикселей."""
    variants = [("Battle Brothers", "Боевые братья"), ("Battie Brothers", "Боевые братишки"),
                ("Battle Brothers.", "Боевые братья."), ("Battle Brcthers", "Боевые бретеры")]

    def process(self, frame, min_score=0.6, crops=None, keep=()):
        t, tr = self.variants[self.calls % len(self.variants)]
        d = self.calls % 3
        self.calls += 1
        self.crops.append(crops)
        return Result([_b(t, (100 + d, 80 - d, 160 + d, 100), tr)] + list(keep), frame.monitor, (0, 0, 300, 200), 1, 1)


def test_lens_over_animated_game_shows_steady_translation():
    class AnimatedGrabber(FakeGrabber):
        def grab(self, monitor, region=None):  # фон под лупой всё время меняется, как в игре
            self.img[70:110, 90:170] = np.random.randint(0, 255, (40, 80, 3), np.uint8)
            return super().grab(monitor, region)

    g, e, shown = AnimatedGrabber(), NoisyEngine(), []
    w = Worker(lambda: e, CaptureSpec(interval_ms=200), on_result=lambda r, k: shown.append(r),
               on_status=lambda c, t: None, make_grabber=lambda: g)
    w.focus = lambda: (100, 80, 160, 100)
    w.start()
    try:
        assert wait(lambda: e.calls >= 4, 10), e.calls
        time.sleep(0.3)
    finally:
        w.stop()
        w.join(3)
    seen = {(b.translation, tuple(b.box)) for r in shown for b in r.blocks}
    assert seen == {("Боевые братья", (100, 80, 160, 100))}, seen


def test_blinking_waiting_dots_do_not_stop_ai_from_translating_main_text():
    """Внизу экрана «Waiting.» → «Waiting..» → «Waiting...» каждые полсекунды. Раньше каждая смена точек
    прерывала ИИ, и главный текст (реплика героя) не переводился никогда."""
    class DotsGrabber(FakeGrabber):
        def grab(self, monitor, region=None):
            n = int(time.monotonic() * 3) % 3
            self.img[170:190, 20:130] = 60
            self.img[175:185, 20:100 + 6 * n] = 230
            return super().grab(monitor, region)

    class DotsEngine(FakeEngine):
        def process(self, frame, min_score=0.6, crops=None, keep=()):
            self.calls += 1
            n = int(time.monotonic() * 3) % 3
            hero = _b("We must reach the castle before nightfall, brothers.", (20, 20, 280, 60), "быстрый перевод")
            dots = _b("Waiting" + "." * (n + 1), (20, 170, 100 + 6 * n, 190), "Ожидание" + "." * (n + 1))
            # первый кадр — ещё без ИИ (он загружается): перевод уже на экране, его и стережёт сторож
            return Result([hero, dots], frame.monitor, (0, 0, 300, 200), 1, 1, pending=[0] if self.calls > 1 else [])

    class SlowLlm:
        def __init__(self):
            self.cache = {}
            self.server = type("S", (), {"alive": lambda self: True, "stop": lambda self: None})()

        def cached(self, text):
            return self.cache.get(text)

        def translate(self, text):
            self.cancelled = False
            for _ in range(12):  # дольше, чем держатся точки
                time.sleep(0.1)
                if self.cancelled:  # отменённый запрос, как у настоящего ИИ, ничего не запоминает
                    raise RuntimeError("cancelled")
            self.cache[text] = "ИИ: " + text
            return self.cache[text]

        def cancel(self):
            self.cancelled = True

        def save_cache(self):
            pass

    g, e, shown = DotsGrabber(), DotsEngine(), []
    e.llm = SlowLlm()
    w = Worker(lambda: e, CaptureSpec(interval_ms=300), on_result=lambda r, k: shown.append(r),
               on_status=lambda c, t: None, make_grabber=lambda: g)
    w.ai_only = True
    w.can_watch = lambda: True
    w.start()
    try:
        w.set_auto(True)
        assert wait(lambda: any(b.translation.startswith("ИИ:") for r in shown for b in r.blocks), 15), \
            [[b.translation for b in r.blocks] for r in shown[-3:]]
    finally:
        w.stop()
        w.join(3)
