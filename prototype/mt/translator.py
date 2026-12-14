"""Офлайн-перевод EN→RU: Opus-MT (Marian) через CTranslate2.

Видеокарта NVIDIA, если CTranslate2 её видит, иначе процессор.
Перевод идёт по предложениям, каждое предложение кэшируется: в игре одни и те же
строки (кнопки, подсказки, заголовки) повторяются постоянно, и повтор не стоит ничего.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

import ctranslate2
import sentencepiece as spm

LATIN = re.compile(r"[A-Za-z]")
# Конец предложения: . ! ? … и закрывающая кавычка после них, затем пробел.
_SENT_END = re.compile(r"(?<=[.!?…])[\"'”’»)]*\s+(?=[\"'“‘«(]?[A-Z0-9])")


def worth_translating(text: str) -> bool:
    """Переводим только строки, где есть хотя бы 2 латинские буквы (числа, 48/48 и иероглифы-иконки — нет)."""
    return len(LATIN.findall(text)) >= 2


_OPEN_Q = "\"'“‘«"
_CLOSE_Q = "\"'”’»"
_STRAY_Q = re.compile(r"^[\"“”«»]+|[\"“”«»]+$")


def unquote(text: str) -> tuple[str, bool]:
    """Абзац целиком в кавычках (реплика) → текст без кавычек и признак.
    Иначе кавычки разрезаются по предложениям, и модель путается."""
    t = text.strip()
    if len(t) > 2 and t[0] in _OPEN_Q and t[-1] in _CLOSE_Q:
        return t[1:-1].strip(), True
    return t, False


def russian_quotes(text: str) -> str:
    """Прямые двойные кавычки → «ёлочки», по очереди открывающая/закрывающая."""
    out, opened = [], False
    for ch in text:
        if ch in "\"“”":
            out.append("»" if opened else "«")
            opened = not opened
        else:
            out.append(ch)
    return "".join(out)


def split_sentences(text: str) -> list[str]:
    parts = []
    last = 0
    for m in _SENT_END.finditer(text):
        # Разрез сразу после знака и кавычки, пробелы выбрасываем.
        cut = m.start() + len(m.group(0).rstrip())
        parts.append(text[last:cut].strip())
        last = m.end()
    parts.append(text[last:].strip())
    return [p for p in parts if p]


def _add_cuda_dll_dirs() -> None:
    """Windows: cuBLAS из pip-пакета nvidia-cublas-cu12 лежит не в PATH — подсказываем, где искать."""
    if sys.platform != "win32":
        return
    try:
        import nvidia  # type: ignore
    except ImportError:
        return
    for root in getattr(nvidia, "__path__", []):
        for bin_dir in Path(root).glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


def pick_device(prefer: str = "auto") -> tuple[str, str]:
    """Возвращает (device, compute_type)."""
    if prefer in ("auto", "cuda"):
        _add_cuda_dll_dirs()
        try:
            if ctranslate2.get_cuda_device_count() > 0:
                return "cuda", "int8_float16"
        except Exception:
            pass
        if prefer == "cuda":
            raise RuntimeError("CTranslate2 не видит видеокарту NVIDIA (нет драйвера или cuBLAS 12)")
    return "cpu", "int8"


def _short_label(s: str) -> bool:
    """Подпись интерфейса: 1–3 слова С Заглавных, без точки (Stash, Melee Defense, Start Battle)."""
    w = s.split()
    return 1 <= len(w) <= 3 and s[-1].isalpha() and all(x[:1].isupper() for x in w) and not s.isupper()


def _prepare(s: str) -> str:
    # ВЕРХНИЙ РЕГИСТР модель переводит плохо (транслитом), а подписи С Заглавных Букв
    # принимает за имена собственные (Stash → «Сташ»). Переводим как обычный текст.
    if s.isupper() and len(s) > 3:
        return s.capitalize()
    if _short_label(s):
        return s.lower()
    return s


def _restore(src: str, tr: str) -> str:
    if src.isupper() and len(src) > 3:
        return tr.upper()
    if _short_label(src):
        tr = tr.rstrip(".")
        return tr[:1].upper() + tr[1:]
    return tr


class Translator:
    def __init__(self, model_dir: str | Path, device: str = "auto", threads: int = 0,
                 cache_file: str | Path | None = None, cache_size: int = 20000, beam_size: int = 4):
        model_dir = Path(model_dir)
        self.device, self.compute_type = pick_device(device)
        try:
            self.model = ctranslate2.Translator(str(model_dir), device=self.device,
                                                compute_type=self.compute_type, intra_threads=threads)
        except Exception:
            if self.device != "cuda" or device == "cuda":
                raise
            # Видеокарта нашлась, но не запустилась (например, нет cuBLAS) — работаем на процессоре.
            self.device, self.compute_type = "cpu", "int8"
            self.model = ctranslate2.Translator(str(model_dir), device="cpu",
                                                compute_type="int8", intra_threads=threads)
        self.sp_src = spm.SentencePieceProcessor(model_file=str(model_dir / "source.spm"))
        self.sp_tgt = spm.SentencePieceProcessor(model_file=str(model_dir / "target.spm"))
        meta = model_dir / "meta.json"
        # Многоязычные модели (opus-mt-tc-big-en-zle) просят метку языка перед текстом.
        self.src_prefix = json.loads(meta.read_text("utf-8")).get("src_prefix", "") if meta.exists() else ""
        self.beam_size = beam_size
        self.cache: OrderedDict[str, str] = OrderedDict()
        self.cache_size = cache_size
        self.cache_file = Path(cache_file) if cache_file else None
        self.hits = self.misses = 0
        self._lock = threading.Lock()
        if self.cache_file and self.cache_file.exists():
            self.cache.update(json.loads(self.cache_file.read_text("utf-8")))

    # --- кэш ---
    @staticmethod
    def _key(s: str) -> str:
        return " ".join(s.split())

    def save_cache(self) -> None:
        if self.cache_file:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cache, ensure_ascii=False), "utf-8")
            tmp.replace(self.cache_file)

    # --- перевод ---
    def _translate_raw(self, sentences: list[str]) -> list[str]:
        tokens = []
        for s in sentences:
            t = self.sp_src.encode(s, out_type=str)
            if self.src_prefix:
                t = [self.src_prefix] + t
            tokens.append(t + ["</s>"])
        res = self.model.translate_batch(tokens, beam_size=self.beam_size, max_decoding_length=256,
                                         repetition_penalty=1.1)
        return [self.sp_tgt.decode(r.hypotheses[0]) for r in res]

    def translate_sentences(self, sentences: list[str]) -> list[str]:
        out: list[str | None] = []
        todo: dict[str, list[int]] = {}
        with self._lock:
            for i, s in enumerate(sentences):
                k = self._key(s)
                if k in self.cache:
                    self.cache.move_to_end(k)
                    out.append(self.cache[k])
                    self.hits += 1
                else:
                    out.append(None)
                    todo.setdefault(k, []).append(i)
        if todo:
            keys = list(todo)
            # ВЕРХНИЙ РЕГИСТР (заголовки) модель переводит плохо: переводим как обычное предложение
            # и возвращаем регистр обратно.
            done = self._translate_raw([_prepare(k) for k in keys])
            with self._lock:
                for k, tr in zip(keys, done):
                    tr = _restore(k, tr)
                    self.cache[k] = tr
                    self.misses += 1
                    for i in todo[k]:
                        out[i] = tr
                while len(self.cache) > self.cache_size:
                    self.cache.popitem(last=False)
        return out  # type: ignore[return-value]

    def translate(self, texts: list[str]) -> list[str]:
        """Каждый текст (абзац) режется на предложения; все предложения всех текстов идут одной пачкой."""
        spans, flat = [], []
        for t in texts:
            inner, quoted = unquote(t)
            sents = split_sentences(inner) if worth_translating(inner) else []
            spans.append((len(flat), len(sents), quoted))
            flat.extend(sents)
        tr = self.translate_sentences(flat) if flat else []
        result = []
        for t, (a, n, quoted) in zip(texts, spans):
            if not n:
                result.append(t)
                continue
            # Модель иногда сама дописывает кавычку в начале или конце предложения — убираем.
            body = " ".join(_STRAY_Q.sub("", x).strip() if quoted else x for x in tr[a:a + n])
            body = russian_quotes(body)
            result.append(f"«{body}»" if quoted else body)
        return result


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Перевести строки EN→RU (по одной на строку из stdin или аргументов)")
    ap.add_argument("model")
    ap.add_argument("text", nargs="*")
    ap.add_argument("--device", default="auto")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    tr = Translator(a.model, device=a.device)
    lines = a.text or [l.rstrip("\n") for l in sys.stdin if l.strip()]
    t0 = time.perf_counter()
    for src, dst in zip(lines, tr.translate(lines)):
        print(f"{src}\n  → {dst}")
    print(f"[{tr.device}/{tr.compute_type}] {time.perf_counter() - t0:.2f} с", file=sys.stderr)
