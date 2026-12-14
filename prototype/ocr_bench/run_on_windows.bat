@echo off
chcp 65001 >nul
rem Замер OCR на вашем компьютере. Нужен Python 3.11+ (python.org, галочка "Add to PATH").
cd /d "%~dp0"
if not exist .venv (
  echo Создаю окружение...
  python -m venv .venv || (echo Не найден Python. Установите его с python.org и запустите снова. & pause & exit /b 1)
)
call .venv\Scripts\activate.bat
pip install -q -r requirements-windows.txt
echo.
echo 1) Захват 10 кадров из Battle Brothers (откройте игру в режиме "оконный без рамки")
python capture_window.py "Battle Brothers" shots --every 4 --count 10
echo.
echo 2) Сравнение движков на снятых кадрах
python bench.py shots --engines windows-ocr,rapidocr,rapidocr-gpu --out results
echo.
echo Готово. Пришлите папку results (или файл results\summary.json) в чат.
pause
