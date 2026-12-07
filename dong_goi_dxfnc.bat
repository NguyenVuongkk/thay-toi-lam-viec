@echo off
REM Dong goi phan mem rieng DXF to NC -> dist\DXFtoNC\DXFtoNC.exe
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller --noconfirm --windowed --name DXFtoNC --collect-submodules dxfnc --hidden-import PySide6.QtCore --hidden-import PySide6.QtGui --hidden-import PySide6.QtWidgets --hidden-import matplotlib.path --collect-data ezdxf run_dxfnc.py
.venv\Scripts\python installer\thu_gon.py dist\DXFtoNC
echo Xong. File chay: dist\DXFtoNC\DXFtoNC.exe
pause
