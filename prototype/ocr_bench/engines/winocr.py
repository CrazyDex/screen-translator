"""Встроенное OCR Windows 10/11 (Windows.Media.Ocr). Работает только на Windows.
Нужен пакет: pip install winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage winrt-Windows.Foundation
и установленный английский языковой пакет OCR (обычно есть, если в системе есть английский)."""
import asyncio
from pathlib import Path

class Engine:
    name = "windows-ocr"
    def __init__(self):
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.globalization import Language
        self.engine = OcrEngine.try_create_from_language(Language("en-US"))
        if self.engine is None:
            raise RuntimeError("Нет английского пакета OCR: Параметры → Время и язык → Язык → English")

    async def _run(self, path):
        from winrt.windows.storage import StorageFile, FileAccessMode
        from winrt.windows.graphics.imaging import BitmapDecoder
        f = await StorageFile.get_file_from_path_async(str(Path(path).resolve()))
        stream = await f.open_async(FileAccessMode.READ)
        bmp = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()
        res = await self.engine.recognize_async(bmp)
        out = []
        for line in res.lines:
            ws = list(line.words)
            x1 = min(w.bounding_rect.x for w in ws); y1 = min(w.bounding_rect.y for w in ws)
            x2 = max(w.bounding_rect.x + w.bounding_rect.width for w in ws)
            y2 = max(w.bounding_rect.y + w.bounding_rect.height for w in ws)
            out.append((line.text, (x1, y1, x2, y2)))
        return out

    def __call__(self, path):
        return asyncio.run(self._run(path))
