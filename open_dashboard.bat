@echo off
setlocal
cd /d "%~dp0"

if exist "config.cmd" call "config.cmd"

if not defined DASHBOARD_HOST set "DASHBOARD_HOST=192.168.58.94"
if not defined PORT set "PORT=8000"

echo Opening:
echo http://%DASHBOARD_HOST%:%PORT%/?v=20261123-5

start "" "http://%DASHBOARD_HOST%:%PORT%/?v=20261123-5"
