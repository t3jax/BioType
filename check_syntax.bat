@echo off
cd /d D:\BioType_v8

echo Checking Python syntax for files...
echo.

python -m py_compile app\ai\context_engine.py
if %errorlevel% equ 0 (
    echo PASS: app\ai\context_engine.py
) else (
    echo FAIL: app\ai\context_engine.py
)

python -m py_compile app\monitors\activity_detector.py
if %errorlevel% equ 0 (
    echo PASS: app\monitors\activity_detector.py
) else (
    echo FAIL: app\monitors\activity_detector.py
)

python -m py_compile app\core\database.py
if %errorlevel% equ 0 (
    echo PASS: app\core\database.py
) else (
    echo FAIL: app\core\database.py
)

python -m py_compile app\ai\ai_engine.py
if %errorlevel% equ 0 (
    echo PASS: app\ai\ai_engine.py
) else (
    echo FAIL: app\ai\ai_engine.py
)

python -m py_compile app\ai\light_ml.py
if %errorlevel% equ 0 (
    echo PASS: app\ai\light_ml.py
) else (
    echo FAIL: app\ai\light_ml.py
)

python -m py_compile app\core\biotype_app.py
if %errorlevel% equ 0 (
    echo PASS: app\core\biotype_app.py
) else (
    echo FAIL: app\core\biotype_app.py
)

python -m py_compile app\ui\gui.py
if %errorlevel% equ 0 (
    echo PASS: app\ui\gui.py
) else (
    echo FAIL: app\ui\gui.py
)
