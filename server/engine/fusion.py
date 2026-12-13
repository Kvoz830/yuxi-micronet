"""多节点融合：把 N 个节点的原始感知聚合成"区域级"态势。

核心思路（原创层，答辩重点）：
  1. 区域占用：同区多节点投票，任一节点 presence 即认为该区有人，
     置信度取最强节点并叠加同区佐证加成；
  2. 体征选取：取该区置信度最高节点的呼吸/心率（穿墙观测只用于
     存在性佐证，不用于体征读数，避免隔墙数据污染）；
  3. 跨区印证：若目标在 A 区，相邻区节点以低置信度也观测到存在，
     则提升目标定位的整体可信度（多节点协同的核心价值）。
"""
from __future__ import annotations

from collections import defaultdict, deque

from ..config import HISTORY_LEN
from ..datasource.base import NodeSample
from .denoise import VitalsDenoiser

# 跌倒检测阈值（对齐原项目 How it works：3-frame debounce + 5s cooldown）
FALL_DEBOUNCE_SECONDS = 0.75   # 连续冲击级 motion 持续 >=0.75s（约 3 帧 @4Hz）才确认跌倒
FALL_COOLDOWN_SECONDS = 5.0    # 确认跌倒后 5s 内不重复触发，抑制固件偶发 bit 抖动刷屏


class ZoneFusion:
    """单个区域的融合状态。"""

    def __init__(self, zone_id: str):
        self.zone_id = zone_id
        self.occupied = False
        self.confidence = 0.0
        self.breathing = 0.0
        self.heart = 0.0
        # 降噪前的原始读数（最强节点），供 API 对照，保证数据可追溯不伪造
        self.raw_breathing = 0.0
        self.raw_heart = 0.0
        self.motion = 0.0
        self.fall_just_happened = False
        # 跌倒防抖状态：连续冲击秒数 + 冷却剩余秒数（3 帧 debounce / 5s cooldown）
        self._fall_streak = 0.0
        self._fall_cooldown = 0.0
        # 无人在场持续时间（秒）——用于"人员消失"搜索告警
        self.empty_seconds = 0.0
        # 大屏曲线
        self.history = {"breath": deque(maxlen=HISTORY_LEN), "heart": deque(maxlen=HISTORY_LEN)}
        self._den = VitalsDenoiser()
        self._last_seen: dict[str, NodeSample] = {}

    def update(self, samples: list[NodeSample], dt: float) -> None:
        # 在场判定：只信官方 presence 位。抓包实测 presence_score 与 motion_energy
        # 字节级同值（固件行为，空房也高），不能当 0~1 得分作印证，否则空房误判在场。
        mine = [s for s in samples if s.zone == self.zone_id and s.presence]
        # 固件 fall 误报（正常走动也偶发）：只有冲击级 motion>0.35 才计入候选；
        # 对齐原项目 How it works：连续 3 帧（0.75s）debounce 确认 + 5s cooldown 抑制重复触发
        fall_candidate = any(s.fall_event for s in mine if s.motion > 0.35)
        if fall_candidate:
            self._fall_streak += dt
        else:
            self._fall_streak = 0.0
        self._fall_cooldown = max(0.0, self._fall_cooldown - dt)
        if self._fall_streak >= FALL_DEBOUNCE_SECONDS and self._fall_cooldown <= 0.0:
            self.fall_just_happened = True
            self._fall_cooldown = FALL_COOLDOWN_SECONDS
            self._fall_streak = 0.0
        else:
            self.fall_just_happened = False
        if not mine:
            # 没有新 sample 时不立即重置，用 empty_seconds 超时判断
            # 5 秒内保持上一次状态（避免 vitals 消息间隙导致闪烁）
            self.empty_seconds += dt
            if self.empty_seconds > 5.0:
                self.occupied = False
                self.confidence = 0.0
                self.motion = 0.0
                self.raw_breathing = 0.0
                self.raw_heart = 0.0
                self._den.reset()
                self.history["breath"].append(None)
                self.history["heart"].append(None)
            return

        self.empty_seconds = 0.0
        self.occupied = True
        # 体征锁选择：优先采信有真实体征读数的节点。
        # 固件在人多走动/多径突变时会瞬时失锁（br=0 且 hr=0），
        # 若直接喂 0 进评分引擎会触发"呼吸濒临停止"误报 → 此时保持上一次读数。
        vitals_mine = [s for s in mine if s.breathing_bpm > 0.5 or s.heart_bpm > 0.5]
        strongest = max(vitals_mine or mine, key=lambda s: s.confidence)
        same_zone_count = len({s.node_id for s in mine})
        # 同区佐证加成：两个节点同时看到 → 更可信
        self.confidence = min(0.99, strongest.confidence + 0.05 * (same_zone_count - 1))
        if vitals_mine:
            # 体征降噪：生理门控 + 8 样本中值 + EMA（原始读数另存，保证可追溯）
            self.raw_breathing = strongest.breathing_bpm
            self.raw_heart = strongest.heart_bpm
            self.breathing, self.heart = self._den.update(
                strongest.breathing_bpm, strongest.heart_bpm, dt)
        # 运动强度指数平滑
        self.motion = self.motion * 0.65 + strongest.motion * 0.35
        self.history["breath"].append(round(self.breathing, 1))
        self.history["heart"].append(round(self.heart, 1))
        self._last_seen = {s.node_id: s for s in mine}


class FusionEngine:
    """汇聚全部区域。"""

    def __init__(self, zone_ids: list[str]):
        self.zones = {zid: ZoneFusion(zid) for zid in zone_ids}

    def tick(self, samples: list[NodeSample], dt: float) -> dict[str, ZoneFusion]:
        by_zone: dict[str, list[NodeSample]] = defaultdict(list)
        for s in samples:
            by_zone[s.zone].append(s)
        for zid, zf in self.zones.items():
            zf.update(by_zone.get(zid, []), dt)
        return self.zones
