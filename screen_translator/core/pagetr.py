"""Перевод текста веб-страниц для расширения браузера.

Расширение присылает абзацы страницы с разметкой: ссылка, жирный шрифт и другие вложенные элементы
заменены метками <a1>…</a1>, а то, что переводить нельзя (сноска [1], картинка, формула), — меткой <x2/>.
Абзац переводится целиком, метки остаются вокруг переведённых слов, и расширение ставит ссылки на место.
Если переводчик потерял или перепутал метки, абзац переводится кусками между метками: связность хуже,
но ни одна ссылка не пропадёт.

Английский переводит быстрый переводчик (Opus-MT) или ИИ, остальные языки — только ИИ (TranslateGemma
знает около 55 языков). Русский текст расширение не присылает.
"""
from __future__ import annotations

import logging
import re
from collections import Counter

from screen_translator.core.translator import CYRILLIC, worth_translating

log = logging.getLogger(__name__)

TAG = re.compile(r"<(/?)([ax])(\d{1,3})(/?)>")
_LETTER = re.compile(r"[^\W\d_]")

# Языки, которые понимает TranslateGemma (коды ISO 639-1, как их отдаёт определитель языка Chrome).
LANG_NAMES = {
    "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian", "pt": "Portuguese",
    "nl": "Dutch", "pl": "Polish", "uk": "Ukrainian", "be": "Belarusian", "cs": "Czech", "sk": "Slovak",
    "sl": "Slovenian", "hr": "Croatian", "sr": "Serbian", "bs": "Bosnian", "bg": "Bulgarian", "mk": "Macedonian",
    "ro": "Romanian", "hu": "Hungarian", "fi": "Finnish", "et": "Estonian", "lv": "Latvian", "lt": "Lithuanian",
    "sv": "Swedish", "no": "Norwegian", "nb": "Norwegian", "da": "Danish", "is": "Icelandic", "el": "Greek",
    "tr": "Turkish", "az": "Azerbaijani", "kk": "Kazakh", "uz": "Uzbek", "ky": "Kyrgyz", "tg": "Tajik",
    "hy": "Armenian", "ka": "Georgian", "ar": "Arabic", "he": "Hebrew", "fa": "Persian", "ur": "Urdu",
    "hi": "Hindi", "bn": "Bengali", "pa": "Punjabi", "gu": "Gujarati", "mr": "Marathi", "ta": "Tamil",
    "te": "Telugu", "kn": "Kannada", "ml": "Malayalam", "th": "Thai", "vi": "Vietnamese", "id": "Indonesian",
    "ms": "Malay", "tl": "Filipino", "fil": "Filipino", "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
    "sw": "Swahili", "af": "Afrikaans", "ca": "Catalan", "gl": "Galician", "eu": "Basque", "ga": "Irish",
    "cy": "Welsh", "sq": "Albanian", "mn": "Mongolian", "ne": "Nepali", "si": "Sinhala", "km": "Khmer",
    "lo": "Lao", "my": "Burmese", "am": "Amharic", "la": "Latin", "eo": "Esperanto",
}


def norm_lang(code: str | None) -> str:
    """«en-US» → «en», «zh-Hant» → «zh»; пусто или «und» — неизвестный язык."""
    c = (code or "").strip().lower().replace("_", "-").split("-")[0]
    return "" if c in ("", "und", "unknown", "xx") else c


def lang_name(code: str) -> str:
    return LANG_NAMES.get(norm_lang(code), "")


def strip_tags(s: str) -> str:
    return TAG.sub("", s)


def _tokens(s: str) -> list[str]:
    return [m.group(0) for m in TAG.finditer(s)]


def well_formed(src: str, out: str) -> bool:
    """В переводе те же метки, что в оригинале, каждая один раз, и пары вложены правильно."""
    if Counter(_tokens(src)) != Counter(_tokens(out)):
        return False
    stack = []
    for m in TAG.finditer(out):
        close, kind, num, selfclose = m.groups()
        if kind == "x":
            if not selfclose or close:
                return False
            continue
        if close:
            if not stack or stack.pop() != num:
                return False
        else:
            stack.append(num)
    return not stack


def pieces(s: str) -> list[tuple[bool, str]]:
    """Текст с метками → [(это метка?, кусок)]."""
    out, last = [], 0
    for m in TAG.finditer(s):
        if m.start() > last:
            out.append((False, s[last:m.start()]))
        out.append((True, m.group(0)))
        last = m.end()
    if last < len(s):
        out.append((False, s[last:]))
    return out


def has_words(s: str) -> bool:
    return bool(_LETTER.search(s))


