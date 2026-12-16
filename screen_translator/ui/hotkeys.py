"""Глобальные горячие клавиши Windows: работают, даже когда активна игра.

Основной способ — низкоуровневый перехват клавиатуры (WH_KEYBOARD_LL): сочетание ловится раньше всех
и «съедается», поэтому игра не получает букву (RegisterHotKey этого не умеет: игры, читающие клавиатуру
через DirectInput / Raw Input, видели «T» из Ctrl+Alt+T). Если перехват не поставился — RegisterHotKey.

Отдельный поток со своей очередью сообщений; нажатия передаются колбэком (из этого потока).
На других системах глобальные клавиши не поддерживаются — работает меню в трее.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Callable

log = logging.getLogger(__name__)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_APP = 0x0312, 0x8000

_NAMED = {
    "SPACE": 0x20, "TAB": 0x09, "ENTER": 0x0D, "RETURN": 0x0D, "ESC": 0x1B, "ESCAPE": 0x1B, "BACKSPACE": 0x08,
    "INS": 0x2D, "INSERT": 0x2D, "DEL": 0x2E, "DELETE": 0x2E, "HOME": 0x24, "END": 0x23,
    "PGUP": 0x21, "PAGEUP": 0x21, "PGDOWN": 0x22, "PAGEDOWN": 0x22, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27,
    "DOWN": 0x28, "PAUSE": 0x13, "CAPSLOCK": 0x14, "CAPS": 0x14, "PRINT": 0x2C, "SCROLLLOCK": 0x91, "`": 0xC0, "~": 0xC0, "-": 0xBD, "=": 0xBB,
    "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "\\": 0xDC,
}
_MODS = {"CTRL": MOD_CONTROL, "CONTROL": MOD_CONTROL, "ALT": MOD_ALT, "SHIFT": MOD_SHIFT, "WIN": MOD_WIN, "META": MOD_WIN}


def parse(seq: str) -> tuple[int, int] | None:
    """«Ctrl+Alt+T» → (модификаторы, код клавиши). None — не разобрали или нет обычной клавиши."""
    if not seq or not isinstance(seq, str):
        return None
    parts = [p.strip() for p in seq.replace(" ", "").split("+")]
    if seq.endswith("++"):
        parts = parts[:-2] + ["="]  # «Ctrl++» — плюс на основной клавиатуре
    mods, key = 0, None
    for p in parts:
        u = p.upper()
        if not u:
            continue
        if u in _MODS:
            mods |= _MODS[u]
        elif key is None:
            key = _vk(u)
            if key is None:
                return None
        else:
            return None  # две обычные клавиши
    if key is None:
        return None
    return mods, key


def _vk(u: str) -> int | None:
    if len(u) == 1 and ("A" <= u <= "Z" or "0" <= u <= "9"):
        return ord(u)
    if u.startswith("F") and u[1:].isdigit() and 1 <= int(u[1:]) <= 24:
        return 0x70 + int(u[1:]) - 1
    if u.startswith("NUM") and u[3:].isdigit() and len(u) == 4:
        return 0x60 + int(u[3:])
    return _NAMED.get(u)


HOLD_KEYS = ["", "CapsLock", "`", "Insert", "Pause", "ScrollLock"] + [f"F{i}" for i in range(1, 13)]
# Лупа: одна клавиша из того же списка или сочетание (как раньше, Ctrl+Alt+L)
LENS_KEYS = HOLD_KEYS + ["Ctrl+Alt+L"]
SINGLE = ("hold", "lens")  # привязки, которым можно дать одну клавишу без Ctrl/Alt/Shift


def key_title(k: str) -> str:
    """Как показать клавишу человеку."""
    return {"": "нет", "`": "Ё (`)", "CapsLock": "Caps Lock", "ScrollLock": "Scroll Lock"}.get(k, k)


class HotkeyManager:
    """set({"translate": "Ctrl+Alt+T", ...}) — заменить набор; on_press(имя) — колбэк из потока клавиш.
    Привязка с именем "hold" — одна клавиша без модификаторов: при нажатии приходит "hold",
    при отпускании "hold_up" (перевод, пока клавиша зажата). Привязке "lens" тоже можно дать одну клавишу:
    нажатие — "lens". Одиночные клавиши работают только через перехват. on_key(имя) вызывается при каждом
    срабатывании — для проверки клавиши в настройках."""

    def __init__(self, on_press: Callable[[str], None], on_error: Callable[[str], None] | None = None):
        self.on_press = on_press
        self.on_error = on_error or (lambda m: None)
        self.supported = sys.platform == "win32"
        self._wanted: dict[str, str] = {}
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self.failed: list[str] = []

    def start(self) -> None:
        if not self.supported or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(2)

    def set(self, bindings: dict[str, str]) -> None:
        with self._lock:
            self._wanted = dict(bindings)
        if self.supported and self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_APP + 1, 0, 0)

    def stop(self) -> None:
        if self.supported and self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32")
        self._tid = kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # создать очередь сообщений потока

        LRESULT = ctypes.c_ssize_t

        class KBD(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        user32.SetTimer.restype = ctypes.c_size_t
        user32.GetAsyncKeyState.restype = ctypes.c_short
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        table: dict[tuple[int, int], str] = {}
        down: set[int] = set()
        # Когда клавишу последний раз видели нажатой (время из события, мс). Отпускание может потеряться:
        # под нагрузкой Windows пропускает перехват, если он ответил дольше таймаута. Тогда клавиша навсегда
        # считалась «зажатой»: её нажатия глотались как автоповтор — горячая клавиша переставала работать,
        # а буква (L в Ctrl+Alt+L) не печаталась. Автоповтор идёт каждые 30–500 мс, поэтому нажатие после
        # паузы больше секунды или без нужных Ctrl/Alt — это новое нажатие, а не автоповтор.
        seen: dict[int, int] = {}
        down_mods: dict[int, int] = {}
        singles: dict[int, str] = {}   # одиночная клавиша → имя привязки ("hold", "lens")
        sdown: set[int] = set()
        # Для проверки на живом экране: принимать и нажатия от программ (иначе их не отличить от игры-бота)
        injected_ok = bool(os.environ.get("ST_ACCEPT_INJECTED"))

        def mods_now() -> int:
            m = 0
            if user32.GetAsyncKeyState(0x11) & 0x8000:
                m |= MOD_CONTROL
            if user32.GetAsyncKeyState(0x12) & 0x8000:
                m |= MOD_ALT
            if user32.GetAsyncKeyState(0x10) & 0x8000:
                m |= MOD_SHIFT
            if (user32.GetAsyncKeyState(0x5B) | user32.GetAsyncKeyState(0x5C)) & 0x8000:
                m |= MOD_WIN
            return m

        def proc(code, wparam, lparam):
            try:
                if code == 0 and table:
                    kb = ctypes.cast(lparam, ctypes.POINTER(KBD)).contents
                    vk = kb.vkCode
                    name = singles.get(vk)
                    if name and (injected_ok or not (kb.flags & 0x10)) and not mods_now():  # 0x10 — от программы
                        if wparam in (0x100, 0x104):
                            fresh = vk not in sdown or kb.time - seen.get(vk, 0) > 1000
                            seen[vk] = kb.time
                            if fresh:                    # автоповтор зажатой клавиши не считаем
                                sdown.add(vk)
                                self._fire(name)
                        elif wparam in (0x101, 0x105):
                            sdown.discard(vk)
                            if name == "hold":
                                self._fire("hold_up")
                        return 1                         # клавишу не пускаем дальше (игра, Caps Lock не включается)
                    if vk in sdown and wparam in (0x101, 0x105):  # отпустили, когда уже зажали Ctrl/Alt
                        sdown.discard(vk)
                        if singles.get(vk) == "hold":
                            self._fire("hold_up")
                        return 1
                    if wparam in (0x100, 0x104):        # WM_KEYDOWN, WM_SYSKEYDOWN
                        mods = mods_now()
                        if vk in down:
                            if mods == down_mods.get(vk) and kb.time - seen.get(vk, 0) <= 1000:
                                seen[vk] = kb.time
                                return 1                 # автоповтор зажатой клавиши — тоже не пускаем в игру
                            down.discard(vk)             # отпускание потерялось — это новое нажатие
                        name = table.get((mods, vk))
                        if name:
                            down.add(vk)
                            down_mods[vk] = mods
                            seen[vk] = kb.time
                            self._fire(name)
                            return 1
                    elif wparam in (0x101, 0x105) and vk in down:  # отпускание той же клавиши
                        down.discard(vk)
                        return 1
            except Exception:
                log.exception("перехват клавиатуры")
            return user32.CallNextHookEx(None, code, wparam, lparam)

        self._proc = HOOKPROC(proc)  # держим ссылку, иначе сборщик мусора удалит колбэк
        hook = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
        self.mode = "hook" if hook else "register"
        if not hook:
            log.warning("перехват клавиатуры не поставился (%s), использую RegisterHotKey", ctypes.get_last_error())
        self._ready.set()
        ids: dict[int, str] = {}

        def register():
            for i in list(ids):
                user32.UnregisterHotKey(None, i)
            ids.clear()
            table.clear()
            singles.clear()
            sdown.clear()
            self.failed = []
            with self._lock:
                wanted = dict(self._wanted)
            bad = []
            for n, (name, seq) in enumerate(wanted.items(), start=1):
                p = parse(seq)
                if name in SINGLE and seq and (name == "hold" or (p and not p[0])):
                    vk = _vk(seq.strip().upper())
                    if vk is None or not hook:
                        bad.append(f"{key_title(seq)} (одна клавиша без Ctrl/Alt здесь не работает)")
                    elif vk in singles:
                        bad.append(f"{key_title(seq)} (уже занята)")
                    else:
                        singles[vk] = name
                    continue
                if not p:
                    if seq:
                        bad.append(f"{seq} (не понял сочетание)")
                    continue
                mods, vk = p
                if hook:
                    if not mods:
                        bad.append(f"{seq} (нужен Ctrl, Alt, Shift или Win)")
                        continue
                    table[(mods, vk)] = name
                elif user32.RegisterHotKey(None, n, mods | MOD_NOREPEAT, vk):
                    ids[n] = name
                else:
                    bad.append(seq)
            self.failed = bad
            if bad:
                self.on_error("Эти горячие клавиши не работают: " + ", ".join(bad) + ". Выберите другие в настройках.")

        register()
        # Windows молча снимает перехват, если он хоть раз ответил дольше ~1 с (компьютер под нагрузкой).
        # Поэтому раз в 2 минуты ставим его заново — иначе горячие клавиши «отваливаются» посреди игры.
        if hook:
            user32.SetTimer(None, 0, 120_000, None)
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in ids:
                self._fire(ids[msg.wParam])
            elif msg.message == WM_APP + 1:
                register()
            elif msg.message == 0x0113 and hook:  # WM_TIMER
                new = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
                if new:
                    user32.UnhookWindowsHookEx(hook)
                    hook = new
                    down.clear()
        for i in ids:
            user32.UnregisterHotKey(None, i)
        if hook:
            user32.UnhookWindowsHookEx(hook)

    def _fire(self, name: str) -> None:
        try:
            self.on_press(name)
        except Exception:
            log.exception("Ошибка обработчика горячей клавиши")
