@echo off
chcp 65001 >nul
rem Шаг 2: офлайн-перевод на вашем компьютере (видеокарта NVIDIA, если есть). Нужен Python 3.11+.
cd /d "%~dp0"
if not exist .venv (
  echo Создаю окружение...
  python -m venv .venv || (echo Не найден Python. Установите его с python.org и запустите снова. & pause & exit /b 1)
)
call .venv\Scripts\activate.bat
pip install -q -r requirements-windows.txt
if not exist models\opus-mt-tc-big-en-ru\model.bin (
  echo.
  echo 1) Скачиваю модель перевода ^(~300 МБ, один раз^)...
  pip install -q -r requirements-convert.txt
  python get_model.py || (echo Не получилось скачать модель. & pause & exit /b 1)
)
set SHOTS=..\ocr_bench\shots
if not exist %SHOTS% (
  echo.
  echo 2) Захват 10 кадров из Battle Brothers ^(откройте игру в режиме "оконный без рамки"^)
  python ..\ocr_bench\capture_window.py "Battle Brothers" %SHOTS% --every 4 --count 10
)
echo.
echo 3) Распознавание и перевод: видеокарта
python pipeline.py models\opus-mt-tc-big-en-ru %SHOTS% --device auto --ocr-gpu --json results-gpu.json --previews previews
echo.
echo 4) То же на процессоре, для сравнения
python pipeline.py models\opus-mt-tc-big-en-ru %SHOTS% --device cpu --json results-cpu.json
echo.
echo Готово. Пришлите в чат файлы results-gpu.json, results-cpu.json и пару картинок из папки previews.
pause
