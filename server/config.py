"""布局与运行配置加载。

布局文件 layout.json 描述：区域（房间）、感知节点、隔墙关系。
比赛演示时按真实场地修改此文件即可，代码无需改动。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Nano 桥接器（sensing_bridge.py）的 WebSocket 地址（真机模式）。
RUVIEW_WS_URL = os.environ.get("RUVIEW_WS_URL", "ws://192.168.58.165:8765")
DATA_SOURCE = "ruview"

# ESP32 固件发送的 node_id 是整数（实际部署 4 节点：1/2/5/6），映射到布局配置的字符串 ID
NODE_ID_MAP = {"1": "n1", "2": "n2", "5": "ext1", "6": "ext2"}

# 数据管线节拍（秒）：与节点 20Hz 原始流不同，引擎按 4Hz 聚合即可满足救援态势需求
TICK_SECONDS = 0.25
HISTORY_LEN = 300  # 大屏保留 5 分钟历史曲线


@dataclass
class Zone:
    id: str
    name: str
    grid: tuple[int, int, int, int]  # 大屏平面图坐标 [x, y, w, h]


@dataclass
class NodeCfg:
    id: str
    zone: str
    name: str
    pos: tuple[float, float] | None = None  # 网格坐标[x,y]（定位算法锚点，缺省取区域中心）


def load_layout(path: Path | None = None) -> tuple[list[Zone], list[NodeCfg], set[frozenset[str]]]:
    """读取布局，返回 (区域列表, 节点列表, 相邻区域集合)。"""
    path = path or BASE_DIR / "layout.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    zones = [Zone(z["id"], z["name"], tuple(z["grid"])) for z in data["zones"]]
    nodes = [NodeCfg(n["id"], n["zone"], n["name"],
                     tuple(n["pos"]) if n.get("pos") else None) for n in data["nodes"]]
    adj: set[frozenset[str]] = set()
    for w in data.get("walls", []):
        a, b = w["between"]
        adj.add(frozenset((a, b)))
    # v5.9.5：4 角区单小房间（2x2 网格）中 CSI 是房间级感知，
    # 对角区同样互相渗透——对 ≤6 区的小房间关闭邻接图（全互邻），
    # 让隔墙抑制与"一人多区"位置去重覆盖对角组合，消除单人双区误判。
    zids = [z.id for z in zones]
    if len(zids) <= 6:
        adj = {frozenset((a, b)) for i, a in enumerate(zids) for b in zids[i + 1:]}
    return zones, nodes, adj
