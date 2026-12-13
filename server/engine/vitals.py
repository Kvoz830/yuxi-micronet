"""生命体征交叉验证：多节点读数一致性检查 + 异常识别。

穿墙场景的痛点：隔墙节点也能"看到"人，但读数质量差。
若同区多节点读数互相矛盾，说明观测受到多径污染，
此时降低该区体征可信度（大屏上以置信度体现），而不是给出错误数字。
"""
from __future__ import annotations

BREATH_NORMAL = (10.0, 24.0)   # 成人静息呼吸参考区间（次/分）
HEART_NORMAL = (50.0, 110.0)   # 成人静息心率参考区间（次/分）


def validate(breathing: float, heart: float, cross_nodes: int) -> dict:
    """返回 {status, issues, trust}。

    status: normal | warn | critical | invalid
    trust : 0~1，体征数字的可信度（供大屏展示与评分加权）
    """
    issues: list[str] = []
    status = "normal"

    # 体征失锁：固件在无目标/信号弱时输出 0（可能持续到 8 秒窗口归零），
    # 不代表生理性过缓/骤停，一律视为"读数无效"而非危重，避免假危重告警。
    if breathing <= 0 or heart <= 0:
        issues.append("体征失锁（读数无效）")
        trust = min(0.95, 0.55 + 0.2 * max(0, cross_nodes - 1))
        return {"status": "invalid", "issues": issues, "trust": round(trust, 2)}

    if breathing < BREATH_NORMAL[0] - 4:      # <6 次/分：呼吸抑制，极危
        issues.append("呼吸严重过缓")
        status = "critical"
    elif breathing > BREATH_NORMAL[1] + 6:    # >30 次/分：呼吸窘迫
        issues.append("呼吸急促")
        status = "critical" if breathing > 32 else "warn"

    if heart > HEART_NORMAL[1] + 20:          # >130：可能应激/失血
        issues.append("心率异常升高")
        status = "critical" if status != "critical" else status
    elif heart < HEART_NORMAL[0] - 10:
        issues.append("心率过低")
        status = "critical"

    # 交叉验证：单节点观测的体征可信度打折
    trust = min(0.95, 0.55 + 0.2 * max(0, cross_nodes - 1))
    return {"status": status, "issues": issues, "trust": round(trust, 2)}


def arbitrate(readings: list[dict]) -> dict:
    """多节点体征一致性仲裁：同一目标的多路观测 → 仲裁读数 + 真实一致节点数。

    readings: [{"br": float, "hr": float, "conf": float, "cross_wall": bool}, ...]
      由 localization 位置质心去重的 persons["zones"] 提供（同一人被相邻区同时
      观测到）；主区读数与隔墙区读数一并仲裁。

    规则：
      - 无效读数（br<=0.5，固件失锁）不参与；
      - 以最高置信度读数为锚，呼吸 ±25%、心率 ±15% 内视为一致；
      - 一致读数按置信度加权平均作为最终读数；
      - 矛盾的隔墙读数降级为存在性佐证（不进入读数）；
      - 全部矛盾（各说各话）→ trust 压到 0.4 以下，宁缺毋假。

    返回 {"br", "hr", "trust", "agree_nodes", "issues"}。
    """
    valid = [r for r in readings if float(r.get("br", 0.0) or 0.0) > 0.5]
    if not valid:
        # 文案与 validate 的失锁 issue 一致，便于 triage 合并去重
        return {"br": 0.0, "hr": 0.0, "trust": 0.0, "agree_nodes": 0,
                "issues": ["体征失锁（读数无效）"]}
    if len(valid) == 1:
        r = valid[0]
        return {"br": round(float(r["br"]), 1), "hr": round(float(r["hr"]), 1),
                "trust": 0.55, "agree_nodes": 1, "issues": []}

    anchor = max(valid, key=lambda r: float(r.get("conf", 0.0) or 0.0))
    abr = max(float(anchor["br"]), 1e-6)
    ahr = max(float(anchor["hr"]), 1e-6)
    agree = [r for r in valid
             if abs(float(r["br"]) - float(anchor["br"])) / abr < 0.25
             and abs(float(r["hr"]) - float(anchor["hr"])) / ahr < 0.15]
    trust = min(0.95, 0.55 + 0.2 * (len(agree) - 1))
    issues: list[str] = []
    if len(agree) < len(valid):
        issues.append("多节点读数不一致，隔墙污染读数已降级为存在性佐证")
        if len(agree) <= 1:
            trust = min(trust, 0.4)  # 各说各话：可信度压到 0.4 以下
    wsum = sum(max(float(r.get("conf", 0.0) or 0.0), 0.0) for r in agree) or 1.0
    br = sum(float(r["br"]) * max(float(r.get("conf", 0.0) or 0.0), 0.0)
             for r in agree) / wsum
    hr = sum(float(r["hr"]) * max(float(r.get("conf", 0.0) or 0.0), 0.0)
             for r in agree) / wsum
    return {"br": round(br, 1), "hr": round(hr, 1), "trust": round(trust, 2),
            "agree_nodes": len(agree), "issues": issues}
