@echo off
setlocal
cd /d "%~dp0"

echo ==================================================
echo   ReelVault - DIT Offload Studio Installer
echo ==================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10+ was not found on PATH.
    echo Please install Python from https://www.python.org/downloads/
    echo and make sure "Add Python to PATH" is checked.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment in .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/3] Using existing .venv virtual environment.
)

echo [2/3] Upgrading pip and installing dependencies ...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

echo.
echo [3/3] Installation complete!
echo You can now launch ReelVault anytime by double-clicking run.bat
echo.
set /p LAUNCH="Launch ReelVault now? (Y/N): "
if /i "%LAUNCH%"=="Y" (
    start "" "%~dp0run.bat"
)
endlocal
