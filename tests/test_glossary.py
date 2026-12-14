import json

from screen_translator import paths
from screen_translator.core import glossary as G


def bb():
    return G.build(G.available(paths.builtin_glossaries_dir()), {})


def test_builtin_glossaries_load_and_are_valid():
    files = G.available(paths.builtin_glossaries_dir())
    ids = [f.id for f in files]
    assert ids[0] == "general" and "battle_brothers" in ids
    for f in files:
        assert f.terms, f.id
        for k, v in f.terms.items():
            assert k.strip() == k and v.strip() == v, (f.id, k)
            assert any("а" <= c.lower() <= "я" or c == "ё" for c in v) or v in ("ОК",), (f.id, k, v)
        raw = json.loads(f.path.read_text("utf-8"))
        assert set(raw) >= {"id", "name", "terms"}


def test_exact_lookup_with_numbers_and_case():
    g = bb()
    assert g.lookup("Melee Defense + 15") == "Защита в ближнем бою + 15"
    assert g.lookup("Ranged Defense + 25") == "Защита от дальних атак + 25"
    assert g.lookup("Maximum Fatigue -16") == "Макс. усталость -16"
    assert g.lookup("Worth 200") == "Стоимость 200"
    assert g.lookup("KITE SHIELD") == "КАПЛЕВИДНЫЙ ЩИТ"
    assert g.lookup("Stash") == "Обоз"
    assert g.lookup("DAY 95") == "ДЕНЬ 95"
    assert g.lookup("Not interested.") == "Не интересует."
    assert g.lookup("Something unknown") is None
    assert g.lookup("30-45 120%") is None


def test_protect_and_restore_terms_inside_sentence():
    g = bb()
    text, found = g.protect("The Orc Warrior hits your Kite Shield.")
    assert text == "<1> hits your <2>."  # артикль уходит в метку
    assert found == [("Orc Warrior", "Орк-воин"), ("Kite Shield", "Каплевидный щит")]
    assert g.restore("<1> бьёт ваш <2>.", found) == "Орк-воин бьёт ваш каплевидный щит."
    assert g.restore("<1> бьёт.", found) is None  # потерянная метка → переводим без меток


def test_single_words_are_not_replaced_inside_phrases():
    g = bb()
    text, found = g.protect("Hold steady and leave now.")
    assert found == [] and text == "Hold steady and leave now."


def test_fixes_and_user_glossary_overrides(tmp_path):
    user = tmp_path / "user.json"
    G.GlossaryFile(id="user", name="Мой", terms={"Stash": "Склад"}, fixes={"щит": "щитъ"}, path=user).save()
    files = G.available(paths.builtin_glossaries_dir(), user)
    g = G.build(files, {"battle_brothers": True})
    assert g.lookup("Stash") == "Склад"
    assert g.fix("Защита мели") == "Защита в ближнем бою"
    assert g.fix("Большой щит") == "Большой щитъ"
    assert g.fix("Защита в ближнем бою") == "Защита в ближнем бою"


def test_disabled_glossary_is_not_used():
    files = G.available(paths.builtin_glossaries_dir())
    g = G.build(files, {"battle_brothers": False})
    assert g.lookup("Melee Defense") is None
    assert g.lookup("Options") == "Настройки"


def test_broken_user_glossary_does_not_crash(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{ это не json", "utf-8")
    files = G.available(paths.builtin_glossaries_dir(), bad)
    assert all(f.id != "user" for f in files)


def test_version_changes_with_content():
    a = G.Glossary([G.GlossaryFile(id="a", name="a", terms={"X y": "икс"})])
    b = G.Glossary([G.GlossaryFile(id="a", name="a", terms={"X y": "игрек"})])
    assert a.version != b.version


def test_proper_names_keep_capital_inside_sentence():
    g = bb()
    text, found = g.protect("Only for followers of Davkul and the Wiederganger.")
    out = g.restore(text.replace("Only for followers of", "Только для последователей").replace("and", "и"), found)
    assert "Давкул" in out and "видергангер" in out
