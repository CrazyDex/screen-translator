"""Офлайн-перевод EN→RU: Opus-MT tc-big (Marian) через CTranslate2.

Видеокарта NVIDIA, если CTranslate2 её видит, иначе процессор.
Абзац режется на предложения, каждое предложение кэшируется: в игре одни и те же
строки (кнопки, подсказки, заголовки) повторяются постоянно, и повтор не стоит ничего.
Поверх модели — словари терминов (glossary.py).
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
from collections import OrderedDict
from pathlib import Path

from screen_translator.core.glossary import Glossary, keep_signs

log = logging.getLogger(__name__)

# Меняется, когда меняется обработка перевода: старый кэш с прежними ошибками тогда не берём
# (2 — 1.5.3: возвращаем потерянную точку в конце предложения).
CACHE_FORMAT = 2
LATIN = re.compile(r"[A-Za-z]")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
# Конец предложения: . ! ? … и закрывающая кавычка после них, затем пробел и заглавная.
_SENT_END = re.compile(r"(?<=[.!?…])[\"'”’»)]*\s+(?=[\"'“‘«(]?[A-Z0-9])")
_OPEN_Q = "\"'“‘«"
_CLOSE_Q = "\"'”’»"
_STRAY_Q = re.compile(r"^[\"“”«»]+|[\"“”«»]+$")
_UNK = re.compile(r"\s*⁇\s*")
# Модель училась на Википедии и дописывает её пометки: «(англ.)», «(неопр.)», «(рус.)».
_WIKI_TAG = re.compile(r"\s*\((?:англ|неопр|рус|нем|фр|исп|лат|итал|яп|кит|арн)\.?\)", re.IGNORECASE)
_ABBREV = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|St|vs|etc|e\.g|i\.e)\.$", re.IGNORECASE)


_URL = re.compile(
    r"(?:https?://|www\.)\S+|\S+@[\w-]+\.\w+|"
    r"\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|ru|io|gov|edu|uk|de|fr|info|app|dev|co|me|tv|gg|us)\b(?:/\S*)?",
    re.IGNORECASE)
# «760 km», «5 kg», «12 px» — число с единицей измерения: переводить нечего.
_NUM_UNIT = re.compile(r"^[\W\d_]*\d[\W\d_]*[A-Za-z]{1,3}\.?$")


def worth_translating(text: str) -> bool:
    """Переводим только текст, где ≥ 2 латинские буквы и латиницы больше, чем кириллицы.
    Адреса сайтов и почты, числа с единицами — не переводим (модель только портит их)."""
    if _NUM_UNIT.match(text.strip()):
        return False
    rest = _URL.sub(" ", text)
    lat = len(LATIN.findall(rest))
    if rest != text and lat < 6:  # адрес и пара букв рядом: «example.com (англ.)»
        return False
    return lat >= 2 and lat > len(CYRILLIC.findall(text))


def unquote(text: str) -> tuple[str, bool]:
    """Абзац целиком в кавычках (реплика) → текст без кавычек и признак.
    Иначе кавычки разрезаются по предложениям, и модель путается."""
    t = text.strip()
    if len(t) > 2 and t[0] in _OPEN_Q and t[-1] in _CLOSE_Q:
        inner = t[1:-1].strip()
        # «"Да," сказал он, "нет"» — это не одна реплика, а две. Снимаем кавычки, только если внутри их нет.
        if not any(q in inner for q in "\"“”"):
            return inner, True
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
    parts: list[str] = []
    last = 0
    for m in _SENT_END.finditer(text):
        cut = m.start() + len(m.group(0).rstrip())
        piece = text[last:cut].strip()
        if _ABBREV.search(piece):  # «Mr. Smith» — не конец предложения
            continue
        parts.append(piece)
        last = m.end()
    parts.append(text[last:].strip())
    return [p for p in parts if p]


def _is_label(s: str) -> bool:
    """Подпись интерфейса: 1–4 слова С Заглавных, без точки в конце (Stash, Melee Defense, Start Battle)."""
    w = s.split()
    return (1 <= len(w) <= 4 and s[-1:].isalpha() and all(x[:1].isupper() or not x[:1].isalpha() for x in w)
            and not s.isupper())


def _is_caps(s: str) -> bool:
    letters = [c for c in s if c.isalpha()]
    return len(letters) > 3 and all(c.isupper() for c in letters)


def prepare(s: str) -> str:
    """Текст для модели. ВЕРХНИЙ РЕГИСТР модель переводит транслитом, а Подписи С Заглавных
    принимает за имена (Stash → «Сташ») — переводим как обычный текст.
    Одно слово — в кавычках: без них модель склоняет имена (Oskar → «Оскара»), с точкой —
    дописывает «(неопр.)», а в кавычках лучше всего узнаёт и слова, и имена (Stash → «Тайник»)."""
    t = s
    if _is_caps(t):
        t = t.capitalize() if " " in t.strip() else t[:1] + t[1:].lower()
    elif _is_label(t) and " " in t.strip():
        t = t[:1] + t[1:].lower()
    if len(t.split()) == 1 and t[-1:].isalpha():
        t = f'"{t}"'
    return t


_END_MARKS = ".!?…"
_CLOSERS = "\"'”’»)]"


def _keep_end_mark(src: str, tr: str) -> str:
    """Модель иногда теряет точку в конце предложения («Welcome to the settings menu.» → «Добро пожаловать
    в меню настроек»), и при склейке абзаца предложения сливаются. Знак конца из оригинала возвращаем."""
    core = src.rstrip().rstrip(_CLOSERS)
    if not core or core[-1] not in _END_MARKS or not tr:
        return tr
    body = tr.rstrip()
    tail = len(body) - len(body.rstrip(_CLOSERS))
    head = body[:len(body) - tail] if tail else body
    if not head:
        return tr
    if core.endswith(("...", "…")) and head.endswith(".") and not head.endswith(("..", "…")):
        return head[:-1] + "…" + body[len(head):]   # «Loading...» → «Загрузка…», а не «Загрузка.»
    if head[-1] in _END_MARKS + ":;":
        return tr
    mark = "…" if core.endswith(("...", "…")) else core[-1]
    if mark == ".":
        return body + "."   # по-русски точка — после кавычки: Он сказал «Стоп».
    return head + mark + body[len(head):]


def restore(src: str, tr: str) -> str:
    tr = _UNK.sub(" ", tr).strip()
    if "(" not in src:
        tr = _WIKI_TAG.sub("", tr).strip()
    one_word = len(src.split()) == 1 and src[-1:].isalpha()
    if one_word:
        tr = tr.strip(' ."“”«»\'')
    elif _is_label(src) and not src.endswith("."):
        tr = tr.rstrip(".")
    tr = _keep_end_mark(src, tr)
    if _is_caps(src):
        return tr.upper()
    if (one_word or _is_label(src)) and tr:
        tr = tr[:1].upper() + tr[1:]
    return tr


def _add_cuda_dll_dirs(extra: list[Path]) -> None:
    """Windows: cuBLAS лежит не в PATH (папка программы/скачанная библиотека) — подсказываем, где искать."""
    if sys.platform != "win32":
        return
    dirs = list(extra)
    try:
        import nvidia  # type: ignore  # pip-пакет nvidia-cublas-cu12 при запуске из исходников
        for root in getattr(nvidia, "__path__", []):
            dirs += list(Path(root).glob("*/bin"))
    except ImportError:
        pass
    for d in dirs:
        if d.is_dir():
            try:
                os.add_dll_directory(str(d))
            except OSError:
                pass
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


def pick_device(prefer: str = "auto", cuda_dirs: list[Path] | None = None) -> tuple[str, str]:
    """(device, compute_type). prefer: auto / off / gpu:<название>. Быстрый перевод умеет считать только
    на NVIDIA (CUDA): если выбрана другая видеокарта — он идёт на процессоре."""
    import ctranslate2

    from screen_translator import gpus
    card = gpus.resolve(prefer)
    if card is not None and card.nvidia:
        _add_cuda_dll_dirs(cuda_dirs or [])
        try:
            if ctranslate2.get_cuda_device_count() > 0:
                # GTX 10xx (Pascal) не умеет float16: там int8_float32, иначе перевод уходил на процессор.
                have = ctranslate2.get_supported_compute_types("cuda")
                for ct in ("int8_float16", "int8_float32", "int8", "float32"):
                    if ct in have:
                        return "cuda", ct
        except Exception as e:  # нет драйвера NVIDIA
            log.info("Видеокарта для перевода недоступна: %s", e)
    return "cpu", "int8"


class Translator:
    def __init__(self, model_dir: str | Path, device: str = "auto", threads: int = 0,
                 cache_file: str | Path | None = None, cache_size: int = 50000, beam_size: int = 4,
                 glossary: Glossary | None = None, cuda_dirs: list[Path] | None = None):
        import ctranslate2
        import sentencepiece as spm

        model_dir = Path(model_dir)
        self.device, self.compute_type = pick_device(device, cuda_dirs)
        self.model = None
        # Токенизаторы нужны до пробного перевода на видеокарте: раньше проба падала на «нет sp_src»,
        # и перевод всегда уходил на процессор, даже со скачанным cuBLAS.
        self.sp_src = spm.SentencePieceProcessor(model_file=str(model_dir / "source.spm"))
        self.sp_tgt = spm.SentencePieceProcessor(model_file=str(model_dir / "target.spm"))
        meta = model_dir / "meta.json"
        self.src_prefix = json.loads(meta.read_text("utf-8")).get("src_prefix", "") if meta.exists() else ""
        self.beam_size = beam_size
        self._model_lock = threading.Lock()
        self._cpu_args = None  # пробный перевод ниже должен падать сразу, без перехода на процессор
        if self.device == "cuda":
            try:
                self.model = ctranslate2.Translator(str(model_dir), device="cuda",
                                                    compute_type=self.compute_type)
                self._translate_raw(["Test."])  # cuBLAS подгружается при первом переводе
            except Exception as e:
                log.warning("Перевод на видеокарте не запустился (%s), работаю на процессоре", e)
                self.model = None
                self.device, self.compute_type = "cpu", "int8"
        if self.model is None:
            self.model = ctranslate2.Translator(str(model_dir), device="cpu", compute_type="int8",
                                                intra_threads=threads)
        self._cpu_args = (str(model_dir), threads)
        self.glossary = glossary or Glossary()
        self.cache: OrderedDict[str, str] = OrderedDict()
        self.cache_size = cache_size
        self.cache_file = Path(cache_file) if cache_file else None
        self.hits = self.misses = 0
        self._lock = threading.Lock()   # кэш
        self._load_cache()

    # --- кэш ---
    @staticmethod
    def _key(s: str) -> str:
        return " ".join(s.split())

    def _load_cache(self) -> None:
        if not (self.cache_file and self.cache_file.exists()):
            return
        try:
            raw = json.loads(self.cache_file.read_text("utf-8"))
            # Кэш годится, только если словари не менялись: иначе там старые варианты терминов.
            if (isinstance(raw, dict) and raw.get("glossary") == self.glossary.version
                    and raw.get("format") == CACHE_FORMAT):
                self.cache.update(raw.get("items") or {})
        except (OSError, ValueError) as e:
            log.warning("Кэш переводов не прочитался: %s", e)

    def set_glossary(self, glossary: Glossary) -> None:
        with self._lock:
            if glossary.version != self.glossary.version:
                self.cache.clear()
            self.glossary = glossary

    def save_cache(self) -> None:
        if not self.cache_file:
            return
        with self._lock:
            data = {"glossary": self.glossary.version, "format": CACHE_FORMAT, "items": dict(self.cache)}
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
            tmp.replace(self.cache_file)
        except OSError as e:
            log.warning("Кэш переводов не сохранился: %s", e)

    def clear_cache(self) -> None:
        with self._lock:
            self.cache.clear()

    # --- перевод ---
    def _translate_raw(self, sentences: list[str]) -> list[str]:
        out: list[str] = []
        for i in range(0, len(sentences), 32):
            chunk = sentences[i:i + 32]
            tokens = []
            for s in chunk:
                t = self.sp_src.encode(s, out_type=str)[:400]
                if self.src_prefix:
                    t = [self.src_prefix] + t
                tokens.append(t + ["</s>"])
            with self._model_lock:
                try:
                    res = self.model.translate_batch(tokens, beam_size=self.beam_size, max_decoding_length=300,
                                                     repetition_penalty=1.1, no_repeat_ngram_size=0)
                except Exception as e:
                    if self.device != "cuda" or self._cpu_args is None:
                        raise
                    # Видеокарта сбилась посреди работы (кончилась память под игру): дальше — на процессоре.
                    import ctranslate2
                    log.warning("Перевод на видеокарте сломался (%s), перехожу на процессор", e)
                    md, threads = self._cpu_args
                    self.model = ctranslate2.Translator(md, device="cpu", compute_type="int8", intra_threads=threads)
                    self.device, self.compute_type = "cpu", "int8"
                    res = self.model.translate_batch(tokens, beam_size=self.beam_size, max_decoding_length=300,
                                                     repetition_penalty=1.1, no_repeat_ngram_size=0)
            out += [self.sp_tgt.decode(r.hypotheses[0]) for r in res]
        return out

    def _looks_like_name(self, s: str) -> bool:
        """Одно слово с заглавной, которого модель не знает как обычное слово (режется на 3+ части):
        имя или название места. Модель такие склоняет и путает (Windfeste → «Ветер»), лучше оставить."""
        w = s.strip()
        if " " in w or not w[:1].isupper() or not w.isalpha():
            return False
        return len(self.sp_src.encode(w.lower(), out_type=str)) >= 3

    def _translate_new(self, sentences: list[str], keep_names: bool = True) -> list[str]:
        """Перевод предложений, которых нет в кэше: словарь → метки → модель → исправления."""
        g = self.glossary
        result: list[str | None] = [None] * len(sentences)
        jobs: list[tuple[int, str, list]] = []
        for i, s in enumerate(sentences):
            hit = g.lookup(s)
            if hit is not None:
                result[i] = hit
                continue
            if keep_names and self._looks_like_name(s):
                result[i] = s  # имя или название (HUGO, LONNEBERG) — оставляем как есть, плашка не нужна
                continue
            protected, found = g.protect(s)
            if found and not LATIN.search(_strip_ph(protected)):
                result[i] = g.restore(protected, found)  # предложение — только термины и знаки
                continue
            jobs.append((i, protected, found))
        if jobs:
            raw = self._translate_raw([prepare(p) for _, p, _ in jobs])
            retry = []
            for (i, p, found), tr in zip(jobs, raw):
                tr = restore(p, tr)
                done = g.restore(tr, found)
                if done is None:  # модель потеряла метку — переводим без меток
                    retry.append(i)
                else:
                    result[i] = done
            if retry:
                plain = [g.rewrite_only(sentences[i]) for i in retry]
                for i, p, tr in zip(retry, plain, self._translate_raw([prepare(p) for p in plain])):
                    result[i] = restore(p, tr)
        return [g.fix(r or "") for r in result]

    def translate_sentences(self, sentences: list[str], keep_names: bool = True) -> list[str]:
        """keep_names=False — одно незнакомое слово с заглавной не считать именем: на сайтах это чаще
        пункт меню или заголовок (Etymology, Demographics), а не имя персонажа."""
        out: list[str | None] = []
        todo: dict[str, list[int]] = {}
        with self._lock:
            for i, s in enumerate(sentences):
                k = self._key(s) if keep_names else "\x01" + self._key(s)
                if k in self.cache:
                    self.cache.move_to_end(k)
                    out.append(self.cache[k])
                    self.hits += 1
                else:
                    out.append(None)
                    todo.setdefault(k, []).append(i)
        if todo:
            keys = list(todo)
            done = self._translate_new([k.lstrip("\x01") for k in keys], keep_names)
            with self._lock:
                for k, tr in zip(keys, done):
                    self.cache[k] = tr
                    self.misses += 1
                    for i in todo[k]:
                        out[i] = tr
                while len(self.cache) > self.cache_size:
                    self.cache.popitem(last=False)
        return out  # type: ignore[return-value]

    def translate(self, texts: list[str], keep_names: bool = True) -> list[str]:
        """Каждый текст (абзац) — целиком по словарю или по предложениям; все предложения — одной пачкой."""
        spans, flat = [], []
        whole: dict[int, str] = {}
        for n, t in enumerate(texts):
            hit = self.glossary.lookup(t) if worth_translating(t) else None
            if hit is not None:
                whole[n] = hit
                spans.append((0, 0, False))
                continue
            inner, quoted = unquote(t)
            sents = split_sentences(inner) if worth_translating(inner) else []
            spans.append((len(flat), len(sents), quoted))
            flat.extend(sents)
        tr = self.translate_sentences(flat, keep_names) if flat else []
        result = []
        for n, (t, (a, k, quoted)) in enumerate(zip(texts, spans)):
            if n in whole:
                result.append(whole[n])
                continue
            if not k:
                result.append(t)
                continue
            # Модель иногда сама дописывает кавычку в начале или конце предложения — убираем.
            body = " ".join(_STRAY_Q.sub("", x).strip() if quoted else x for x in tr[a:a + k])
            body = russian_quotes(body)
            result.append(keep_signs(t, f"«{body}»" if quoted else body))
        return result


def _strip_ph(s: str) -> str:
    return re.sub(r"<\d+>", "", s)
