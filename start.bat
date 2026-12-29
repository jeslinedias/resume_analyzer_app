@echo off
title Resume Matcher & In-Flight AI Analyzer
echo ============================================
echo   Resume Matcher ^& In-Flight AI Analyzer
echo ============================================
if not exist ".venv" (
    echo Creating Python virtual environment...
    python -m venv .venv
)
call .venv\Scripts\activate.bat
echo Installing / verifying dependencies...
pip install -r requirements.txt --quiet
echo Starting local server on http://127.0.0.1:8000 ...
start http://127.0.0.1:8000
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
pause
