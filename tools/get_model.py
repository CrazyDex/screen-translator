"""Скачивает модель Opus-MT с huggingface.co и переводит её в формат CTranslate2 (int8).

    python get_model.py            # большая модель tc-big (по умолчанию, лучше качество)
    python get_model.py --small    # базовая opus-mt-en-ru (в 3 раза меньше, хуже перевод)

Нужны пакеты transformers, torch, sentencepiece, sacremoses и ctranslate2 — только для конвертации.
Готовая модель кладётся в models/ в корне репозитория; сборка программы берёт её оттуда.
"""
from __future__ import annotations

import argparse
import json
import shutil
import urllib.request
from pathlib import Path

MODELS = {
    # Helsinki-NLP/opus-mt-tc-big-en-zle: английский → восточнославянские (русский, украинский, белорусский).
    # Просит метку языка >>rus<< перед текстом.
    "big": ("Helsinki-NLP/opus-mt-tc-big-en-zle", "opus-mt-tc-big-en-ru", ">>rus<<"),
    "small": ("Helsinki-NLP/opus-mt-en-ru", "opus-mt-en-ru", ""),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--small", action="store_true")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "models"))
    a = ap.parse_args()
    repo, name, prefix = MODELS["small" if a.small else "big"]
    out = Path(a.out) / name
    if (out / "model.bin").exists():
        print(f"Уже есть: {out}")
        return

    from ctranslate2.converters import TransformersConverter

    print(f"Скачиваю и конвертирую {repo} …")
    tmp = out.with_name(name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    TransformersConverter(repo).convert(str(tmp), quantization="int8")
    for f in ("source.spm", "target.spm"):
        for attempt in range(5):  # huggingface.co иногда отвечает 429 — повторяем
            try:
                urllib.request.urlretrieve(f"https://huggingface.co/{repo}/resolve/main/{f}", tmp / f)
                break
            except Exception:
                if attempt == 4:
                    raise
                import time
                time.sleep(10 * (attempt + 1))
    (tmp / "meta.json").write_text(json.dumps({"source": repo, "src_prefix": prefix}), "utf-8")
    tmp.rename(out)
    size = sum(p.stat().st_size for p in out.iterdir()) / 2**20
    print(f"Готово: {out} ({size:.0f} МБ)")


if __name__ == "__main__":
    main()
