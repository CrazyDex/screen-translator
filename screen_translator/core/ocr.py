"""Распознавание текста: PaddleOCR (PP-OCR) через ONNX Runtime — пакет rapidocr.

На Windows используется onnxruntime-directml: распознавание идёт на любой видеокарте
(NVIDIA, AMD, Intel) через DirectX 12. Если видеокарта не запустилась — на процессоре.
"""
from __future__ import annotations

import logging
import os
import re

import numpy as np

from screen_translator.core.layout import Line

log = logging.getLogger(__name__)


def default_threads() -> int:
    """Половина ядер (но не меньше 2): вторая половина остаётся игре."""
    n = os.cpu_count() or 4
    return max(2, n // 2)


# На ноутбуке DirectX первой отдаёт встроенную видеокарту (Intel/AMD), и распознавание шло на ней —
# в разы медленнее, чем на игровой (RTX). Просим у DirectML самую мощную видеокарту.
_DML_FAST = {"performance_preference": "high_performance", "device_filter": "gpu"}


class _DmlChoice:
    """На время создания движков подставить настройки DirectML (rapidocr сам их передать не умеет)."""

    def __init__(self, cfg: dict | None):
        self.cfg = cfg
        self._old = None

    def __enter__(self):
        if self.cfg is None:
            return self
        try:
            from rapidocr.inference_engine.onnxruntime import provider_config as pc
            self._pc = pc
            self._old = pc.ProviderConfig.dml_ep_cfg
            cfg = dict(self.cfg)
            pc.ProviderConfig.dml_ep_cfg = lambda _self: dict(cfg)
        except Exception as e:  # noqa: BLE001
            log.debug("выбор видеокарты для DirectML недоступен: %s", e)
            self._old = None
        return self

    def __exit__(self, *exc):
        if self._old is not None:
            self._pc.ProviderConfig.dml_ep_cfg = self._old
        return False


class Ocr:
    def __init__(self, gpu: str = "auto", threads: int = 0):
        from rapidocr import RapidOCR

        threads = threads or default_threads()
        self._base = base = {
            "Global.use_cls": False,          # в играх текст горизонтальный — поворот не проверяем (быстрее)
            "Global.log_level": "warning",
            "EngineConfig.onnxruntime.intra_op_num_threads": threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            # По умолчанию поиск строк растягивает картинку так, чтобы её МЕНЬШАЯ сторона была 736 точек.
            # Полоса субтитров 1190×160 раздувалась до 5400×736: на процессоре 3–5 с вместо 0,4 с, а строка
            # субтитра рвалась на куски («is t» + «that» + «we simply»). Кусок экрана распознаём в его
            # настоящем размере, как и весь экран, — уменьшаем только картинки больше 4096 точек.
            "Det.limit_type": "max",
            "Det.limit_side_len": 4096,
        }
        self.device = "cpu"
        self.engine = None
        self._dml_cfg = None
        from screen_translator import gpus
        card = gpus.resolve(gpu)
        if card is not None and _dml_available():
            log.info("Распознавание: видеокарта %s", card.name)
            # номер адаптера DirectX — та самая видеокарта, что выбрана в настройках
            for cfg in [{"device_id": str(card.index)}] + ([_DML_FAST] if gpus.normalize(gpu) == "auto" else []):
                try:
                    with _DmlChoice(cfg):
                        self.engine = RapidOCR(params={**base, "EngineConfig.onnxruntime.use_dml": True})
                    self.engine(np.zeros((64, 256, 3), np.uint8))  # проверка, что DirectML поднялся
                    self.device = "gpu"
                    self._dml_cfg = cfg
                    break
                except Exception as e:
                    log.warning("Распознавание на видеокарте не запустилось (%s)", e)
                    self.engine = None
            if self.engine is None:
                log.warning("Работаю на процессоре")
        if self.engine is None:
            self.engine = RapidOCR(params=base)
        # Вторая модель — только для строк (восточнославянские языки + латиница). Основная модель не знает
        # кириллицы и читает русский текст как латинскую абракадабру («Включите режим» → «Bκote pexk»),
        # которую потом пытается перевести. Подозрительные строки перечитываем этой моделью и выбрасываем русские.
        self._ru_rec = None
        self._ru_seen: dict[str, bool] = {}  # текст строки → русская ли (проверка дорогая, ответ запоминаем)
        self._load_ru(self.device == "gpu")

    def _load_ru(self, dml: bool) -> None:
        from rapidocr import RapidOCR
        try:
            from rapidocr.utils.typings import LangRec, ModelType, OCRVersion
            params = {**self._base, "Rec.lang_type": LangRec.ESLAV, "Rec.ocr_version": OCRVersion.PPOCRV5,
                      "Rec.model_type": ModelType.MOBILE}
            if dml:
                params["EngineConfig.onnxruntime.use_dml"] = True
            with _DmlChoice(getattr(self, "_dml_cfg", None) if dml else None):
                self._ru_rec = RapidOCR(params=params)._load_rec_model()
        except Exception as e:
            self._ru_rec = None
            log.warning("Модель для русского текста не загрузилась (%s): русские строки отсеиваю по буквам", e)

    def _to_cpu(self) -> None:
        from rapidocr import RapidOCR
        self.engine = RapidOCR(params=self._base)
        self.device = "cpu"
        self._load_ru(False)

    def __call__(self, bgr: np.ndarray, min_score: float = 0.0) -> list[Line]:
        """Кадр BGR (как в OpenCV) → строки текста с рамками в координатах кадра."""
        if bgr.size == 0 or min(bgr.shape[:2]) < 8:
            return []
        try:
            r = self.engine(bgr, return_word_box=True)
            words = getattr(r, "word_results", None)
        except TypeError:  # старая RapidOCR без рамок слов
            r, words = self.engine(bgr), None
        except Exception as e:
            if self.device != "gpu":
                raise
            # Видеокарта «отвалилась» (кончилась память под игру, сброс драйвера): DirectML после этого
            # ломается насовсем, и раньше каждый кадр падал с ошибкой до перезапуска программы.
            log.warning("Распознавание на видеокарте сломалось (%s), перехожу на процессор", str(e)[-300:])
            self._to_cpu()
            r = self.engine(bgr, return_word_box=True)
            words = getattr(r, "word_results", None)
        if r.txts is None or r.boxes is None:
            return []
        scores = r.scores if r.scores is not None else [1.0] * len(r.txts)
        if not words or len(words) != len(r.txts):
            words = [None] * len(r.txts)
        out = []
        for t, b, s, wr in zip(r.txts, r.boxes, scores, words):
            if s < min_score or not t.strip():
                continue
            xs, ys = [p[0] for p in b], [p[1] for p in b]
            line = Line(t.strip(), (float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))), float(s))
            out += split_wide_gaps(line, wr)
        return self._drop_russian(bgr, drop_cut_lines(out, bgr.shape[0]))

    def _drop_russian(self, bgr: np.ndarray, lines: list[Line]) -> list[Line]:
        """Убрать строки, которые на самом деле написаны по-русски (справка, рабочий стол, русские игры)."""
        # Перечитываем только сомнительные строки (русские буквы, похожие на латинские, — «в поиске» →
        # «B noe» — дают уверенность ниже 0,97), не больше RU_CHECK_MAX за кадр, и запоминаем ответ по тексту.
        # Раньше на видеокарте перечитывались все строки: на GTX 1050 это 12–22 с на кадр с Википедией.
        bad = {i for i, ln in enumerate(lines) if self._ru_seen.get(ln.text) is True}
        check = [i for i, ln in enumerate(lines)
                 if ln.text not in self._ru_seen and LATIN2.search(ln.text)
                 and (suspicious(ln) or ln.score < 0.97)]
        check = sorted(check, key=lambda i: lines[i].score)[:RU_CHECK_MAX]
        if not check:
            return [ln for i, ln in enumerate(lines) if i not in bad] if bad else lines
        if self._ru_rec is None:
            bad |= {i for i in check if NON_ASCII_LETTER.search(lines[i].text)}
        else:
            from rapidocr.ch_ppocr_rec.typings import TextRecInput
            h, w = bgr.shape[:2]
            crops = []
            for i in check:
                x0, y0, x1, y1 = lines[i].box
                crops.append(bgr[max(0, int(y0)):min(h, int(y1) + 1), max(0, int(x0)):min(w, int(x1) + 1)])
            try:
                res = self._ru_rec(TextRecInput(img=crops))
                if len(self._ru_seen) > 5000:
                    self._ru_seen.clear()
                for i, txt in zip(check, res.txts or ()):
                    ru = is_russian(txt)
                    self._ru_seen[lines[i].text] = ru
                    if ru:
                        bad.add(i)
            except Exception as e:
                log.debug("проверка русского текста: %s", e)
                bad |= {i for i in check if NON_ASCII_LETTER.search(lines[i].text)}
        if bad:
            log.debug("пропущены русские строки: %s", [lines[i].text for i in sorted(bad)])
        return [ln for i, ln in enumerate(lines) if i not in bad]


