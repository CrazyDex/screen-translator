"""Весь путь на настоящих скриншотах Battle Brothers (из Steam). Нужны модель и скриншоты."""
import numpy as np
import pytest

from tests.conftest import SHOTS, needs_model, needs_shots


@pytest.fixture(scope="module")
def engine():
    from screen_translator import config
    from screen_translator.app import make_engine
    return make_engine(config.Settings())


def run(engine, name):
    from PIL import Image

    from screen_translator.core.capture import Frame, Monitor
    img = np.array(Image.open(SHOTS / name).convert("RGB"))[:, :, ::-1].copy()
    res = engine.process(Frame(img, 0, 0, Monitor(1, 0, 0, img.shape[1], img.shape[0])))
    return {b.text: b.translation for b in res.blocks}


@needs_model
@needs_shots
def test_inventory_tooltip(engine):
    t = run(engine, "bb03.jpg")
    assert t.get("Melee Defense + 15") == "Защита в ближнем бою + 15"
    assert t.get("KITE SHIELD") == "КАПЛЕВИДНЫЙ ЩИТ"
    assert t.get("Start Battle") == "Начать бой"


@needs_model
@needs_shots
def test_event_window(engine):
    t = run(engine, "bb06.jpg")
    joined = " ".join(t.values())
    assert "800 крон" in joined and "боевые братья" in joined.lower()
    assert "Защита мели" not in joined
