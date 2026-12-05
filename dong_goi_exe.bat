@echo off
REM Dong goi thanh file SMTJigManager.exe trong thu muc dist\SMTJigManager
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller --noconfirm --windowed --name SMTJigManager --collect-submodules smtjig --hidden-import PySide6.QtCore --hidden-import PySide6.QtGui --hidden-import PySide6.QtWidgets --hidden-import matplotlib.backends.backend_qtagg --collect-data ezdxf --collect-data matplotlib --add-data "samples/demo_board.zip;samples" --add-data "smtjig/resources;smtjig/resources" run.py
echo.
echo Xong. File chay: dist\SMTJigManager\SMTJigManager.exe
pause
