"""Сайты: меню в ряд, адреса, пометки Википедии, размер и положение перевода."""
import os

import pytest

from screen_translator.core.layout import Line, group_lines
from screen_translator.core.ocr import drop_cut_lines, split_wide_gaps
from screen_translator.core.translator import restore, worth_translating

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def W(t, x0, x1):
    return (t, 0.99, [[x0, 0], [x1, 0], [x1, 20], [x0, 20]])


def test_menu_row_is_split_into_items():
    ln = Line("Sport Business Technology Health", (482, 89, 740, 114))
    words = [W("Sport", 482, 518), W("Business", 536, 592), W("Technology", 605, 680), W("Health", 697, 740)]
    assert [p.text for p in split_wide_gaps(ln, words)] == ["Sport", "Business", "Technology", "Health"]


def test_prose_and_labels_with_values_are_not_split():
    prose = Line("The Alaska Railroad (reporting mark ARR) is", (365, 125, 703, 156))
    words = [W("The", 365, 393), W("Alaska", 400, 448), W("Railroad", 455, 513), W("(reporting", 525, 598),
             W("mark", 605, 643), W("ARR)", 650, 683), W("is", 690, 703)]
    assert len(split_wide_gaps(prose, words)) == 1
    stat = Line("Maximum Fatigue -16", (689, 0, 830, 16))
    assert len(split_wide_gaps(stat, [W("Maximum", 689, 750), W("Fatigue", 758, 806), W("-16", 806, 830)])) == 1
    worth = Line("Worth 200", (661, 0, 736, 17))  # значение за иконкой монеты остаётся с подписью
    assert len(split_wide_gaps(worth, [W("Worth", 661, 696), W("200", 715, 736)])) == 1


def test_line_cut_by_frame_edge_is_dropped():
    lines = [Line("Some text here", (0, 100, 300, 120)), Line("More text", (0, 130, 300, 150)),
             Line("Other line", (0, 160, 300, 180)), Line("aets as a simnle", (0, 889, 300, 900))]
    assert [l.text for l in drop_cut_lines(lines, 900)] == ["Some text here", "More text", "Other line"]


def test_urls_and_units_are_not_translated():
    assert not worth_translating("alaskarailroad.com (arn.)")
    assert not worth_translating("• 760 kM")
    assert worth_translating("Visit www.python.org for more information")
    assert worth_translating("State of Alaska")


def test_wikipedia_tags_are_removed():
    assert restore("3. An Informal Introduction", "3. (англ.) Неформальное введение") == "3. Неформальное введение"
    assert restore("Fort (old) name", "Форт (стар.) (англ.) имя") == "Форт (стар.) (англ.) имя"


def test_url_line_is_not_glued_to_label_and_numbers_stay_apart():
    blocks = group_lines([Line("Alaska", (805, 725, 861, 751)), Line("alaskarailroad.com", (804, 762, 956, 789))])
    assert len(blocks) == 2
    blocks = group_lines([Line("467 mi", (660, 190, 708, 204)), Line("752 km", (660, 204, 708, 218))])
    assert len(blocks) == 2


def test_centered_paragraph_is_one_block():
    lines = [Line("GitHub Actions makes it easy to automate all your software workflows, now", (514, 255, 1086, 275)),
             Line("with world-class CI/CD. Build, test, and deploy your code right from GitHub.", (513, 279, 1087, 299)),
             Line("Make code reviews, branch management, and issue triaging work the way you", (505, 303, 1095, 323)),
             Line("want.", (780, 327, 820, 347))]
    blocks = group_lines(lines)
    assert len(blocks) == 1 and blocks[0].centered


@pytest.fixture(scope="module")
def qapp():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_font_not_bigger_than_original(qapp):
    from screen_translator.ui.overlay import source_px
    # Википедия: шрифт 16 px, рамка OCR 25–31 px — кегль берём по ширине строки, а не по высоте рамки.
    px = source_px([("trains in the state of Alaska. The railroad's mainline runs between Seward on the southern coast and",
                     763.0)], 27)
    assert 12 <= px <= 19  # раньше было 0,74 × 27 = 20 — крупнее оригинала


def test_short_labels_get_size_of_nearby_text(qapp):
    from screen_translator.ui.overlay import even_sizes
    sizes = even_sizes([16.0, 16.5, 15.5, 22.4, 16.0], [40, 30, 25, 4, 6])
    assert sizes[3] < 18


def test_single_line_stays_left_and_respects_neighbour(qapp):
    from PySide6.QtCore import QRectF

    from screen_translator.ui.overlay import fit_block
    bounds = QRectF(0, 0, 1600, 900)
    plan = fit_block("Железная дорога Аляски", QRectF(360, 34, 183, 30), 30, 1.0, bounds, True, px=18)
    assert plan.rect.left() == 360  # текст начинается там же, где оригинал
    plan = fit_block("Искусство", QRectF(822, 89, 30, 25), 25, 1.0, bounds, True, px=15, right=865)
    assert plan.font.pixelSize() < 15  # уменьшили, чтобы не залезть на соседний пункт меню


def test_bad_word_boxes_do_not_split_line():
    # рамки слов сжаты к началу строки (так бывает с DirectML) — строку не режем
    ln = Line("Sport Business Technology Health", (482, 89, 1740, 114))
    words = [W("Sport", 482, 500), W("Business", 536, 560), W("Technology", 605, 640), W("Health", 697, 720)]
    assert split_wide_gaps(ln, words) == [ln]


def test_long_translation_of_label_wraps_in_its_column(qapp):
    from PySide6.QtCore import QRectF

    from screen_translator.ui.overlay import fit_block
    # Карточка Википедии у края узкого окна браузера: «Freight and passenger railroad».
    window = QRectF(0, 0, 900, 900)
    plan = fit_block("Железнодорожная линия, используемая для перевозки грузов и пассажиров.",
                     QRectF(640, 400, 210, 22), 22, 1.0, window, True, px=14)
    assert plan.rect.left() >= 600 and plan.rect.right() <= 900  # не вылезли за окно
    assert plan.rect.width() <= 210 * 1.3 + 1
    assert plan.wrap and plan.rect.height() > 22


def test_plate_does_not_cover_other_windows(qapp):
    from PySide6.QtCore import QRectF

    from screen_translator.ui.overlay import Overlay
    ov = Overlay()
    ov._origin, ov._dpr = (0, 0), 1.0
    ov.resize(1600, 900)
    ov.windows = [(1000, 100, 1500, 600), (0, 0, 1600, 900)]  # сверху — другое окно, под ним браузер
    ov.own_rects = [(200, 500, 600, 800)]                     # настройки переводчика
    area, clip = ov._window_of(QRectF(700, 300, 200, 20), QRectF(0, 0, 1600, 900))
    assert area == QRectF(0, 0, 1600, 900)
    assert not clip.contains(QRectF(1100, 300, 10, 10).toAlignedRect().center())
    assert not clip.contains(QRectF(300, 600, 10, 10).toAlignedRect().center())
    assert clip.contains(QRectF(800, 305, 10, 10).toAlignedRect().center())
    area, _ = ov._window_of(QRectF(1100, 200, 100, 20), QRectF(0, 0, 1600, 900))
    assert area == QRectF(1000, 100, 500, 500)  # текст в верхнем окне — раскладываем в его рамке
