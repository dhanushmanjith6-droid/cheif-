@echo off
cd /d "%~dp0"
set PYTHONPATH=%~dp0src;%~dp0
if exist .venv\Scripts\python.exe (
    .venv\Scripts\python.exe -m chief_app %*
) else (
    python -m chief_app %*
)
