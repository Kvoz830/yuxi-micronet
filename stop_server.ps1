$ErrorActionPreference = "SilentlyContinue"
$port = 8000
$configPath = Join-Path $PSScriptRoot "config.cmd"

if (Test-Path -LiteralPath $configPath) {
    $portLine = Get-Content -LiteralPath $configPath |
        Where-Object { $_ -match '^set "PORT=' } |
        Select-Object -First 1
    $match = [regex]::Match([string]$portLine, 'PORT=(\d+)')
    if ($match.Success) {
        $port = [int]$match.Groups[1].Value
    }
}

Write-Host "Checking TCP port $port..."
$connections = Get-NetTCPConnection -LocalPort $port -State Listen
if (-not $connections) {
    Write-Host "No backend process is listening on port $port."
    exit 0
}

$stopped = 0
foreach ($connection in $connections) {
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($connection.OwningProcess)"
    $commandLine = [string]$process.CommandLine
    $isShunxiServer = $commandLine -match "uvicorn" -and $commandLine -match "server\.main"
    if ($isShunxiServer) {
        Write-Host "Stopping RescueSense backend PID $($connection.OwningProcess)..."
        Stop-Process -Id $connection.OwningProcess -Force
        $stopped += 1
    } else {
        Write-Host "Port $port is used by another process; it was not stopped."
        Write-Host "PID: $($connection.OwningProcess)"
        Write-Host "Command: $commandLine"
    }
}

if ($stopped -gt 0) {
    Write-Host "Stopped $stopped RescueSense backend process(es)."
} else {
    Write-Host "No RescueSense backend was stopped."
}
