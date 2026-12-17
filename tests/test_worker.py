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


def test_lens_recognizes_only_under_itself_and_follows_the_mouse():
    g, e, res, st = FakeGrabber(), FakeEngine(), [], []
    box = [(100, 80, 160, 100)]
    w = Worker(lambda: e, CaptureSpec(interval_ms=300), on_result=lambda r, k: res.append(k),
               on_status=lambda c, t: st.append(c), make_grabber=lambda: g)
    w.focus = lambda: box[0]
    w.start()
    try:
        # Ручной режим, лупа включена: она сама распознаёт место под собой, без команды.
        # (Раньше тест ещё и посылал «перевести сейчас» — на медленной машине команда приходила после
        # первого шага лупы, и выходило два распознавания вместо одного: тест падал раз в несколько запусков.)
        assert wait(lambda: e.calls >= 1)
        assert e.crops[0] == [(94, 76, 166, 104)]  # только место под лупой (с запасом), а не весь экран
        time.sleep(0.5)
        n = e.calls
        time.sleep(0.8)
        assert e.calls == n, "под лупой ничего не менялось — распознавать снова не нужно"
        box[0] = (20, 140, 80, 160)  # мышь ушла в другое место
        assert wait(lambda: e.calls > n), "лупа должна распознать новое место и в ручном режиме"
        assert e.crops[n] == [(14, 136, 86, 164)]
        n = e.calls
        g.img[140:160, 20:80] = 220  # под лупой сменилась картинка (субтитр)
        assert wait(lambda: e.calls > n)
        box[0] = None  # лупу выключили — дальше ручной режим ждёт команды
        n = e.calls
        time.sleep(0.8)
        assert e.calls == n
    finally:
        w.stop()
        w.join(3)


def test_playing_video_is_translated_without_waiting_for_a_still_picture():
    """Видео меняется каждый кадр: ждать, пока картинка устоится, нельзя — субтитр пропадёт раньше."""
    class VideoGrabber(FakeGrabber):
        def grab(self, monitor, region=None):
            self.img[100:200, :] = np.random.randint(0, 255, (100, 300, 3), np.uint8)
            return super().grab(monitor, region)

    g, e, res, st = VideoGrabber(), FakeEngine(), [], []
    w = make(g, e, res, st)
    try:
        w.set_auto(True)
        time.sleep(4.0)
        assert e.calls >= 6, e.calls
    finally:
        w.stop()
        w.join(3)


def test_playing_video_recognizes_only_the_subtitle_band():
    """Во весь экран идёт ролик: после первого кадра распознаём только полосу, где был субтитр."""
    class VideoGrabber(FakeGrabber):
        def grab(self, monitor, region=None):
            self.img[0:200, 0:300] = np.random.randint(0, 255, (200, 300, 3), np.uint8)
            return super().grab(monitor, region)

    class SubEngine(FakeEngine):
        def process(self, frame, min_score=0.6, crops=None, keep=()):
            self.calls += 1
            self.crops.append(crops)
            b = Block([Line("Subtitle line here", (60, 160, 240, 180))], "Строка субтитра")
            return Result([b], frame.monitor, (0, 0, 300, 200), 1, 1)

    g, e, res, st = VideoGrabber(), SubEngine(), [], []
    w = make(g, e, res, st)
    try:
        w.set_auto(True)
        assert wait(lambda: e.calls >= 8, 10)
        bands = [c for c in e.crops if c and len(c) == 1 and c[0][3] - c[0][1] < 100]
        assert bands, e.crops
        assert all(c[0][1] >= 100 for c in bands)  # полоса — внизу кадра, где был субтитр
        # иногда заново ищем субтитры — во всей нижней части видео, а не во всём видео (на процессоре это секунды)
        assert any(c and c[0][1] == 110 and c[0][3] == 200 for c in e.crops[3:]), e.crops
    finally:
        w.stop()
        w.join(3)


def test_old_caption_on_a_changed_video_picture_is_not_left_hanging():
    """Видео сменило план: надпись, распознанная на прошлом плане вне полосы субтитров, не должна висеть."""
    class VideoGrabber(FakeGrabber):
        def grab(self, monitor, region=None):
            self.img[0:200, 0:300] = np.random.randint(0, 255, (200, 300, 3), np.uint8)
            return super().grab(monitor, region)

    class SubEngine(FakeEngine):
        def process(self, frame, min_score=0.6, crops=None, keep=()):
            self.calls += 1
            blocks = [Block([Line("Subtitle line here", (60, 160, 240, 180))], "Строка субтитра")]
            if self.calls == 1:
                blocks.append(Block([Line("Enjoyment", (40, 20, 120, 40))], "Наслаждение"))
            return Result(blocks + list(keep), frame.monitor, (0, 0, 300, 200), 1, 1)

    g, e, res, st = VideoGrabber(), SubEngine(), [], []
    shown = []
    w = Worker(lambda: e, CaptureSpec(interval_ms=300), on_result=lambda r, k: shown.append(r),
               on_status=lambda c, t: st.append(c), make_grabber=lambda: g)
    w.start()
    try:
        w.set_auto(True)
        assert wait(lambda: e.calls >= 5, 10)
        last = shown[-1]
        assert all(b.translation != "Наслаждение" for b in last.blocks), [b.translation for b in last.blocks]
    finally:
        w.stop()
        w.join(3)


def test_when_video_stops_the_whole_screen_is_recognized_once():
    """Пока шло видео, распознавали только полосу субтитров. Видео встало (или открыли страницу) — весь экран."""
    class VideoGrabber(FakeGrabber):
        playing = True

        def grab(self, monitor, region=None):
            if self.playing:
                self.img[0:200, 0:300] = np.random.randint(0, 255, (200, 300, 3), np.uint8)
            return super().grab(monitor, region)

    class SubEngine(FakeEngine):
        def process(self, frame, min_score=0.6, crops=None, keep=()):
            self.calls += 1
            self.crops.append(crops)
            b = Block([Line("Subtitle line here", (60, 160, 240, 180))], "Строка субтитра")
            return Result([b] + list(keep), frame.monitor, (0, 0, 300, 200), 1, 1)

    g, e, res, st = VideoGrabber(), SubEngine(), [], []
    w = make(g, e, res, st)
    try:
        w.set_auto(True)
        assert wait(lambda: any(c and len(c) == 1 and c[0][3] - c[0][1] < 100 for c in e.crops), 10)
        g.playing = False
        n = e.calls
        assert wait(lambda: any(c is None for c in e.crops[n:]), 6), e.crops[n:]
    finally:
        w.stop()
        w.join(3)


def test_different_text_of_the_same_shape_is_not_the_same_letters():
    """Заголовок вкладки «Alaska - Wikipedia» сменился на «Alaska — Википедия»: перевод старого не должен остаться."""
    import pytest
    from PIL import Image, ImageDraw, ImageFont
    from screen_translator.core.engine import same_letters
    try:
        f = ImageFont.truetype("segoeui.ttf", 15)
    except OSError:
        pytest.skip("нет шрифта Segoe UI")

    def img(text):
        im = Image.new("L", (900, 24), 255)
        ImageDraw.Draw(im).text((2, 2), text, fill=40, font=f)
        return np.array(im.resize((450, 12)))

    def same(a, b):
        w = int(max(f.getlength(a), f.getlength(b))) + 4
        return same_letters((0, 0, w, 24), (0, 0, 900, 24), img(a), img(b))

    assert same("Search Wikipedia", "Search Wikipedia")
    assert not same("Alaska - Wikipedia", "Alaska — Википедия")
    assert not same("Search Wikipedia", "Проверка URL в ресурсе")
