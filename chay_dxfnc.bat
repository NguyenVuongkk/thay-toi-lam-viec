@echo off
REM Chay phan mem rieng DXF to NC (xuat chuong trinh CNC tu ban ve DXF)
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\pythonw run_dxfnc.py %*
