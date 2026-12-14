"""Показ перевода внутри игры (полноэкранный режим и «без рамки»), как оверлеи Steam и Discord.

Зачем: OpenGL-игры (Battle Brothers) в полноэкранном режиме и даже «без рамки» драйвер NVIDIA выводит
на экран в обход Windows — обычное окно поверх игры не видно, а снимок экрана бывает чёрным или старым.
Поэтому в выбранные игры подгружается маленькая библиотека (ingame/stoverlay32.dll или 64.dll,
исходник — native/ingame/stoverlay.c). Через общую память она:
  * отдаёт кадр игры для распознавания;
  * рисует поверх кадра картинку перевода, которую готовит программа.

Подключается только к играм из списка в настройках (по умолчанию — Battle Brothers). В сетевых играх
с античитом так делать нельзя: античит может принять это за чит.
"""
from __future__ import annotations

import ctypes
import logging
import mmap
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from screen_translator import paths

log = logging.getLogger(__name__)

MAGIC = 0x564F5453
MAXW, MAXH = 3840, 2160
HDR = 256
BUF = MAXW * MAXH * 4
SIZE = HDR + 2 * BUF
# Смещения полей в общей памяти (см. native/ingame/shared.h)
F = {name: i * 4 for i, name in enumerate(
    ("magic", "version", "game_w", "game_h", "frames", "ov_seq", "ov_ack", "ov_w", "ov_h", "ov_on", "cap_req",
     "cap_done", "cap_w", "cap_h", "hook_mode", "error", "app_beat", "client_x", "client_y", "gl_ok"))}

DEFAULT_GAMES = ["BattleBrothers.exe"]
IS_WIN = sys.platform == "win32"


def ingame_dir() -> Path:
    return paths.app_root() / "ingame"


def supported() -> bool:
    d = ingame_dir()
    return IS_WIN and (d / "stoverlay32.dll").exists() and (d / "st_inject32.exe").exists()


# ---------------------------------------------------------------- процессы
def find_processes(names: list[str]) -> list[tuple[int, str]]:
    """(pid, имя exe) запущенных процессов из списка (без учёта регистра)."""
    if not IS_WIN or not names:
        return []
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    want = {n.lower() for n in names}
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    out = []
    if not snap or snap == wintypes.HANDLE(-1).value:
        return out
    try:
        pe = PE()
        pe.dwSize = ctypes.sizeof(PE)
        ok = k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            if pe.szExeFile.lower() in want:
                out.append((pe.th32ProcessID, pe.szExeFile))
            ok = k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k32.CloseHandle(snap)
    return out


def is_32bit(pid: int) -> bool:
    """Процесс 32-битный (на 64-битной Windows)?"""
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        raise OSError(f"нет доступа к процессу {pid}")
    try:
        wow = wintypes.BOOL()
        k32.IsWow64Process(h, ctypes.byref(wow))
        return bool(wow.value)
    finally:
        k32.CloseHandle(h)


def inject(pid: int) -> None:
    bits = "32" if is_32bit(pid) else "64"
    exe = ingame_dir() / f"st_inject{bits}.exe"
    dll = ingame_dir() / f"stoverlay{bits}.dll"
    if not exe.exists() or not dll.exists():
        raise OSError(f"нет файлов для {bits}-битных игр")
    r = subprocess.run([str(exe), str(pid), str(dll)], capture_output=True, timeout=20,
                       creationflags=0x08000000)
    if r.returncode != 0:
        msg = {2: "нет доступа к игре (игра запущена от администратора?)", 6: "библиотека не загрузилась"}
        raise OSError(msg.get(r.returncode, f"код {r.returncode}"))
    log.info("Подключился к игре (pid %d, %s бит)", pid, bits)


def _open_existing(name: str) -> mmap.mmap | None:
    """Открыть общую память, только если её уже создала библиотека в игре."""
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenFileMappingW.restype = wintypes.HANDLE
    h = k32.OpenFileMappingW(0x0002 | 0x0004, False, name)  # FILE_MAP_WRITE | FILE_MAP_READ
    if not h:
        return None
    k32.CloseHandle(h)  # mmap с тем же именем откроет тот же объект
    return mmap.mmap(-1, SIZE, tagname=name)


