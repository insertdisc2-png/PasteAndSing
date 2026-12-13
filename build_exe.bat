@echo off
setlocal
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py -3
if "%PY%"=="" where python >nul 2>nul && set PY=python
if "%PY%"=="" (
  echo Python is not installed. Download it at https://www.python.org/downloads/
  pause
  exit /b 1
)
%PY% -m pip install --disable-pip-version-check -r requirements.txt pyinstaller

set ICON_ARGS=
if exist "icon.ico" (
  echo Using icon.ico...
  set ICON_ARGS=--icon=icon.ico --add-data "icon.ico;."
) else (
  echo [Info] icon.ico not found, building with default icon.
)

%PY% -m PyInstaller --noconsole --onefile --name PasteAndSing --collect-all imageio_ffmpeg --add-data "fonts;fonts" %ICON_ARGS% pasteandsing.py
echo.
echo Done. Output: dist\PasteAndSing.exe  (standalone, no Python required)
pause