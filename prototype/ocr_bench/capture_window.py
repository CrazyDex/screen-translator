"""Снимает окно игры через Windows Graphics Capture и сохраняет кадры в папку.
Работает только на Windows 10 (1903+) / 11. Игра — в режиме «Оконный без рамки» или в окне.

  python capture_window.py "Battle Brothers" shots --every 3 --count 10

Каждые N секунд сохраняет кадр; заодно меряет, сколько занимает захват.
"""
import argparse, time
from pathlib import Path
from windows_capture import WindowsCapture, Frame, InternalCaptureControl


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("window"); ap.add_argument("out")
    ap.add_argument("--every", type=float, default=3.0); ap.add_argument("--count", type=int, default=10)
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    state = {"n": 0, "last": 0.0, "frames": 0, "t0": time.perf_counter()}

    cap = WindowsCapture(cursor_capture=False, draw_border=False, monitor_index=None, window_name=a.window)

    @cap.event
    def on_frame_arrived(frame: Frame, control: InternalCaptureControl):
        state["frames"] += 1
        now = time.perf_counter()
        if now - state["last"] >= a.every:
            state["last"] = now
            path = out / f"shot-{state['n']:03d}.png"
            frame.save_as_image(str(path))
            state["n"] += 1
            print(f"сохранён {path.name} ({frame.width}x{frame.height})")
            if state["n"] >= a.count:
                control.stop()

    @cap.event
    def on_closed():
        dt = time.perf_counter() - state["t0"]
        print(f"готово: {state['n']} снимков, поток кадров ≈ {state['frames'] / dt:.0f} кадров/с")

    print(f"Жду окно «{a.window}». Переключитесь в игру и откройте экраны с текстом.")
    cap.start()


if __name__ == "__main__":
    main()
