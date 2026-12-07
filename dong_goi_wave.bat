@echo off
REM Dong goi phan mem rieng Wave Pallet Designer -> dist\WavePalletDesigner\WavePalletDesigner.exe
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller --noconfirm --windowed --name WavePalletDesigner --collect-submodules smtjig --collect-submodules wavejig --hidden-import PySide6.QtCore --hidden-import PySide6.QtGui --hidden-import PySide6.QtWidgets --hidden-import matplotlib.backends.backend_qtagg --collect-data ezdxf --collect-data matplotlib --add-data "samples/demo_board.zip;samples" --add-data "smtjig/resources;smtjig/resources" run_wave.py
.venv\Scripts\python installer\thu_gon.py dist\WavePalletDesigner
echo Xong. File chay: dist\WavePalletDesigner\WavePalletDesigner.exe
pause
