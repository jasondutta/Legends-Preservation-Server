@echo off
setlocal
cd /d "%~dp0"

set "PYTHON="
if exist ".venv\Scripts\python.exe" (
    set "PYTHON=%~dp0.venv\Scripts\python.exe"
) else (
    where python >nul 2>nul
    if errorlevel 1 (
        echo Python 3 was not found on PATH.
        echo Install Python 3 or create the project .venv environment first.
        exit /b 2
    )
    set "PYTHON=python"
)

"%PYTHON%" -m pip install -r requirements-build.txt
if errorlevel 1 exit /b %ERRORLEVEL%

"%PYTHON%" -m PyInstaller --noconfirm --clean --onefile --windowed --name Legends-Preservation-Server --icon images\LPS.ico --add-data "images;images" launcher_gui.py
if errorlevel 1 exit /b %ERRORLEVEL%

echo.
echo Launcher built: dist\Legends-Preservation-Server.exe
echo The EXE is the GUI only. Keep the server Python files and supporting project folders beside it.
