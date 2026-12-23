@echo off
cd /d "%~dp0"
if not exist .venv py -m venv .venv
.venv\Scripts\python -m pip install -q google-genai pyautogui pyperclip "pillow>=10.1"
.venv\Scripts\python chief.py
pause