# ---------------------------------------------------------------- связь с игрой
class GameLink:
    def __init__(self, pid: int, mm: mmap.mmap, exe: str = ""):
        self.pid, self.mm, self.exe = pid, mm, exe
        self._seq = self.get("ov_seq")
        self._cap = self.get("cap_req")
        self._frames = (self.get("frames"), time.monotonic())
        self.last_frame = None

    @classmethod
    def open(cls, pid: int, exe: str = "") -> "GameLink | None":
        mm = _open_existing(f"Local\\ScreenTranslatorGame_{pid}") if IS_WIN else None
        if mm is None:
            return None
        link = cls(pid, mm, exe)
        if link.get("magic") != MAGIC:
            mm.close()
            return None
        return link

    def get(self, name: str) -> int:
        return int.from_bytes(self.mm[F[name]:F[name] + 4], "little", signed=True)

    def set(self, name: str, value: int) -> None:
        self.mm[F[name]:F[name] + 4] = int(value & 0xFFFFFFFF).to_bytes(4, "little")

    def beat(self) -> None:
        """«Пульс» программы: без него библиотека через 3 с перестаёт рисовать перевод."""
        tick = ctypes.windll.kernel32.GetTickCount() if IS_WIN else int(time.monotonic() * 1000)
        self.set("app_beat", tick)

    def rendering(self, within: float = 3.0) -> bool:
        """Игра рисует кадры (счётчик растёт)."""
        n = self.get("frames")
        now = time.monotonic()
        if n != self._frames[0]:
            self._frames = (n, now)
            return True
        return now - self._frames[1] < within

    @property
    def origin(self) -> tuple[int, int]:
        return self.get("client_x"), self.get("client_y")

    @property
    def size(self) -> tuple[int, int]:
        return self.get("game_w"), self.get("game_h")

    def grab(self, timeout: float = 0.5) -> np.ndarray | None:
        """Кадр игры (BGR, сверху вниз) или None, если игра не ответила (свёрнута, на паузе)."""
        self._cap = (self._cap + 1) & 0x7FFFFFFF
        self.set("cap_req", self._cap)
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self.get("cap_done") == self._cap:
                w, h = self.get("cap_w"), self.get("cap_h")
                if not (0 < w <= MAXW and 0 < h <= MAXH):
                    return None
                start = HDR + BUF
                a = np.frombuffer(self.mm, np.uint8, w * h * 4, start).reshape(h, w, 4)
                self.last_frame = np.ascontiguousarray(a[::-1, :, :3])  # снизу вверх → сверху вниз, без альфы
                return self.last_frame
            time.sleep(0.005)
        return None

    def show(self, bgra: bytes | memoryview | None, w: int, h: int) -> None:
        """Картинка перевода (BGRA premultiplied, сверху вниз) или None — убрать перевод."""
        if bgra is None or w <= 0 or h <= 0:
            self.set("ov_on", 0)
            return
        w, h = min(w, MAXW), min(h, MAXH)
        # Ждём, пока библиотека заберёт прошлую картинку (не пишем поверх той, что она читает).
        t0 = time.monotonic()
        while self.get("ov_ack") != self._seq and time.monotonic() - t0 < 0.2 and self.rendering(0.5):
            time.sleep(0.005)
        self.mm[HDR:HDR + w * h * 4] = bytes(bgra)[:w * h * 4]
        self.set("ov_w", w)
        self.set("ov_h", h)
        self._seq = (self._seq + 1) & 0x7FFFFFFF
        self.set("ov_seq", self._seq)
        self.set("ov_on", 1)
        self.beat()

    def hide(self) -> None:
        self.set("ov_on", 0)

    def close(self) -> None:
        try:
            self.hide()
            self.mm.close()
        except Exception:
            pass


def link_alive(link: GameLink | None) -> bool:
    if link is None:
        return False
    if IS_WIN:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        h = k32.OpenProcess(0x1000 | 0x00100000, False, link.pid)  # QUERY_LIMITED | SYNCHRONIZE
        if not h:
            return False
        try:
            return k32.WaitForSingleObject(h, 0) != 0  # 0 — процесс завершился
        finally:
            k32.CloseHandle(h)
    return os.path.exists(f"/proc/{link.pid}")
