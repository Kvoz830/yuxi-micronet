﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿﻿"""余息微网 · 边缘服务入口。

启动：
    cd D:\\yuxi-micronet
    pip install -r requirements.txt
    uvicorn server.main:app --host 0.0.0.0 --port 8000

大屏：浏览器打开 http://<本机IP>:8000/
接口：
    GET  /api/state        当前融合态势快照
    GET  /api/health       健康检查（数据源、节点在线数）
    WS   /ws/dashboard     1Hz 推送态势快照
"""
from __future__ import annotations

import asyncio
import os
import time
from collections import deque

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import DATA_SOURCE, HISTORY_LEN, TICK_SECONDS
from .datasource.base import NodeSample
from .datasource.ruview_ws import RuViewSource
from .engine.fusion import FusionEngine
from .engine.localization import LocalizationEngine
from .engine.triage import TriageEngine
from .engine.csi_model import CsiDlEngine

app = FastAPI(title="余息微网 · 边缘态势服务")
DASHBOARD_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard")
app.mount("/css", StaticFiles(directory=os.path.join(DASHBOARD_DIR, "css")), name="dashboard-css")
app.mount("/js", StaticFiles(directory=os.path.join(DASHBOARD_DIR, "js")), name="dashboard-js")

ZONES_CFG, NODES_CFG, ADJACENCY = None, None, None
fusion = FusionEngine([])
localization = LocalizationEngine([], [], set())
triage = TriageEngine()
# 深度学习通道（官方预训练 CSI 编码器）：与统计管线并行，仅作辅助层；
# 模型文件缺失时自动降级，不影响主链路
dl_engine = CsiDlEngine()
alerts: deque = deque(maxlen=50)
node_online: dict[str, bool] = {}
clients: set[WebSocket] = set()
last_snapshot: dict = {}
last_loc: dict = {}
_source = None
# 告警去重：同 (区, 文本) 60 秒内只推一次，防止数据抖动刷屏
_alert_last: dict[tuple, float] = {}
# 节点离线判定：超过 STALE_SECONDS 无新样本即视为离线（node_online 双向更新）
STALE_SECONDS = 10.0
# 可选轻量鉴权：设置环境变量 RUVIEW_API_TOKEN 后，/api/localization/calibrate
# 需携带 X-Admin-Token 头且值一致才放行；未设置时保持向后兼容（脚本直接 POST）。
ADMIN_TOKEN = os.environ.get("RUVIEW_API_TOKEN", "")


def _push_alert(ts: str, zone: str, text: str, color: str) -> None:
    key = (zone, text)
    t = time.time()
    if t - _alert_last.get(key, 0.0) < 60.0:
        return
    _alert_last[key] = t
    alerts.appendleft({"ts": ts, "zone": zone, "text": text, "color": color})


def _make_source():
    src = RuViewSource(NODES_CFG)
    # 桥接器转发的 ADR-069 特征包 → 深度学习编码器
    src.set_features_callback(dl_engine.handle_features)
    return src


def build_snapshot(samples: list[NodeSample] | None = None) -> dict:
    sample_by_node = {s.node_id: s for s in samples or []}

    def node_snapshot(n) -> dict:
        s = sample_by_node.get(n.id) or NodeSample(n.id, n.zone)
        return {
            "id": n.id, "name": n.name, "zone": n.zone,
            "online": node_online.get(n.id, False),
            "presence": s.presence,
            "breathing": round(s.breathing_bpm, 1),
            "heart": round(s.heart_bpm, 1),
            "motion": round(s.motion, 2),
            "confidence": round(s.confidence, 2),
            "rssi": s.rssi,
            "motion_energy": round(s.motion_energy, 2),
            "presence_score": round(s.presence_score, 2),
            "fall_event": s.fall_event,
        }

    loc_persons = last_loc.get("persons", [])
    results = triage.tick(dict(fusion.zones), TICK_SECONDS, loc_persons=loc_persons)
    queue = triage.rescue_queue(results, dict(fusion.zones), loc_persons=loc_persons)
    # zone → person 映射（与 triage 内部口径一致），供告警判定"有人区"
    person_of_zone: dict[str, dict] = {}
    for p in loc_persons:
        for zid in [p["zone"], *p.get("zones", [])]:
            person_of_zone.setdefault(zid, p)
    # 告警：跌倒 / 危急等级 / 人员消失
    now = time.strftime("%H:%M:%S")
    for r in results:
        zf = fusion.zones[r.zone_id]
        zone_occupied = zf.occupied or r.zone_id in person_of_zone
        if zf.fall_just_happened:
            _push_alert(now, r.zone_id, "检测到跌倒冲击", "#ef4444")
        # 体征类告警双重门控：区内有人 + 体征锁有效（全 0 = 固件失锁，不可评"危急"）
        has_vitals = zf.breathing > 0 or zf.heart > 0
        if r.level == "危重" and zone_occupied and has_vitals:
            _push_alert(now, r.zone_id, "；".join(r.reasons) or "存活指数危重", "#ef4444")
        elif r.level == "紧急" and zone_occupied and has_vitals:
            _push_alert(now, r.zone_id, "；".join(r.reasons) or "进入紧急状态", "#f97316")

    # 区域占用/置信度改用 localization 层（fusion 层因固件 presence 位恒 False 已失效）
    zone_has_person = {p["zone"]: True for p in loc_persons}

    return {
        "ts": now,
        "source": DATA_SOURCE,
        "zones": [
            {
                "id": z.id, "name": z.name, "grid": list(z.grid),
                "occupied": z.id in zone_has_person,
                "confidence": round(last_loc.get("zone_probs", {}).get(z.id, 0.0), 2),
                "prob": last_loc.get("zone_probs", {}).get(z.id, 0.0),
                "breathing": round(f.breathing, 1), "heart": round(f.heart, 1),
                "raw_breathing": round(f.raw_breathing, 1), "raw_heart": round(f.raw_heart, 1),
                "motion": round(f.motion, 2), "empty_seconds": int(f.empty_seconds),
                "score": r.score, "level": r.level, "color": r.color,
                "reasons": r.reasons,
                "history": {"breath": list(f.history["breath"])[-30:],
                            "heart": list(f.history["heart"])[-30:]},
            }
            for z, f, r in zip([z for z in ZONES_CFG],
                               [fusion.zones[z.id] for z in ZONES_CFG],
                               [next(r for r in results if r.zone_id == z.id) for z in ZONES_CFG])
        ],
        "nodes": [node_snapshot(n) for n in NODES_CFG],
        "localization": last_loc,
        "dl": dl_engine.snapshot(),
        "alerts": list(alerts)[:12],
        "rescue_queue": queue,
    }


