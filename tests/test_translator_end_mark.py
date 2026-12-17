"""Точка в конце предложения не теряется (Opus-MT иногда её выбрасывает, и предложения абзаца сливались)."""
from screen_translator.core.translator import _keep_end_mark, restore


def test_lost_period_is_restored():
    assert _keep_end_mark("Welcome to the settings menu.", "Добро пожаловать в меню настроек") == \
        "Добро пожаловать в меню настроек."
    assert _keep_end_mark("Are you sure?", "Вы уверены") == "Вы уверены?"
    assert _keep_end_mark('He said "Stop."', "Он сказал «Стоп»") == "Он сказал «Стоп»."
    assert _keep_end_mark('He asked "Why?"', "Он спросил «Почему»") == "Он спросил «Почему?»"
    assert _keep_end_mark("Loading...", "Загрузка.") == "Загрузка…"


def test_nothing_added_where_not_needed():
    assert _keep_end_mark("Settings", "Настройки") == "Настройки"
    assert _keep_end_mark("Done.", "Готово.") == "Готово."
    assert _keep_end_mark("Wait!", "Подождите!") == "Подождите!"
    assert _keep_end_mark("Note:", "Примечание:") == "Примечание:"
    assert restore("Main Menu", "Главное меню.") == "Главное меню"