def is_russian(s: str) -> bool:
    letters = _LETTER.findall(s)
    return bool(letters) and sum(1 for c in letters if CYRILLIC.match(c)) > 0.6 * len(letters)


def _join_piece(src: str, tr: str) -> str:
    """Перевод куска между метками с теми же пробелами по краям, что у оригинала («is a <a1>» → «— <a1>»)."""
    lead = src[:len(src) - len(src.lstrip())]
    trail = src[len(src.rstrip()):]
    return lead + tr.strip() + trail


_WORD = re.compile(r"\w+")
_MERGED = re.compile(r"<((?:/?[ax]\d{1,4}/?)(?:\s+/?[ax]\d{1,4}/?)+)>")


def repair_tags(s: str) -> str:
    """Переводчик иногда склеивает соседние метки: «<x25/ x26/ x27/>», «</a2 x4/>» — разделяем обратно."""
    return _MERGED.sub(lambda m: "".join(f"<{p}>" for p in m.group(1).split()), s)


def drop_stray_brackets(s: str) -> str:
    """Расширение заменяет «<» и «>» в тексте страницы на «‹ ›», поэтому любая другая угловая скобка
    в переводе — мусор переводчика (незнакомую букву «ə» он пишет как «<»)."""
    keep = [(m.start(), m.end()) for m in TAG.finditer(s)]
    out, last = [], 0
    for a, b in keep:
        out.append(s[last:a].replace("<", "").replace(">", ""))
        out.append(s[a:b])
        last = b
    out.append(s[last:].replace("<", "").replace(">", ""))
    return "".join(out)


def peel(s: str) -> tuple[str, str, str]:
    """Метки-вставки (сноски, значки) в самом начале и в конце абзаца переводчику не нужны: снимаем их
    и ставим обратно после перевода."""
    m = re.match(r"^(?:\s*<x\d{1,4}/>)+\s*", s)
    pre = m.group(0) if m else ""
    rest = s[len(pre):]
    m = re.search(r"(?:\s*<x\d{1,4}/>)+\s*$", rest)
    post = m.group(0) if m and m.start() > 0 else ""
    return pre, rest[:len(rest) - len(post)] if post else rest, post


