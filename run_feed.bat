@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Error: .venv not found. Run start.bat or create .venv first.
    exit /b 1
)
".venv\Scripts\python.exe" job_feed.py
