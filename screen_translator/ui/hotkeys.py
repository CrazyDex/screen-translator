"""Глобальные горячие клавиши Windows (RegisterHotKey): работают, даже когда активна игра.

Отдельный поток со своей очередью сообщений; нажатия передаются колбэком (из этого потока).
На других системах глобальные клавиши не поддерживаются — работает меню в трее.
"""
from __future__ import annotations

import logging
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
    "DOWN": 0x28, "PAUSE": 0x13, "PRINT": 0x2C, "SCROLLLOCK": 0x91, "`": 0xC0, "~": 0xC0, "-": 0xBD, "=": 0xBB,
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


class HotkeyManager:
    """set({"translate": "Ctrl+Alt+T", ...}) — заменить набор; on_press(имя) — колбэк из потока клавиш."""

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

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # создать очередь сообщений потока
        self._ready.set()
        ids: dict[int, str] = {}

        def register():
            for i in list(ids):
                user32.UnregisterHotKey(None, i)
            ids.clear()
            self.failed = []
            with self._lock:
                wanted = dict(self._wanted)
            for n, (name, seq) in enumerate(wanted.items(), start=1):
                p = parse(seq)
                if not p:
                    if seq:
                        self.failed.append(f"{seq} (не понял сочетание)")
                    continue
                mods, vk = p
                if user32.RegisterHotKey(None, n, mods | MOD_NOREPEAT, vk):
                    ids[n] = name
                else:
                    self.failed.append(seq)
            if self.failed:
                self.on_error("Эти горячие клавиши уже заняты другой программой: " + ", ".join(self.failed)
                              + ". Выберите другие в настройках.")

        register()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in ids:
                try:
                    self.on_press(ids[msg.wParam])
                except Exception:
                    log.exception("Ошибка обработчика горячей клавиши")
            elif msg.message == WM_APP + 1:
                register()
        for i in ids:
            user32.UnregisterHotKey(None, i)
