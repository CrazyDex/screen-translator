"""Видеокарты компьютера: список для настроек и выбор, на какой считать.

Значение настройки: "auto" — лучшая (игровая, если есть, иначе встроенная), "off" — только процессор,
"gpu:<название>" — конкретная видеокарта. Список берём у DirectX (DXGI): он только перечисляет адаптеры
и ничего на них не запускает. Номер адаптера в этом списке — тот же, что ждёт DirectML (распознавание).
"""
from __future__ import annotations

import logging
import re
import sys
from dataclasses import dataclass

log = logging.getLogger(__name__)

NVIDIA, AMD, INTEL = 0x10DE, 0x1002, 0x8086


@dataclass(frozen=True)
class Adapter:
    index: int        # номер в DXGI (= device_id для DirectML)
    name: str
    vendor: int
    vram_mb: int      # своя видеопамять (у встроенной почти нет)
    luid: int = 0     # чтобы найти эту видеокарту в счётчиках Windows (занятая видеопамять)

    @property
    def nvidia(self) -> bool:
        return self.vendor == NVIDIA

    @property
    def discrete(self) -> bool:
        return self.vendor != INTEL and self.vram_mb >= 1024

    @property
    def label(self) -> str:
        mem = f", {self.vram_mb / 1024:.0f} ГБ" if self.vram_mb >= 1024 else " (встроенная)"
        return f"{self.name}{mem}"


_cache: list[Adapter] | None = None


def list_adapters(refresh: bool = False) -> list[Adapter]:
    global _cache
    if _cache is not None and not refresh:
        return list(_cache)
    out: list[Adapter] = []
    if sys.platform == "win32":
        try:
            out = _dxgi_adapters()
        except Exception as e:  # noqa: BLE001
            log.warning("не удалось получить список видеокарт: %s", e)
    _cache = out
    return list(out)


