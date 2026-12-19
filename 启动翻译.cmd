@echo off
setlocal
set "ROOT=%~dp0"

set "PYW="
for /f "delims=" %%I in ('where pythonw.exe 2^>nul') do if not defined PYW set "PYW=%%I"
if not defined PYW if exist "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" set "PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"

if not defined PYW (
  echo Python 3 was not found. Please run bridge\valtrans_launcher.py with Python.
  pause
  exit /b 1
)
start "" "%PYW%" "%ROOT%bridge\valtrans_launcher.py"
exit /b 0