async def pipeline():
    """数据管线：数据源 → 融合 → 评分 → 广播。"""
    import sys
    loop = asyncio.get_event_loop()
    last = loop.time()
    # 用 dict 按 node_id 保留最近 sample，避免 vitals 消息间隙导致数据丢失
    latest: dict[str, NodeSample] = {}

    async def collect(s: NodeSample):
        node_online[s.node_id] = True
        latest[s.node_id] = s  # 按 node_id 覆盖，保留最新值

    try:
        await _source.start(collect)
    except Exception as e:
        print(f"[PIPELINE] 数据源启动失败: {e}", flush=True)
        return

    while True:
        await asyncio.sleep(TICK_SECONDS)
        now = loop.time()
        dt = now - last
        last = now
        # 节点离线淘汰：超过 STALE_SECONDS 无新样本的节点移出 latest，
        # node_online 按"最近 STALE_SECONDS 内有样本"双向更新（可上线也可离线），
        # 避免离线节点的旧样本持续污染融合/定位（旧逻辑 node_online 只增不减）。
        cutoff = time.time() - STALE_SECONDS
        for nid, s in list(latest.items()):
            if s.ts < cutoff:
                del latest[nid]
        for n in NODES_CFG:
            node_online[n.id] = n.id in latest
        # 用当前所有节点的最新 sample 喂给 fusion
        samples = list(latest.values())
        fusion.tick(samples, dt)
        # 定位与人数估计（基于 CSI 证据，不使用 RSSI）
        global last_snapshot, last_loc
        last_loc = localization.tick(samples, dt)
        last_snapshot = build_snapshot(samples)
        dead = set()
        for ws in clients:
            try:
                await ws.send_json(last_snapshot)
            except Exception:
                dead.add(ws)
        clients.difference_update(dead)


@app.on_event("startup")
async def startup():
    global ZONES_CFG, NODES_CFG, ADJACENCY, fusion, localization, _source
    from .config import load_layout
    ZONES_CFG, NODES_CFG, ADJACENCY = load_layout()
    fusion = FusionEngine([z.id for z in ZONES_CFG])
    localization = LocalizationEngine(ZONES_CFG, NODES_CFG, ADJACENCY)
    _source = _make_source()
    asyncio.create_task(pipeline())


@app.get("/")
async def index():
    return FileResponse(os.path.join(DASHBOARD_DIR, "index.html"))


@app.get("/api/state")
async def state():
    return last_snapshot


@app.get("/api/health")
async def health():
    return {"source": DATA_SOURCE, "nodes_online": sum(node_online.values()),
            "nodes_total": len(NODES_CFG), "ok": all(node_online.values())}


@app.post("/api/localization/calibrate")
async def loc_calibrate(x_admin_token: str | None = Header(default=None)):
    """触发 30 秒空房基线采集（调用前请清空房间，期间人员离开感知区）。

    已设置环境变量 RUVIEW_API_TOKEN 时，需在请求头携带 X-Admin-Token
    （值一致才放行）；未设置时任何调用方均可触发（向后兼容）。
    """
    if ADMIN_TOKEN and x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="invalid admin token")
    localization.start_calibration()
    return {"ok": True, "seconds": 30, "note": "空房基线采集中，请保持房间无人 30 秒"}


@app.websocket("/ws/dashboard")
async def ws_dashboard(ws: WebSocket):
    await ws.accept()
    clients.add(ws)
    if last_snapshot:
        await ws.send_json(last_snapshot)
    try:
        while True:
            await ws.receive_text()  # 心跳/忽略
    except WebSocketDisconnect:
        clients.discard(ws)
