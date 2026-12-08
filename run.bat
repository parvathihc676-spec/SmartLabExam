@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Creating Python virtual environment...
  python -m venv .venv
)
call .venv\Scripts\activate
python -m pip install -r backend\requirements.txt
python run.py
pause