_WORD = re.compile(r"[^\W\d_]{3,}")
RU_CHECK_MAX = 24
LATIN2 = re.compile(r"[A-Za-z].*[A-Za-z]")
NON_ASCII_LETTER = re.compile(r"[^\W\d_A-Za-z]")
CYR = re.compile(r"[\u0400-\u04FF]")


def split_wide_gaps(line: Line, words) -> list[Line]:
    """OCR склеивает в одну строку пункты меню, стоящие в ряд («Home News Sport Business»),
    и подпись со значением («Owner      State of Alaska»). Режем строку там, где пробел
    между словами намного шире обычного: каждый кусок переводится отдельно и на своём месте."""
    if not words or len(words) < 2:
        return [line]
    try:
        ws = []
        for w in words:
            txt, pts = str(w[0]), w[2]
            wx = [float(p[0]) for p in pts]
            ws.append((txt, min(wx), max(wx)))
    except (TypeError, IndexError, ValueError):
        return [line]
    if "".join(t for t, _, _ in ws).replace(" ", "") != line.text.replace(" ", ""):
        return [line]  # рамки слов не совпали с текстом строки — не рискуем
    # Рамки слов должны покрывать рамку строки от края до края. На некоторых видеокартах RapidOCR
    # отдаёт их сжатыми к началу строки — тогда резать нельзя: кусок строки получал весь текст
    # абзаца и рисовался узкой полоской слева.
    tol = max(1.5 * line.h, 0.08 * (line.box[2] - line.box[0]))
    if abs(ws[0][1] - line.box[0]) > tol or abs(ws[-1][2] - line.box[2]) > tol \
            or any(b[1] < a[1] - 2 for a, b in zip(ws, ws[1:])):
        return [line]
    # Ширину пробела меряем в средних знаках строки: обычный пробел ≈ 0,5–1 знака,
    # между пунктами меню и колонками таблицы — 1,5 знака и больше.
    # В строке пункта меню все слова с заглавной и нет знаков предложения — там режем
    # по пробелу от 1,4 знака; в обычном тексте — только по очень широкому (колонки таблицы).
    char_w = (ws[-1][2] - ws[0][1]) / max(1, len(line.text))
    menu = len(ws) >= 2 and all(t[:1].isupper() or not t[:1].isalpha() for t, _, _ in ws) \
        and not re.search(r"[.,;:!?()]", line.text)
    limit = max((1.4 if menu else 2.6) * char_w, 0.3 * line.h)
    parts, cur = [], [ws[0]]
    for prev, w in zip(ws, ws[1:]):
        if w[1] - prev[2] > limit:
            parts.append(cur)
            cur = []
        cur.append(w)
    parts.append(cur)
    # Режем, только если в каждом куске есть слово: «Worth ●200» — подпись со значением, их не разделяем.
    merged = [parts[0]]
    for p in parts[1:]:
        if _WORD.search(" ".join(t for t, _, _ in p)) and _WORD.search(" ".join(t for t, _, _ in merged[-1])):
            merged.append(p)
        else:
            merged[-1] = merged[-1] + p
    parts = merged
    if len(parts) == 1:
        return [line]
    y0, y1 = line.box[1], line.box[3]
    return [Line(" ".join(t for t, _, _ in p), (max(line.box[0], p[0][1] - 2), y0, min(line.box[2], p[-1][2] + 2), y1),
                 line.score) for p in parts]


