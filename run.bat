@echo off
setlocal
cd /d "%~dp0"
set PY=
set PYW=
where py >nul 2>nul && (set PY=py -3& set PYW=pyw -3)
if "%PY%"=="" where python >nul 2>nul && (set PY=python& set PYW=pythonw)
if "%PY%"=="" (
  echo Python is not installed.
  echo Download it at https://www.python.org/downloads/ and CHECK "Add python.exe to PATH" during installation.
  start https://www.python.org/downloads/
  pause
  exit /b 1
)
echo Checking required libraries (this may take a moment on first run)...
%PY% -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo Failed to install dependencies. Please check your internet connection.
  pause
  exit /b 1
)
start "" %PYW% pasteandsing.py