"""Проверка показа внутри игры на Windows (CI): тестовая OpenGL-программа, подключение, кадр, перевод.

    python packaging/check_ingame.py <папка с gltest32.exe, st_inject32.exe, stoverlay32.dll> [32|64]
"""
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from screen_translator import ingame  # noqa: E402

d = Path(sys.argv[1]).resolve()
bits = sys.argv[2] if len(sys.argv) > 2 else "32"
ingame.ingame_dir = lambda: d

p = subprocess.Popen([str(d / f"gltest{bits}.exe"), "40"], stdout=subprocess.PIPE, text=True)
lines: queue.Queue = queue.Queue()
threading.Thread(target=lambda: [lines.put(ln.strip()) for ln in p.stdout], daemon=True).start()
first = lines.get(timeout=20)
assert first.startswith("pid "), first
pid = int(first.split()[1])
try:
    assert ingame.is_32bit(pid) == (bits == "32")
    ingame.inject(pid)
    link = None
    for _ in range(100):
        link = ingame.GameLink.open(pid, f"gltest{bits}.exe")
        if link:
            break
        time.sleep(0.05)
    assert link, "общая память не появилась"
    print(f"::notice::Внутри игры ({bits} бит): перехват {link.get('hook_mode')}, ошибка {link.get('error')}")
    assert link.get("hook_mode") in (1, 2), "SwapBuffers не перехвачен"
    t0 = time.time()
    while link.get("frames") < 5 and time.time() - t0 < 10:
        time.sleep(0.05)
    assert link.get("frames") >= 5, "кадры не идут через перехват"
    img = link.grab(3.0)
    assert img is not None, "кадр не пришёл"
    h, w = img.shape[:2]
    c = img[h // 2, w // 2]
    print(f"::notice::Кадр игры {w}×{h}, центр BGR={tuple(int(x) for x in c)}, начало {link.origin}")
    assert c[0] > 200 and c[2] < 50, "в кадре нет синего фона игры"
    # Перевод: красный квадрат по центру (BGRA premultiplied)
    import numpy as np
    ov = np.zeros((h, w, 4), np.uint8)
    ov[h // 4: 3 * h // 4, w // 4: 3 * w // 4] = (0, 0, 255, 255)
    link.beat()
    link.show(ov.tobytes(), w, h)
    ok = False
    last = ""
    t0 = time.time()
    while time.time() - t0 < 8:
        link.beat()
        try:
            ln = lines.get(timeout=1)
        except queue.Empty:
            continue
        if ln.startswith("px "):
            last = ln
            r, g, b = map(int, ln.split()[1:4])
            if r > 200 and b < 50:
                ok = True
                break
    print(f"::notice::Перевод внутри игры виден: {ok} ({last}), кадров {link.get('frames')}, "
          f"gl_ok {link.get('gl_ok')}, ov_ack {link.get('ov_ack')}/{link.get('ov_seq')}, ov_on {link.get('ov_on')}, "
          f"ошибка {link.get('error')}")
    assert ok, "перевод не нарисовался в кадре игры"
    link.hide()
finally:
    p.kill()
