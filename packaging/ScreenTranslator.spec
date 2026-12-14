# -*- mode: python ; coding: utf-8 -*-
# Сборка: pyinstaller packaging/ScreenTranslator.spec --noconfirm   (из корня репозитория)
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parent
datas = [
    (str(ROOT / "screen_translator" / "glossaries"), "screen_translator/glossaries"),
    (str(ROOT / "screen_translator" / "assets"), "screen_translator/assets"),
    (str(ROOT / "screen_translator" / "VERSION"), "screen_translator"),
]
datas += collect_data_files("rapidocr")          # config.yaml и модели распознавания (*.onnx)
datas += collect_data_files("certifi")
binaries = collect_dynamic_libs("ctranslate2") + collect_dynamic_libs("onnxruntime")

excludes = ["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQuick", "PySide6.QtQml",
            "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtPdf", "PySide6.QtCharts", "PySide6.QtDataVisualization",
            "torch", "transformers", "matplotlib", "scipy", "pandas", "IPython", "pytest"]

a = Analysis([str(ROOT / "packaging" / "run.py")], pathex=[str(ROOT)], binaries=binaries, datas=datas,
             hiddenimports=["screen_translator.app"], excludes=excludes, noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ScreenTranslator", console=False,
          icon=str(ROOT / "packaging" / "icon.ico"), version=str(ROOT / "packaging" / "version_info.txt"),
          upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="ScreenTranslator", upx=False)
