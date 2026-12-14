"""Точка входа для PyInstaller."""
import multiprocessing

from screen_translator.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
