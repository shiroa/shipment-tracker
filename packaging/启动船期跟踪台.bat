@echo off
rem ================================================================
rem  Shipment Tracker launcher (Windows)
rem  Just double-click this file.
rem ================================================================
setlocal
cd /d "%~dp0"

set "EXE=%~dp0ShipmentTracker\ShipmentTracker.exe"

if not exist "%EXE%" (
    echo [ERROR] ShipmentTracker.exe not found.
    echo         Please make sure you extracted the WHOLE archive,
    echo         and that the "ShipmentTracker" folder is next to this file.
    echo.
    pause
    exit /b 1
)

start "" "%EXE%"
endlocal
