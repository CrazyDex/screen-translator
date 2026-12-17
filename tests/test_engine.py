

def test_overlapping_crops_do_not_double_a_line():
    from screen_translator.core.engine import _mostly_same_place
    assert _mostly_same_place((349, 849, 880, 890), (350, 852, 882, 889))
    assert not _mostly_same_place((349, 816, 880, 850), (350, 852, 882, 889))
