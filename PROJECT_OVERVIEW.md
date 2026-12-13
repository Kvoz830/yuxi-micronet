# 余息微网 — 穿墙生命体征感知救援系统 · 项目总结

> **余息微网** ｜ 版本 v2.0（含 v5.3 算法）｜ 2026-11-23

---

## 一、项目概述

基于 WiFi-CSI（Channel State Information）的 ESP32-S3 四节点穿墙生命体征感知救援系统。利用 WiFi 信道状态信息的相位变化，实现**非接触式**穿墙人体感知（存在性、呼吸、心率、跌倒），为空房巡检、地震废墟搜救、火灾后室内排查等场景提供实时态势大屏。

### 核心能力

| 能力 | 说明 |
|---|---|
| 穿墙人体感知 | 基于 WiFi-CSI 相位方差，隔墙检测人体存在，无需摄像头/穿戴设备 |
| 体征遥测 | 远程提取呼吸率（BPM）和心率（BPM），无需接触人体 |
| 跌倒检测 | 运动突变 + 体征突变推断跌倒事件，触发告警 |
| 多节点协同 | 4 节点 TDM 时分组网，覆盖房间 4 角，跨节点交叉验证 |
| 救援优先级排序 | 原创存活指数评分引擎（0-100分），自动生成救援队列 |

### 系统架构（三层）

```
┌─────────────────────────────────────────────────────────────┐
│  L1 感知层（ESP32-S3 × 4）                                   │
│  感知节点固件 · 板端体征计算(edge-tier=2)                     │
│  TDM 时分组网(slot 0-3) · UDP 5005 上报                       │
└──────────┬──────────────────────────────────────────────────┘
           │ UDP 5005
┌──────────▼──────────────────────────────────────────────────┐
│  L2 边缘网关（Jetson Nano）                                   │
│  sensing_bridge.py v3 · UDP→WebSocket 桥接                   │
│  32B Vitals Packet 解析 · 48B 质量包置信度补充                │
│  WS 8765 推送 · HTTP 8766 状态查询                            │
└──────────┬──────────────────────────────────────────────────┘
           │ WebSocket 8765
┌──────────▼──────────────────────────────────────────────────┐
│  L3/L4 态势引擎 + 大屏（Windows PC）                          │
│  FastAPI · 融合引擎 · 存活评分 · WebSocket 1Hz 广播             │
│  大屏地址: http://192.168.58.94:8000                         │
└─────────────────────────────────────────────────────────────┘
```

---

## 二、网络拓扑与端口说明

### 2.1 设备清单

| 设备 | IP 地址 | MAC 地址 | 角色 |
|---|---|---|---|
| Windows PC | 192.168.58.94 | DC-56-7B-DE-60-73 | 态势引擎 + Web 大屏 |
| Jetson Nano | 192.168.58.165 | 48-B0-2D-5B-C2-63 | 边缘网关（桥接器） |
| 路由器 | 192.168.58.81 | — | tplogin.cn 管理 |
| ESP32-S3 × 4 | DHCP（动态） | — | 感知节点 |

> PC 和 Nano 均已在路由器绑定静态 IP。ESP32 连路由器 2.4GHz，PC 连 5GHz（同网段 192.168.58.x）。

### 2.2 端口分配

| 端口 | 协议 | 方向 | 用途 |
|---|---|---|---|
| 5005 | UDP | ESP32 → Nano | 节点上报 CSI/体征数据包 |
| 8765 | WebSocket | Nano → PC | 桥接器推送解析后的 JSON 报文 |
| 8766 | HTTP | Nano → 任意 | 桥接器状态查询（/status, /health） |
| 8000 | HTTP + WS | PC → 浏览器 | FastAPI 大屏服务（/api/state, /api/health, /ws/dashboard） |

### 2.3 WiFi 配置

| 项 | 值 |
|---|---|
| 2.4GHz SSID | TP-LINK_5191（ESP32 节点连接） |
| 5GHz SSID | TP-LINK_5G_5191（PC 连接） |
| WiFi 密码 | 部署时填写（不写入文档） |
| 网段 | 192.168.58.0/24 |

