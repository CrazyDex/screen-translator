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


def test_line_split_by_an_icon_stays_in_its_paragraph():
    """Википедия: строка разорвана значком звука — правый кусок не должен стать отдельной плашкой поверх абзаца."""
    ls = [Line("Alaska (/ə.ˈlæs.kə/", (479, 396, 640, 416), 0.95),
          Line(", ə-LASS-kə)[4] is a U.S. state located in the northwestern", (647, 394, 1055, 416), 0.97),
          Line("regions of North America. Part of the Western United States region, it is one of the two",
               (479, 421, 1088, 442), 0.99),
          Line("non-contiguous U.S. states, alongside Hawaii. Alaska is the northernmost,", (479, 447, 1000, 468), 0.99)]
    blocks = group_lines(ls)
    assert len(blocks) == 1, [b.text for b in blocks]
    assert "LASS-kə)[4] is a U.S. state" in blocks[0].text


def test_menu_items_in_one_row_stay_separate():
    blocks = group_lines([Line("File", (10, 10, 40, 30)), Line("Edit", (60, 10, 90, 30)), Line("View", (110, 10, 150, 30))])
    assert [b.text for b in blocks] == ["File", "Edit", "View"]
