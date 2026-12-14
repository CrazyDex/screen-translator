"""Прокрутка/сдвиг камеры: готовые плашки двигаются вместе с текстом сразу, до нового распознавания."""
import numpy as np
import cv2

from screen_translator.core.engine import find_shift, shift_blocks, small_gray
from screen_translator.core.layout import Block, Line


def _page(h=900, w=1200, seed=1):
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 250, np.uint8)
    y = 120
    i = 0
    while y < h - 20:
        words = " ".join(rng.choice(["alpha", "railroad", "freight", "passenger", "state", "river", "mountain"],
                                    size=6))
        cv2.putText(img, f"{i} {words}", (40, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (20, 20, 20), 2)
        y += 34
        i += 1
    return img


def _scrolled(img, dy):
    out = np.full_like(img, 250)
    head = 100  # неподвижная шапка сайта
    out[:head] = img[:head]
    out[head:img.shape[0] - dy] = img[head + dy:]
    return out


def test_scroll_moves_blocks():
    img = _page()
    cv2.putText(img, "Header menu", (40, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
    new = _scrolled(img, 68)
    area = (100, 50, img.shape[1], img.shape[0])  # кадр не в начале экрана
    para = Block([Line("10 text", (100 + 38, 50 + 120 + 34 * 10 - 24, 100 + 700, 50 + 120 + 34 * 10 + 8))])
    head = Block([Line("Header menu", (100 + 38, 50 + 36, 100 + 260, 50 + 68))])
    res = shift_blocks([para, head], area, small_gray(img), small_gray(new))
    assert res is not None
    blocks, (dx, dy) = res
    assert abs(dx) < 3 and abs(dy + 68) < 3
    assert len(blocks) == 2
    moved = blocks[0]
    assert abs(moved.box[1] - (para.box[1] - 68)) < 3
    assert blocks[1].box == head.box  # шапка осталась на месте


def test_no_shift_on_same_or_new_picture():
    img = _page()
    g = small_gray(img)
    assert find_shift(g, g.copy()) is None
    other = small_gray(_page(seed=7)[:, ::-1].copy())
    res = shift_blocks([Block([Line("x", (40, 100, 700, 130))])], (0, 0, 1200, 900), g, other)
    assert res is None or res[0] == []
