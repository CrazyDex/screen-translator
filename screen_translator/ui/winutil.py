"""Мелочи Windows через ctypes: окно, пропускающее клики, исключение из захвата экрана,
поверх всех окон, автозапуск. На других системах функции ничего не делают."""
from __future__ import annotations

import logging
import os
import sys

log = logging.getLogger(__name__)

IS_WIN = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008
WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, wintypes.UINT]
    user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowExW.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND


def make_click_through(hwnd: int) -> None:
    """Окно не получает ни щелчков, ни фокуса: всё уходит в игру под ним."""
    if not IS_WIN or not hwnd:
        return
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style |= WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


def exclude_from_capture(hwnd: int, on: bool = True) -> bool:
    """Окно не видно в снимках экрана (Windows 10 2004+). True — получилось."""
    if not IS_WIN or not hwnd:
        return False
    ok = bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if on else WDA_NONE))
    if not ok and on:
        log.warning("SetWindowDisplayAffinity не сработал (ошибка %s): старая Windows? Буду прятать окно на время снимка",
                    ctypes.get_last_error())
    return ok


def raise_topmost(hwnd: int) -> None:
    """Игры иногда сами встают поверх всех — возвращаем оверлей наверх, не забирая фокус."""
    if not IS_WIN or not hwnd:
        return
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Рамка окна в физических пикселях рабочего стола (x0, y0, x1, y1) или None."""
    if not IS_WIN or not hwnd:
        return None
    r = wintypes.RECT()
    if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


def cursor_pos() -> tuple[int, int] | None:
    """Где курсор мыши, в физических пикселях рабочего стола (для лупы). None не на Windows."""
    if not IS_WIN:
        return None
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return None
    return pt.x, pt.y


def visible_windows() -> list[tuple[int, int, int, int]]:
    """Рамки видимых окон других программ сверху вниз (как они лежат на экране), в физических пикселях.
    По ним перевод не вылезает за окно своего текста и не закрывает соседние окна. Пусто не на Windows."""
    if not IS_WIN:
        return []
    out: list[tuple[int, int, int, int]] = []
    me = os.getpid()
    dwm = _dwm()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        r = _other_window_box(hwnd, me, dwm)
        if r is not None:
            out.append(r)
        return True

    try:
        user32.EnumWindows(cb, 0)
    except Exception as e:  # noqa: BLE001
        log.debug("EnumWindows: %s", e)
        return []
    return out[:200]


def _dwm():
    try:
        return ctypes.WinDLL("dwmapi")
    except OSError:
        return None


def _other_window_box(hwnd, me: int, dwm) -> tuple[int, int, int, int] | None:
    """Рамка видимого окна другой программы (без тени) или None, если окно не видно или это наше окно."""
    try:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == me:
            return None
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TRANSPARENT and ex & WS_EX_LAYERED:  # чужие оверлеи, пропускающие клики
            return None
        r = wintypes.RECT()
        if dwm is not None:
            cloaked = wintypes.DWORD()
            if dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
                return None  # окно другого рабочего стола или спрятанное приложение UWP
            ok = dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) == 0  # без тени
        else:
            ok = False
        if not ok and not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
        if ex & WS_EX_TOOLWINDOW and r.right - r.left >= user32.GetSystemMetrics(0) \
                and r.bottom - r.top >= user32.GetSystemMetrics(1):
            return None  # прозрачный оверлей во весь экран (NVIDIA, Discord): он ничего не закрывает
        if r.right - r.left >= 40 and r.bottom - r.top >= 30:
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


# Браузеры на Chromium, для которых есть расширение «Экранный переводчик: перевод сайтов».
BROWSER_EXES = {"chrome.exe", "msedge.exe", "browser.exe", "opera.exe", "brave.exe", "vivaldi.exe", "chromium.exe",
                "yandex.exe", "arc.exe"}


def default_chromium() -> tuple[str, str] | None:
    """Браузер на Chromium, который стоит на компьютере, и адрес его страницы расширений: (exe, адрес)."""
    if not IS_WIN:
        return None
    import winreg

    def app_path(exe: str) -> str | None:
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                    v = winreg.QueryValue(k, None)
                    if v and os.path.isfile(v.strip('"')):
                        return v.strip('"')
            except OSError:
                pass
        return None

    # Браузер по умолчанию — первым.
    prog = ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations"
                            r"\https\UserChoice") as k:
            prog = str(winreg.QueryValueEx(k, "ProgId")[0]).lower()
    except OSError:
        pass
    known = [("chrome", "chrome.exe", "chrome://extensions/"), ("msedge", "msedge.exe", "edge://extensions/"),
             ("yandex", "browser.exe", "browser://extensions/"), ("opera", "opera.exe", "opera://extensions/"),
             ("brave", "brave.exe", "brave://extensions/"), ("vivaldi", "vivaldi.exe", "vivaldi://extensions/")]
    known.sort(key=lambda t: t[0] not in prog)
    local = os.environ.get("LOCALAPPDATA", "")
    for _, exe, page in known:
        p = app_path(exe)
        if not p and exe == "browser.exe" and local:
            cand = os.path.join(local, "Yandex", "YandexBrowser", "Application", "browser.exe")
            p = cand if os.path.isfile(cand) else None
        if p:
            return p, page
    return None


def _process_exe(pid: int) -> str:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        k32.CloseHandle(h)


_exe_cache: dict[int, str] = {}


def browser_windows() -> list[tuple[int, int, int, int]]:
    """Видимые части окон браузеров (Chrome, Edge, Яндекс Браузер и др.). Когда сайты переводит расширение,
    перевод с экрана их пропускает: иначе на странице был бы двойной перевод."""
    if not IS_WIN:
        return []
    found: list[int] = []
    cls = ctypes.create_unicode_buffer(64)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value != "Chrome_WidgetWin_1":
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            exe = _exe_cache.get(pid.value)
            if exe is None:
                exe = _exe_cache[pid.value] = _process_exe(pid.value)
                if len(_exe_cache) > 500:
                    _exe_cache.clear()
            if exe in BROWSER_EXES:
                found.append(int(hwnd))
        except Exception:  # noqa: BLE001
            pass
        return True

    try:
        user32.EnumWindows(cb, 0)
    except Exception as e:  # noqa: BLE001
        log.debug("EnumWindows: %s", e)
        return []
    out = []
    for h in found:
        r = window_rect(h)
        # Браузер во весь экран — это почти всегда видео: его субтитры (вшитые в картинку) расширение не
        # переведёт, поэтому такое окно переводим с экрана, как раньше.
        if r and r[2] - r[0] >= 100 and r[3] - r[1] >= 100 and not _fills_monitor(h, r):
            out += uncovered_parts(h, r)
    return out


def _fills_monitor(hwnd: int, r) -> bool:
    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]
    try:
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        mon = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)  # MONITOR_DEFAULTTONEAREST
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return False
        m = mi.rcMonitor
        return r[0] <= m.left and r[1] <= m.top and r[2] >= m.right and r[3] >= m.bottom
    except Exception:  # noqa: BLE001
        return False


def subtract_rects(rect, covers) -> list[tuple[int, int, int, int]]:
    """Части прямоугольника (x0, y0, x1, y1), не закрытые ни одним из covers."""
    parts = [tuple(rect)]
    for c in covers:
        nxt = []
        for x0, y0, x1, y1 in parts:
            cx0, cy0, cx1, cy1 = max(x0, c[0]), max(y0, c[1]), min(x1, c[2]), min(y1, c[3])
            if cx0 >= cx1 or cy0 >= cy1:
                nxt.append((x0, y0, x1, y1))
                continue
            if y0 < cy0:
                nxt.append((x0, y0, x1, cy0))
            if cy1 < y1:
                nxt.append((x0, cy1, x1, y1))
            if x0 < cx0:
                nxt.append((x0, cy0, cx0, cy1))
            if cx1 < x1:
                nxt.append((cx1, cy0, x1, cy1))
        parts = nxt
        if not parts:
            break
    return [p for p in parts if p[2] - p[0] >= 4 and p[3] - p[1] >= 4]


def uncovered_parts(hwnd: int, rect) -> list[tuple[int, int, int, int]]:
    """Видимые части окна программы: без кусков, закрытых окнами других программ, лежащими выше.
    Окно настроек, оставленное позади браузера или игры, не должно вырезать дыру в переводе."""
    if not IS_WIN or not hwnd:
        return [tuple(rect)]
    me, dwm = os.getpid(), _dwm()
    covers = []
    h = user32.GetWindow(wintypes.HWND(hwnd), 3)  # GW_HWNDPREV — окно над этим
    n = 0
    while h and n < 500:
        r = _other_window_box(h, me, dwm)
        if r is not None:
            covers.append(r)
        h = user32.GetWindow(h, 3)
        n += 1
    return subtract_rects(rect, covers)


def taskbar_parts() -> list[tuple[int, int, int, int]]:
    """Где панель задач Windows. Её не переводим: часы и мигающие значки иначе заставляли распознавать
    низ экрана снова и снова. Если впереди игра или видео во весь экран (панель закрыта) — ничего не вырезаем.
    Только простые вызовы: без обхода чужих окон и DWM (это делается по таймеру в главном потоке)."""
    if not IS_WIN:
        return []
    fg = user32.GetForegroundWindow()
    fr = window_rect(fg) if fg else None
    out = []
    for cls in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        h = None
        for _ in range(8):
            h = user32.FindWindowExW(None, h, cls, None)
            if not h:
                break
            if not user32.IsWindowVisible(h):
                continue
            r = window_rect(h)
            if not r or r[2] <= r[0] or r[3] <= r[1]:
                continue
            if fr and fr[0] <= r[0] and fr[1] <= r[1] and fr[2] >= r[2] and fr[3] >= r[3] and h != fg:
                continue  # панель закрыта окном во весь экран
            out.append(r)
    return out


BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "browser.exe", "brave.exe", "vivaldi.exe",
            "yandex.exe", "arc.exe", "chromium.exe", "waterfox.exe", "librewolf.exe"}


def foreground_exe() -> str:
    """Имя exe окна переднего плана (chrome.exe), или пустая строка."""
    if not IS_WIN:
        return ""
    try:
        user32.GetForegroundWindow.restype = wintypes.HWND
        fg = user32.GetForegroundWindow()
        if not fg:
            return ""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        h = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(520)
            n = wintypes.DWORD(520)
            if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return ""
            return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
        finally:
            k32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        return ""


def foreground_info(overlay_hwnd: int = 0) -> dict | None:
    """Что сейчас на переднем плане — для журнала: окно, его стиль, на весь ли экран, выше ли наш перевод."""
    if not IS_WIN:
        return None
    try:
        user32.GetForegroundWindow.restype = wintypes.HWND
        fg = user32.GetForegroundWindow()
        if not fg:
            return None
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(fg, cls, 256)
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(fg, title, 256)
        ex = user32.GetWindowLongPtrW(fg, GWL_EXSTYLE)
        style = user32.GetWindowLongPtrW(fg, -16)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        above = None
        if overlay_hwnd:
            # Идём от окна переднего плана вверх по z-порядку: встретили своё окно — перевод выше игры.
            user32.GetWindow.restype = wintypes.HWND
            user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
            h, above, n = fg, False, 0
            while h and n < 5000:
                h = user32.GetWindow(h, 3)  # GW_HWNDPREV
                n += 1
                if h and int(h) == int(overlay_hwnd):
                    above = True
                    break
        return {"hwnd": int(fg), "class": cls.value, "title": title.value[:60], "pid": pid.value,
                "topmost": bool(ex & WS_EX_TOPMOST), "popup": bool(style & 0x80000000),
                "rect": window_rect(int(fg)), "overlay_above": above}
    except Exception as e:  # только для журнала
        return {"error": str(e)}


# --- автозапуск через HKCU\...\Run ---
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "ScreenTranslator"


def set_autostart(on: bool, command: str) -> bool:
    if not IS_WIN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, _RUN_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(k, _RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError as e:
        log.warning("Автозапуск не настроился: %s", e)
        return False


def system_prefers_dark() -> bool | None:
    """Тёмная тема Windows (настройка «Режим приложений»). None — неизвестно."""
    if not IS_WIN:
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            v, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            return v == 0
    except OSError:
        return None
