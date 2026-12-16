from screen_translator.core.glossary import Glossary, GlossaryFile, keep_signs
from screen_translator.ui.winutil import subtract_rects


def test_keep_signs_restores_lost_plus_and_minus():
    assert keep_signs("Attack +15", "Атака 15") == "Атака +15"
    assert keep_signs("Melee Defense -10", "Защита в ближнем бою 10") == "Защита в ближнем бою -10"
    assert keep_signs("Ranged skill +5%", "Навык дальнего боя 5%") == "Навык дальнего боя +5%"
    assert keep_signs("Resolve +10, Initiative -5", "Решимость 10, инициатива 5") == "Решимость +10, инициатива -5"


def test_keep_signs_leaves_correct_and_ranges_alone():
    assert keep_signs("Attack +15", "Атака +15") == "Атака +15"
    assert keep_signs("Fatigue -3", "Усталость −3") == "Усталость −3"
    assert keep_signs("Damage 25-40", "Урон 25-40") == "Урон 25-40"
    assert keep_signs("Range 3 - 5 tiles", "Дальность от 3 до 5 клеток") == "Дальность от 3 до 5 клеток"
    assert keep_signs("Gold +200", "Золото 1200") == "Золото 1200"  # другое число — не трогаем
    assert keep_signs("+1 Morale", "+1 Боевой дух") == "+1 Боевой дух"


def test_exclamation_term_does_not_shadow_plain_term():
    g = Glossary([GlossaryFile("t", "t", terms={"Attack!": "Атаковать!", "Attack": "Атака"})])
    assert g.lookup("Attack +15") == "Атака +15"
    assert g.lookup("Attack!") == "Атаковать!"
    g2 = Glossary([GlossaryFile("t", "t", terms={"Attack": "Атака", "Attack!": "Атаковать!"})])
    assert g2.lookup("Attack +15") == "Атака +15"


def test_subtract_rects_hidden_window_leaves_nothing():
    # окно настроек целиком под браузером — ничего не маскируем
    assert subtract_rects((572, 165, 1348, 844), [(0, 0, 1920, 1040)]) == []


def test_subtract_rects_partly_covered():
    parts = subtract_rects((100, 100, 500, 400), [(300, 0, 1000, 1000)])
    assert parts == [(100, 100, 300, 400)]
    area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in subtract_rects((0, 0, 100, 100), [(25, 25, 75, 75)]))
    assert area == 100 * 100 - 50 * 50


def test_subtract_rects_uncovered():
    assert subtract_rects((0, 0, 10, 10), [(20, 20, 30, 30)]) == [(0, 0, 10, 10)]


def test_clipped_top_line_dropped():
    from screen_translator.core.layout import Line, group_lines
    lines = [Line("tne center or tne state. It passes inrougn", (476, 117, 992, 133), 0.92),
             Line("Park, to which 17% of visitors travel by train.", (476, 140, 992, 160), 1.0),
             Line("and some more words here to finish it.", (476, 166, 900, 186), 1.0)]
    blocks = group_lines(lines)
    assert blocks[0].text.startswith("Park,")


def test_multicolumn_paragraph_stays_whole():
    from screen_translator.core.layout import Line, group_lines
    lines = []
    for i in range(6):
        y = 100 + i * 26
        lines.append(Line(f"the paragraph line number {i} continues with words and more", (480, y, 1010, y + 20)))
        lines.append(Line(f"Menu {i}", (220, y + 3, 300, y + 21)))
        lines.append(Line(f"Side {i}", (1170, y + 1, 1260, y + 19)))
    blocks = [b for b in group_lines(lines) if b.box[0] > 400 and b.box[0] < 500]
    assert len(blocks) == 1 and len(blocks[0].lines) == 6


