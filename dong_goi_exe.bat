@echo off
REM Dong goi thanh file SMTJigManager.exe trong thu muc dist\SMTJigManager
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller --noconfirm --windowed --name SMTJigManager --collect-submodules smtjig --hidden-import PySide6.QtCore --hidden-import PySide6.QtGui --hidden-import PySide6.QtWidgets --hidden-import matplotlib.backends.backend_qtagg --collect-data ezdxf --collect-data matplotlib --add-data "samples/demo_board.zip;samples" --add-data "smtjig/resources;smtjig/resources" run.py
.venv\Scripts\python installer\thu_gon.py dist\SMTJigManager
echo.
echo Xong. File chay: dist\SMTJigManager\SMTJigManager.exe
REM Bo cai (can Inno Setup 6: https://jrsoftware.org/isdl.php)
set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist %ISCC% (
  for /f %%v in ('.venv\Scripts\python -c "import smtjig;print(smtjig.__version__)"') do set VER=%%v
  %ISCC% /DAppVersion=%VER% installer\SMTJigManager.iss
  .venv\Scripts\python installer\make_latest_json.py %VER% dist
  echo Bo cai: dist\SMTJigManager-Setup-%VER%.exe
) else (
  echo Chua cai Inno Setup 6 - bo qua buoc tao bo cai.
)
pause