def _dxgi_adapters() -> list[Adapter]:
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    class DESC1(ctypes.Structure):
        _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", wintypes.UINT), ("DeviceId", wintypes.UINT),
                    ("SubSysId", wintypes.UINT), ("Revision", wintypes.UINT),
                    ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
                    ("SharedSystemMemory", ctypes.c_size_t), ("LuidLow", wintypes.DWORD), ("LuidHigh", wintypes.LONG),
                    ("Flags", wintypes.UINT)]

    iid = GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
    factory = ctypes.c_void_p()
    dxgi = ctypes.WinDLL("dxgi")
    if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0:
        return []

    def method(obj, idx, *argtypes):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[idx])

    out: list[Adapter] = []
    try:
        enum = method(factory, 12, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))  # EnumAdapters1
        i = 0
        while i < 16:
            ad = ctypes.c_void_p()
            if enum(factory, i, ctypes.byref(ad)) != 0:
                break  # DXGI_ERROR_NOT_FOUND — адаптеры кончились
            try:
                d = DESC1()
                if method(ad, 10, ctypes.POINTER(DESC1))(ad, ctypes.byref(d)) == 0 and not d.Flags & 2:
                    if "basic render" not in d.Description.lower():  # программный адаптер Microsoft
                        out.append(Adapter(i, d.Description.strip(), d.VendorId,
                                           int(d.DedicatedVideoMemory // (1024 * 1024)),
                                           ((d.LuidHigh & 0xFFFFFFFF) << 32) | d.LuidLow))
            finally:
                method(ad, 2)(ad)  # Release
            i += 1
    finally:
        method(factory, 2)(factory)
    return out


def normalize(choice: str) -> str:
    if choice == "on":  # старое «Видеокарта» — теперь «лучшая»
        return "auto"
    if choice in ("auto", "off") or (isinstance(choice, str) and choice.startswith("gpu:") and len(choice) > 4):
        return choice
    return "auto"


def best(adapters: list[Adapter]) -> Adapter | None:
    if not adapters:
        return None
    return max(adapters, key=lambda a: (a.discrete, a.vram_mb))


def resolve(choice: str, adapters: list[Adapter] | None = None) -> Adapter | None:
    """Видеокарта для настройки или None — считать на процессоре."""
    choice = normalize(choice)
    if choice == "off":
        return None
    ads = list_adapters() if adapters is None else adapters
    if choice == "auto":
        return best(ads)
    name = choice[4:]
    for a in ads:
        if a.name == name:
            return a
    log.warning("выбранной видеокарты «%s» нет — работаю на процессоре", name)
    return None


def _norm_name(s: str) -> str:
    s = re.sub(r"\((?:r|tm)\)|®|™", "", s.lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def same_card(a: str, b: str) -> bool:
    """Название из DirectX и из Vulkan (llama.cpp) пишутся чуть по-разному: «Intel(R) UHD Graphics 620»."""
    x, y = _norm_name(a), _norm_name(b)
    return bool(x) and bool(y) and (x == y or x in y or y in x)


# ИИ (TranslateGemma 4B) на видеокарте: файл модели + память на контекст и вычисления + то, что держат сам
# Windows и открытые окна. На GTX 1050 (4 ГБ) модель 2,3 ГБ не загрузилась: драйвер сбросил карту.
AI_EXTRA_MB = 2048


def ai_need_mb(model_mb: int | None = None) -> int:
    if not model_mb:
        try:
            from screen_translator.core import llm
            mp = llm.model_path()
            model_mb = int(mp.stat().st_size // (1024 * 1024)) if mp else 2400
        except Exception:  # noqa: BLE001
            model_mb = 2400
    return model_mb + AI_EXTRA_MB


def ai_fit(card: Adapter | None, model_mb: int | None = None) -> tuple[bool, str]:
    """Потянет ли видеокарта ИИ. (да/нет, пояснение для пользователя)."""
    if card is None:
        return False, "видеокарта не выбрана — ИИ работает на процессоре"
    need = ai_need_mb(model_mb)
    gb = lambda mb: f"{mb / 1024:.1f}".replace(".", ",")  # noqa: E731
    if not card.discrete:
        return False, (f"{card.name} — встроенная видеокарта без своей видеопамяти. ИИ нужно {gb(need)} ГБ "
                       "видеопамяти, поэтому он работает на процессоре.")
    if card.vram_mb < need:
        return False, (f"У видеокарты {card.name} {gb(card.vram_mb)} ГБ видеопамяти, а ИИ нужно {gb(need)} ГБ. "
                       "На ней ИИ не поместится (видеокарта может зависнуть или сброситься), поэтому он работает на процессоре.")
    return True, f"ИИ работает на видеокарте {card.name} ({gb(card.vram_mb)} ГБ, нужно {gb(need)} ГБ)."


def vram_used_mb(card: Adapter) -> int | None:
    """Сколько своей видеопамяти этой видеокарты сейчас занято всеми программами (игрой, нами, Windows).
    Счётчик Windows «GPU Adapter Memory → Dedicated Usage»: есть у любой видеокарты, ничего на ней не запускает."""
    if sys.platform != "win32" or not card.luid:
        return None
    import ctypes
    from ctypes import wintypes

    class VAL(ctypes.Structure):
        _fields_ = [("CStatus", wintypes.DWORD), ("largeValue", ctypes.c_longlong)]

    class ITEM(ctypes.Structure):
        _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", VAL)]

    pdh = ctypes.WinDLL("pdh")
    q, c = ctypes.c_void_p(), ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
        return None
    try:
        if pdh.PdhAddEnglishCounterW(q, r"\GPU Adapter Memory(*)\Dedicated Usage", 0, ctypes.byref(c)) != 0:
            return None
        if pdh.PdhCollectQueryData(q) != 0:
            return None
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        pdh.PdhGetFormattedCounterArrayW(c, 0x400, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            return None
        buf = (ctypes.c_byte * size.value)()
        if pdh.PdhGetFormattedCounterArrayW(c, 0x400, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return None
        items = ctypes.cast(buf, ctypes.POINTER(ITEM))
        tag = "luid_0x%08x_0x%08x" % (card.luid >> 32, card.luid & 0xFFFFFFFF)
        used = [items[i].FmtValue.largeValue for i in range(count.value)
                if (items[i].szName or "").lower().startswith(tag)]
        return int(sum(used) // (1024 * 1024)) if used else None
    finally:
        pdh.PdhCloseQuery(q)