def test_narrow_column_wraps_before_names():
    from screen_translator.core.layout import Line, group_lines
    texts = ["In 1903 a company called the Alaska", "Central Railroad began to build a rail",
             "line beginning at Seward, on the", "Kenai Peninsula in Alaska,", "northward. The company built 51"]
    lines = [Line(t, (760, 480 + i * 26, 1010 if i != 3 else 950, 500 + i * 26)) for i, t in enumerate(texts)]
    assert len(group_lines(lines)) == 1


def test_stat_list_not_glued():
    from screen_translator.core.layout import Line, group_lines
    texts = ["Melee Skill 55", "Ranged Skill 40", "Melee Defense 10"]
    lines = [Line(t, (100, 100 + i * 24, 260, 118 + i * 24)) for i, t in enumerate(texts)]
    assert len(group_lines(lines)) == 3


def test_plan_crop_popup_only():
    import numpy as np
    from screen_translator.core.capture import thumbnail
    from screen_translator.core.engine import plan_crop
    from screen_translator.core.layout import Block, Line
    img = np.full((1000, 1600, 3), 255, np.uint8)
    old = thumbnail(img)
    pop = img.copy()
    pop[300:500, 600:900] = 40  # всплыла подсказка
    new = thumbnail(pop)
    hit = Block([Line("under the popup", (550, 280, 1000, 300))])
    far = Block([Line("far away text", (100, 800, 400, 820))])
    pop[990:1000, 0:300] = 0  # строка адреса ссылки внизу — отдельный кусок
    new = thumbnail(pop)
    crops, keep, holes = plan_crop([hit, far], (0, 0, 1600, 1000), old, new)
    assert holes == [hit.box]
    assert keep == [far]
    assert len(crops) == 2
    x0, y0, x1, y1 = max(crops, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
    # подсказка и абзац под ней целиком (строки абзаца рядом с подсказкой распознаются заново), не больше
    assert x0 <= 550 and x1 >= 1000 and y0 <= 280 and y1 >= 500 and x1 - x0 < 500 and y1 - y0 < 280
    scrolled = np.roll(img, 0, axis=0); scrolled[:, :] = 0
    assert plan_crop([hit, far], (0, 0, 1600, 1000), old, thumbnail(scrolled)) is None


def test_plan_crop_restores_hidden_paragraph():
    """Окно закрылось: абзац, который оно закрывало, распознаётся целиком, а не кусочком."""
    import numpy as np
    from screen_translator.core.capture import thumbnail
    from screen_translator.core.engine import plan_crop
    img = np.full((1000, 1600, 3), 255, np.uint8)
    pop = img.copy()
    pop[300:500, 600:900] = 40
    hole = (100, 280, 1000, 600)  # абзац, убранный, пока было открыто окно
    crops, keep, holes = plan_crop([], (0, 0, 1600, 1000), thumbnail(pop), thumbnail(img), holes=[hole])
    assert holes == []
    x0, y0, x1, y1 = crops[0]
    assert x0 <= 100 and y0 <= 280 and x1 >= 1000 and y1 >= 600


def test_crop_through_text_is_widened():
    """Кусок прошёл по середине строк (закрылось окно, под которым был абзац) — строки не теряются."""
    import numpy as np

    from screen_translator.core.capture import Frame, Monitor
    from screen_translator.core.engine import Block, Engine, Line

    img = np.full((400, 1000, 3), 255, np.uint8)
    img[100:120, 100:800] = 0  # строка текста
    seen = []

    def fake_ocr(part, min_score=0.6):
        seen.append(part.shape[1])
        ys, xs = np.where(part[:, :, 0] < 50)
        if not len(xs):
            return []
        return [Line("A long line of text here", (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))]

    eng = Engine.__new__(Engine)
    eng.ocr = fake_ocr
    eng.llm = None
    eng.translator = type("T", (), {"translate": lambda self, xs: ["перевод"] * len(xs)})()
    frame = Frame(img, 0, 0, Monitor(1, 0, 0, 1000, 400))
    old = Block([Line("old", (90, 300, 200, 320))], "старый")
    hit = Block([Line("fragment", (100, 100, 300, 120))], "кусок")
    res = eng.process(frame, crops=[(300, 50, 700, 200)], keep=[old, hit])
    boxes = [b.box for b in res.blocks]
    assert (100, 100, 800, 120) in boxes  # строка целиком, после расширения куска
    assert old.box in boxes and hit.box not in boxes  # старый кусок строки заменён
    assert len(seen) == 2


def test_merge_rects_joins_tab_strip_only():
    from screen_translator.core.engine import merge_rects

    tabs = [[48, 0, 212, 52], [218, 0, 352, 52], [388, 0, 522, 52], [548, 0, 672, 52]]
    assert merge_rects(tabs) == [[48, 0, 672, 52]]
    far = [[838, 268, 1292, 802], [0, 988, 282, 1062], [1358, 148, 1422, 212]]
    assert len(merge_rects(far)) == 3  # подсказка, строка адреса и значок — отдельно


def test_dropdown_grazing_paragraph_edge_keeps_its_plate():
    import numpy as np

    from screen_translator.core.engine import Block, Line, stale_blocks

    para = Block([Line("A paragraph of text", (380, 270, 1180, 370))], "абзац")
    old = np.full((108, 192), 200, np.int16)
    edge = old.copy()
    edge[10:60, 10:39] = 30  # список до x=390 задевает левый край абзаца (x=380)
    assert stale_blocks([para], (0, 0, 1920, 1080), old, edge) == []
    over = old.copy()
    over[25:40, 50:80] = 30  # окно легло на середину абзаца
    assert stale_blocks([para], (0, 0, 1920, 1080), old, over) == [0]


def test_subtitle_over_moving_video_is_not_stale():
    import cv2
    import numpy as np

    from screen_translator.core.engine import Block, Line, small_gray, stale_blocks
    from screen_translator.core.capture import thumbnail

    rng = np.random.default_rng(1)

    def frame(text):
        img = rng.integers(0, 255, (400, 800, 3), dtype=np.uint8)  # «видео» — каждый кадр другое
        img[300:360, 100:700] //= 4                                   # полупрозрачная подложка субтитра
        cv2.putText(img, text, (120, 345), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)
        return img

    sub = Block([Line("Hello there my friend", (100, 300, 700, 360))], "Привет, друг")
    area = (0, 0, 800, 400)
    a, b, c = frame("Hello there my friend"), frame("Hello there my friend"), frame("Something else now")
    assert stale_blocks([sub], area, thumbnail(a), thumbnail(b)) == [0]  # без букв — «сменилось»
    assert stale_blocks([sub], area, thumbnail(a), thumbnail(b), old_gray=small_gray(a), new_gray=small_gray(b)) == []
    assert stale_blocks([sub], area, thumbnail(a), thumbnail(c), old_gray=small_gray(a), new_gray=small_gray(c)) == [0]


def test_plan_crop_takes_the_whole_paragraph_whose_lines_changed():
    """Сменились верхние строки абзаца во всю ширину: распознаём абзац целиком, а не только его верх
    (иначе первая строка переводилась отдельно, а остальные оставались без перевода)."""
    import numpy as np
    from screen_translator.core.capture import thumbnail
    from screen_translator.core.engine import plan_crop
    from screen_translator.core.layout import Block, Line
    img = np.full((1000, 1600, 3), 255, np.uint8)
    old = thumbnail(img)
    ch = img.copy()
    ch[600:700, 400:1000] = 60  # сменились две верхние строки абзаца
    para = Block([Line("first line of the paragraph", (420, 640, 980, 660)),
                  Line("second line", (420, 666, 980, 686)), Line("third line", (420, 692, 980, 712)),
                  Line("fourth line at the bottom", (420, 718, 980, 738))])
    crops, keep, holes = plan_crop([para], (0, 0, 1600, 1000), old, thumbnail(ch))
    assert keep == []
    assert any(c[1] <= 640 and c[3] >= 738 for c in crops), crops
