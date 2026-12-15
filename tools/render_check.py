"""Нарисовать перевод поверх скриншота так же, как его рисует оверлей (для проверки вида без игры).

    python tools/render_check.py скриншот.png [скриншот2.png …] --out папка [--subs]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--subs", action="store_true")
    ap.add_argument("--lens", help="показать лупу у точки x,y (режим «только в лупе»)")
    a = ap.parse_args()

    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QImage, QPainter, QPixmap
    from PySide6.QtWidgets import QApplication

    from screen_translator import config
    from screen_translator.app import make_engine
    from screen_translator.core.capture import Frame, Monitor
    from screen_translator.ui.overlay import Overlay

    app = QApplication([])  # noqa: F841 — нужен для QFont и рисования
    s = config.load()
    eng = make_engine(s)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for path in a.images:
        img = np.array(Image.open(path).convert("RGB"))
        h, w = img.shape[:2]
        mon = Monitor(1, 0, 0, w, h)
        res = eng.process(Frame(img[:, :, ::-1].copy(), 0, 0, mon), s.min_confidence)
        ov = Overlay()
        ov.display = "subs" if a.subs else "over"
        ov.resize(w, h)
        ov._origin, ov._dpr = (0, 0), 1.0
        ov.result = res
        if a.lens:  # лупа у точки x,y
            from PySide6.QtCore import QPointF
            lx, ly = (float(v) for v in a.lens.split(","))
            ov._cursor_local = lambda: QPointF(lx, ly)
            ov.set_lens(True)
        pix = QPixmap.fromImage(QImage(img.data, w, h, 3 * w, QImage.Format_RGB888).copy())
        layer = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        layer.fill(0)
        ov.render(layer, QPoint(0, 0))  # оверлей очищает свой фон — рисуем на прозрачный слой
        p = QPainter(pix)
        p.drawImage(0, 0, layer)
        p.end()
        dst = out / (Path(path).stem + ("-subs" if a.subs else "-over") + ".png")
        pix.save(str(dst))
        print(dst, f"OCR {res.ocr_ms} мс, перевод {res.mt_ms} мс, надписей {len(res.blocks)}")


if __name__ == "__main__":
    main()
