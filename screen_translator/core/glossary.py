"""Словари терминов поверх машинного перевода.

Модель не знает игровых терминов: Melee Defense → «Защита мели», Kite Shield → «Кайт щит».
Словарь чинит это тремя способами:

1. **Точное совпадение.** Надпись целиком — термин (возможно, с числом: «Melee Defense + 15»,
   «Worth 200»): берём перевод из словаря, модель не нужна. Так переводятся кнопки,
   характеристики, названия предметов и навыков.
2. **Термин внутри предложения.** Перед переводом термин заменяется меткой <1>, модель
   переводит предложение вокруг метки, затем метка меняется на русский термин.
   Работает только для терминов из 2+ слов и слов, отмеченных как «внутри текста»:
   одиночные слова вроде Steady или Leave внутри обычной фразы значат другое.
3. **Исправления перевода.** Замены уже в русском тексте («лучшие руки» → «лучшее оружие»).

Формат файла словаря (JSON):

    {
      "id": "battle_brothers",
      "name": "Battle Brothers",
      "description": "Термины игры Battle Brothers",
      "terms":  {"Melee Defense": "Защита в ближнем бою", ...},
      "inline": {"Wiederganger": "Видергангер", ...},   # одиночные слова, которые менять и внутри фраз
      "fixes":  {"лучшие руки": "лучшее оружие", ...},
      "inline_phrases": true,            # термины из 2+ слов менять и внутри предложений
      "exact_only": ["Not interested"]   # …кроме этих (обычные фразы, а не термины)
    }
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

# Число, проценты, дроби и знаки вокруг термина: «+ 15», «-16», «25%», «3/8», «(3/8)», «: 12».
_NUM = r"[-+−–]?\s*\d[\d.,]*\s*%?(?:\s*/\s*\d[\d.,]*)?"
_AFFIX_RE = re.compile(
    rf"^(?P<pre>(?:{_NUM})\s*[x×]?\s*)?(?P<core>.*?[^\W\d_].*?)(?P<post>\s*(?::\s*|\s)?\(?(?:{_NUM})\)?\s*)?$"
)
_PH_RE = re.compile(r"[<«]\s?(\d{1,2})\s?[>»]")  # модель иногда пишет метку как «1»


def norm(s: str) -> str:
    """Ключ для поиска: без регистра, лишних пробелов, точки/двоеточия/восклицания в конце, с прямыми апострофами."""
    s = s.replace("’", "'").replace("‘", "'").replace("`", "'")
    s = " ".join(s.split()).strip(" .:!")
    return s.casefold()


def match_case(src: str, dst: str) -> str:
    """Регистр перевода по образцу оригинала: ВЕРХНИЙ → ВЕРХНИЙ, иначе как в словаре."""
    letters = [c for c in src if c.isalpha()]
    if len(letters) >= 2 and all(c.isupper() for c in letters):
        return dst.upper()
    return dst


@dataclass
class GlossaryFile:
    id: str
    name: str
    description: str = ""
    terms: dict[str, str] = field(default_factory=dict)
    inline: dict[str, str] = field(default_factory=dict)
    fixes: dict[str, str] = field(default_factory=dict)
    inline_cs: dict[str, str] = field(default_factory=dict)   # как inline, но только при точном регистре (Knock Out)
    rewrite: dict[str, str] = field(default_factory=dict)     # английский термин → английский пересказ для модели
    proper: list[str] = field(default_factory=list)          # имена собственные: внутри фразы с заглавной
    inline_phrases: bool = True        # менять термины из 2+ слов и внутри предложений
    exact_only: list[str] = field(default_factory=list)  # фразы, которые менять только целиком
    hints: dict[str, str] = field(default_factory=dict)  # только подсказки ИИ-переводчику (быстрый их не видит)
    path: Path | None = None

    @classmethod
    def load(cls, path: Path) -> "GlossaryFile":
        raw = json.loads(Path(path).read_text("utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("словарь должен быть объектом JSON")

        def strmap(key):
            m = raw.get(key) or {}
            if not isinstance(m, dict):
                raise ValueError(f"«{key}» должен быть объектом")
            return {str(k).strip(): str(v).strip() for k, v in m.items() if str(k).strip() and str(v).strip()}

        return cls(id=str(raw.get("id") or Path(path).stem), name=str(raw.get("name") or Path(path).stem),
                   description=str(raw.get("description") or ""), terms=strmap("terms"),
                   inline=strmap("inline"), fixes=strmap("fixes"), inline_cs=strmap("inline_cs"),
                   rewrite=strmap("rewrite"), proper=[str(x) for x in raw.get("proper") or []],
                   inline_phrases=bool(raw.get("inline_phrases", True)),
                   exact_only=[str(x) for x in raw.get("exact_only") or []], hints=strmap("hints"),
                   path=Path(path))

    def save(self, path: Path | None = None) -> None:
        path = Path(path or self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"id": self.id, "name": self.name, "description": self.description,
                "terms": dict(sorted(self.terms.items(), key=lambda kv: kv[0].casefold())),
                "inline": self.inline, "inline_cs": self.inline_cs, "rewrite": self.rewrite,
                "fixes": self.fixes, "proper": self.proper, "inline_phrases": self.inline_phrases,
                "exact_only": self.exact_only, "hints": self.hints}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(path)


class Glossary:
    """Несколько словарей вместе. Более поздний словарь (например, свой) перекрывает ранние."""

    def __init__(self, files: list[GlossaryFile] | None = None):
        self.files = list(files or [])
        self.exact: dict[str, str] = {}
        self.exact_punct: dict[str, str] = {}  # «attack!» — надпись с «!»/«?» целиком
        inline: dict[str, tuple[str, str]] = {}
        inline_cs: dict[str, str] = {}
        rewrite: dict[str, str] = {}
        llm_hints: dict[str, str] = {}
        self.proper: set[str] = set()
        self.fixes: list[tuple[str, str]] = []
        for f in self.files:
            skip = {norm(x) for x in f.exact_only}
            for k, v in f.terms.items():
                if k.rstrip()[-1:] in "!?":
                    # «Attack!» (кнопка) не должна перекрывать «Attack» (характеристика): norm() их склеивает.
                    self.exact.setdefault(norm(k), v)
                    self.exact_punct[" ".join(k.split()).casefold()] = v
                else:
                    self.exact[norm(k)] = v
                if f.inline_phrases and len(k.split()) >= 2 and norm(k) not in skip:
                    inline[norm(k)] = (k, v)
            for k, v in f.inline.items():
                self.exact.setdefault(norm(k), v)
                inline[norm(k)] = (k, v)
            for k, v in f.inline_cs.items():
                self.exact.setdefault(norm(k), v)
                inline_cs[k] = v
            rewrite.update(f.rewrite)
            llm_hints.update(f.hints)
            self.proper |= {norm(x) for x in f.proper}
            self.fixes += list(f.fixes.items())
        # Длинные термины — первыми: «Ancient Honor Guard» раньше, чем «Honor Guard».
        self._inline = sorted(inline.values(), key=lambda kv: -len(kv[0]))
        self._inline_re = None
        if self._inline:
            alts = "|".join(_term_pattern(k) for k, _ in self._inline)
            # Артикль перед термином забираем в метку: в русском его нет, а «the <1>» модель портит.
            self._inline_re = re.compile(rf"(?:\b(?:the|a|an)\s+)?(?<![\w'-])(?P<t>{alts})(?![\w-])", re.IGNORECASE)
            self._inline_map = {norm(k): v for k, v in self._inline}
        self._cs_map = inline_cs
        self._cs_re = None
        if inline_cs:
            alts = "|".join(_term_pattern(k) for k in sorted(inline_cs, key=len, reverse=True))
            self._cs_re = re.compile(rf"(?:\b(?:[Tt]he|[Aa]n?)\s+)?(?<![\w'-])(?P<t>{alts})(?![\w-])")
        # Пересказ для модели: «Melee Defense» → «defense in close combat», и модель сама ставит
        # русский термин в нужный падеж («увеличивает вашу защиту в ближнем бою»).
        self._rewrite = [(re.compile(rf"(?<![\w'-]){_term_pattern(k)}(?![\w-])"), v)
                         for k, v in sorted(rewrite.items(), key=lambda kv: -len(kv[0]))]
        self.fixes.sort(key=lambda kv: -len(kv[0]))
        self._hints = [(re.compile(rf"(?<![\w'-]){_term_pattern(k)}(?![\w-])", re.IGNORECASE), k, v)
                       for k, v in llm_hints.items()]
        self.version = hashlib.sha1(json.dumps([self.exact, self._inline, sorted(inline_cs.items()),
                                                sorted(rewrite.items()), self.fixes, sorted(llm_hints.items())],
                                               ensure_ascii=False,
                                               sort_keys=True).encode()).hexdigest()[:12]

    def __len__(self) -> int:
        return len(self.exact)

    # 1. Надпись целиком
    def lookup(self, text: str) -> str | None:
        t = " ".join(text.split())
        if t.casefold() in self.exact_punct:
            return match_case(t, self.exact_punct[t.casefold()])
        hit = self.exact.get(norm(t))
        if hit is not None:
            end = t[-1:]
            if end in ".!?…" and not hit.endswith(end):  # «Not interested.» → «Не интересует.»
                hit = hit.rstrip(".!?…") + end
            return match_case(t, hit)
        m = _AFFIX_RE.match(t)
        if not m or not (m.group("pre") or m.group("post")):
            return None
        core = m.group("core").strip()
        hit = self.exact.get(norm(core))
        if hit is None:
            return None
        pre, post = (m.group("pre") or ""), (m.group("post") or "")
        return f"{pre}{match_case(core, hit)}{post}"

    # 2. Термины внутри предложения
    def protect(self, sentence: str) -> tuple[str, list[tuple[str, str]]]:
        """Термины → метки <1>, <2>… Возвращает текст с метками и список (оригинал, перевод) по номерам."""
        found: list[tuple[str, str]] = []

        def sub(m: re.Match) -> str:
            src = m.group("t")
            dst = match_case(src, self._inline_map[norm(src)])
            if norm(src) in self.proper:
                dst = "\x00" + dst  # пометка «не делать строчной» — снимается в restore
            found.append((src, dst))
            return f"<{len(found)}>"

        def sub_cs(m: re.Match) -> str:
            src = m.group("t")
            found.append((src, self._cs_map.get(src) or self._cs_map[" ".join(src.split())]))
            return f"<{len(found)}>"

        text = self._inline_re.sub(sub, sentence) if self._inline_re else sentence
        if self._cs_re:
            text = self._cs_re.sub(sub_cs, text)
        for rx, repl in self._rewrite:
            text = rx.sub(repl, text)
        return text, found

    def hints(self, text: str) -> list[tuple[str, str]]:
        """Термины словаря, встретившиеся в тексте: (английский, русский) — подсказка для ИИ-переводчика."""
        out: dict[str, str] = {}
        if self._inline_re:
            for m in self._inline_re.finditer(text):
                src = m.group("t")
                out.setdefault(" ".join(src.split()), self._inline_map[norm(src)])
        if self._cs_re:
            for m in self._cs_re.finditer(text):
                src = " ".join(m.group("t").split())
                out.setdefault(src, self._cs_map.get(src) or self._cs_map.get(m.group("t"), ""))
        for rx, _ in self._rewrite:
            for m in rx.finditer(text):
                src = " ".join(m.group(0).split())
                ru = self.exact.get(norm(src))
                if ru:
                    out.setdefault(src, ru)
        for rx, k, v in self._hints:
            m = rx.search(text)
            if m:
                out.setdefault(" ".join(m.group(0).split()), v)
        return [(k, v) for k, v in out.items() if v]

    def rewrite_only(self, sentence: str) -> str:
        for rx, repl in self._rewrite:
            sentence = rx.sub(repl, sentence)
        return sentence

    @staticmethod
    def restore(translation: str, found: list[tuple[str, str]]) -> str | None:
        """Метки → русские термины. None, если модель потеряла или исказила метку."""
        if not found:
            return translation
        nums = [int(n) for n in _PH_RE.findall(translation)]
        if sorted(nums) != list(range(1, len(found) + 1)):
            return None

        def sub(m: re.Match) -> str:
            src, dst = found[int(m.group(1)) - 1]
            if dst.startswith("\x00"):
                return dst[1:]
            at_start = translation[:m.start()].strip(" «\"'(—-") == ""
            # Внутри предложения термин — обычное слово: «ваш каплевидный щит», а не «ваш Каплевидный щит».
            if not at_start and dst[:1].isupper() and not dst[1:2].isupper():
                return dst[:1].lower() + dst[1:]
            return dst

        return _PH_RE.sub(sub, translation)

    # 3. Исправления в готовом переводе
    def fix(self, translation: str) -> str:
        """Замены целых слов и фраз (не кусков слов: «щит» не трогает «Защита»)."""
        for wrong, right in self.fixes:
            if wrong not in translation and wrong[:1].upper() + wrong[1:] not in translation:
                continue
            pat = re.compile(rf"(?<!\w){re.escape(wrong)}(?!\w)")
            translation = pat.sub(right, translation)
            if wrong[:1].isalpha():
                cap, cap_r = wrong[:1].upper() + wrong[1:], right[:1].upper() + right[1:]
                if cap != wrong:
                    translation = re.sub(rf"(?<!\w){re.escape(cap)}(?!\w)", cap_r, translation)
        return translation


# Число со знаком: в начале или после пробела/скобки/двоеточия, знак вплотную к цифре («+15», «-10%», «±2»).
# «25-40» и «3 - 5» (диапазоны) сюда не попадают.
_SIGNED = re.compile(r"(?:^|(?<=[\s(\[:]))([+\-−±])(\d+(?:[.,]\d+)?%?)(?![\d])")


def keep_signs(src: str, dst: str) -> str:
    """«Attack +15» → «Атака +15», а не «Атака 15»: переводчик (особенно ИИ) теряет знак у чисел.
    Если в переводе есть то же число без знака — возвращаем знак, как в оригинале."""
    if not dst:
        return dst
    for sign, num in _SIGNED.findall(src):
        digits = re.escape(num.rstrip("%"))
        if re.search(rf"[+\-−–±]\s?{digits}(?![\d])", dst):
            continue  # знак на месте (возможно, «−» вместо «-» — это не ошибка)
        m = re.search(rf"(?<![\w+\-−–±.,]){digits}(?![\d.,]\d)(?!\d)", dst)
        if m:
            dst = dst[:m.start()] + sign + dst[m.start():]
    return dst


def _term_pattern(term: str) -> str:
    # Пробелы в термине — любые пробелы; апострофы — любые апострофы.
    parts = [re.escape(w).replace("'", "['’]") for w in term.split()]
    return r"\s+".join(parts)


def available(builtin_dir: Path, user_file: Path | None = None) -> list[GlossaryFile]:
    """Все словари: встроенные (по алфавиту, общий — первым) и свой — последним."""
    out: list[GlossaryFile] = []
    for p in sorted(Path(builtin_dir).glob("*.json"), key=lambda p: (p.stem != "general", p.stem)):
        try:
            out.append(GlossaryFile.load(p))
        except (OSError, ValueError) as e:
            log.error("Словарь %s не загрузился: %s", p.name, e)
    if user_file is not None:
        if user_file.exists():
            try:
                g = GlossaryFile.load(user_file)
                g.id = "user"
                out.append(g)
            except (OSError, ValueError) as e:
                log.error("Свой словарь %s не загрузился: %s", user_file, e)
        else:
            out.append(GlossaryFile(id="user", name="Мой словарь",
                                    description="Ваши термины. Перекрывают встроенные словари.", path=user_file))
    return out


def build(files: list[GlossaryFile], enabled: dict[str, bool]) -> Glossary:
    """Собирает включённые словари. Свой словарь включён всегда."""
    return Glossary([f for f in files if f.id == "user" or enabled.get(f.id, True)])
