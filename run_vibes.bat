@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Virtual environment not found. Please create .venv and install requirements.txt.
    pause
    exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" -m vibes.main