> ESP32-S3 仅支持 2.4GHz。5GHz 网络**不可**用于节点连接。

---

## 三、节点部署方案

### 3.1 节点分配表

| node_id | 布局ID | 角色 | 部署区域 | 天线类型 | 供电 | TDM 槽位 |
|---|---|---|---|---|---|---|
| 1 | n1 | 固定 | 左前角 | 板载 PCB | USB 常供电 | 0 |
| 2 | n2 | 固定 | 右后角 | 板载 PCB | USB 常供电 | 1 |
| 5 | ext1 | 机动 | 左后角 | 外置 IPEX | 电池 | 2 |
| 6 | ext2 | 机动 | 右前角 | 外置 IPEX | 电池 | 3 |

> 与 `server/layout.json`（比赛场地 · 4 角区，2026-11-23）保持一致。

> 外置 IPEX 天线节点 RSSI ≈ 39 dB，优于板载 PCB 天线节点 RSSI ≈ 32 dB，CSI 信号质量更好。

### 3.2 机动节点价值

- **搜救延伸**：救援队突入未知区域前，先掷入机动节点，30 秒内纳入态势网
- **动态补盲**：某固定区信号置信度低时，机动节点前移补强
- **多场景复用**：校园夜间巡查，废墟搜救，养老院巡检等场景无需重新布线

---

## 四、固件说明

### 4.1 固件版本

| 项 | 值 |
|---|---|
| 固件 | 感知节点固件（v0.8.8 基线：CSI 采集 + 板端体征计算） |
| 平台 | ESP32-S3-DevKitC-1（8MB Flash） |
| 板端计算 | edge-tier=2（板端直接输出呼吸/心率/跌倒） |
| 组网 | TDM 时分组网（tdm-slot 0-3, tdm-total 4） |
| 上行 | UDP 直传 Nano:5005 |

### 4.2 v0.8.8 相比 v0.6.6 的改进

- v0.6.6 在无人时输出虚假心率基线 ~40 BPM
- v0.8.8 修复此问题（实测心率 52-98 BPM、呼吸 16-25 BPM）

### 4.3 数据包格式（真机实测，小端序）

| 包类型 | Magic | 长度 | 用途 |
|---|---|---|---|
| Vitals Packet | 0xC5110002 | 32B | **主数据源**：呼吸/心率/RSSI/presence/fall/motion |
| Quality Packet | 0xC5110003 | 48B | 置信度补充：呼吸/心率置信度、信号质量 |
| Extended Packet | 0xC5110006 | 60B | 备用：呼吸/心率/心率置信 |
| CSI Raw | 0xC5110001 | 404/276/148B | CSI 原始数据，忽略 |
| Lightweight | 0xC511A110 | 32B | 轻量包，忽略 |

**32B Vitals Packet 结构（`<IBBHIbbHffII`）**：

```
偏移  字段           类型      说明
0     magic          u32       0xC5110002
4     node_id        u8        节点编号（固件支持 1-6，本项目部署 4 个）
5     flags          u8        bit0=presence, bit1=fall, bit2=motion
6     breathing_fp   u16       呼吸定点值，÷100 = BPM
8     heart_fp       u32       心率定点值，÷10000 = BPM
12    rssi           i8        真实 RSSI（负数，-19~-54 dB）
13    persons        i8        检测到的人数
14    reserved       u16       保留
16    motion_energy  f32       相位方差（运动能量）
20    energy_dup     f32       能量副本
24    ts_ms          u32       设备时间戳（毫秒）
28    reserved       u32       保留
```

---

## 五、文件结构

