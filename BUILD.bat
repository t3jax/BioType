@echo off
title BioType — Build Installer
color 0B

echo.
echo  ==========================================
echo   BioType — Build Installer
echo  ==========================================
echo.

:: ── Step 1: Check PyInstaller ────────────────────────────────────────────────
pyinstaller --version >nul 2>&1
if errorlevel 1 (
    echo  Installing PyInstaller...
    pip install pyinstaller
    if errorlevel 1 (
        color 0C
        echo  ERROR: pip install failed.
        pause & exit /b 1
    )
)

:: ── Step 2: Clean old build ───────────────────────────────────────────────────
echo  Cleaning previous build...
if exist build   rmdir /s /q build
if exist dist    rmdir /s /q dist

:: ── Step 3: Run PyInstaller ───────────────────────────────────────────────────
echo.
echo  Running PyInstaller...
echo  (This takes 1-3 minutes on first run)
echo.
pyinstaller biotype.spec --noconfirm

if errorlevel 1 (
    color 0C
    echo.
    echo  ERROR: PyInstaller failed. Check output above.
    pause & exit /b 1
)

if not exist "dist\BioType\BioType.exe" (
    color 0C
    echo.
    echo  ERROR: dist\BioType\BioType.exe not found after build.
    pause & exit /b 1
)

echo.
echo  PyInstaller build complete!
echo  Output: dist\BioType\BioType.exe
echo.

:: ── Step 4: Run Inno Setup ────────────────────────────────────────────────────
set INNO="C:\Program Files (x86)\Inno Setup 6\ISCC.exe"

if not exist %INNO% (
    echo  Inno Setup not found at %INNO%
    echo.
    echo  To create the installer:
    echo    1. Download Inno Setup from https://jrsoftware.org/isinfo.php
    echo    2. Install it
    echo    3. Run this BUILD.bat again
    echo.
    echo  OR: you can manually open installer.iss in Inno Setup Compiler
    echo      and click Build ^> Compile
    echo.
    echo  Your standalone app is already ready at:
    echo    dist\BioType\BioType.exe
    pause & exit /b 0
)

echo  Running Inno Setup...
mkdir installer_output 2>nul
%INNO% installer.iss

if errorlevel 1 (
    color 0C
    echo.
    echo  ERROR: Inno Setup compilation failed.
    pause & exit /b 1
)

echo.
color 0A
echo  ==========================================
echo   BUILD COMPLETE
echo  ==========================================
echo.
echo  Installer: installer_output\BioType_Setup_v1.0.0.exe
echo.
echo  This installer:
echo    - Shows install wizard
echo    - Creates Start Menu entry
echo    - Offers Desktop shortcut
echo    - Adds to Windows Add/Remove Programs
echo    - Preserves user data on upgrade
echo    - Kills running instance before install
echo.
pause
