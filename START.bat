@echo off
title BioType — Setup ^& Launch
color 0B

echo.
echo  ==========================================
echo   BioType — First Run Setup
echo  ==========================================
echo.

:: Check Python is installed
python --version >nul 2>&1
if errorlevel 1 (
    color 0C
    echo  ERROR: Python not found.
    echo  Please install Python 3.10+ from https://python.org
    echo  Make sure to tick "Add Python to PATH" during install.
    echo.
    pause
    exit /b 1
)

:: Check if packages are already installed (skip if they are)
python -c "import pynput, pystray, plyer, sklearn, numpy, pandas, joblib" >nul 2>&1
if not errorlevel 1 (
    echo  Dependencies already installed — launching BioType...
    echo.
    goto :launch
)

echo  Installing dependencies (one-time setup)...
echo.
pip install -r requirements.txt
if errorlevel 1 (
    color 0C
    echo.
    echo  ERROR: Installation failed.
    echo  Try running this file as Administrator.
    echo.
    pause
    exit /b 1
)

echo.
echo  Setup complete!
echo.

:launch
python main.py