```
D:\yuxi-micronet\
├── dashboard\
│   └── index.html                      # 大屏前端（HTML+CSS+JS 单页应用）
│
├── server\                             # FastAPI 态势引擎
│   ├── main.py                         # 服务入口：API 路由 + 数据管线 + WebSocket 广播
│   ├── config.py                       # 布局加载 + 节点映射 + 数据源配置
│   ├── layout.json                     # 场景布局：区域、节点、隔墙关系
│   ├── __init__.py
│   ├── datasource\
│   │   ├── base.py                     # 数据源抽象接口 + NodeSample 数据结构
│   │   ├── ruview_ws.py               # 真机数据源：订阅 Nano WebSocket
│   │   ├── simulated.py               # 模拟数据源（开发/演示兜底用）
│   │   └── __init__.py
│   └── engine\
│       ├── fusion.py                   # 多节点融合引擎（区域级态势聚合）
│       ├── triage.py                   # 存活评分引擎（0-100分 + 救援队列）
│       ├── vitals.py                   # 体征交叉验证（异常识别 + 可信度）
│       └── __init__.py
│
├── nano\                               # Jetson Nano 部署文件
│   ├── sensing_bridge.py               # 桥接器 v3（运行版，systemd 管理）
│   └── sensing-bridge.service          # systemd 服务配置
│
├── tools\                              # 调试与运维工具
│   ├── sensing_bridge_v3.py            # 桥接器 v3 源码（开发版，含完整注释）
│   ├── ssh_run.py                      # SSH 执行：上传脚本到 Nano 并运行
│   ├── ssh_read.py                     # SSH 读取：读取 Nano 上的文件
│   ├── cap_raw.py                      # UDP 5005 原始抓包工具
│   ├── cap2.py                         # 抓包分析工具 v2
│   ├── cap3.py                         # 抓包分析工具 v3
│   └── bridge_current.py              # 桥接器当前运行版备份
│
├── firmware\                           # ESP32 固件与配网
│   ├── flash_ruview.ps1               # 一键刷机脚本（探测/擦除/刷写/配网）
│   ├── provision.py                    # NVS 配网工具（WiFi/节点号/区域/TDM）
│   ├── ESP32节点部署方案.md            # 节点部署方案文档
│   ├── sensing_bridge_v088.py          # v0.8.8 适配版桥接器
│   ├── sensing_bridge_local.py    # 桥接器本地版
│   ├── bin\                            # 固件二进制文件
│   │   ├── v0.8.8\                    # v0.8.8 固件（当前使用）
│   │   │   ├── bootloader.bin          #   引导加载器
│   │   │   ├── partition-table.bin     #   分区表
│   │   │   ├── ota_data_initial.bin    #   OTA 初始数据
│   │   │   ├── esp32-csi-node.bin      #   主固件（1.1MB）
│   │   │   ├── FLASHING.md             #   刷写说明
│   │   │   ├── RELEASE_NOTES.md        #   发行说明
│   │   │   ├── README.md                #   固件说明文档
│   │   │   ├── SHA256SUMS.txt           #   校验和
│   │   │   └── version.txt              #   "0.8.8"
│   │   ├── bootloader.bin              # v0.8.8 副本（根目录）
│   │   ├── esp32-csi-node.bin
│   │   ├── partition-table.bin
│   │   ├── ota_data_initial.bin
│   │   ├── esp32-csi-node-4mb.bin      # 4MB Flash 变体
│   │   ├── partition-table-4mb.bin
│   │   └── *_v066.bin.bak              # v0.6.6 备份
│   ├── prov_state\                     # 配网状态文件（每串口一个 JSON）
│   │   └── COM7~COM17.json            # 记录已写入的 NVS 参数
│   └── node1~6_flash.log              # 刷机日志
│
├── requirements.txt                    # Python 依赖（fastapi, uvicorn, websockets）
├── start_server.vbs                    # Windows 开机自启脚本
├── server.log                          # 服务标准输出日志
├── server.err.log                      # 服务错误日志
└── PROJECT_OVERVIEW.md                 # 本文档
```

---

## 六、核心代码说明

### 6.1 感知桥接器 v3（`nano/sensing_bridge.py`）

**部署位置**：Jetson Nano，systemd 服务 `sensing-bridge`（enabled/active）

**职责**：监听 UDP 5005，解析 ESP32 感知节点固件数据包，通过 WebSocket 8765 推送 JSON

**关键设计**：

1. **32B Vitals Packet 为主数据源**：通过 tcpdump 被动抓包分析发现旧版桥接器解析 60B 包且字段偏移全错（把运动能量当呼吸→网页永远 5 BPM；RSSI 固定假值 39）。v3 使用 32B 格式（magic 0xC5110002），呼吸 = u16/100，心率 = u32/10000，RSSI 为真实负数。

