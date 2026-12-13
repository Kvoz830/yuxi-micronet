﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿# ============================================================
# 余息微网 · ESP32 感知节点固件一键刷机脚本（ESP32-S3）
#
# 用法（在 D:\yuxi-micronet\firmware 目录下，PowerShell 执行）：
#   .\flash_ruview.ps1 -Port COM7 -NodeId 1 -Zone front_left `
#       -Ssid "你的WiFi名" -Password "WiFi密码" -TargetIp 192.168.1.20
#
# 多节点 TDM 时分组网（4 节点示例）：
#   .\flash_ruview.ps1 -Port COM7 -NodeId 1 -TdmSlot 0 -TdmTotal 4 -Zone front_left  -Ssid ... -Password ... -TargetIp ...
#   .\flash_ruview.ps1 -Port COM7 -NodeId 2 -TdmSlot 1 -TdmTotal 4 -Zone back_right  -Ssid ... -Password ... -TargetIp ...
#   .\flash_ruview.ps1 -Port COM7 -NodeId 5 -TdmSlot 2 -TdmTotal 4 -Zone back_left   -Ssid ... -Password ... -TargetIp ...
#   .\flash_ruview.ps1 -Port COM7 -NodeId 6 -TdmSlot 3 -TdmTotal 4 -Zone front_right -Ssid ... -Password ... -TargetIp ...
#
# 参数说明：
#   -Port      串口号；不传则自动探测已插入的 ESP32-S3
#   -FlashSize 8mb（默认）或 4mb，按开发板 Flash 大小选择
#   -NodeId    节点编号 0-255，与 layout.json / 大屏节点对应
#   -Zone      区域名（living / bedA / bedB，对应 layout.json）
#   -TargetIp  Jetson Nano（或运行 sensing-server 的电脑）的局域网 IP
#   -EdgeTier  板端处理等级：0=原始CSI 1=统计 2=板端体征计算（默认 2）
# ============================================================
param(
    [string]$Port = "",
    [ValidateSet("8mb", "4mb")]
    [string]$FlashSize = "8mb",
    [int]$NodeId = 1,
    [string]$Zone = "",
    [string]$Ssid = "",
    [string]$Password = "",
    [string]$TargetIp = "",
    [int]$TargetPort = 5005,
    [int]$TdmSlot = -1,
    [int]$TdmTotal = -1,
    [int]$EdgeTier = 2,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Py = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
$Bin = Join-Path $PSScriptRoot "bin"
$Prov = Join-Path $PSScriptRoot "provision.py"

if (-not (Test-Path $Py)) { Write-Error "未找到虚拟环境 Python：$Py"； exit 1 }
if (-not (Test-Path (Join-Path $Bin "bootloader.bin"))) { Write-Error "固件缺失：请先确认 $Bin 下有 6 个 .bin 文件"； exit 1 }

# ---- 1. 串口探测 -------------------------------------------------------
if (-not $Port) {
    Write-Host "未指定 -Port，开始探测 ESP32 串口..." -ForegroundColor Cyan
    $json = & $Py -c "import serial.tools.list_ports, json; print(json.dumps([p.device for p in serial.tools.list_ports.comports()]))"
    $ports = $json | ConvertFrom-Json
    if (-not $ports) { Write-Error "未发现任何串口设备，请用 USB-C 数据线连接开发板后重试"； exit 1 }
    foreach ($p in $ports) {
        Write-Host "  探测 $p ..." -NoNewline
        $id = & $Py -m esptool --port $p --baud 115200 chip-id 2>&1 | Out-String
        if ($id -match "ESP32-S3") {
            Write-Host " 是 ESP32-S3" -ForegroundColor Green
            $Port = $p; break
        } else { Write-Host " 跳过" -ForegroundColor DarkGray }
    }
    if (-not $Port) { Write-Error "所有串口都不是 ESP32-S3。若是蓝牙串口请忽略；请确认板子已插好"； exit 1 }
}
Write-Host "目标板：$Port  Flash:$FlashSize  NodeId:$NodeId  Zone:$Zone" -ForegroundColor Cyan

# ---- 2. 组装刷写命令 ---------------------------------------------------
$offsets = if ($FlashSize -eq "8mb") {
    @{ "bootloader.bin" = "0x0"; "partition-table.bin" = "0x8000"; "ota_data_initial.bin" = "0xf000"; "esp32-csi-node.bin" = "0x20000" }
} else {
    @{ "bootloader.bin" = "0x0"; "partition-table-4mb.bin" = "0x8000"; "ota_data_initial.bin" = "0xf000"; "esp32-csi-node-4mb.bin" = "0x20000" }
}
$flashArgs = @("-m", "esptool", "--chip", "esp32s3", "--port", $Port, "--baud", "460800", "write-flash", "--flash-mode", "dio", "--flash-size", $FlashSize.ToUpper())
foreach ($k in $offsets.Keys) { $flashArgs += @($offsets[$k], (Join-Path $Bin $k)) }

# ---- 3. 擦除 + 刷写 ----------------------------------------------------
if ($DryRun) {
    Write-Host "[DryRun] esptool $($flashArgs -join ' ')" -ForegroundColor Yellow
} else {
    Write-Host "擦除 Flash ..." -ForegroundColor Cyan
    & $Py -m esptool --chip esp32s3 --port $Port --baud 460800 erase-flash
    if ($LASTEXITCODE -ne 0) { Write-Error "擦除失败（按住板子上 BOOT 键再按 RESET 进入下载模式后重试）"； exit 1 }
    Write-Host "写入固件（约 30-60 秒）..." -ForegroundColor Cyan
    & $Py @flashArgs
    if ($LASTEXITCODE -ne 0) { Write-Error "固件写入失败"； exit 1 }
}

# ---- 4. 配网（WiFi + 聚合器 + 节点身份写入 NVS）--------------------------
if ($Ssid -and $Password -and $TargetIp) {
    $provArgs = @($Prov, "--port", $Port, "--chip", "esp32s3",
        "--state-dir", (Join-Path $PSScriptRoot "prov_state"),
        "--ssid", $Ssid, "--password", $Password,
        "--target-ip", $TargetIp, "--target-port", $TargetPort,
        "--node-id", $NodeId, "--edge-tier", $EdgeTier)
    if ($Zone)   { $provArgs += @("--zone", $Zone) }
    if ($TdmSlot -ge 0 -and $TdmTotal -gt 0) { $provArgs += @("--tdm-slot", $TdmSlot, "--tdm-total", $TdmTotal) }
    if ($DryRun) {
        Write-Host "[DryRun] provision.py $($provArgs -join ' ')" -ForegroundColor Yellow
    } else {
        Write-Host "写入配网信息（WiFi/节点号/区域/聚合器）..." -ForegroundColor Cyan
        & $Py @provArgs
        if ($LASTEXITCODE -ne 0) { Write-Error "配网写入失败"； exit 1 }
    }
} else {
    Write-Warning "未提供完整 -Ssid/-Password/-TargetIp，本次只刷固件不配网。稍后可单独运行 provision.py 配网。"
}

# ---- 5. 复位运行 --------------------------------------------------------
if (-not $DryRun) {
    & $Py -m esptool --chip esp32s3 --port $Port --baud 115200 run 2>$null
    Write-Host "`n完成！节点 $NodeId ($Zone) 已刷写并复位。" -ForegroundColor Green
    Write-Host "查看运行日志： & `"$Py`" -m serial.tools.miniterm $Port 115200"
}
