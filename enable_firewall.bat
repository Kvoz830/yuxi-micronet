@echo off
setlocal

net session >nul 2>&1
if errorlevel 1 (
  echo Please run this file as Administrator.
  pause
  exit /b 1
)

set "PORT=8000"
if exist "config.cmd" call "config.cmd"

netsh advfirewall firewall delete rule name="RescueSense Dashboard TCP %PORT%" >nul 2>&1
netsh advfirewall firewall add rule name="RescueSense Dashboard TCP %PORT%" dir=in action=allow protocol=TCP localport=%PORT% profile=private,domain

echo.
echo Firewall rule enabled for TCP %PORT%.
pause