2. **48B 质量包补充置信度**：32B 包不含置信度字段，由 48B 质量包（magic 0xC5110003）提供呼吸/心率置信度、信号质量（均 0~1），按 node_id 合并到对应节点状态。

3. **fall 虚检过滤**：节点固件在无体动时 fall 位可能误报，v3 实现 `fall=1 且 motion=0` 时过滤为虚检。

4. **纯标准库 WebSocket**：Nano 为 Python 3.6.9，无第三方库支持，桥接器用 `hashlib`+`base64` 手动实现 WebSocket 握手和帧编解码，零依赖。

5. **体征数据原样透传**：不做生理范围过滤，保证数据真实。

### 6.2 态势引擎（`server/main.py` + `server/engine/`）

**部署位置**：Windows PC，uvicorn + FastAPI，端口 8000

**数据管线**：`数据源(真机 WebSocket) → 融合引擎(FusionEngine) → 评分引擎(TriageEngine) → WebSocket 4Hz 广播`

#### 6.2.1 融合引擎 `fusion.py`（原创层，答辩重点）

核心思路：
1. **区域占用**：同区多节点投票，任一节点 presence 即认为该区有人；置信度取最强节点 + 同区佐证加成（+0.05/节点）
2. **体征选取**：取该区置信度最高节点的呼吸/心率（穿墙观测只用于存在性佐证，不用于体征读数，避免隔墙数据污染）
3. **跨区印证**：相邻区节点低置信度观测到存在时，提升目标定位可信度
4. **指数平滑**：α=0.35 指数移动平均，避免大屏数字跳变
5. **5 秒容错**：vitals 消息间隙期间保持上次状态，避免闪烁

#### 6.2.2 存活评分引擎 `triage.py`（项目原创核心）

对每个有人区域计算 0~100 的"存活指数"：

| 评分因子 | 权重 | 说明 |
|---|---|---|
| 呼吸状态 | 0.40 | 最强生存信号；<2=濒临停止(10分)，2-4=60分，4-8=75分，>24=80分，>28=70分 |
| 体动特征 | 0.30 | 跌倒冲击=15分；正常=100分（固件 motion 检测不可靠，仅跌倒降分） |
| 心率状态 | 0.20 | <35=严重过缓(25分)，35-45=70分，>110=65分，>125=25分 |
| 在场连续性 | 0.10 | 占位因子（满分；旧"曾有人后消失"降分分支因不可达已移除） |

等级映射：≥75 稳定(绿) / 50-74 关注(黄) / 25-49 紧急(橙) / <25 危重(红)

体征可信度加权：`score = score × trust + 60 × (1 - trust)`，低可信时向中性回调，避免误报。

#### 6.2.3 体征验证 `vitals.py`

多节点读数一致性检查 + 异常识别。单节点观测可信度打折（trust = 0.55 + 0.2 × (cross_nodes - 1)，上限 0.95）。

#### 6.2.4 定位与人数估计 `localization.py`（v5.3 算法，项目核心创新）

**职责**：基于 CSI 证据（不使用 RSSI）做多节点人体定位与人数估计，输出 zone_probs / persons / count / reliable 字段。

**v5.3 算法栈（6 层，从下到上）**：

| 层 | 名称 | 作用 | 关键参数 |
|----|------|------|---------|
| L1 | me EMA(τ=3s) | 短平滑替代 8s 均值，消除滞后（ps==me 且 clamp 后恒 1.0，仅 debug 记录） | `ME_EMA_TAU=3.0` |
| L2 | me AND 门 | me 绝对量过低直接归零（明确无人区） | `ME_GATE=3.5` `ME_GATE_HARD=2.0` |
| L3 | me 长窗 P10 自适应基线 | 每节点学自己空房本底，抵消外置天线高敏感度 | `LONG_HIST_SECONDS=120` `ME_EXCESS_ON=3.0` `ME_EXCESS_OFF=1.0` |
| L4 | 迟滞阈值 + 8 帧表决 | 稳定性保证，避免边界抖动 | `VOTE_TICKS=8` `VOTE_NEED=5` |
| L5 | 隔墙抑制 | 相邻区交叉检测时不重复计数 | `BLEED_RATIO=1.50` `STRONG_SECOND=0.65` |
| L6 | 位置质心去重 | 相邻区目标质心 <1.25 网格合并为 1 人 | `DEDUP_DIST=1.25` |

