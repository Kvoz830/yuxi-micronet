"""真机数据源：订阅 Nano 桥接器的 WebSocket 流。

Nano 桥接器 (sensing_bridge.py) 在 ws://192.168.58.165:8765 上推送三类消息：
  1. "vitals"  — 单节点实时报文（每次收到 UDP 包即推送）
  2. "feature" — 官方 ADR-069 特征向量包（48B/0xC5110003，1Hz，8 维归一化
                  CSI 特征），转发给深度学习编码器 csi-embed-v2
  3. "node_status" — 全量节点状态（每 5 秒一次，含在线/离线）

字段映射对照 Nano 桥接器（sensing_bridge.py，v0.8.8 官方 32B Vitals Packet）输出：
  node_id: int(1/2/5/6，实际部署 4 节点) → 映射到布局配置 "n1"/"n2"/"ext1"/"ext2"
  presence/fall/motion: bool（官方 flags 位）
  persons: 固件人数启发值（官方文档：slot-capacity 启发式，非真实计数，仅弱佐证）
  breathing_bpm/heart_rate_bpm: float（官方定点缩放后的原值）
  presence_score: float（抓包实测：固件填的与 motion_energy 同值，非 0~1 归一化得分）
  motion_energy: float（CSI 相位方差）
  rssi: i8 有符号
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

import websockets

from ..config import NODE_ID_MAP, RUVIEW_WS_URL, NodeCfg
from .base import DataSource, NodeSample

log = logging.getLogger("ruview_ws")


class RuViewSource(DataSource):
    def __init__(self, nodes: list[NodeCfg], url: str = RUVIEW_WS_URL):
        self._nodes = {n.id: n for n in nodes}
        self._url = url
        self._task: asyncio.Task | None = None
        self._on_sample = None
        self._on_features = None  # 深度学习特征包回调（可选）

    def set_features_callback(self, cb) -> None:
        """注册特征包回调：cb(node_id: str, features: list[float])。"""
        self._on_features = cb

    def _resolve_node(self, raw_id) -> NodeCfg | None:
        """把桥接器的 node_id（int 或 str）映射到布局配置的 NodeCfg。"""
        key = str(raw_id)
        mapped = NODE_ID_MAP.get(key, key)
        return self._nodes.get(mapped)

    def _parse(self, msg: dict, node: NodeCfg) -> NodeSample | None:
        """解析单条 vitals 报文（sensing_bridge v3，32B 官方 Vitals Packet）。"""
        presence = bool(msg.get("presence", False))
        fall = bool(msg.get("fall", False))
        motion_flag = bool(msg.get("motion", False))
        breathing = float(msg.get("breathing_bpm", 0.0) or 0.0)
        heart = float(msg.get("heart_rate_bpm", 0.0) or 0.0)
        rssi = int(msg.get("rssi", -60))
        persons = int(msg.get("persons", 0) or 0)

        # 官方真实字段：presence_score（固件 60s 环境自适应校准后的在场得分 0~1）
        presence_score = min(float(msg.get("presence_score", 0.0) or 0.0), 1.0)
        motion_energy = float(msg.get("motion_energy", 0.0) or 0.0)

        # 节点置信度直接取真实 presence_score（桥接器只透传官方字段，不编造置信度）
        confidence = presence_score

        # 运动强度：固件 motion 位为主，能量为辅
        motion = 0.6 if motion_flag else (min(motion_energy / 10.0, 0.5) if motion_energy > 0 else 0.0)

        # 在场判定：只信官方 presence 位。
        # 抓包实测（2026-11-23）：32B Vitals 包 @20 presence_score 与 @16 motion_energy
        # 字节级相同（固件填的同值，空房也 ~8），并非 0~1 归一化得分；
        # 用它做 ≥0.5 次级印证会把空房误判为在场，故不做任何推断翻转。

        return NodeSample(
            node_id=node.id,
            zone=node.zone,
            presence=presence,
            breathing_bpm=breathing,
            heart_bpm=heart,
            motion=motion,
            confidence=confidence,
            rssi=rssi,
            fall_event=fall,
            persons=persons,
            presence_score=min(presence_score, 1.0),
            motion_energy=motion_energy,
        )

    async def _pump(self):
        backoff = 2
        while True:
            try:
                async with websockets.connect(self._url, ping_interval=None) as ws:
                    log.info("已连接 Nano 桥接器: %s", self._url)
                    backoff = 2
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue

                        msg_type = msg.get("type", "")

                        if msg_type == "vitals":
                            # 单节点实时报文
                            node = self._resolve_node(msg.get("node_id"))
                            if node:
                                sample = self._parse(msg, node)
                                if sample:
                                    await self._on_sample(sample)

                        elif msg_type == "feature":
                            # ADR-069 特征向量包 → 深度学习编码器（同步回调，<0.1ms）
                            if self._on_features:
                                node = self._resolve_node(msg.get("node_id"))
                                features = msg.get("features")
                                if node and isinstance(features, list) and len(features) == 8:
                                    self._on_features(node.id, features)

                        elif msg_type == "node_status":
                            # 全量状态：用于初始上线 / 补漏
                            # 新桥接器 nodes 是 dict {node_id: {...}}，旧版是 list
                            raw_nodes = msg.get("nodes", {})
                            if isinstance(raw_nodes, dict):
                                ns_iter = raw_nodes.values()
                            else:
                                ns_iter = raw_nodes
                            for ns in ns_iter:
                                node = self._resolve_node(ns.get("node_id"))
                                if node and ns.get("online"):
                                    ps = min(float(ns.get("presence_score", 0.0) or 0.0), 1.0)
                                    br = float(ns.get("breathing_bpm", 0.0) or 0.0)
                                    hr = float(ns.get("heart_rate_bpm", 0.0) or 0.0)
                                    persons = int(ns.get("persons", 0) or 0)
                                    pres = bool(ns.get("presence", False))
                                    sample = NodeSample(
                                        node_id=node.id,
                                        zone=node.zone,
                                        presence=pres,
                                        breathing_bpm=br,
                                        heart_bpm=hr,
                                        motion=0.6 if ns.get("motion") else 0.0,
                                        confidence=ps,
                                        rssi=ns.get("rssi", -60),
                                        fall_event=ns.get("fall", False),
                                        persons=persons,
                                        presence_score=ps,
                                        motion_energy=float(ns.get("motion_energy", 0.0) or 0.0),
                                    )
                                    await self._on_sample(sample)

            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("Nano 桥接器连接断开：%s，%ss 后重连", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def start(self, on_sample) -> None:
        self._on_sample = on_sample
        self._task = asyncio.create_task(self._pump())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
