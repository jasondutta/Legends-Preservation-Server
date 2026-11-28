@echo off
setlocal
cd /d "%~dp0"
title Legends Preservation Server - Setup

echo.
echo ============================================================
echo   Legends Preservation Server - Python setup
echo ============================================================
echo.
echo This will create a local .venv folder and install the
echo Python packages required by the preservation server.
echo It will not change your system-wide Python installation.
echo.

set "PYTHON_COMMAND="

where py >nul 2>nul
if not errorlevel 1 set "PYTHON_COMMAND=py -3"

if not defined PYTHON_COMMAND (
    where python >nul 2>nul
    if not errorlevel 1 set "PYTHON_COMMAND=python"
)

if not defined PYTHON_COMMAND (
    echo ERROR: Python was not found.
    echo Install Python 3.10 or newer from https://www.python.org/downloads/windows/
    echo During installation, enable "Add python.exe to PATH".
    goto :failed
)

%PYTHON_COMMAND% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python 3.10 or newer is required.
    echo Install a supported Python 3 version and run this setup again.
    goto :failed
)

if not exist "requirements.txt" (
    echo ERROR: requirements.txt was not found.
    echo Make sure you extracted the complete release ZIP.
    goto :failed
)

echo [1/3] Creating the local Python environment...
%PYTHON_COMMAND% -m venv ".venv"
if errorlevel 1 (
    echo ERROR: Could not create the .venv environment.
    goto :failed
)

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: The virtual environment was not created correctly.
    goto :failed
)

echo.
echo [2/3] Installing required Python packages...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --upgrade pip
if errorlevel 1 (
    echo ERROR: Could not prepare pip.
    goto :failed
)

".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "requirements.txt"
if errorlevel 1 (
    echo ERROR: One or more required packages could not be installed.
    echo Check your internet connection and try running this setup again.
    goto :failed
)

echo.
echo [3/3] Checking the installation...
".venv\Scripts\python.exe" -c "import flask, UnityPy, nrbf"
if errorlevel 1 (
    echo ERROR: The package check failed.
    echo Run this setup again. If the problem continues, keep the error details.
    goto :failed
)

echo.
echo ============================================================
echo   Setup completed successfully.
echo ============================================================
echo.
echo You can now open Legends-Preservation-Server.exe.
echo.
pause
exit /b 0

:failed
echo.
echo ============================================================
echo   Setup was not completed.
echo ============================================================
echo.
echo Correct the issue shown above and run this file again.
echo No system-wide Python packages have been installed.
echo.
pause
exit /b 1