def drop_cut_lines(lines: list[Line], frame_h: int) -> list[Line]:
    """Строка, обрезанная краем кадра (страница прокручена), читается мусором
    («aets as a simnle»). Убираем строки у верхнего/нижнего края, заметно ниже обычных."""
    if len(lines) < 3:
        return lines
    hs = sorted(ln.h for ln in lines)
    typical = hs[len(hs) // 2]
    return [ln for ln in lines
            if not ((ln.box[1] <= 1 or ln.box[3] >= frame_h - 2) and ln.h < 0.7 * typical)]


def suspicious(ln: Line) -> bool:
    """Строка могла быть русской, прочитанной латиницей: чужие буквы, низкая уверенность
    или слишком мало букв для такой длинной рамки (кириллица распознаётся пробелами)."""
    t = ln.text
    if NON_ASCII_LETTER.search(t) or ln.score < 0.93:
        return True
    x0, y0, x1, y1 = ln.box
    h = max(1.0, y1 - y0)
    expected = (x1 - x0) / (0.55 * h)          # примерно столько знаков помещается в рамку
    return len(t.replace(" ", "")) < 0.45 * expected


def is_russian(text: str) -> bool:
    """В строке заметная доля кириллицы — значит, переводить её не нужно."""
    letters = [c for c in text if c.isalpha()]
    cyr = len(CYR.findall(text))
    n = max(1, len(letters))
    # Русская фраза с английскими словами внутри («режим Borderless Windowed») — тоже русская.
    return (cyr >= 3 and cyr >= 0.1 * n) or (cyr >= 2 and cyr >= 0.3 * n)


def _dml_available() -> bool:
    try:
        import onnxruntime as ort
        return "DmlExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False
