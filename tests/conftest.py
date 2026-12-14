import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _isolated_data(tmp_path, monkeypatch):
    """Каждый тест — со своей папкой данных, чтобы не трогать настройки пользователя."""
    monkeypatch.setenv("ST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ST_LOCAL_DIR", str(tmp_path / "local"))


def model_dir():
    from screen_translator import paths
    return paths.mt_model_dir()


needs_model = pytest.mark.skipif(
    not (os.environ.get("ST_MODEL_DIR") or (ROOT / "models" / "opus-mt-tc-big-en-ru" / "model.bin").exists()),
    reason="нет модели перевода (задайте ST_MODEL_DIR)")

SHOTS = Path(os.environ.get("ST_SHOTS_DIR", ROOT / "shots"))
needs_shots = pytest.mark.skipif(not SHOTS.is_dir() or not any(SHOTS.glob("*.jpg")),
                                 reason="нет скриншотов Battle Brothers (ST_SHOTS_DIR)")
