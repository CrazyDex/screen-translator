import numpy as np

from screen_translator.core.capture import changed, looks_black, thumbnail
from screen_translator.core.colors import sample_colors
from screen_translator.core.engine import stale_blocks
from screen_translator.core.layout import Block, Line


def test_change_detection_sees_new_text_line():
    a = np.full((1080, 1920, 3), 40, np.uint8)
    b = a.copy()
    b[500:516, 100:400:3] = 230  # строка мелкого текста
    ta, tb = thumbnail(a), thumbnail(b)
    assert not changed(ta, thumbnail(a.copy()))
    assert changed(ta, tb)


def test_black_frame():
    assert looks_black(np.zeros((100, 100, 3), np.uint8))
    assert not looks_black(np.full((100, 100, 3), 90, np.uint8))


def test_colors_light_text_on_dark():
    img = np.full((40, 200, 3), (40, 30, 20), np.uint8)
    img[15:25, 20:180:2] = (235, 220, 180)
    bg, fg = sample_colors(img, (0, 0, 200, 40))
    assert sum(bg) < 150 and sum(fg) > 500


def test_stale_blocks_detects_changed_area():
    a = np.full((400, 400, 3), 50, np.uint8)
    b = a.copy()
    b[100:140, 100:300] = 200
    blocks = [Block([Line("x", (100, 100, 300, 140))]), Block([Line("y", (10, 300, 90, 330))])]
    gone = stale_blocks(blocks, (0, 0, 400, 400), thumbnail(a), thumbnail(b))
    assert gone == [0]
