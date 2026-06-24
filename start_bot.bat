@echo off
chcp 65001 >nul
title MAX News Bot

echo ============================================
echo    MAX News Bot - Запуск
echo ============================================
echo.

:: Kill old processes
taskkill /f /im python.exe 2>nul
taskkill /f /im ssh.exe 2>nul
timeout /t 2 /nobreak >nul

:: Start SSH tunnel in new window
start "SSH Tunnel" cmd /c "ssh -o StrictHostKeyChecking=no -o ServerAliveInterval=30 -R 80:localhost:8080 nokey@localhost.run"

echo [*] Waiting for tunnel...
timeout /t 10 /nobreak >nul

:: Read URL from the SSH window title won't work, so we use a temp file approach
:: Actually let's just use a Python script to parse the URL

:: Start bot with a dummy URL first, will fix later
python bot_max.py https://placeholder.localhost.run
pause