**两条执行分支**：
- **未校准分支**（baseline.json 缺失时）：走 L1+L2+L3+L4+L5+L6，用 me 长窗 P10 自适应基线（bootstrap 15 秒内用绝对阈值）；仅应急、精度低于校准分支
- **校准分支**（手动触发 `/api/localization/calibrate`，或全网静默自动触发）：30 秒空房采集后，用 z-score 线性斜坡替代 L1-L3，更精确但需要房间能真正清空

**真机物理限制**：
- 1-2 人场景：count 输出准确（reliable=True）
- 3+ 人靠近节点：count 会过检（reliable=False，自动标注"精度下降"）
- 这是 WiFi-CSI 信号饱和特性，不是算法 bug

**数据流**：
```
每帧 NodeSample(4 个) →
  L1: me EMA 平滑（ps 仅 debug） →
  L2: me AND 门归零虚警 →
  L3: me 长窗 P10 自适应基线 me_excess →
  L4: 8 帧表决 occupied 状态 →
  L5: 隔墙抑制吸收弱邻区 →
  L6: 位置质心去重 →
  输出: zone_probs / persons / count / reliable
```

**输出字段（API /api/state 的 localization 节点）**：
```json
{
  "count": 2,
  "reliable": true,
  "persons": [
    {"id": "P1", "zone": "living", "x": 1.07, "y": 0.6, "prob": 0.78, "fw_persons": 0}
  ],
  "zone_probs": {"living": 0.78, "hall": 0.13, ...},
  "node_debug": {"n1": {"me30": 8.33, "ps30": 0.65, "evidence": 0.75}, ...},
  "calibrated": false,
  "note": ""
}
```

**调试方法**：
```powershell
# 抓 1 帧原始数据看各节点 me/ps
python tools/dump_raw.py

# 连续 12 秒看 me/ps 统计
python tools/dump_continuous.py

# 3 次采样定位输出（看 count 稳定性）
python tools/sample_loc.py

# 触发空房基线校准（房间必须真正清空 30 秒）
Invoke-RestMethod -Uri "http://192.168.58.94:8000/api/localization/calibrate" -Method Post

# 注意：未校准分支仅应急、精度低（me P10 基线需 2 分钟收敛），
# 正常流程等待静默自动校准或手动校准，不建议清空 baseline.json
```

### 6.3 真机数据源 `ruview_ws.py`

**职责**：连接 Nano 桥接器 WebSocket（ws://192.168.58.165:8765），解析 JSON 报文为 `NodeSample`

**关键逻辑**：
- 节点 ID 映射：固件 node_id(int) → 布局配置 ID（本项目部署 n1/n2/ext1/ext2 4 个节点）
- 综合置信度：取 `max(breathing_confidence, heartbeat_confidence, signal_quality, presence_score)` 真实值
- presence 软推断：固件 presence 位为 False 但 persons>0 或置信度>0.3 且体征非零 → 判定有人
- 全零且无人 → 明确不在场
- 自动重连：断线后 2s 指数退避重连（上限 30s）

### 6.4 大屏前端 `dashboard/index.html`

**单页应用**（HTML + CSS + 原生 JS，无框架依赖）

布局：
- 顶栏：系统标题 + 数据源标识 + 节点在线状态
- 平面图区：2×2 网格地图（比赛场地 4 角区），每区域显示区域名/存活评分/体征数据/置信度/节点标识
- 右侧面板：告警列表 + 救援优先级队列
- 底部：实时体征曲线（呼吸/心率 30 点历史）

数据获取：WebSocket `/ws/dashboard` 1Hz 推送，自动重连。

### 6.5 固件刷写脚本 `flash_ruview.ps1`

**功能**：自动探测 ESP32-S3 串口 → 擦除 Flash → 写入 4 分区固件 → 写入 NVS 配网参数 → 复位运行

