"""Настройки программы: JSON в папке данных пользователя. Битый файл не роняет программу."""
from __future__ import annotations

import json
import logging
import shutil
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from screen_translator import paths

log = logging.getLogger(__name__)

MODES = ("auto", "manual")
AREAS = ("screen", "region")
DISPLAYS = ("over", "subs", "lens")
THEMES = ("system", "dark", "light")
SUBS_POSITIONS = ("bottom", "top")
GPU_CHOICES = ("auto", "on", "off")
SITES_MODES = ("extension", "screen")
PROFILES = ("games", "reading")
PROFILE_NAMES = {"games": "Игры", "reading": "Сайты и программы"}
# Что меняется при смене профиля. Свои правки в каждом профиле запоминаются отдельно.
PROFILE_KEYS = ("mode", "interval_ms", "display", "ai", "ai_engine", "glossaries", "area", "region",
                "manual_hide_s", "min_confidence", "ai_gpu")
AI_ENGINES = ("local", "cloud")
CLOUD_PROVIDERS = ("yandex", "gemini", "openai", "custom", "server")
PROFILE_PRESETS = {
    # Игры: быстро, сам следит за экраном, игровой словарь включён. ИИ (если включат) — на процессоре:
    # видеопамять нужна игре, вдвоём им её не хватает (тормоза, вылет, сброс драйвера).
    "games": {"mode": "auto", "interval_ms": 700, "display": "over", "ai": False, "ai_gpu": "off",
              "glossaries": {"general": True, "games": True}, "area": "screen", "manual_hide_s": 0},
    # Сайты и программы: по горячей клавише, перевод ИИ (медленнее, но лучше), без игровых словарей.
    "reading": {"mode": "manual", "interval_ms": 1500, "display": "over", "ai": True, "ai_gpu": "auto",
                "glossaries": {"general": True, "games": False}, "area": "screen", "manual_hide_s": 0},
}

# Программы, текст из которых никогда не уходит в облако (то же, что core.cloud.DEFAULT_EXCLUDE)
CLOUD_EXCLUDE = ("KeePass.exe", "KeePassXC.exe", "1Password.exe", "Bitwarden.exe", "Telegram.exe",
                 "WhatsApp.exe", "Signal.exe")


