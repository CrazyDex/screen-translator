"""Кадр → OCR (RapidOCR) → абзацы → перевод (CTranslate2). Печатает результат и время каждого этапа.

    python pipeline.py МОДЕЛЬ кадр1.png [кадр2.png | папка ...] [--json out.json] [--previews папка]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ocr_bench"))

from layout import Block, Line, group_lines  # noqa: E402
from translator import Translator, worth_translating  # noqa: E402


def make_ocr(gpu: bool = False):
    from engines.rapid import Engine, GpuEngine
    return GpuEngine() if gpu else Engine()


def process(image, ocr, tr: Translator) -> tuple[list[Block], dict]:
    t0 = time.perf_counter()
    lines = [Line(t, tuple(float(v) for v in box)) for t, box in ocr(image)]
    t1 = time.perf_counter()
    blocks = [b for b in group_lines(lines) if worth_translating(b.text)]
    for b, t in zip(blocks, tr.translate([b.text for b in blocks])):
        b.translation = t
    t2 = time.perf_counter()
    return blocks, {"ocr_ms": round((t1 - t0) * 1000), "mt_ms": round((t2 - t1) * 1000),
                    "lines": len(lines), "blocks": len(blocks)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("images", nargs="+")
    ap.add_argument("--device", default="auto", help="auto | cuda | cpu (перевод)")
    ap.add_argument("--ocr-gpu", action="store_true", help="RapidOCR на видеокарте (DirectML, Windows)")
    ap.add_argument("--cache", help="файл кэша переводов (json)")
    ap.add_argument("--json", help="сохранить абзацы и перевод сюда")
    ap.add_argument("--previews", help="папка для картинок-превью (перевод поверх и субтитры)")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    images = []
    for p in map(Path, a.images):
        images += sorted(x for x in p.iterdir() if x.suffix.lower() in (".png", ".jpg", ".jpeg")) if p.is_dir() else [p]
    a.images = [str(x) for x in images]

    ocr = make_ocr(a.ocr_gpu)
    tr = Translator(a.model, device=a.device, cache_file=a.cache)
    print(f"Перевод: {tr.device}/{tr.compute_type}")
    report = []
    for img in a.images:
        blocks, t = process(img, ocr, tr)
        print(f"\n=== {img}: OCR {t['ocr_ms']} мс, перевод {t['mt_ms']} мс, абзацев {t['blocks']}")
        for b in blocks:
            print(f"  {b.text}\n    → {b.translation}")
        report.append({"image": str(img), **t,
                       "blocks": [{"box": [round(float(v)) for v in b.box], "line_h": round(float(b.line_h), 1), "lines": len(b.lines),
                                   "line_texts": [l.text for l in b.lines],
                                   "line_boxes": [[round(float(v)) for v in l.box] for l in b.lines],
                                   "en": b.text, "ru": b.translation} for b in blocks]})
    # Повторный прогон тех же кадров: перевод целиком из кэша.
    t0 = time.perf_counter()
    for img in a.images[:1]:
        _, t = process(img, ocr, tr)
    print(f"\nПовтор первого кадра: перевод {t['mt_ms']} мс (кэш: {tr.hits} попаданий, {tr.misses} промахов)")
    tr.save_cache()
    mt = [r["mt_ms"] for r in report]
    ocr_t = [r["ocr_ms"] for r in report]
    print(f"Итого: {len(report)} кадров, OCR медиана {sorted(ocr_t)[len(ocr_t) // 2]} мс, "
          f"перевод медиана {sorted(mt)[len(mt) // 2]} мс (без кэша), устройство перевода {tr.device}")
    if a.json:
        Path(a.json).write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    if a.previews:
        from PIL import Image
        from render_preview import render_over, render_subs
        out = Path(a.previews)
        out.mkdir(parents=True, exist_ok=True)
        for r in report:
            if not r["blocks"]:
                continue
            img = Image.open(r["image"])
            stem = Path(r["image"]).stem
            render_over(img, r["blocks"]).save(out / f"{stem}-poverh.png")
            render_subs(img, r["blocks"]).save(out / f"{stem}-subtitry.png")
        print(f"Превью: {out}")


if __name__ == "__main__":
    main()
