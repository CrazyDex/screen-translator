from screen_translator.core.translator import (prepare, restore, russian_quotes, split_sentences, unquote,
                                               worth_translating)


def test_worth_translating():
    assert worth_translating("Start Battle")
    assert not worth_translating("48/48")
    assert not worth_translating("国W目")
    assert not worth_translating("Защита в ближнем бою + 15")  # уже русский (наш же перевод)
    assert not worth_translating("X")


def test_split_sentences_keeps_abbreviations():
    assert split_sentences("Hello there. How are you? Fine!") == ["Hello there.", "How are you?", "Fine!"]
    assert split_sentences("Mr. Smith came. He left.") == ["Mr. Smith came.", "He left."]
    assert split_sentences('He said "Go." Then left.') == ['He said "Go."', "Then left."]


def test_unquote_and_quotes():
    assert unquote('"Evening, travelers."') == ("Evening, travelers.", True)
    assert unquote('"Yes," he said, "no."')[1] is False
    assert russian_quotes('Он сказал "да" и "нет"') == "Он сказал «да» и «нет»"


def test_prepare_restore_caps_and_labels():
    assert prepare("ALONG THE ROAD...") == "Along the road..."
    assert restore("ALONG THE ROAD...", "Вдоль дороги...") == "ВДОЛЬ ДОРОГИ..."
    assert prepare("Start Battle") == "Start battle"
    assert prepare("Stash") == '"Stash"'
    assert restore("Stash", '"Тайник".') == "Тайник"
    assert restore("OSKAR", "«Оскар»") == "ОСКАР"
    assert restore("Hello world.", "Привет ⁇ мир.") == "Привет мир."
