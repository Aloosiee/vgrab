@echo off
setlocal
set "PYTHONUTF8=1"
set "PY=%~dp0.venv\Scripts\python.exe"
"%PY%" -c "import yt_dlp" 2>nul
if errorlevel 1 call :setup
if errorlevel 1 (pause & exit /b 1)
"%PY%" "%~dp0vgrab.py" %*
pause
exit /b

:setup
echo Setting up (first run only)...
if exist "%~dp0.venv" rmdir /s /q "%~dp0.venv"
py -3 -m venv "%~dp0.venv" 2>nul || python -m venv "%~dp0.venv"
if errorlevel 1 (echo Python 3 was not found. Install it with: winget install Python.Python.3.12 & exit /b 1)
"%PY%" -m pip install -q -U pip -r "%~dp0requirements.txt"
exit /b %errorlevel%
