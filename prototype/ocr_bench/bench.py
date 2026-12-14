"""Сравнение движков OCR по точности и скорости.

  python bench.py <папка> [--engines rapidocr,tesseract,windows-ocr] [--out results]

Если рядом с картинкой лежит N.json (эталон из gen_synthetic.py), считаются
метрики: CER (доля ошибочных символов) и доля строк, прочитанных почти идеально
(CER ≤ 5%). Для настоящих скриншотов без эталона сохраняется распознанный текст
и картинка с рамками — для проверки глазами.
"""
import argparse, importlib, json, statistics, time
from pathlib import Path
from PIL import Image, ImageDraw

ENGINES = {  # имя → (модуль, класс)
    "rapidocr": ("engines.rapid", "Engine"),
    "rapidocr-gpu": ("engines.rapid", "GpuEngine"),
    "tesseract": ("engines.tess", "Engine"),
    "windows-ocr": ("engines.winocr", "Engine"),
}


def lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def overlap(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1])
    return ix * iy / area if area else 0


def score(gt_lines, found):
    res = []
    for g in gt_lines:
        # все найденные строки, перекрывающие эталонную, склеиваем слева направо
        parts = sorted([f for f in found if overlap(g["box"], f[1]) > 0.3 or overlap(f[1], g["box"]) > 0.5], key=lambda f: f[1][0])
        text = " ".join(p[0] for p in parts)
        cer = lev(" ".join(g["text"].split()), " ".join(text.split())) / max(1, len(g["text"]))
        res.append({"gt": g["text"], "ocr": text, "cer": cer, "size": g["size"]})
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder"); ap.add_argument("--engines", default="rapidocr,tesseract"); ap.add_argument("--out", default="results")
    a = ap.parse_args()
    imgs = sorted(p for p in Path(a.folder).iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg") and not p.name.startswith("."))
    out = Path(a.out); out.mkdir(exist_ok=True)
    summary = {}
    for name in a.engines.split(","):
        mod, cls = ENGINES[name]
        try:
            eng = getattr(importlib.import_module(mod), cls)()
        except Exception as ex:  # движок недоступен на этой машине
            print(name, "пропущен:", ex); continue
        eng(imgs[0])  # прогрев
        times, lines = [], []
        for p in imgs:
            t = time.perf_counter(); found = eng(p); times.append(time.perf_counter() - t)
            gt = p.with_suffix(".json")
            if gt.exists():
                lines += score(json.loads(gt.read_text())["lines"], found)
            im = Image.open(p).convert("RGB"); d = ImageDraw.Draw(im)
            for txt, b in found:
                d.rectangle(b, outline=(255, 0, 255), width=2)
            im.save(out / f"{name}-{p.stem}.jpg", quality=80)
            (out / f"{name}-{p.stem}.txt").write_text("\n".join(t for t, _ in found), encoding="utf-8")
        s = {"images": len(imgs), "median_ms": round(statistics.median(times) * 1000), "max_ms": round(max(times) * 1000)}
        if lines:
            s["mean_cer_pct"] = round(100 * statistics.mean(l["cer"] for l in lines), 1)
            s["lines_ok_pct"] = round(100 * sum(l["cer"] <= 0.05 for l in lines) / len(lines), 1)
            small = [l for l in lines if l["size"] <= 15]
            if small:
                s["small_text_ok_pct"] = round(100 * sum(l["cer"] <= 0.05 for l in small) / len(small), 1)
            (out / f"{name}-errors.json").write_text(json.dumps([l for l in lines if l["cer"] > 0.05], ensure_ascii=False, indent=1), encoding="utf-8")
        summary[name] = s
        print(name, s)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
