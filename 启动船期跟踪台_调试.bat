@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" "%~dp0main.py"
echo.
echo Program exited with code %errorlevel%. Close this window.
pause
endlocal