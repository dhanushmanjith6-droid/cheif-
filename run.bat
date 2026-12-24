@echo off
cd /d "%~dp0"
if not exist .venv py -m venv .venv
if exist "app_win\bin\Release\net10.0-windows\ChiefShell.exe" (
    start "" "app_win\bin\Release\net10.0-windows\ChiefShell.exe" %*
    exit /b 0
)
.venv\Scripts\python -m pip install -q google-genai pyautogui pyperclip websockets "pillow>=10.1"
.venv\Scripts\python chief.py %*
