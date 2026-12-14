"""Перевод с моделью: термины, имена, кэш. Нужна модель (ST_MODEL_DIR)."""
import pytest

from tests.conftest import needs_model


@pytest.fixture(scope="module")
def tr():
    from screen_translator import paths
    from screen_translator.core import glossary as G
    from screen_translator.core.translator import Translator
    g = G.build(G.available(paths.builtin_glossaries_dir()), {})
    return Translator(paths.mt_model_dir(), device="off", glossary=g)


@needs_model
def test_game_terms(tr):
    out = tr.translate(["Melee Defense + 15", "KITE SHIELD", "Stash", "Perks", "Start Battle", "Leave", "Health Potion"])
    assert out == ["Защита в ближнем бою + 15", "КАПЛЕВИДНЫЙ ЩИТ", "Хранилище", "Перки", "Начать бой", "Уйти",
                   "Зелье здоровья"]


@needs_model
def test_names_stay_and_quotes(tr):
    out = tr.translate(["LONNEBERG", "Grollfeste", '"Evening, travelers. Might I interest you in some wares?"'])
    assert out[0] == "LONNEBERG" and out[1] == "Grollfeste"
    assert out[2].startswith("«") and out[2].endswith("»") and "путешественники" in out[2]


@needs_model
def test_terms_inside_sentence(tr):
    out = tr.translate(["The Orc Warrior raises his Kite Shield."])[0]
    assert "орк-воин" in out.lower() and "каплевидный щит" in out.lower()


@needs_model
def test_cache_hit(tr):
    tr.translate(["A massive stone citadel built into the steep mountains"])
    hits = tr.hits
    tr.translate(["A massive stone citadel built into the steep mountains"])
    assert tr.hits == hits + 1
