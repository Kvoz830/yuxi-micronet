"""数据源抽象：无论模拟源还是真机源，都产出统一的 NodeSample。

NodeSample 对齐感知节点固件的输出粒度：
每个节点给出其感知到的"主导目标"的存在性、呼吸率、心率、运动强度。
"""
from __future__ import annotations

import abc
import time
from dataclasses import dataclass, field


@dataclass
class NodeSample:
    node_id: str
    zone: str                 # 节点所在区域（来自布局配置）
    ts: float = field(default_factory=time.time)
    presence: bool = False    # 是否感知到人
    breathing_bpm: float = 0.0
    heart_bpm: float = 0.0
    motion: float = 0.0       # 0~1 运动强度
    confidence: float = 0.0   # 0~1 节点对该目标的感知置信度（受穿墙衰减影响）
    rssi: int = -60
    fall_event: bool = False  # 本周期检测到跌倒冲击（由运动突变+体征突变推断）
    # ── v0.8.8 固件真实输出（定位/人数估计算法使用，全部透传不伪造）──
    persons: int = 0          # 固件人数启发值（官方：slot-capacity，非真实计数，仅弱佐证）
    presence_score: float = 0.0  # 固件 60s 环境自适应校准后的在场得分 0~1（官方 f32 原值）
    motion_energy: float = 0.0   # CSI 相位方差 f32 原值（运动能量），定位证据之一


class DataSource(abc.ABC):
    """数据源接口：start 后持续把 NodeSample 推给回调。"""

    @abc.abstractmethod
    async def start(self, on_sample) -> None: ...

    @abc.abstractmethod
    async def stop(self) -> None: ...
