@echo off
cd /d "%~dp0app"
call npm run build
if errorlevel 1 pause & exit /b 1
start "" /b node scripts\run-electron.js
