@echo off
setlocal
set "PYTHONUTF8=1"
set "F=%~1"
if "%F%"=="" set /p "F=Folder to check (you can drag it here): "
"%~dp0.venv\Scripts\python.exe" "%~dp0vgrab.py" --check "%F:"=%"
pause
