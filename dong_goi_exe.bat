@echo off
REM Dong goi thanh file SMTJigManager.exe trong thu muc dist\SMTJigManager
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller --noconfirm --windowed --name SMTJigManager --collect-data ezdxf --collect-data matplotlib run.py
echo.
echo Xong. File chay: dist\SMTJigManager\SMTJigManager.exe
pause