**参数**：
```powershell
.\flash_ruview.ps1 -Port COM7 -FlashSize 8mb -NodeId 1 -TdmSlot 0 -TdmTotal 4 `
    -Zone front_left -Ssid "TP-LINK_5191" -Password "<WiFi密码>" -TargetIp 192.168.58.165
```

### 6.6 配网工具 `provision.py`

**功能**：写入 WiFi 凭证 + 聚合器地址 + 节点身份到 ESP32 NVS 分区，免编译改配置

**增量写入**：合并 CLI 参数与上次状态文件（`prov_state/COM*.json`），支持部分重配

---

## 七、API 接口说明

### 7.1 大屏页面

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 返回大屏 HTML 页面 |

### 7.2 REST API

| 方法 | 路径 | 返回 | 说明 |
|---|---|---|---|
| GET | `/api/state` | JSON | 当前融合态势快照（区域/节点/告警/救援队列/定位） |
| GET | `/api/health` | JSON | 健康检查（数据源、节点在线数、ok 标志） |
| POST | `/api/localization/calibrate` | JSON | 触发 30 秒空房基线采集（房间必须清空；设置 RUVIEW_API_TOKEN 环境变量后需携带 X-Admin-Token 头） |

**`/api/health` 响应示例**：
```json
{
  "source": "ruview",
  "nodes_online": 4,
  "nodes_total": 4,
  "ok": true
}
```

**`/api/state` 响应字段**：

```json
{
  "ts": "20:51:41",           // 时间戳
  "source": "ruview",         // 数据源标识
  "zones": [{                 // 区域列表
    "id": "living",           // 区域ID
    "name": "客厅",           // 区域名
    "grid": [0,0,2,1],        // 大屏网格坐标 [x,y,w,h]
    "occupied": true,         // 是否有人
    "confidence": 0.99,       // 置信度 0~1
    "breathing": 21.1,        // 呼吸 BPM
    "heart": 78.2,            // 心率 BPM
    "motion": 0.6,            // 运动强度 0~1
    "empty_seconds": 0,       // 无人在场持续秒数
    "score": 90.0,            // 存活指数 0~100
    "level": "稳定",          // 等级文字
    "color": "#10b981",       // 等级颜色
    "reasons": [],            // 评分原因列表
    "history": {              // 30点历史曲线
      "breath": [...],
      "heart": [...]
    }
  }],
  "nodes": [{                 // 节点列表
    "id": "n1",
    "name": "固定节点1(板载天线)",
    "zone": "mobile1",
    "online": true
  }],
  "alerts": [],               // 最近12条告警
  "rescue_queue": [],         // 救援优先级队列（按分数升序）
  "localization": {           // v5.3 定位与人数估计
    "count": 2,               // 估计人数
    "reliable": true,         // 是否可信（>2 人时 false）
    "persons": [              // 检测到的人目标列表
      {"id": "P1", "zone": "living", "x": 1.07, "y": 0.6, "prob": 0.78}
    ],
    "zone_probs": {           // 各区有人概率
      "living": 0.78, "hall": 0.13, "bedA": 0.0, ...
    },
    "node_debug": {            // 节点级原始数据（调试用）
      "n1": {"me30": 8.33, "ps30": 0.65, "evidence": 0.75}
    },
    "calibrated": false,      // 是否走校准分支
    "note": ""                 // 精度下降提示
  }
}
```

### 7.3 WebSocket

| 路径 | 方向 | 频率 | 说明 |
|---|---|---|---|
| `/ws/dashboard` | 服务器→客户端 | 1Hz | 推送完整态势快照（同 `/api/state` 格式） |

---

## 八、运行与部署

### 8.1 PC 端（态势引擎 + 大屏）

**依赖安装**：
```powershell
cd D:\yuxi-micronet
.\.venv\Scripts\pip install -r requirements.txt
```

**手动启动**：
```powershell
.\.venv\Scripts\python.exe -m uvicorn server.main:app --host 0.0.0.0 --port 8000
```

**开机自启**：Windows Startup 文件夹快捷方式 `ShunxiMicronet.lnk` → `wscript.exe` 调用 `start_server.vbs` → 隐藏窗口启动 uvicorn，日志写入 `server.log` / `server.err.log`

**大屏访问**：浏览器打开 `http://192.168.58.94:8000/`