@dataclass
class Settings:
    # Как запускать перевод
    mode: str = "auto"                 # auto — сам каждые interval_ms; manual — по горячей клавише
    interval_ms: int = 700
    area: str = "screen"               # screen — весь монитор; region — выделенная область
    region: list[int] | None = None    # [x, y, w, h] в пикселях монитора
    monitor: int = 1                   # номер монитора, как в Windows: 1 — основной
    translate_on_start: bool = True    # начать переводить сразу после запуска
    manual_hide_s: int = 0             # ручной режим: спрятать перевод через N секунд (0 — до следующего нажатия)

    # Как показывать
    display: str = "over"              # over — поверх оригинала; subs — полосой субтитров; lens — только в лупе
    lens_cm: float = 10.0              # ширина лупы в сантиметрах (высота — половина ширины)
    font_scale: float = 1.0
    plate_opacity: float = 1.0         # непрозрачность плашки под переводом (меньше 1 — сквозь неё виден оригинал)
    subs_position: str = "bottom"
    subs_font_size: int = 24
    subs_max_lines: int = 10
    subs_short_labels: bool = False    # показывать в субтитрах и короткие подписи (кнопки, характеристики)
    exclude_from_capture: bool = True  # окно перевода не попадает в захват экрана (иначе мигает при снимке)

    # Горячие клавиши
    hk_translate: str = "Ctrl+Alt+T"
    hk_toggle_auto: str = "Ctrl+Alt+A"
    hk_region: str = "Ctrl+Alt+R"
    hk_hide: str = "Ctrl+Alt+H"
    hk_display: str = "Ctrl+Alt+M"
    hk_lens: str = "CapsLock"          # показать / убрать лупу у курсора: одна клавиша или сочетание
    hk_hold: str = "`"                 # перевод, пока клавиша зажата (одна клавиша, ` — это Ё; "" — выключено)
    keys_v: int = 2                    # версия раскладки клавиш (2 — лупа на Caps Lock, удержание на Ё)

    # Перевод и словари
    glossaries: dict[str, bool] = field(default_factory=lambda: {"general": True, "games": True})
    gpu: str = "auto"                  # видеокарта: auto (лучшая) / off (процессор) / gpu:<название>
    cpu_threads: int = 0               # 0 — подобрать самому (половина ядер, чтобы игре хватило)
    min_confidence: float = 0.6        # строки, в которых распознавание не уверено, не переводим
    ai: bool = False                   # уточнять перевод ИИ (TranslateGemma), если модель скачана
    ai_show: str = "ai"                # ai — показывать только перевод ИИ; both — сначала быстрый, потом ИИ
    ai_gpu: str = "auto"               # где работает ИИ: auto (там же, где распознавание) / off (процессор)
    browser_auto: bool = True          # в окне браузера переводить автоматически (выкл. — только клавиша и лупа)
    ai_engine: str = "local"           # где работает ИИ: local — на этом компьютере; cloud — в облаке по интернету
    cloud_provider: str = "yandex"     # yandex / gemini / openai / custom (любой сервис, совместимый с OpenAI)
    cloud_keys: dict = field(default_factory=dict)    # сервис → ключ, зашифрованный средствами Windows (DPAPI)
    cloud_url: str = ""                # адрес API для «другого сервиса»
    cloud_server_url: str = ""         # адрес своего сервера перевода (server/st_translate), https://адрес:8091
    cloud_server_pin: str = ""         # SHA-256 сертификата своего сервера: запоминается при первом подключении
    cloud_models: dict = field(default_factory=dict)  # сервис → своя модель вместо стандартной
    cloud_limit_k: int = 1000          # лимит облака в тысячах знаков за месяц (0 — без лимита)
    cloud_privacy_ok: bool = False     # человек прочитал, что текст с экрана уходит в облако, и согласился
    cloud_exclude: list[str] = field(default_factory=lambda: list(CLOUD_EXCLUDE))  # из этих программ — не в облако
    ingame: bool = True                # показывать перевод внутри игры (полноэкранный режим) для игр из списка
    ingame_games: list[str] = field(default_factory=lambda: ["BattleBrothers.exe"])
    # Сайты: extension — переводит расширение браузера прямо в тексте страницы (окна браузера с экрана не
    # переводятся, пока расширение на связи); screen — как раньше, с экрана, расширение молчит.
    sites_mode: str = "extension"

    # Профили: «Игры» и «Сайты и программы»
    profile: str = "games"
    profiles: dict = field(default_factory=dict)  # сохранённые значения PROFILE_KEYS для каждого профиля

    # Программа
    theme: str = "system"
    autostart: bool = False
    check_updates: bool = True
    first_run_done: bool = False

    def normalized(self) -> "Settings":
        """Подрезает значения до допустимых, чтобы ручная правка файла не ломала программу."""
        def pick(v, allowed, default):
            return v if v in allowed else default

        d = Settings()
        self.mode = pick(self.mode, MODES, d.mode)
        self.area = pick(self.area, AREAS, d.area)
        self.display = pick(self.display, DISPLAYS, d.display)
        self.theme = pick(self.theme, THEMES, d.theme)
        self.subs_position = pick(self.subs_position, SUBS_POSITIONS, d.subs_position)
        from screen_translator import gpus
        self.gpu = gpus.normalize(self.gpu)
        self.ai_gpu = "off" if self.ai_gpu == "off" else "auto"
        self.ai = bool(self.ai)
        self.ai_show = pick(self.ai_show, ("ai", "both"), d.ai_show)
        self.sites_mode = pick(self.sites_mode, SITES_MODES, d.sites_mode)
        self.profile = pick(self.profile, PROFILES, d.profile)
        self.ai_engine = pick(self.ai_engine, AI_ENGINES, d.ai_engine)
        self.cloud_provider = pick(self.cloud_provider, CLOUD_PROVIDERS, d.cloud_provider)
        if not isinstance(self.cloud_keys, dict):
            self.cloud_keys = {}
        self.cloud_keys = {k: v for k, v in self.cloud_keys.items() if k in CLOUD_PROVIDERS and isinstance(v, str)}
        if not isinstance(self.cloud_models, dict):
            self.cloud_models = {}
        self.cloud_models = {k: str(v).strip()[:120] for k, v in self.cloud_models.items()
                             if k in CLOUD_PROVIDERS and isinstance(v, str) and v.strip()}
        self.cloud_url = str(self.cloud_url or "").strip()[:300]
        self.cloud_server_url = str(self.cloud_server_url or "").strip()[:300]
        self.cloud_server_pin = str(self.cloud_server_pin or "").strip().lower()[:64]
        self.cloud_limit_k = int(min(1_000_000, max(0, _num(self.cloud_limit_k, d.cloud_limit_k))))
        self.cloud_privacy_ok = bool(self.cloud_privacy_ok)
        if not isinstance(self.cloud_exclude, list):
            self.cloud_exclude = list(d.cloud_exclude)
        self.cloud_exclude = [str(x).strip() for x in self.cloud_exclude if str(x).strip()][:50]
        if not isinstance(self.profiles, dict):
            self.profiles = {}
        self.ingame = bool(self.ingame)
        self.browser_auto = bool(self.browser_auto)
        if not isinstance(self.ingame_games, list):
            self.ingame_games = list(d.ingame_games)
        self.ingame_games = [str(x).strip() for x in self.ingame_games if str(x).strip()][:20]
        self.interval_ms = int(min(5000, max(300, _num(self.interval_ms, d.interval_ms))))
        self.manual_hide_s = int(min(120, max(0, _num(self.manual_hide_s, 0))))
        self.font_scale = float(min(2.5, max(0.5, _num(self.font_scale, 1.0))))
        self.plate_opacity = float(min(1.0, max(0.3, _num(self.plate_opacity, d.plate_opacity))))
        if abs(self.plate_opacity - 0.96) < 1e-6:  # старое значение по умолчанию: сквозь плашку просвечивал оригинал
            self.plate_opacity = 1.0
        self.lens_cm = float(min(30.0, max(3.0, _num(self.lens_cm, d.lens_cm))))
        self.subs_font_size = int(min(60, max(10, _num(self.subs_font_size, d.subs_font_size))))
        self.subs_max_lines = int(min(20, max(1, _num(self.subs_max_lines, d.subs_max_lines))))
        self.monitor = int(max(1, _num(self.monitor, 1)))
        self.cpu_threads = int(min(64, max(0, _num(self.cpu_threads, 0))))
        self.min_confidence = float(min(0.95, max(0.0, _num(self.min_confidence, d.min_confidence))))
        if self.region is not None:
            try:
                r = [int(v) for v in self.region]
                self.region = r if len(r) == 4 and r[2] >= 8 and r[3] >= 8 else None
            except (TypeError, ValueError):
                self.region = None
        if not isinstance(self.glossaries, dict):
            self.glossaries = dict(d.glossaries)
        from screen_translator.ui.hotkeys import HOLD_KEYS
        if self.hk_hold not in HOLD_KEYS:
            self.hk_hold = d.hk_hold
        if not isinstance(self.hk_lens, str):
            self.hk_lens = d.hk_lens
        if self.hk_lens and self.hk_lens == self.hk_hold:  # одна клавиша на два дела не работает
            self.hk_hold = "" if self.hk_lens == "`" else "`"
        for k in ("hk_translate", "hk_toggle_auto", "hk_region", "hk_hide", "hk_display"):
            if not isinstance(getattr(self, k), str):
                setattr(self, k, getattr(d, k))
        return self


