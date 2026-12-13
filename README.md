# 余息微网（Yuxi MicroNet）

**基于 WiFi-CSI 的穿墙生命体征感知与救援态势系统**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![ESP32-S3](https://img.shields.io/badge/Node-ESP32--S3-E7352C?logo=espressif&logoColor=white)
![Edge](https://img.shields.io/badge/Edge-Jetson%20Nano-76B900?logo=nvidia&logoColor=white)
![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-lightgrey)

> 利用 WiFi 信道状态信息（Channel State Information, CSI）的相位变化，实现**非接触、穿墙、隐私友好**的人体存在感知、体征遥测与多节点协同定位，为应急搜救与智慧监护场景提供实时态势决策支持。全链路数据来自真实硬件（4× ESP32-S3 + Jetson Nano），数据零伪造。

---

## 一、项目简介

本系统利用 WiFi 信道状态信息（CSI）的相位变化，实现**非接触式**穿墙人体感知，包括：
- 人体存在性检测与人数估计
- 呼吸率 / 心率远程提取
- 跌倒事件检测
- 多节点协同定位
- 存活指数评分与救援优先级排序
- **预训练深度学习通道**：csi-embed-v2 编码器实时生成 128 维 CSI 特征嵌入与存在概率辅助判读（与统计管线并行、互为印证）

适用于空房巡检、地震废墟搜救、火灾后室内排查、养老院巡检等场景。

### 核心功能

| 功能 | 说明 |
| --- | --- |
| 穿墙人体感知 | 基于 CSI 相位方差与运动能量双通道证据，隔墙检测存在性与人数（1-2 人可靠） |
| 非接触体征遥测 | 远程提取呼吸率 / 心率（BPM），逐节点自适应基线抵消天线差异 |
| 跌倒检测 | 运动突变 + 体征突变联合推断，三重防抖抑制误报 |
| 多节点协同定位 | 原创 v5.3 六层证据栈：EMA → AND 门 → P10 基线 → 迟滞表决 → 隔墙抑制 → 位置质心去重 |
| 存活指数评分 | 呼吸/体动/心率/连续性四因子加权 0-100 分，四级告警 + 救援优先级队列 |
| 体征一致性仲裁 | 同一目标多节点读数共识仲裁，隔墙污染读数自动降级 |
| 深度学习特征通道 | csi-embed-v2 对比编码器（9,280 参数）纯 NumPy 推理，128 维嵌入辅助判读 |

---

## 二、系统架构（三层）

![系统硬件架构](docs/images/01-硬件架构.png)

```
┌──────────────────────────────────────────────────────┐
│  L1 感知层（ESP32-S3 × 4）                            │
│  感知节点固件(v0.8.8 基线) · edge-tier=2 板端体征计算      │
│  TDM 时分组网(slot 0-3) · UDP 5005 上报                   │
└──────────┬───────────────────────────────────────────┘
           │ UDP 5005
┌──────────▼───────────────────────────────────────────┐
│  L2 边缘网关（Jetson Nano）                            │
│  sensing_bridge.py · UDP→WebSocket 桥接               │
│  32B Vitals + 48B 特征包解析 · WS 8765 推送            │
└──────────┬───────────────────────────────────────────┘
           │ WebSocket 8765
┌──────────▼───────────────────────────────────────────┐
│  L3/L4 态势引擎 + 大屏（Windows PC）                   │
│  FastAPI · 融合引擎 · z-score 定位(主) ·               │
│  csi-embed-v2 深度学习嵌入(辅) · 存活评分 · WS 4Hz 广播  │
│  大屏: http://<PC_IP>:8000                            │
└──────────────────────────────────────────────────────┘
```

![实现原理](docs/images/02-实现原理.png)

---

## 三、快速启动

### 3.1 环境要求
- Python 3.10+
- Windows 10/11
- 局域网内 ESP32-S3 节点 + Jetson Nano 桥接器

### 3.2 安装依赖
```powershell
cd D:\yuxi-micronet
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

### 3.3 启动服务
```powershell
.\.venv\Scripts\python.exe -m uvicorn server.main:app --host 0.0.0.0 --port 8000
```

### 3.4 访问大屏
浏览器打开 `http://127.0.0.1:8000/`

### 3.5 健康检查
```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/health"
```

---

## 四、目录结构

```
yuxi-micronet/
├── dashboard/
│   ├── index.html                  # 大屏前端页面
│   ├── css/style.css               # 检查态势控制台样式
│   └── js/
│       ├── data-adapter.js         # /api/state + /ws/dashboard 数据适配
│       └── app.js                  # 区域、人员、节点、呼吸趋势、心率节律与事件渲染
│
├── server/                         # FastAPI 态势引擎
│   ├── main.py                     # 服务入口：API + 数据管线 + WebSocket 广播
│   ├── config.py                   # 布局加载 + 节点映射 + 数据源配置
│   ├── layout.json                 # 场景布局（区域/节点/隔墙关系）
│   ├── datasource/
│   │   ├── base.py                 # NodeSample 数据结构 + DataSource 抽象
│   │   └── ruview_ws.py            # 真机数据源（订阅 Nano WebSocket）
│   ├── models/                     # 预训练深度学习模型
│   │   ├── csi-embed-v2.safetensors            # 8→64→128 对比编码器权重（HF 发布）
│   │   ├── presence-head.json                  # 存在检测头（辅助置信度，不参与人数判决）
│   │   └── csi-embed-v2.py  # 编码器模型（通道结构对照）
│   └── engine/
│       ├── fusion.py               # 多节点融合引擎（区域级态势聚合）
│       ├── csi_model.py            # 深度学习通道（纯 NumPy 推理 csi-embed-v2 编码器）
│       ├── localization.py         # 定位与人数估计（v5.9.7 z-score 算法）
│       ├── triage.py               # 存活评分引擎（0-100 分 + 救援队列）
│       ├── denoise.py              # 体征去噪（滑动窗口中值）
│       ├── baseline.json           # 空房基线（me 均值/标准差）
│       └── vitals.py               # 体征交叉验证
│
├── nano/
│   └── sensing_bridge.py           # Jetson Nano 桥接器（UDP 5005 → WS 8765，32B Vitals + 48B 特征包）
│
├── tools/
│   ├── ssh_run.py                  # SSH 到 Nano 执行命令
│   └── ...                         # 其他调试工具
│
├── firmware/
│   ├── flash_ruview.ps1            # 一键刷机脚本
│   ├── provision.py                # NVS 配网工具
│   ├── bin/v0.8.8/                 # 感知节点固件 v0.8.8 基线
│   └── ESP32节点部署方案.md          # 节点部署文档
│
├── requirements.txt
├── PROJECT_OVERVIEW.md             # 项目详细说明文档
└── README.md                       # 本文档
```

---

## 五、核心算法

### 5.1 定位与人数估计（`server/engine/localization.py`）

采用 **z-score 校准算法**（v5.9.7），核心思路：

1. **空房基线校准**：房间清空后采集 30 秒 CSI 相位方差（motion_energy），计算每节点的均值与标准差并落盘
2. **z-score 证据**：实时 motion_energy 与基线比较，`z = (me - mean) / std`，经线性斜坡映射为 [0,1] 证据值
3. **区域表决**：每区域 8 帧 5 票表决窗口（2 秒），避免边界抖动翻转
4. **隔墙抑制**：强区吸收相邻弱区的渗透信号
5. **位置质心去重**：相邻区目标质心距离 < 1.25 网格时合并为 1 人
6. **人数封顶**：count ≤ 2 时 reliable=True；>2 时自动标注"精度下降，建议人工复核"

**关键参数**（`localization.py` 顶部）：
```python
Z_MIN = 1.0          # z-score 低于此值证据=0
Z_MAX = 2.5          # z≥2.5 证据=1.0
ON_THR = 0.5         # 区域占用证据阈值
VOTE_TICKS = 8       # 表决窗口（2 秒）
VOTE_NEED = 5        # 需 8 帧中 5 帧达标
DEDUP_DIST = 1.25    # 位置去重距离
CAL_SECONDS = 30     # 基线采集时长
```

### 5.2 存活评分（`server/engine/triage.py`）

对每个有人区域计算 0~100 的"存活指数"：

| 评分因子 | 权重 | 说明 |
|---|---|---|
| 呼吸状态 | 0.40 | <2BPM=危重(10分)，2-4=60，4-8=75，>8=80 |
| 体动特征 | 0.30 | 跌倒冲击=15分，正常=100分 |
| 心率状态 | 0.20 | <35=严重过缓(25分)，35-45=70，正常=100 |
| 在场连续性 | 0.10 | 曾有人后突然消失=30分 |

等级映射：≥75 稳定(绿) / 50-74 关注(黄) / 25-49 紧急(橙) / <25 危重(红)

跌倒事件判定（`server/engine/fusion.py`）：固件 fall 位在正常走动
时也偶发，融合层采用「冲击级 motion>0.35 门控 + 连续 3 帧(0.75s) debounce 确认 + 5 秒
cooldown 冷却」三重防抖，仅真跌倒进入告警与评分，抑制误报刷屏。

### 5.3 深度学习通道（`server/engine/csi_model.py`）

接入 **预训练对比编码器 `csi-embed-v2`**（HuggingFace 发布，
见 `server/models/`），与 5.1 的 z-score 统计管线构成 **双通道架构**：

```
真实硬件数据（4 × ESP32-S3，edge-tier=2 板端计算）
        │
        ├── 32B Vitals Packet ──► z-score 统计管线 ──► 人数/占位/定位（主判据，v5.9.7）
        │
        └── 48B Feature Packet(1Hz) ──► csi-embed-v2 编码器 ──► 128 维嵌入 + 存在概率（辅助判据）
```

| 通道 | 职责 | 数据来源 |
|---|---|---|
| 统计通道（主） | 人数估计、区域占位、人员定位 | 32B Vitals Packet → z-score 证据表决 |
| 深度学习通道（辅） | 128 维特征嵌入、帧间时序相似度、存在概率 | 48B ADR-069 特征包 → 编码器推理 |

**模型特点**
- 架构：8 → 64 → 128 三层对比编码器（Linear + BatchNorm + GELU），可训练参数 **9280** 个
- 训练：InfoNCE 自监督对比学习，held-out 时间三元组测试准确率 **82.3%**
- 推理：**纯 NumPy 前向复现**（不依赖 PyTorch / TensorFlow），单帧耗时 < 0.1ms
- 另发布 4-bit 量化版本（约 8KB），可用于板端部署（本项目当前在 PC 端推理）

**输入契约（数据零伪造）**
输入直接使用固件板端归一化的 8 维特征（`0xC5110003` 48B 包，1Hz），由 Nano 桥接器
原样透传，服务端不做任何生成或外推：

`[存在得分, 运动能量, 呼吸÷30, 心率÷120, 相位方差, 人数÷4, 跌倒, (RSSI+100)/100]`

**presence-head 的诚实使用**
本项目仅将其输出作为**辅助置信度**在大屏展示，**不参与**人数判决与占位判定——
所有计数仍由 z-score 统计管线独立计算，两通道结果互为印证。

**优雅降级**
模型文件或 numpy 缺失时服务照常启动，大屏显示「特征通道: 未启用」，统计通道功能完全不受影响。

---

## 六、固件与协议

### 6.1 固件
- **版本**：感知节点固件 v0.8.8 基线（CSI 采集 + 板端体征计算）
- **平台**：ESP32-S3-DevKitC-1（8MB Flash）
- **板端计算**：edge-tier=2（节点直接输出呼吸/心率/跌倒）
- **组网**：TDM 时分组网（tdm-slot 0-3, tdm-total 4）
- **上行**：UDP 直传 Nano:5005

### 6.2 32B Vitals Packet 格式（小端 `<IBBHIbbHffII`）

| 偏移 | 字段 | 类型 | 说明 |
|---|---|---|---|
| 0 | magic | u32 | 0xC5110002 |
| 4 | node_id | u8 | 节点编号（支持 1-6，本项目部署 4 个） |
| 5 | flags | u8 | bit0=presence, bit1=fall, bit2=motion |
| 6 | breathing_fp | u16 | 呼吸定点值，÷100 = BPM |
| 8 | heart_fp | u32 | 心率定点值，÷10000 = BPM |
| 12 | rssi | i8 | 真实 RSSI |
| 13 | persons | u8 | 人数启发值（slot-capacity，非真实计数） |
| 16 | motion_energy | f32 | CSI 相位方差（运动能量） |
| 20 | presence_score | f32 | 固件在场得分（实测与 motion_energy 同值） |
| 24 | ts_ms | u32 | 设备时间戳 |

> **实测结论**：presence_score 与 motion_energy 字节级相同（固件行为），非 0~1 归一化得分。

### 6.3 48B ADR-069 Feature Packet 格式（小端 `<IBBHq8f`）

| 偏移 | 字段 | 类型 | 说明 |
|---|---|---|---|
| 0 | magic | u32 | 0xC5110003 |
| 4 | node_id | u8 | 节点编号 |
| 5 | reserved | u8 | 保留 |
| 6 | seq | u16 | 包序号 |
| 8 | ts_us | i64 | 设备时间戳（微秒） |
| 16 | features[8] | 8×f32 | 固件板端归一化特征（1Hz） |

8 维特征（固件 `edge_processing.h` 定义，均归一化到 0~1）：
`存在得分 / 运动能量 / 呼吸÷30 / 心率÷120 / 相位方差 / 人数÷4 / 跌倒 / (RSSI+100)/100`

该包是预训练编码器 csi-embed-v2 的标准输入，由桥接器原样透传（不解析为体征字段）。

---

## 七、API 接口

### 7.1 大屏页面
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 返回大屏 HTML 页面 |

### 7.2 REST API
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/state` | 当前融合态势快照（含 `dl` 编码器状态字段） |
| GET | `/api/health` | 健康检查（数据源、节点在线数） |
| POST | `/api/localization/calibrate` | 触发 30 秒空房基线采集 |

### 7.3 WebSocket
| 路径 | 方向 | 频率 | 说明 |
|---|---|---|---|
| `/ws/dashboard` | 服务器→客户端 | 4Hz | 推送完整态势快照 |

---

## 八、部署说明

### 8.1 ESP32 节点刷写
```powershell
cd firmware
.\flash_ruview.ps1 -Port COM7 -NodeId 1 -TdmSlot 0 -TdmTotal 4 -Zone front_left `
    -Ssid "SSID" -Password "PASSWORD" -TargetIp 192.168.58.165
```

### 8.2 Nano 桥接器
桥接器部署在 Jetson Nano（`/home/nano/sensing_bridge.py`），监听 UDP 5005，通过 WebSocket 8765 推送。

### 8.3 空房校准（每次部署后必做）
感知节点固件每次启动需 60 秒空房间环境学习基线：
1. 所有人离开感知范围
2. 同时给所有节点上电
3. 保持房间空旷 60-90 秒
4. 调用 `/api/localization/calibrate` 触发 30 秒基线采集

---

## 九、已知限制（WiFi-CSI 物理特性）

| 场景 | 表现 | 原因 |
|---|---|---|
| 1-2 人活动 | count 准确（reliable=True） | 算法甜区 |
| 3+ 人靠近节点 | count 过检（reliable=False） | CSI 信号全网饱和 |
| 完全静止人体 | 与空房信号难以区分 | CSI 检测的是运动/活动 |
| 呼吸率 <2 BPM 或心率 <35 BPM | 判为危重 | 体征接近停止 |

> 这是 WiFi-CSI 技术固有的物理极限，非算法缺陷。系统对 >2 人场景会自动标注"精度下降，建议人工复核"。

---

## 十、技术决策

| 决策 | 理由 |
|---|---|
| 感知层固件基线与自研分层 | 节点固件负责 CSI 采集与板端体征计算；Nano 边缘桥接与 L3/L4 融合、评分、定位全自研 |
| TDM 时分组网 | 多节点同频采集会互相污染 CSI |
| edge-tier=2 板端计算 | 降低上行带宽，节点直接输出体征 |
| 32B Vitals Packet 为主数据源 | 逐字节对齐协议文档，不猜解未公开格式 |
| 体征数据零伪造 | 全透传真实硬件数据，仅允许 fall 虚检过滤 |
| z-score 校准算法 | 抵消外置/板载天线本底差异，1-2 人场景计数准确 |
| 双通道融合（z-score 主 + DL 辅） | 统计管线可解释、裁决稳定；预训练编码器提供学习到的特征表征，且可独立降级 |
| 纯 NumPy 复现编码器 | 不引入 PyTorch 重型依赖，PC/Nano/树莓派均可运行；单帧推理 <0.1ms |

---

## 十一、能力清单

本项目完整能力清单如下（**数据全程真实，零伪造**）：

| 能力 | 本项目实现 |
|---|---|
| 🫁 呼吸率（bandpass 0.1–0.5Hz + zero-crossing） | ✅ 板端 edge-tier=2 已算，服务端做生理门控 + 8 样本中值 + EMA 平滑 |
| 💓 心率（bandpass 0.8–2.0Hz + zero-crossing） | ✅ 同上（板端算，服务端平滑） |
| 👤 存在检测（trained head + phase-variance fallback） | ✅ DL presence-head + z-score 空房基线（对应 phase-variance fallback） |
| 🧬 CSI embeddings（128 维对比编码器） | ✅ `csi_model.py` 纯 NumPy 推理 csi-embed-v2 |
| 🚶 运动 / 活动（motion-band power + phase acceleration） | ✅ 固件 motion 位 + motion_energy |
| 🤸 **跌倒检测（phase-acceleration + 3-frame debounce + 5s cooldown）** | ✅ 本次补齐：motion>0.35 门控 + 3 帧 debounce + 5s cooldown |
| 🧮 多人计数（adaptive P95 + dedup factor） | ✅ z-score + P90 量化 + 位置质心去重（DEDUP_DIST=1.25 实测定版） |
| 🦴 17-keypoint 姿态估计 | ⛔ 超出救援态势需求范围，未引入 |
| 🌍 世界模型 / 3D 点云 / 105-module 目录 / SNN | ⛔ 不在本项目落地范围，保持系统聚焦救援态势 |

> 说明：呼吸/心率的 bandpass 提取在感知节点固件内部完成，服务端无原始 CSI 相位流，
> 故不做重复提取（架构决策而非遗漏）；姿态/世界模型等超范围能力本项目不引入，避免虚假宣传。

---

*详细说明请参阅 [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md)*
