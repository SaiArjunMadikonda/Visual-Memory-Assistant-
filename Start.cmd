@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
if exist "..\..\work\venv\Scripts\python.exe" if exist "..\..\work\visual-memory-runtime\models\yolov8n.onnx" (
    set "VMA_HOME=%~dp0..\..\work\visual-memory-runtime"
    "..\..\work\venv\Scripts\python.exe" launch.py
    goto :end
)
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 goto :end
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :end
".venv\Scripts\python.exe" launch.py
:end
if errorlevel 1 pause
