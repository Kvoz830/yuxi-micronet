@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if exist "config.cmd" call "config.cmd"

if not defined RUVIEW_WS_URL set "RUVIEW_WS_URL=ws://192.168.58.165:8765"
if not defined HOST set "HOST=0.0.0.0"
if not defined PORT set "PORT=8000"
if not defined OPEN_BROWSER set "OPEN_BROWSER=1"

if not exist "runtime\python.exe" (
  echo [ERROR] runtime\python.exe was not found.
  pause
  exit /b 1
)

if exist "stop_server.ps1" (
  echo Stopping an old RescueSense backend if one is running...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_server.ps1"
)

powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (
  echo.
  echo [ERROR] Port %PORT% is still in use by another process.
  echo Close the old server or run stop_server.bat, then try again.
  echo.
  netstat -ano | findstr :%PORT%
  pause
  exit /b 1
)

set "PYTHONUTF8=1"

echo ============================================================
echo   RescueSense / YuXi MicroNet
echo   Frontend version : 2026.11.23
echo ============================================================
echo   Nano bridge : %RUVIEW_WS_URL%
echo   Listen host : %HOST%
echo   Listen port : %PORT%
echo.
echo   Local URL   : http://127.0.0.1:%PORT%/?v=20261123-5

for /f "usebackq delims=" %%I in (`powershell -NoProfile -Command "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue ^| Where-Object { $_.IPAddress -notlike '127.*' -and $_.PrefixOrigin -ne 'WellKnown' } ^| Select-Object -First 1 -ExpandProperty IPAddress"`) do set "LAN_IPS=%%I"
if defined LAN_IPS echo   LAN URL     : http://%LAN_IPS%:%PORT%/
echo ============================================================
echo.

if "%OPEN_BROWSER%"=="1" (
  start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:%PORT%/?v=20261123-5"
)

"runtime\python.exe" -m uvicorn server.main:app --host "%HOST%" --port "%PORT%"

echo.
echo Server stopped.
pause
