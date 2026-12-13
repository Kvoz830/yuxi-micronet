"""存活态势评分引擎（项目原创核心）。

对每个有人区域计算 0~100 的"存活指数"，并生成救援优先级队列。
评分因子（加权规则模型，可插拔替换为 ML 模型）：
  呼吸状态 0.40 —— 最强生存信号
  体动特征 0.30 —— 跌倒后长时间不动是高危信号
  心率状态 0.20
  在场连续性 0.10 —— 曾有人后突然消失，提示需要搜索（如被掩埋、移位）

等级映射：>=75 稳定 / 50-74 关注 / 25-49 紧急 / <25 危重
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .fusion import ZoneFusion
from .vitals import arbitrate, validate

LEVELS = [
    (75, "稳定", "#10b981"),
    (50, "关注", "#f59e0b"),
    (25, "紧急", "#f97316"),
    (0,  "危重", "#ef4444"),
]


@dataclass
class TriageResult:
    zone_id: str
    score: float = 100.0
    level: str = "稳定"
    color: str = "#10b981"
    reasons: list[str] = field(default_factory=list)


class TriageEngine:
    def __init__(self):
        self._score: dict[str, float] = {}

    def tick(self, zones: dict[str, ZoneFusion], dt: float,
             loc_persons: list[dict] | None = None) -> list[TriageResult]:
        """zones: 融合区状态。loc_persons: localization 输出的 persons（含
        "zones" 合并区信息），用于把"同一人被多个区同时观测"的多路读数
        交给多节点体征一致性仲裁；未提供时回退单区读数。"""
        # zone → 观测到它的 person（同一人跨多区时共享读数做仲裁）
        person_of_zone: dict[str, dict] = {}
        for p in (loc_persons or []):
            for zid in [p["zone"], *p.get("zones", [])]:
                person_of_zone.setdefault(zid, p)

        results: list[TriageResult] = []
        for zid, zf in zones.items():
            # 占用判定与大屏一致：fusion 的 presence 位真机恒 False 已失效，
            # 以 localization persons（含合并区）为主判据，zf.occupied 作兜底
            if not (zf.occupied or zid in person_of_zone):
                results.append(TriageResult(zone_id=zid, score=100.0, level="稳定", color=LEVELS[0][2]))
                continue

            # --- 多节点体征一致性仲裁：同一目标的多路观测 → 仲裁读数 + 真实一致节点数 ---
            readings: list[dict] = []
            person = person_of_zone.get(zid)
            if person:
                seen: set[str] = set()
                for pz in [person["zone"], *person.get("zones", [])]:
                    if pz in seen:
                        continue
                    seen.add(pz)
                    zf2 = zones.get(pz)
                    if zf2 is not None:
                        readings.append({"br": zf2.breathing, "hr": zf2.heart,
                                         "conf": zf2.confidence,
                                         "cross_wall": pz != person["zone"]})
            if not readings:  # 定位未输出对应 person：回退本区单路读数
                readings = [{"br": zf.breathing, "hr": zf.heart,
                             "conf": zf.confidence, "cross_wall": False}]
            arb = arbitrate(readings)

            v = validate(arb["br"], arb["hr"], cross_nodes=max(1, arb["agree_nodes"]))
            # 可信度以仲裁为准（含一致性印证/矛盾降级/失锁信息），
            # 替换旧的"occupied 二值近似"（cross_nodes=2 if occupied else 1）
            v["trust"] = arb["trust"]
            v["issues"] = list(dict.fromkeys(arb["issues"] + v["issues"]))

            # 体征失锁（呼吸/心率任一方为 0 = 固件无有效读数）：
            # 一律按满分跳过生理评分，避免"8 秒窗口归零"被误判为
            # 呼吸濒停/心率过低而触发假危重告警（详见 vitals.validate）。
            vitals_valid = arb["br"] > 0 and arb["hr"] > 0

            breath_s = 100.0
            # 节点固件未校准时输出呼吸 2-8 BPM 虚检值
            # 只有呼吸<2（几乎不可能活人）才判濒临停止
            if vitals_valid and arb["br"] < 2:
                breath_s = 10.0
                v["issues"].append("呼吸濒临停止")
            elif vitals_valid and arb["br"] < 4:
                breath_s = 60.0
            elif vitals_valid and arb["br"] < 8:
                breath_s = 75.0
            elif vitals_valid and arb["br"] > 28:
                breath_s = 70.0
            elif vitals_valid and arb["br"] > 24:
                breath_s = 80.0

            motion_s = 100.0
            # 只有跌倒才判定高危，去掉"无体动"降分（固件 motion 检测不可靠）
            if zf.fall_just_happened:
                motion_s = 15.0

            heart_s = 100.0
            # 心率<35 才判严重过缓（考虑节点固件设计下限 40 BPM）
            if vitals_valid and (arb["hr"] > 125 or (0 < arb["hr"] < 35)):
                heart_s = 25.0
            elif vitals_valid and arb["hr"] < 45:
                heart_s = 70.0
            elif vitals_valid and arb["hr"] > 110:
                heart_s = 65.0

            presence_s = 100.0
            # 旧"曾有人后突然消失 → 30 分"降分分支不可达（无人区已在
            # 前面 continue 返回），已删除；权重结构保持 0.10 × 100 不变。

            score = (0.40 * breath_s + 0.30 * motion_s +
                     0.20 * heart_s + 0.10 * presence_s)
            # 体征可信度加权：低可信时向中性回调，避免误报
            score = score * v["trust"] + 60.0 * (1 - v["trust"])
            self._score[zid] = score

            level, color = next((lv, c) for th, lv, c in LEVELS if score >= th)
            reasons = list(dict.fromkeys(v["issues"]))  # 去重保序
            if zf.fall_just_happened:
                reasons.insert(0, "检测到跌倒冲击")
            results.append(TriageResult(zid, round(score, 1), level, color, reasons))
        return results

    def rescue_queue(self, results: list[TriageResult], zones: dict[str, ZoneFusion],
                     loc_persons: list[dict] | None = None) -> list[dict]:
        """救援优先级：分数最低（最危急）优先；占用判定与 tick 一致
        （localization persons 为主，zf.occupied 兜底）。"""
        person_of_zone: dict[str, dict] = {}
        for p in (loc_persons or []):
            for zid in [p["zone"], *p.get("zones", [])]:
                person_of_zone.setdefault(zid, p)
        queue = [
            {"zone": r.zone_id, "score": r.score, "level": r.level,
             "color": r.color, "reason": "；".join(r.reasons) or "体征平稳"}
            for r in results
            if zones[r.zone_id].occupied or r.zone_id in person_of_zone
        ]
        queue.sort(key=lambda x: x["score"])
        return queue
