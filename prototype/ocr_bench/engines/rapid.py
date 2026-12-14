"""PaddleOCR (PP-OCR) через ONNX Runtime — пакет rapidocr.
Engine — на процессоре; GpuEngine — на видеокарте через DirectML
(нужен пакет onnxruntime-directml вместо onnxruntime, работает с любой видеокартой под Windows)."""
from rapidocr import RapidOCR


class Engine:
    name = "rapidocr"
    params = None

    def __init__(self):
        self.e = RapidOCR(params=self.params)

    def __call__(self, path):
        r = self.e(str(path))
        if r.txts is None:
            return []
        out = []
        for t, b in zip(r.txts, r.boxes):
            xs, ys = [p[0] for p in b], [p[1] for p in b]
            out.append((t, (min(xs), min(ys), max(xs), max(ys))))
        return out


class GpuEngine(Engine):
    name = "rapidocr-gpu"
    params = {
        "EngineConfig.onnxruntime.use_dml": True,
    }