def switch_profile(s: Settings, new: str) -> Settings:
    """Запомнить текущие значения в старом профиле и взять значения нового (или его стандартные)."""
    if new not in PROFILES or new == s.profile:
        return s
    s.profiles[s.profile] = {k: json.loads(json.dumps(getattr(s, k))) for k in PROFILE_KEYS}
    vals = {**PROFILE_PRESETS[new], **s.profiles.get(new, {})}
    for k, v in vals.items():
        if k in PROFILE_KEYS:
            setattr(s, k, json.loads(json.dumps(v)))
    s.profile = new
    return s.normalized()


def _num(v, default):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def load(path: Path | None = None) -> Settings:
    path = path or paths.settings_file()
    if not path.exists():
        return Settings()
    try:
        raw = json.loads(path.read_text("utf-8-sig"))  # Блокнот и PowerShell сохраняют с меткой BOM
        if not isinstance(raw, dict):
            raise ValueError("не объект")
    except (OSError, ValueError) as e:
        log.warning("Настройки не прочитались (%s), беру стандартные; старый файл → .bad", e)
        try:
            shutil.copy2(path, path.with_suffix(".bad"))
        except OSError:
            pass
        return Settings()
    known = {f.name for f in fields(Settings)}
    s = Settings(**{k: v for k, v in raw.items() if k in known})
    if raw.get("keys_v", 1) < 2:
        # До 1.4.2 лупа была на Ctrl+Alt+L, а удержание — на Caps Lock. Теперь лупа включается одной
        # клавишей Caps Lock, а удержание — на Ё. Свои сочетания пользователя не трогаем.
        if s.hk_lens == "Ctrl+Alt+L":
            s.hk_lens = "CapsLock"
        if s.hk_hold == "CapsLock" and s.hk_lens == "CapsLock":
            s.hk_hold = "`"
        s.keys_v = 2
    if isinstance(s.glossaries, dict):  # новые встроенные словари включены по умолчанию
        s.glossaries = {**Settings().glossaries, **s.glossaries}
    return s.normalized()


def save(s: Settings, path: Path | None = None) -> None:
    path = path or paths.settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(s.normalized()), ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)


def ai_device(s: "Settings") -> str:
    """Где работает ИИ: на процессоре или на той же видеокарте, что выбрана для распознавания."""
    return "off" if s.ai_gpu == "off" else s.gpu

