@echo off
REM Chay phan mem rieng Wave Pallet Designer (thiet ke pallet han song)
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\pythonw run_wave.py
