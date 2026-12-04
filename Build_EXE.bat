@echo off
setlocal
title Build Aventa Pulse Installer

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Build_Installer.ps1"
if errorlevel 1 (
    echo.
    echo Build installer gagal. Periksa pesan error di atas.
    pause
    exit /b 1
)

echo.
echo Build installer selesai. Tekan tombol apa saja untuk menutup jendela ini.
pause >nul
