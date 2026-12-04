@echo off
REM Cai dat lan dau va chay phan mem (can Python 3.11+ tu python.org, tick "Add to PATH")
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\pythonw run.py
