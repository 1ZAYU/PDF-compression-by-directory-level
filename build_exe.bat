@echo off
REM Build PDF Compressor EXE
REM Requires: pip install pyinstaller

echo === Building PDF Compressor EXE ===
echo.

cd /d "%~dp0"

echo [1/2] Cleaning previous build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo [2/2] Building with PyInstaller...
pyinstaller --onefile --windowed --name "PDF压缩工具" --clean --noconfirm pdf_compressor_app.py

if %ERRORLEVEL% EQU 0 (
    echo.
    echo === Build SUCCESS ===
    echo EXE located at: %~dp0dist\PDF压缩工具.exe
    for %%A in ("%~dp0dist\PDF压缩工具.exe") do echo Size: %%~zA bytes
) else (
    echo.
    echo === Build FAILED ===
    pause
)
