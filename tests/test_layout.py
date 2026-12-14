from screen_translator.core.layout import Line, group_lines


def L(t, x0, y0, x1, y1):
    return Line(t, (x0, y0, x1, y1))


def test_paragraph_lines_are_merged():
    lines = [L("While marching along, a lone merchant with his packhorse", 820, 312, 1250, 332),
             L("emerges onto your path. He has his arms out and his hands visible.", 820, 333, 1320, 353)]
    blocks = group_lines(lines)
    assert len(blocks) == 1
    assert blocks[0].text.startswith("While marching along") and blocks[0].text.endswith("visible.")


def test_list_items_and_log_lines_are_not_merged():
    lines = [L("Melee Defense + 15", 645, 272, 860, 296), L("Ranged Defense + 25", 685, 298, 830, 320),
             L("Maximum Fatigue -16", 690, 322, 830, 342)]
    assert len(group_lines(lines)) == 3
    log = [L("Brigand Thug suffers Injured Shoulder", 10, 10, 300, 30), L("Brigand Thug is fleeing", 10, 31, 200, 51)]
    assert len(group_lines(log)) == 2


def test_heading_not_merged_with_text_and_hyphenation():
    lines = [L("KITE SHIELD", 583, 119, 699, 142), L("An elongated wooden shield covered in", 584, 143, 884, 166)]
    assert len(group_lines(lines)) == 2
    b = group_lines([L("It is possi-", 0, 0, 300, 20), L("bly true and long enough here.", 0, 21, 300, 41)])
    assert b[0].text == "It is possibly true and long enough here."


def test_zero_height_lines_do_not_crash():
    assert len(group_lines([L("abc", 0, 10, 10, 10), L("def", 0, 10, 10, 10)])) == 2
