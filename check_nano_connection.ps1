$ErrorActionPreference = "SilentlyContinue"

$nanoHost = "192.168.58.165"
$nanoPort = 8765
$configPath = Join-Path $PSScriptRoot "config.cmd"

if (Test-Path -LiteralPath $configPath) {
    $configLine = Get-Content -LiteralPath $configPath |
        Where-Object { $_ -match "RUVIEW_WS_URL=" } |
        Select-Object -First 1
    $match = [regex]::Match([string]$configLine, "ws://([^:/]+):(\d+)")
    if ($match.Success) {
        $nanoHost = $match.Groups[1].Value
        $nanoPort = [int]$match.Groups[2].Value
    }
}

Write-Host "============================================================"
Write-Host " RescueSense - Nano connection check"
Write-Host "============================================================"
Write-Host " Nano target : ${nanoHost}:${nanoPort}"
Write-Host ""

Write-Host "[1] Local IPv4 addresses"
$addresses = Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object {
        $_.IPAddress -notlike "127.*" -and
        $_.AddressState -eq "Preferred"
    } |
    Select-Object InterfaceAlias, IPAddress, PrefixLength
$addresses | Format-Table -AutoSize

$local58 = $addresses | Where-Object { $_.IPAddress -like "192.168.58.*" }
if ($local58) {
    Write-Host "[OK] Host is on the 192.168.58.x network."
} else {
    Write-Host "[FAIL] Host has no 192.168.58.x address."
    Write-Host "       Connect the Ethernet cable and make sure the adapter is enabled."
}
Write-Host ""

Write-Host "[2] Ping Nano $nanoHost"
$pingOk = Test-Connection -ComputerName $nanoHost -Count 2 -Quiet
if ($pingOk) {
    Write-Host "[OK] Nano responds to ping."
} else {
    Write-Host "[FAIL] Nano does not respond to ping."
    Write-Host "       Check Nano power, Ethernet cable, and router port."
}
Write-Host ""

Write-Host "[3] TCP port ${nanoHost}:${nanoPort}"
$tcp = Test-NetConnection -ComputerName $nanoHost -Port $nanoPort -WarningAction SilentlyContinue
Write-Host "TcpTestSucceeded : $($tcp.TcpTestSucceeded)"
Write-Host ""

if ($tcp.TcpTestSucceeded) {
    Write-Host "[RESULT] Nano bridge is reachable. Start start_server.bat."
    exit 0
}

if ($pingOk) {
    Write-Host "[RESULT] Network path is reachable, but the Nano bridge port is closed."
    Write-Host "         On the Nano, run:"
    Write-Host "           sudo systemctl status sensing-bridge"
    Write-Host "           sudo systemctl restart sensing-bridge"
    Write-Host "           ss -ltnp | grep ${nanoPort}"
} else {
    Write-Host "[RESULT] The host cannot reach the Nano network."
    Write-Host "         Confirm both devices connect to the same router."
    Write-Host "         Prefer the wired Ethernet adapter and check ipconfig."
}

exit 2
