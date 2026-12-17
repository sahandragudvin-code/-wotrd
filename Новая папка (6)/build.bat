@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================
echo   Sборка DocxUnprotector.exe
echo ============================================
echo.

if not exist "docx_unprotector_v5.py" (
    echo [ERROR] docx_unprotector_v5.py not found in this folder.
    pause
    exit /b 1
)

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found in PATH.
    pause
    exit /b 1
)

python --version
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [2/5] Creating venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] venv creation failed.
        pause
        exit /b 1
    )
) else (
    echo [2/5] venv already exists.
)
echo.

call ".venv\Scripts\activate.bat"

echo [3/5] Installing dependencies...
python -m pip install --upgrade pip
python -m pip install pyinstaller msoffcrypto-tool
if errorlevel 1 (
    echo [ERROR] pip install failed.
    pause
    exit /b 1
)
echo.

echo [4/5] Cleaning old build...
if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"
if exist "DocxUnprotector.spec" del /q "DocxUnprotector.spec"
echo.

echo [5/5] Building EXE...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name DocxUnprotector --hidden-import msoffcrypto --collect-all msoffcrypto docx_unprotector_v5.py
if errorlevel 1 (
    echo.
    echo [ERROR] PyInstaller failed. See log above.
    pause
    exit /b 1
)

echo.
if exist "dist\DocxUnprotector.exe" (
    echo ============================================
    echo   DONE!
    echo   File: %cd%\dist\DocxUnprotector.exe
    echo ============================================
    start "" "%cd%\dist"
) else (
    echo [ERROR] dist\DocxUnprotector.exe not found.
    pause
    exit /b 1
)

pause
exit /b 0