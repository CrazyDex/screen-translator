"""Фоновый поток с поддельными снимками и движком: авто-режим, ручной, устаревшие плашки."""

import time

import numpy as np

from screen_translator.core.capture import Frame, Monitor
from screen_translator.core.engine import Result
from screen_translator.core.layout import Block, Line
from screen_translator.core.worker import CaptureSpec, Worker


class FakeGrabber:
    def __init__(self):
        self.img = np.full((200, 300, 3), 60, np.uint8)
        self.grabs = 0

    def grab(self, monitor, region=None):
        self.grabs += 1
        return Frame(self.img.copy(), 0, 0, Monitor(1, 0, 0, 300, 200))

    def close(self):
        pass


class FakeEngine:
    devices = ("cpu", "cpu")

    def __init__(self):
        self.calls = 0
        self.crops = []
        self.delay = 0.0
        self.translator = type("T", (), {"save_cache": lambda self: None})()

    def process(self, frame, min_score=0.6, crops=None, keep=()):
        self.calls += 1
        self.crops.append(crops)
        time.sleep(self.delay)
        b = Block([Line("Hello world", (10, 10, 120, 30))], "Привет, мир")
        return Result([b], frame.monitor, (0, 0, 300, 200), 1, 1)


def make(grabber, engine, results, statuses):
    w = Worker(lambda: engine, CaptureSpec(interval_ms=300), on_result=lambda r, k: results.append(k),
               on_status=lambda c, t: statuses.append(c), make_grabber=lambda: grabber)
    w.start()
    return w


def wait(cond, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_auto_mode_translates_only_on_change():
    g, e, res, st = FakeGrabber(), FakeEngine(), [], []
    w = make(g, e, res, st)
    try:
        w.set_auto(True)
        assert wait(lambda: e.calls == 1)
        time.sleep(1.0)
        assert e.calls == 1, "тот же экран не должен распознаваться снова"
        g.img[10:30, 10:120] = 220  # текст под плашкой сменился
        assert wait(lambda: "partial" in res), "устаревшая плашка должна убраться сразу"
        assert wait(lambda: e.calls == 2)
        assert "ready" in st
    finally:
        w.stop()
        w.join(3)


def test_manual_mode_translates_on_request():
    g, e, res, st = FakeGrabber(), FakeEngine(), [], []
    w = make(g, e, res, st)
    try:
        time.sleep(0.5)
        assert e.calls == 0
        w.translate_now()
        assert wait(lambda: e.calls == 1)
        w.translate_now()  # принудительно — даже без изменений
        assert wait(lambda: e.calls == 2)
    finally:
        w.stop()
        w.join(3)


def test_engine_failure_reports_error():
    st = []

    def bad():
        raise FileNotFoundError("Модель перевода не найдена")
    w = Worker(bad, CaptureSpec(), on_result=lambda r, k: None, on_status=lambda c, t: st.append((c, t)),
               make_grabber=FakeGrabber)
    w.start()
    w.join(3)
    assert st[-1][0] == "error" and "Модель" in st[-1][1]


def test_black_screen_warning():
    g, e, res, st = FakeGrabber(), FakeEngine(), [], []
    g.img[:] = 0
    w = make(g, e, res, st)
    try:
        w.set_auto(True)
        assert wait(lambda: "warning" in st)
        assert e.calls == 0
    finally:
        w.stop()
        w.join(3)



def test_watcher_drops_stale_plates_while_recognizing():
    """Пока идёт долгое распознавание, всплывшая поверх текста подсказка сразу убирает старую плашку."""
    g, e, res, st = FakeGrabber(), FakeEngine(), [], []
    w = make(g, e, res, st)
    w.can_watch = lambda: True
    w.watch_s = 0.05
    try:
        w.set_auto(True)
        assert wait(lambda: e.calls == 1)
        time.sleep(0.5)
        e.delay = 2.0
        g.img[150:190, 200:290] = 10  # что-то сменилось в стороне: начнётся долгое распознавание
        assert wait(lambda: e.calls == 2)
        n = len(res)
        g.img[10:30, 10:120] = 230   # а теперь — прямо под плашкой
        assert wait(lambda: "partial" in res[n:], timeout=1.5), "сторож должен убрать плашку, не дожидаясь распознавания"
        assert e.crops[-1] is not None, "сменился один угол — распознаётся только он"
    finally:
        w.stop()
        w.join(3)

def test_change_away_from_text_does_not_interrupt_ai():
    import numpy as np

    from screen_translator.core.engine import Block, Line
    from screen_translator.core.worker import Worker

    old = np.full((50, 80), 200, np.int16)  # миниатюра 800x500: клетка = 10 px
    blocks = [Block([Line("Some text here", (100, 100, 400, 140))], "текст")]
    area = (0, 0, 800, 500)
    spinner = old.copy()
    spinner[0:3, 70:73] = 20  # значок вкладки мигает в углу
    assert not Worker._touches_text(blocks, area, old, spinner)
    popup = old.copy()
    popup[9:15, 20:45] = 255  # подсказка легла на абзац
    assert Worker._touches_text(blocks, area, old, popup)
    page = np.full((50, 80), 30, np.int16)  # другая страница
    assert Worker._touches_text([], area, old, page)