### 8.2 Nano 端（桥接器）

**服务管理**：
```bash
sudo systemctl status sensing-bridge    # 查看状态
sudo systemctl restart sensing-bridge   # 重启
journalctl -u sensing-bridge -f         # 实时日志
```

**桥接器地址**：
- UDP 监听：`0.0.0.0:5005`（接收 ESP32 数据包）
- WebSocket 推送：`ws://192.168.58.165:8765`
- HTTP 状态：`http://192.168.58.165:8766/status`

### 8.3 ESP32 节点刷写

```powershell
cd <便携包目录>\firmware
# 节点1（示例）
.\flash_ruview.ps1 -Port COM7 -NodeId 1 -TdmSlot 0 -TdmTotal 4 -Zone front_left `
    -Ssid "TP-LINK_5191" -Password "<WiFi密码>" -TargetIp 192.168.58.165
```

### 8.4 空房间校准（每次部署/上电后必做）

感知节点固件每次启动需要 60 秒空房间环境学习 CSI 相位方差基线：

1. 所有人离开感知范围
2. 断电所有 4 个节点
3. 等待 10 秒确保完全断电
4. 同时给所有节点上电
5. 保持房间空旷 60-90 秒
6. 之后人再进入感知范围

---

## 九、关键技术决策

| 决策 | 理由 |
|---|---|
| 感知层固件基线与自研分层 | 节点固件负责 CSI 采集与板端体征计算；Nano 边缘桥接、L3 融合、存活评分、v5.3 定位算法均为自研 |
| TDM 时分组网 | 多节点同频采集会互相污染 CSI，TDM 分时槽位规避同频互扰 |
| edge-tier=2 板端计算 | 降低上行带宽，节点直接输出呼吸/心率/跌倒 |
| 32B Vitals Packet 为主数据源 | 通过 tcpdump 抓包分析确认格式，旧版 60B 解析偏移全错 |
| 纯标准库 WebSocket（Nano 端） | Nano 为 Python 3.6.9，无第三方库支持，零依赖手动实现 |
| fall 虚检过滤 | 节点固件已知行为：无体动时 fall 位误报，需 motion=0 过滤 |
| presence 软推断 | 固件 presence 位可能不稳定，用 persons/置信度/体征多源融合判定 |
| 体征数据零伪造 | 全透传真实硬件数据，仅允许 fall 过滤和 presence 软推断 |

---

## 十、实测数据（2026-11-23 校准后）

4 节点全部在线，60 秒空房间校准后真人进入感知范围：

| 区域 | 有人 | 置信度 | 呼吸(BPM) | 心率(BPM) | 评分 | 等级 |
|---|---|---|---|---|---|---|
| 左前角 | 是 | 0.99 | 21.1 | 78.2 | 90 | 稳定 |
| 右前角 | 是 | 0.81 | 25.0 | 73.0 | 84 | 稳定 |
| 左后角 | 是 | 0.99 | 22.4 | 70.1 | 90 | 稳定 |
| 右后角 | 是 | 0.99 | 31.7 | 70.4 | 81 | 稳定 |

> 呼吸 20-31 BPM、心率 70-78 BPM，全部在正常生理范围，数据真实无伪造。

---

## 十一、v5.3 算法迭代历程与实测（2026-11-23）

### 11.1 算法版本迭代（5 版）

| 版本 | 核心思路 | 问题 |
|------|---------|------|
| v1 | 30s 长窗 z-score 基线 | 2 人静止漏检（呼吸周期峰被稀释） |
| v2 | 8s P90 分位数 | 全网饱和虚警（稀疏峰提取） |
| v3 | 当帧相对差异 | 单帧抖动剧烈不稳定 |
| v4 | 8s 均值 + 全网相对差异归一化 | 多人饱和时区分度不够 |
| **v5.3（当前）** | **ps EMA + me AND 门 + P10 自适应基线 + 位置去重** | **1-2 人准确，3+ 人标注精度下降** |

### 11.2 v5.3 真机实测（2026-11-23）

**测试 1：1-2 人静止场景（算法甜区）**
- 真值 2 人 → count=2 reliable=True ✓
- 3 次采样输出完全一致（4 角区稳定）

**测试 2：5 人远场场景（节点离人远）**
- 真值 5 人 → count=5-6 reliable=False
- 5 人靠近节点导致全网 ps 饱和，物理极限

**测试 3：3 人靠近节点场景**
- 真值 3 人 → count=6 reliable=False
- 3 人靠近导致 3 个节点饱和，过检 3
- 这是 WiFi-CSI 物理特性，不是算法 bug

### 11.3 真机数据特征（dump_raw.py 实测）

| 字段 | 无人 | 有人（1-2 人静止） | 多人靠近节点 |
|------|------|-------------------|--------------|
| motion_energy | 1-3 | 8-13 | 13-19 |
| presence_score | 0.16-0.26 | 0.82-1.0 | 0.6-1.0（全网饱和）|
| breathing_bpm | 0 | 15-35 | 15-35 |
| breathing_confidence | 0.5-0.6 | 0.7-1.0 | 0.7-1.0 |
| 固件 presence 位 | False | False（恒 False）| False |
| 固件 persons | 0 | 0-3（弱可用）| 0-4 |

**核心结论**：
1. 固件 presence 位恒为 False，不可直接使用 → 用 presence_score ≥ 0.5 软判定
2. presence_score 单帧区分度好（0.16 vs 0.82），但多人饱和
3. motion_energy 区分度好（1-3 vs 8-13），但 8s 均值有滞后
4. 呼吸/心率由固件检测，空间弥散，按区取最强置信度节点

### 11.4 算法设计原则（答辩亮点）

1. **不使用 RSSI 定位**：RSSI 是节点↔路由器链路强度，与人体位置无关
2. **逐节点自适应基线**：外置天线节点本底天然偏高，P10 自适应抵消天线差异
3. **多通道融合**：me（运动能量）主证据 + 绝对量 AND 门，过滤单一通道虚警
4. **迟滞+表决保证稳定性**：8 帧 5 票表决，避免边界抖动翻转
5. **位置质心去重**：场景空间有限时，相邻节点交叉检测同人自动合并
6. **真机限制明确标注**：count > 2 自动 reliable=False，不夸大精度

---

## 十二、项目交接清单

### 12.1 必看文档
- [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md)（本文档，先看第〇章快速上手）
- [firmware/ESP32节点部署方案.md](firmware/ESP32节点部署方案.md)
- [firmware/bin/v0.8.8/README.md](firmware/bin/v0.8.8/README.md)

### 12.2 核心代码（按修改频率排序）
1. `server/engine/localization.py` — 定位算法（调参主要在这）
2. `server/main.py` — API 输出格式
3. `server/engine/fusion.py` — 区域融合
4. `server/layout.json` — 场景布局
5. `dashboard/index.html` — 大屏样式

### 12.3 调试工具
- `tools/dump_raw.py` — 抓 1 帧原始报文
- `tools/dump_continuous.py` — 连续 12 秒统计
- `tools/sample_loc.py` — 3 次采样定位输出
- `tools/restart_server.py` — 重启服务
- `tools/ssh_run.py` — SSH 到 Nano 执行命令

### 12.4 让 AI Agent 操作项目的标准流程
```
1. Agent 读 PROJECT_OVERVIEW.md 第〇章 → 了解架构
2. Agent 运行 tools/dump_raw.py → 抓真机当前数据
3. Agent 修改 server/engine/localization.py 阈值常量
4. Agent 运行 tools/restart_server.py → 重启服务
5. Agent 运行 tools/sample_loc.py → 3 次采样验证
6. 输出稳定且接近真值 → 完成；否则回到第 3 步
```

### 12.5 已知限制
- 3+ 人靠近节点场景 count 会过检（WiFi-CSI 物理极限）
- 固件 presence 位恒为 False（已用 presence_score 软判定绕过）
- 固件 persons 字段弱可用（仅作弱佐证）
- breathing_confidence 在 0.5-0.6 时不可靠（已用 0.7 阈值过滤）
- 校准基线采集时房间必须真正清空，否则基线污染导致漏检