# Конец предложения: точка (и закрывающие кавычки, скобки, метки сносок после неё), пробел, заглавная буква
# (возможно, внутри ссылки).
_SENT_END = re.compile(r"(?<=[.!?…])(?:[\"'”’»)]|<x\d{1,4}/>|</a\d{1,4}>)*\s+(?=(?:<a\d{1,4}>)?[\"'“‘«(]?[A-Z0-9])")
_ABBREV = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|St|vs|etc|e\.g|i\.e|U\.S|U\.K|No|Jr|Sr|Inc|Ltd|Co|Mt|Ft|approx)\.(?:[\"'”’»)]|<[^>]+>)*$",
                     re.IGNORECASE)


def split_tagged(text: str) -> list[str]:
    """Предложения абзаца, не разрезая пары меток: ссылка из двух предложений остаётся в одном куске.
    Короткие предложения переводятся точнее: на длинных быстрый переводчик теряет конец и метки."""
    out: list[str] = []
    last = 0
    cuts = []
    for m in _SENT_END.finditer(text):
        piece = text[last:m.end()].rstrip()
        if _ABBREV.search(piece):
            continue
        cuts.append(m.end())
        out.append(text[last:m.end()].strip())
        last = m.end()
    out.append(text[last:].strip())
    out = [o for o in out if o]
    merged: list[str] = []
    open_ = False
    for sent in out:
        if merged and open_:
            merged[-1] += " " + sent
        else:
            merged.append(sent)
        depth = 0
        for m in TAG.finditer(merged[-1]):
            close, kind, _, _ = m.groups()
            if kind == "a":
                depth += -1 if close else 1
        open_ = depth > 0
    return merged


def _same_word(a: str, b: str) -> bool:
    """Одно слово в разных падежах: «штатом» и «штата», «Колумбией» и «Колумбия», «Тихим» и «Тихого»."""
    names = a[:1].isupper() and b[:1].isupper()
    a, b = a.lower(), b.lower()
    if a == b:
        return True
    n = min(len(a), len(b))
    cp = 0
    while cp < n and a[cp] == b[cp]:
        cp += 1
    if n <= 3:
        return False
    if n == 4:
        return cp >= 3
    return cp >= 4 or (names and cp >= 3)


def _match_count(inner: list[str], cand: list[str]) -> int:
    """Сколько слов inner нашлось в cand по порядку."""
    j = hits = 0
    for w in inner:
        for t in range(j, len(cand)):
            if _same_word(w, cand[t]):
                hits += 1
                j = t + 1
                break
    return hits


def project_tags(tagged: str, plain: str) -> str | None:
    """Перенести метки из перевода с метками (быстрый переводчик) на перевод того же абзаца без меток (ИИ).

    ИИ хорошо переводит абзац целиком, но с метками внутри ломает фразу: каждую ссылку переводит отдельно,
    в именительном падеже. Поэтому ИИ переводит чистый текст, а ссылки ставятся на те же слова, что в
    переводе быстрого переводчика: «<a1>штатом США</a1>» → ищем «штат… США» в переводе ИИ.
    None — если какое-то место не нашлось уверенно (тогда остаётся перевод быстрого переводчика)."""
    ai_words = [(m.start(), m.end(), m.group(0)) for m in _WORD.finditer(plain)]
    if not ai_words:
        return None
    fast_words: list[str] = []
    outside: list[str] = []  # слова перевода вне ссылок
    depth = 0
    acc = ""
    pairs: dict[str, tuple[int, int]] = {}
    atoms: list[tuple[str, int, bool]] = []
    spaced: set[str] = set()  # вставки, перед которыми в переводе с метками стоял пробел
    opened = None
    for tag, p in pieces(tagged):
        if not tag:
            fast_words += _WORD.findall(p)
            if not depth:
                outside += _WORD.findall(p)
            acc += p
            continue
        close, kind, num, _ = TAG.fullmatch(p).groups()
        if kind == "a":
            depth += -1 if close else 1
        if kind == "x":
            m = re.search(r"\w([^\w]*)$", acc)
            atoms.append((num, len(fast_words), bool(m and m.group(1).strip())))
            if acc[-1:].isspace():
                spaced.add(num)
        elif not close:
            if opened is not None:
                return None  # вложенные метки — слишком сложно, оставляем быстрый перевод
            opened = (num, len(fast_words))
        else:
            if opened is None or opened[0] != num:
                return None
            pairs[num] = (opened[1], len(fast_words))
            opened = None
    n_f, n_a = max(1, len(fast_words)), len(ai_words)
    ai_list = [w for _, _, w in ai_words]
    ins: list[tuple[int, int, str]] = []  # (позиция, порядок: закрыть / вставка / открыть, метка)
    used: list[tuple[int, int]] = []
    missing: list[tuple[str, int, int]] = []
    for num, (a, b) in pairs.items():
        inner = fast_words[a:b]
        if not inner:
            atoms.append((num, a, False))  # ссылка без слов (значок): ставим, как вставку
            continue
        k, rel, best = len(inner), a / n_f, None
        for ln in range(max(1, k - 2), k + 3):
            for st in range(0, n_a - ln + 1):
                hits = _match_count(inner, ai_list[st:st + ln])
                if not hits:
                    continue
                key = (hits / max(k, ln), -abs(st / n_a - rel))
                if best is None or key > best[0]:
                    best = (key, st, ln)
        if best is None or best[0][0] < 0.5:
            missing.append((num, a, b))
            continue
        st, en = best[1], best[1] + best[2]
        # Лишние слова по краям (не из ссылки) из ссылки убираем.
        while st < en and not any(_same_word(ai_list[st], w) for w in inner):
            st += 1
        while en > st and not any(_same_word(ai_list[en - 1], w) for w in inner):
            en -= 1
        if st >= en or any(st < e and en > s for s, e in used):
            return None
        used.append((st, en))
        ins.append((ai_words[st][0], 2, f"<a{num}>"))
        ins.append((ai_words[en - 1][1], 0, f"</a{num}>"))
    # Несколько ссылок не нашлись по словам (переводчик выбрал другое слово: Anchorage → «Якорь» и «Анкоридж»).
    # Если их немного, ставим по месту в предложении: на столько же слов, с заглавной буквы, если в оригинале
    # так же. Иначе — None, и абзац останется в переводе кусками.
    if missing and len(missing) > max(1, len(pairs) // 4):
        return None
    for num, a, b in missing:
        k = max(1, b - a)
        want = round(a / n_f * n_a)
        cap = all(w[:1].isupper() for w in fast_words[a:b])
        best = None
        for st in range(0, n_a - k + 1):
            en = st + k
            if any(st < e and en > s_ for s_, e in used):
                continue
            if cap and not all(w[:1].isupper() for w in ai_list[st:en]):
                continue
            # слово, которое в переводе кусками стоит вне ссылок, — перевод другого слова оригинала
            if any(_same_word(w, o) for w in ai_list[st:en] for o in outside):
                continue
            d = abs(st - want)
            if best is None or d < best[0]:
                best = (d, st, en)
        if best is None or best[0] > max(3, n_a // 5):
            return None
        _, st, en = best
        used.append((st, en))
        ins.append((ai_words[st][0], 2, f"<a{num}>"))
        ins.append((ai_words[en - 1][1], 0, f"</a{num}>"))
    for num, before, punct in atoms:
        if before == 0:
            pos = 0
        elif before >= len(fast_words):
            pos = len(plain.rstrip())
        else:
            want = round(before / n_f * n_a) - 1
            anchor = fast_words[before - 1]
            cands = [j for j, w in enumerate(ai_list) if _same_word(anchor, w)]
            j = min(cands, key=lambda c: abs(c - want)) if cands else min(max(want, 0), n_a - 1)
            pos = ai_words[j][1]
            if punct:
                pos += len(re.match(r"[^\w\s]*", plain[pos:]).group(0))
        sp = " " if num in spaced and pos > 0 and not plain[pos - 1].isspace() else ""
        if num in pairs:  # пустая ссылка
            ins.append((pos, 1, f"{sp}<a{num}></a{num}>"))
        else:
            ins.append((pos, 1, f"{sp}<x{num}/>"))
    out, last = [], 0
    for pos, _, tag in sorted(ins, key=lambda t: (t[0], t[1])):
        out.append(plain[last:pos])
        out.append(tag)
        last = pos
    out.append(plain[last:])
    res = "".join(out)
    return res if well_formed(tagged, res) else None


class PageTranslator:
    """Переводит абзацы страницы. fast — быстрый переводчик (Translator, только английский),
    llm — LlmTranslator или None (ИИ выключен или ещё грузится)."""

    def __init__(self, fast=None, llm=None):
        self.fast = fast
        self.llm = llm
        # Облачный переводчик (cloud.CloudTranslator) пока переводит только с английского и без меток:
        # translate(text). ИИ на компьютере понимает и язык, и метки: translate(text, src_lang, tags).
        self.llm_any_lang = False
        if llm is not None:
            import inspect
            try:
                self.llm_any_lang = "src_lang" in inspect.signature(llm.translate).parameters
            except (TypeError, ValueError):
                self.llm_any_lang = False

    def _ask(self, text: str, lang: str, tags: bool) -> str | None:
        if self.llm_any_lang:
            return self.llm.translate(text, src_lang=lang, tags=tags)
        return self.llm.translate(text)

    # --- быстрый переводчик: только английский ---
    def _fast(self, texts: list[str]) -> list[str]:
        return self.fast.translate(texts, keep_names=False)

    def _fast_many(self, texts: list[str]) -> list[str]:
        """Абзацы с метками → переводы с теми же метками. Абзац переводится по предложениям; предложение,
        в котором переводчик перепутал метки, переводится заново без меток, и ссылки переносятся на перевод."""
        if not texts:
            return []
        plans: list[tuple[str, list[str], str] | None] = []
        flat: list[str] = []
        for t in texts:
            if not worth_translating(strip_tags(t)):
                plans.append(None)
                continue
            pre, core, post = peel(t)
            sents = split_tagged(core)
            plans.append((pre, sents, post))
            flat += sents
        trs = [drop_stray_brackets(repair_tags(x)) for x in (self._fast(flat) if flat else [])]
        bad = [i for i, (src, tr) in enumerate(zip(flat, trs)) if not well_formed(src, tr)]
        if bad:
            fixed = self._fast_fallback([flat[i] for i in bad])
            for i, tr in zip(bad, fixed):
                trs[i] = tr
        out, pos = [], 0
        for t, plan in zip(texts, plans):
            if plan is None:
                out.append(t)
                continue
            pre, sents, post = plan
            body = " ".join(trs[pos:pos + len(sents)])
            pos += len(sents)
            out.append(pre + body + post)
        return out

    def _fast_fallback(self, sents: list[str]) -> list[str]:
        """Предложения, где метки потерялись: чистый перевод + ссылки по переводу кусков между метками."""
        plain = self._fast([strip_tags(x) for x in sents])
        out = []
        for src, pl in zip(sents, plain):
            by_pieces = self._fast_by_pieces(src)
            pl = drop_stray_brackets(pl)
            res = project_tags(by_pieces, pl) if TAG.search(src) else pl
            if res is None:
                log.debug("метки потерялись, перевожу кусками: %r", src)
                res = by_pieces
            out.append(res)
        return out

    def _fast_by_pieces(self, text: str) -> str:
        parts = pieces(text)
        idx = [i for i, (tag, p) in enumerate(parts) if not tag and worth_translating(p.strip())]
        trs = self._fast([parts[i][1].strip() for i in idx]) if idx else []
        res = [p for _, p in parts]
        for i, tr in zip(idx, trs):
            res[i] = _join_piece(parts[i][1], tr)
        return "".join(res)

    # --- ИИ: любой язык ---
    def _llm_one(self, text: str, lang: str) -> tuple[str | None, str]:
        """(перевод, кто перевёл). Английский абзац со ссылками: ИИ переводит чистый текст, ссылки
        переносятся с перевода быстрого переводчика; не вышло — остаётся быстрый перевод."""
        llm = self.llm
        if llm is None:
            return None, ""
        tagged = bool(TAG.search(text))
        if tagged and lang == "en" and self.fast is not None:
            plain = self._ask(strip_tags(text), "en", False)
            fast = self._fast_many([text])[0]
            if plain:
                res = project_tags(fast, drop_stray_brackets(plain))
                if res is not None:
                    return res, "ai"
                log.debug("ссылки не перенеслись на перевод ИИ: %r / %r", fast, plain)
            return fast, "fast"
        if tagged:
            # Другой язык со ссылками: с метками ИИ переводит каждую ссылку отдельно и ломает падежи
            # («граничит с <a1>Британская Колумбия</a1>»). Поэтому его перевод с метками служит только
            # подсказкой, где ссылки, а сам текст — перевод без меток.
            marked = self._llm_tagged(text, lang, tagged)
            if marked is not None and well_formed(text, marked):
                plain = self._ask(strip_tags(text), lang, False)
                res = project_tags(marked, drop_stray_brackets(plain)) if plain else None
                return (res if res is not None else marked), "ai"
            return marked, "ai"
        return self._llm_tagged(text, lang, tagged), "ai"

    def _llm_tagged(self, text: str, lang: str, tagged: bool) -> str | None:
        tr = self._ask(text, lang, tagged)
        if tr is None:
            return None
        tr = drop_stray_brackets(repair_tags(tr))
        if tagged and not well_formed(text, tr):
            log.debug("ИИ потерял метки, перевожу кусками: %r → %r", text, tr)
            parts = pieces(text)
            res = []
            for tag, p in parts:
                if tag or not has_words(p):
                    res.append(p)
                    continue
                t = self._ask(p.strip(), lang, False)
                res.append(_join_piece(p, t) if t else p)
            tr = "".join(res)
        return tr

    def translate(self, items: list[dict], quality: str = "fast") -> list[dict]:
        """items: [{"text": абзац с метками, "lang": код языка или ""}].
        quality: fast — английский быстрым переводчиком; ai — всё через ИИ (если он запущен).
        Ответ на каждый абзац: {"text": перевод или None, "engine": "fast"/"ai"/None, "error": "need_ai"?}."""
        res: list[dict | None] = [None] * len(items)
        fast_idx = []
        for i, it in enumerate(items):
            text = str(it.get("text") or "")
            lang = norm_lang(it.get("lang"))
            plain = strip_tags(text)
            if not has_words(plain) or is_russian(plain):
                res[i] = {"text": None, "engine": None}  # переводить нечего
                continue
            # Язык не определился (короткий комментарий): ИИ узнает его сам; без ИИ — как английский.
            if lang == "en" and quality != "ai" and self.fast is not None:
                fast_idx.append(i)
                continue
            if lang in ("", "en") and self.llm is None and self.fast is not None:
                fast_idx.append(i)  # просили ИИ, а он не запущен — английский переведёт быстрый
                continue
            if self.llm is None or (lang != "en" and not self.llm_any_lang):
                if lang == "" and self.fast is not None:
                    fast_idx.append(i)
                    continue
                res[i] = {"text": None, "engine": None, "error": "need_ai"}
                continue
            try:
                tr, engine = self._llm_one(text, lang)
            except Exception as e:  # noqa: BLE001 — ИИ упал или занят: английский отдаём быстрому
                log.warning("ИИ не перевёл абзац страницы: %s", e)
                tr, engine = None, ""
            if tr is not None:
                res[i] = {"text": tr, "engine": engine}
            elif lang in ("", "en") and self.fast is not None:
                fast_idx.append(i)
            else:
                res[i] = {"text": None, "engine": None, "error": "ai_failed"}
        if fast_idx:
            trs = self._fast_many([str(items[i].get("text") or "") for i in fast_idx])
            for i, tr in zip(fast_idx, trs):
                src = str(items[i].get("text") or "")
                res[i] = {"text": tr if tr != src else None, "engine": "fast"}
        return res  # type: ignore[return-value]
