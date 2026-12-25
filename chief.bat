@echo off
setlocal
set ROOT=%~dp0
set PYTHONPATH=%ROOT%src;%ROOT%

if "%~1"=="" (
    if exist "%ROOT%.venv\Scripts\pythonw.exe" (
        start "" /D "%ROOT%" "%ROOT%.venv\Scripts\pythonw.exe" "%ROOT%chief.py"
        exit /b 0
    )
)

cd /d "%ROOT%"
if exist "%ROOT%.venv\Scripts\python.exe" (
    "%ROOT%.venv\Scripts\python.exe" -m chief %*
) else (
    python -m chief %*
)
