@echo off
cd /d "%~dp0"
set PYTHONPATH=%~dp0src
if exist .venv\Scripts\python.exe (
    .venv\Scripts\python.exe -m freefall %*
) else (
    python -m freefall %*
)
