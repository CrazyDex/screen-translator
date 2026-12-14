"""Tesseract 5 (LSTM) — классический открытый OCR, только CPU."""
import pytesseract
from PIL import Image

class Engine:
    name = "tesseract"
    def __call__(self, path):
        d = pytesseract.image_to_data(Image.open(path), lang="eng", output_type=pytesseract.Output.DICT)
        rows = {}
        for i, w in enumerate(d["text"]):
            if not w.strip() or float(d["conf"][i]) < 0:
                continue
            k = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
            x, y, ww, hh = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
            if k in rows:
                t, (x1, y1, x2, y2) = rows[k]
                rows[k] = (t + " " + w, (min(x1, x), min(y1, y), max(x2, x + ww), max(y2, y + hh)))
            else:
                rows[k] = (w, (x, y, x + ww, y + hh))
        return list(rows.values())
