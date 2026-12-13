# 余息微网 · ESP32-S3 感知节点方案（4 节点：2 固定 + 2 机动）


## 1. 总体设计

| 项 | 决策 | 理由 |
|---|---|---|
| 固件 | 感知节点固件 v0.8.8 预编译 bin（已下载到 `firmware/bin/v0.8.8/`） | ESP32-S3-DevKitC-1 验证通过；CSI 采集/存在/呼吸/心率/跌倒全内置；自研重心放在 Nano 桥接与 L3/L4 |
| 组网 | 4 节点 TDM 时分组网（tdm-slot 0-3，tdm-total 4） | 多节点同频采集会互相污染 CSI，TDM 分时槽位规避互扰 |
| 上行 | UDP 直传 Nano 桥接器（默认端口 5005） | provision.py 原生支持 target_ip/target_port |
| 板端计算 | edge-tier=2（板端体征计算） | 降低上行带宽，节点直接输出呼吸/心率/跌倒 |
| 配网 | provision.py 写 NVS（免编译改配置） | 换场地只重写 NVS，不重刷固件 |

## 2. 节点分配表

| node_id | 编号 | 角色 | 部署区域 | 供电 | zone 配置值 |
|---|---|---|---|---|---|
| 1 | n1 | 固定 | 左前角 | USB 5V 常供电 | front_left |
| 2 | n2 | 固定 | 右后角 | USB 5V 常供电 | back_right |
| 5 | ext1 | 机动 | 左后角 | 电池（18650+TP4056）或充电宝 | back_left |
| 6 | ext2 | 机动 | 右前角 | 同上 | front_right |

## 3. 硬件清单（每组节点）

| 物料 | 数量 | 说明 |
|---|---|---|
| ESP32-S3-DevKitC-1（8MB Flash） | 4 | 4MB 板用 4mb 固件变体，脚本已支持 |
| USB-C 数据线 | 2 | 固定节点供电 |
| 18650 电池 + TP4056 充电板 + AMS1117-3.3 | 2 | 机动节点供电（或低电流模式充电宝） |
| 自主路由器（2.4G） | 1 | **比赛必带**：现场 WiFi 不可控，自组网才能保证演示稳定 |
| 外壳/标签/魔术贴 | 1 套 | 每节点贴 node_id + zone 标签 |

供电估算：CSI 持续流约 80-120mA@3.3V，3000mAh 18650 续航 ≈ 20h+，覆盖全程比赛。

## 4. 网络规划

- SSID：`yuxi-net`（路由器 2.4G，固定信道 **6**，避开现场拥挤的 1/11）
- 网段：`192.168.50.0/24`，静态分配：
  - Jetson Nano（sensing-server）：`192.168.50.10`（UDP 5005 收节点数据；REST/WS 供态势引擎）
  - 态势引擎+大屏（笔记本或 Nano 同机）：`192.168.50.11`
- CSI 优化参数：`--channel 6`（锁定信道）+ `--filter-mac <路由器MAC>`（只采 AP 帧，抗干扰）

## 5. 配网参数表（provision.py）

| 参数 | 值 | 说明 |
|---|---|---|
| --ssid / --password | yuxi-net / *** | 全节点一致 |
| --target-ip / --target-port | 192.168.50.10 / 5005 | 全节点一致 |
| --node-id | 1~6（本项目部署 1/2/5/6） | 见分配表 |
| --zone | front_left/back_right/back_left/front_right | 按分配表 |
| --tdm-slot / --tdm-total | 0-3 / 4 | 每节点唯一槽位 |
| --edge-tier | 2 | 板端体征计算 |
| --pres-thresh / --fall-thresh | 50 / 15000 | 固件默认，联调期再调 |

## 6. 刷机 SOP（每块板 3 分钟）

环境已就绪：esptool v5.3.1 + NVS 生成器 + 感知节点固件 bin（`firmware/bin/v0.8.8/`）+ 一键脚本。

```powershell
cd D:\yuxi-micronet\firmware
# 节点示例（其余换 -Port/-NodeId/-Zone/-TdmSlot）
.\flash_ruview.ps1 -Port COM7 -FlashSize 8mb -NodeId 1 -TdmSlot 0 -TdmTotal 4 -Zone front_left -Ssid yuxi-net -Password "******" -TargetIp 192.168.50.10
# 机动节点（ext1/ext2）：先按默认部署配 zone，换场景只需重跑 provision 部分
.\flash_ruview.ps1 -Port COM8 -FlashSize 8mb -NodeId 5 -TdmSlot 2 -TdmTotal 4 -Zone back_left   -Ssid yuxi-net -Password "******" -TargetIp 192.168.50.10
# 机动节点换部署位（只重写 NVS，约 10 秒）：
D:\yuxi-micronet\.venv\Scripts\python.exe provision.py --port COM8 --zone back_left --node-id 5
```

看板运行日志：`D:\yuxi-micronet\.venv\Scripts\python.exe -m serial.tools.miniterm COM7 115200`

**刷机失败处理**：擦除失败 → 按住 BOOT 键点按 RESET 进下载模式再试；提示无串口 → 换数据线（很多 USB-C 线只有电没有数据）。

## 7. 联调验收清单

- [ ] 每节点串口日志：WiFi 连上 yuxi-net，CSI 20Hz 持续输出
- [ ] 桥接器（Nano）收到 4 个 node_id 的 UDP 包
- [ ] 穿墙测试：人员位于左前角，同区节点(n1)读数稳定，对角节点以低置信度 presence 佐证
- [ ] TDM 稳定性：4 节点连续运行 30min 无节点掉线
- [ ] 机动节点换位：ext1 掷入新房间 ≤30s 出现在大屏对应区域
- [ ] 跌倒链路：左前角实施跌倒动作 → n1 fall 事件 → 引擎危重告警 → 大屏红色高亮（全链路 ≤3s）

## 8. 风险与预案

| 风险 | 预案 |
|---|---|
| 现场 2.4G 拥挤 | 自带路由器独立组网；预设 hop-channels "1,6,11" 备选 |
| 4 节点 TDM 偶发丢包 | 调低上报频率（vital_int 2000ms）；引擎端已有断线容错 |
| 机动节点电池接触不良 | 魔术贴+焊接固定电池座；演示前电压自检 |
| 板子 Flash 是 4MB | 脚本加 `-FlashSize 4mb` 即可 |


