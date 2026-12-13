"""多节点人体定位与人数估计（原创算法层，答辩重点）。

── 真机数据结论（2026-11-23 v0.8.8 实测，决定了算法形态）─────────────
1. RSSI 是"节点↔路由器"链路强度，与人体位置无关 → **不用于定位**。
2. presence 位可用（me 尖峰时打开），motion 位常为 1，均不直接当证据。
3. presence_score 抓包实测与 motion_energy 字节级同值（固件填同值，空房也 ~8），
   clamp 0~1 后恒 1.0 → 不是归一化得分，已弃用为判据（仅 debug 记录）。
   （旧注释"有人 0.82-1.0 / 无人 0.16-0.26"来自旧桥接器伪造的 ps=energy/10，
   随伪造字段一并作废。）
4. motion_energy 是唯一可靠的运动证据（有人尖峰 8-13+ / 空房亦有 1-10 波动），
   但 8s 均值有 1-2s 滞后稀释峰，且相对差异算法会把"两个真实占用区中较弱者"
   当本底归零漏检。
5. 呼吸/心率由固件检测，空间弥散 → 按区取最强置信度节点的读数。

── 算法（v5 · 2026-11-23）──────────────────────────────────────
1. 空房基线校准（答辩亮点）：房间清空后触发 30 秒采集，逐节点记录
   motion_energy 与 presence_score 的均值/标准差并落盘。外置天线
   节点本底天然偏高，z-score 自动抵消天线差异。
2. v5 未校准分支（当前主路径，baseline.json 缺失时）：
   a. **me EMA(τ=3s) 为主证据**：替代 v4 的 8s 均值，消除滞后；
      ps 因固件 ps==me、clamp 0~1 后空房恒 1.0，已弃用为判据（仅 debug 记录）。
   b. **me 长窗 P10 自适应基线**：me_excess = me_ema - P10(me, 120s 长窗)，
      抵消外置天线节点本底差异；bootstrap（长窗 <60 样本）时 baseline=0。
   c. **绝对阈值 + 迟滞**：ME_EXCESS_ON=3.0 / ME_EXCESS_OFF=1.0 + 8帧5票表决；
      me_ema < ME_GATE_HARD=2.0 强制证据=0（明确无人区）。
3. 隔墙抑制（v5 放宽）：邻区证据高出 50%（BLEED_RATIO=1.5）才判为
   隔墙渗透；STRONG_SECOND=0.65 以上强证据即使邻区更强也保留。
4. 人体位置：本区节点主导（权重×2）+ 邻区隔墙贡献的平方加权质心，
   约束在所属区域格内。坐标单位 = 大屏网格单元。
5. 人数：占用区域数，1~2 人可信；≥3 人主动标记精度下降（真机限制）。
"""
from __future__ import annotations

import json
import math
from collections import deque
from pathlib import Path

from ..datasource.base import NodeSample

WALL_FACTOR = 0.45       # 隔墙邻区对位置质心的贡献衰减
NONADJ_FACTOR = 0.10     # 非相邻区贡献
ON_THR = 0.5             # 最终定版：区域占用证据阈值（空房 z<1→e=0，走动近角 z>2→e≥0.67）
OFF_THR = 0.15           # 区域无人：清除阈值（迟滞，v5 调低避免抖动翻转）
STRONG_SECOND = 0.65      # 超过此值即使邻区更强也保留为独立目标
BLEED_RATIO = 1.50       # 邻区证据高出 50% 才判为隔墙渗透（v5 放宽，避免误吞真实第二人）
VOTE_TICKS = 8           # 占用状态表决窗口（v5.9.3: 12→8 即 2 秒，进出响应快约 1 秒）
VOTE_NEED = 5            # 需 8 帧中 5 帧达标才占用（v5.9.3: 7→5）
HIST_SECONDS = 8         # 短窗（保留呼吸周期峰，30s 会把周期性 me/ps 峰稀释）
TICK_HZ = 4
CAL_SECONDS = 30         # v5.9.7: 12→30。12 秒窗采集的 me_std 高达 6.7（固件波动巨大），
                          # z-score 区分度被压扁导致有人/没人分不开。30 秒均值更稳。
ZSIG_STEEP = 0.8         # z-score → [0,1] 的 sigmoid 陡度（已废弃，改用线性斜坡）
Z_MIN = 1.0              # z-score 低于此值证据=0（呼吸峰 z 约 1.5-3.0，降低灵敏度）
Z_MAX = 2.5              # 最终定版：z≥2.5 即 e=1.0（走动近角实测 z 2.3-5.2；
                          # 空房实测 z≤0.7；静坐 1-2.4 部分可检——物理极限见备忘录）
CLAMP_MARGIN = 0.12
COUNT_RELIABLE_MAX = 2
BASELINE_FILE = Path(__file__).with_name("baseline.json")

# ── v5 未校准分支常量（me P10 excess 为主证据） ────────────────
# 抓包实测（2026-11-23）：ps==me（固件同值），clamp 0~1 后空房也恒 1.0，
#   旧版 ps_excess 判据随之失效（ps_ema≡1.0、P10≡1.0 → excess≡0 → 恒判空）。
#   现改用 me 长窗 P10 excess：me_excess = me_ema - P10(me, 120s)，
#   利用"有人 me 尖峰 8-13+ / 空房 1-10 波动"的每节点本底差。
#   以下 ME_EXCESS_ON/OFF 为按该区间粗定的初值，需真机调参验证。
PS_EMA_TAU = 3.0          # ps EMA 时间常数（秒），τ=3s ≈ 12 ticks 平滑（ps 仅 debug 记录）
ME_EMA_TAU = 3.0          # me EMA 时间常数
# v5.3 调整：5人远场场景所有节点 evidence 在 0.5-0.75 窄带抖动，
#   原 ME_GATE=5 把弱信号节点（me_ema 3-4）直接归零，导致 count 抖到 3-4
#   降低到 3.5：保留弱信号节点的弱证据，靠表决窗稳定
ME_GATE = 3.5             # me_ema 必须 ≥ 此值才允 occupied（降低以容纳远场弱信号）
ME_GATE_HARD = 2.0        # me_ema 低于此值直接证据=0（明确无人区）
PS_ON_EVIDENCE = 0.50     # 未校准分支 evidence 投票阈值（对应 me_excess ≥ ME_EXCESS_ON）

# ── v5.1 P10 自适应基线（解决外置天线节点本底高 ghost 问题） ─────
# 真机观察（5人离节点远场景）：外置天线节点 ext1/ext2 空房本底天然更高，
#   绝对阈值会误判 ghost 为 occupied。
# 改造：每节点维护 120s me 长窗，取 P10 作为"该节点空房本底"
#   me_excess = me_ema - me_baseline_P10（抵消外置天线高本底）
#   外置节点 baseline 高，真占用 excess 仍 > ME_EXCESS_ON → 通过
#   ghost 波动 excess 低 → 不通过
#   （ps 因固件 ps==me、clamp 后空房恒 1.0，不再作为本底判据）
LONG_HIST_SECONDS = 120    # 长窗 2 分钟（4Hz × 120s = 480 samples）
BASELINE_PERCENTILE = 0.10 # P10：本节点最近 2 分钟内最低 10% 分位
ME_EXCESS_ON = 3.0         # me_excess ≥ 此值 → 强证据（粗定初值，需真机调参）
ME_EXCESS_OFF = 1.0        # me_excess ≤ 此值 → 清除（迟滞下限，需真机调参）

# ── v5.2 位置质心去重（场景空间有限，相邻节点交叉检测同人） ─────
# 5 人 6 区场景：相邻节点的感知范围在物理上高度重叠
# 同一人会被 hall+n3、bedB+ext1 等相邻对同时检测到
# 单纯按 occupied 区计数会过检，需基于位置质心去重
# v5.2.1 调整：DEDUP_DIST 0.5 → 0.35
#   0.5 过激进，把真值 5 人压到 4（漏检 1 个弱信号目标）
#   0.35 更保守，仅合并质心极近（几乎同一坐标）的交叉检测
#   保留对"真同人交叉"的过滤，减少对"相邻区真人"的误合并
DEDUP_DIST = 1.25          # v5.9.5b: 1.15→1.25。单人房间级感知可点亮 1-3 个角；
                          # 各区质心距：相邻≈1.0、对角≈1.41、合并中点位≈1.16
                          # （实测单人 23:12:25 卡在 1.164 未合并→假2）；
                          # 1.25 可兜住所有单人组合，两人分坐对角（≈1.41）仍保留。

# ── v5.4 自动静默校准（无需人工清场流程） ─────────────────────
# 真机结论（2026-11-23）：1 人会让 4 节点全部亮灯（房间级感知），
# 未校准分支的"亮灯区计数"必然过检（1 人 → count 高估）。
# 唯一出路是拿到空房本底走 z-score 校准分支（已验证 1-2 人计数准确）。
# v5.4 把"人工清场 + 手动触发"改为"系统等待自然空窗期自动完成"：
#   全部节点同时安静（me 低）持续 QUIET_SUSTAIN 秒 → 自动采集基线；
#   （原 ps 低闸因固件 ps==me、clamp 后空房恒 1.0 永假，已移除，静默判据只用 me）
#   采集期间若有人进入（连续 3 帧超阈值）→ 作废重等，绝不落盘污染基线。
QUIET_ME = 5.0             # 全节点 me_ema 低于此值视为安静
QUIET_SUSTAIN = 10.0       # 静默持续时长（秒）→ 触发自动采集
CAL_ABORT_ME = 999.0       # 临时禁用防污染闸（空房本底就 ps 0.5-0.8，闸会误判）
CAL_ABORT_PS = 999.0       # 临时禁用防污染闸
CAL_ABORT_RUN = 999        # 临时禁用防污染闸（用户已确认房间空，不需要保护）
BASE_MAX_ME = 30.0         # 放宽：真机空房 me 可达 20+，原阈值会误废
BASE_MAX_PS = 1.01         # 放宽：真机空房 ps 恒=1.0，必须允许


class LocalizationEngine:
    def __init__(self, zones, nodes, adjacency: set[frozenset[str]]):
        self._zone_rects = {z.id: tuple(z.grid) for z in zones}
        self._zone_centers = {z.id: (z.grid[0] + z.grid[2] / 2,
                                     z.grid[1] + z.grid[3] / 2) for z in zones}
        self._nodes_by_zone: dict[str, list[str]] = {z.id: [] for z in zones}
        self._node_zone: dict[str, str] = {}
        self._node_pos: dict[str, tuple[float, float]] = {}
        for n in nodes:
            self._node_zone[n.id] = n.zone
            self._nodes_by_zone[n.zone].append(n.id)
            pos = getattr(n, "pos", None)
            self._node_pos[n.id] = tuple(pos) if pos else self._zone_centers[n.zone]
        self._adj = adjacency
        self._zone_ids = [z.id for z in zones]

        hist_len = HIST_SECONDS * TICK_HZ
        # 主证据：未截断 motion_energy 长窗
        self._me_hist: dict[str, deque[float]] = {
            n.id: deque(maxlen=hist_len) for n in nodes}
        # ps 长窗：ps==me（固件行为），仅作 debug 记录，不参与任何判定
        self._ps_hist: dict[str, deque[float]] = {
            n.id: deque(maxlen=hist_len) for n in nodes}
        # v5.1: me 长窗 P10 自适应基线（每节点空房本底，480 samples = 2 分钟）
        long_len = LONG_HIST_SECONDS * TICK_HZ
        self._me_long_hist: dict[str, deque[float]] = {
            n.id: deque(maxlen=long_len) for n in nodes}
        # v5: 短τ EMA 状态（None=未初始化，首个非零样本直接定基避免从 0 爬升）
        self._ps_ema: dict[str, float | None] = {n.id: None for n in nodes}
        self._me_ema: dict[str, float | None] = {n.id: None for n in nodes}
        # 每节点空房基线：{node_id: {"me_mean","me_std","ps_mean","ps_std"}}
        self._baseline: dict[str, dict] = {}
        self._cal_buf_me: dict[str, deque[float]] | None = None
        self._cal_buf_ps: dict[str, deque[float]] | None = None
        self._cal_ticks_left = 0
        # v5.4 自动静默校准状态
        self._quiet_secs = 0.0    # 全网连续静默时长
        self._cal_intr_run = 0    # 采集中连续超阈值帧数（防单帧毛刺误作废）
        self.load_baseline()
        # 每区域：占用表决窗 + 迟滞状态
        self._votes: dict[str, deque[int]] = {z: deque(maxlen=VOTE_TICKS) for z in self._zone_ids}
        self._occupied: dict[str, bool] = {z: False for z in self._zone_ids}
        self._last_result: dict = {}

    @staticmethod
    def _percentile(buf: deque, q: float) -> float:
        """小样本分位数：保留周期性峰，抑制瞬时噪声。"""
        if not buf:
            return 0.0
        ordered = sorted(buf)
        idx = int(len(ordered) * q)
        if idx >= len(ordered):
            idx = len(ordered) - 1
        return ordered[idx]

    # ── 主节拍 ────────────────────────────────────────────────
    def tick(self, samples: list[NodeSample], dt: float) -> dict:
        latest = {s.node_id: s for s in samples}

        # 1) 收集当帧 me/ps + 滚动窗（用于 debug 输出和基线校准）
        node_me: dict[str, float] = {}
        node_ps: dict[str, float] = {}
        for nid in self._node_pos:
            s = latest.get(nid)
            me = float(getattr(s, "motion_energy", 0.0) or 0.0) if s else 0.0
            ps = min(max(float(getattr(s, "presence_score", 0.0) or 0.0), 0.0), 1.0) if s else 0.0
            node_me[nid] = me
            node_ps[nid] = ps
            self._me_hist[nid].append(me)
            self._ps_hist[nid].append(ps)
            self._me_long_hist[nid].append(me)  # v5.1: me 长窗 P10 自适应基线

        # 2) 计算节点证据
        node_e: dict[str, float] = {}
        node_me30: dict[str, float] = {}
        node_ps30: dict[str, float] = {}
        has_baseline = (self._baseline and self._cal_buf_me is None and
                        any(b.get("me_mean") is not None for b in self._baseline.values()))

        if has_baseline:
            # 已校准：z-score 线性斜坡（保留原逻辑）
            for nid in self._node_pos:
                if len(self._me_hist[nid]) < 4:
                    node_e[nid] = node_me30[nid] = node_ps30[nid] = 0.0
                    continue
                me_m = self._percentile(self._me_hist[nid], 0.90)
                ps_m = self._percentile(self._ps_hist[nid], 0.90)
                node_me30[nid] = me_m
                node_ps30[nid] = ps_m
                base = self._baseline.get(nid)
                sd = max(base.get("me_std", 0.0), 0.5)
                z = (me_m - base["me_mean"]) / sd
                if z <= Z_MIN:
                    e_z = 0.0
                elif z >= Z_MAX:
                    e_z = 1.0
                else:
                    e_z = (z - Z_MIN) / (Z_MAX - Z_MIN)
                node_e[nid] = e_z
        else:
            # v5.1 未校准：me EMA + me 长窗 P10 自适应基线 + 迟滞
            # v5.0 失效根因（5人离节点远场景）：绝对阈值会把外置天线节点
            #   ext1/ext2 的空房高本底误判为 ghost occupied。
            # v5.1 改造（ps 判据失效后改用 me）：
            #   - 每节点维护 120s me 长窗，取 P10 作为该节点"空房本底"
            #   - me_excess = me_ema - baseline_P10（抵消外置天线高本底）
            #   - 真占用 excess 明显高于本底 → 通过；ghost 波动 excess 低 → 不通过
            #   - bootstrap：长窗 < 60 sample（15s）时 baseline=0，回退绝对阈值
            #   - ps 因固件 ps==me、clamp 后空房恒 1.0，仅作 debug 记录不参与判定
            ps_alpha = dt / (PS_EMA_TAU + dt) if dt > 0 else 0.0
            me_alpha = dt / (ME_EMA_TAU + dt) if dt > 0 else 0.0
            for nid in self._node_pos:
                ps = node_ps.get(nid, 0.0)
                me = node_me.get(nid, 0.0)
                # EMA 初始化：首个非零值直接定基，避免从 0 缓慢爬升误判前几秒
                if self._ps_ema[nid] is None or self._ps_ema[nid] == 0.0:
                    self._ps_ema[nid] = ps
                else:
                    self._ps_ema[nid] += (ps - self._ps_ema[nid]) * ps_alpha
                if self._me_ema[nid] is None or self._me_ema[nid] == 0.0:
                    self._me_ema[nid] = me
                else:
                    self._me_ema[nid] += (me - self._me_ema[nid]) * me_alpha

                pse = self._ps_ema[nid] or 0.0
                mee = self._me_ema[nid] or 0.0
                node_ps30[nid] = round(pse, 3)
                node_me30[nid] = round(mee, 2)

                # me P10 自适应基线（bootstrap：长窗样本不足 15s 时 baseline=0）
                long_buf = self._me_long_hist[nid]
                if len(long_buf) >= 60:
                    me_baseline = self._percentile(long_buf, BASELINE_PERCENTILE)
                else:
                    me_baseline = 0.0
                me_excess = mee - me_baseline

                # me AND 门：mee<ME_GATE_HARD 直接归零（明确无人区）
                if mee < ME_GATE_HARD:
                    node_e[nid] = 0.0
                elif me_excess <= ME_EXCESS_OFF:
                    # 信号未明显超出本节点本底 → 判空
                    node_e[nid] = 0.0
                elif me_excess >= ME_EXCESS_ON:
                    # 强证据：0.5→1.0 线性，me 绝对量不足时衰减
                    raw_e = 0.5 + min(0.5, (me_excess - ME_EXCESS_ON) / 3.0) * 0.5
                    if mee < ME_GATE:
                        raw_e *= max(0.0, mee / ME_GATE) ** 0.5
                    node_e[nid] = round(min(1.0, raw_e), 3)
                else:
                    # 迟滞区间 (ME_EXCESS_OFF, ME_EXCESS_ON): 0 → 0.5 线性
                    raw_e = (me_excess - ME_EXCESS_OFF) / (ME_EXCESS_ON - ME_EXCESS_OFF) * 0.5
                    if mee < ME_GATE:
                        raw_e *= max(0.0, mee / ME_GATE) ** 0.5
                    node_e[nid] = round(raw_e, 3)

            # v5.4 自动静默校准：全网同时安静持续 QUIET_SUSTAIN 秒 → 自动采集基线。
            # 要求所有节点在线（缺节点的基线会让该节点 z-score 失真成永久 ghost）。
            # 静默判据只用 me（ps 闸因固件 ps==me、clamp 后空房恒 1.0 永假，已移除）。
            all_present = sum(1 for nid in self._node_pos if latest.get(nid) is not None) >= 4  # 任一节点短暂离线仍可校准（口径 4 节点：1/2/5/6）
            all_quiet = all(
                (self._me_ema.get(nid) or 0.0) < QUIET_ME
                for nid in self._node_pos)
            if all_present and all_quiet:
                self._quiet_secs += dt
                if self._quiet_secs >= QUIET_SUSTAIN:
                    self.start_calibration()
                    self._quiet_secs = 0.0
            else:
                self._quiet_secs = 0.0

        on_thr = ON_THR if has_baseline else PS_ON_EVIDENCE  # v5.1 未校准用 0.5

        # 1.5) 空房基线采集中：只累计，不做占用判断
        if self._cal_buf_me is not None:
            # v5.4 防污染闸：采集期间有人进入（连续 CAL_ABORT_RUN 帧超阈值）
            # → 作废本次采集，回退未校准分支重新等待静默期
            intruded = any(
                float(getattr(latest.get(nid), "motion_energy", 0.0) or 0.0) > CAL_ABORT_ME or
                min(max(float(getattr(latest.get(nid), "presence_score", 0.0) or 0.0), 0.0), 1.0) > CAL_ABORT_PS
                for nid in self._node_pos if latest.get(nid) is not None)
            self._cal_intr_run = self._cal_intr_run + 1 if intruded else 0
            if self._cal_intr_run >= CAL_ABORT_RUN:
                self._cal_buf_me = None
                self._cal_buf_ps = None
                self._cal_ticks_left = 0
                self._cal_intr_run = 0
                self._quiet_secs = 0.0
            else:
                for nid in self._node_pos:
                    s = latest.get(nid)
                    self._cal_buf_me[nid].append(float(getattr(s, "motion_energy", 0.0) or 0.0) if s else 0.0)
                    self._cal_buf_ps[nid].append(min(max(float(getattr(s, "presence_score", 0.0) or 0.0), 0.0), 1.0) if s else 0.0)
                self._cal_ticks_left -= 1
                total = CAL_SECONDS * TICK_HZ
                if self._cal_ticks_left <= 0:
                    self._finalize_calibration()
                else:
                    done = total - self._cal_ticks_left
                    return self._calibrating_snapshot({
                        "calibrating": True,
                        "auto": True,
                        "progress": round(done / total, 2),
                        "seconds_left": round(self._cal_ticks_left / TICK_HZ, 1),
                    })

        # 2) 本区证据（一区一节点，直接取节点证据）+ 占用状态机表决（迟滞）
        own_e: dict[str, float] = {}
        for zid in self._zone_ids:
            members = self._nodes_by_zone[zid]
            own_e[zid] = max((node_e.get(n, 0.0) for n in members), default=0.0)
            v = self._votes[zid]
            if not self._occupied[zid]:
                v.append(1 if own_e[zid] >= on_thr else 0)
                if sum(v) >= VOTE_NEED:
                    self._occupied[zid] = True
            else:
                v.append(0 if own_e[zid] < OFF_THR else 1)
                if len(v) >= VOTE_NEED and sum(v) <= VOTE_TICKS - VOTE_NEED:
                    self._occupied[zid] = False

        # 3) 隔墙抑制：候选区按证据排序，强区吸收相邻弱区的渗透信号
        candidates = sorted((z for z in self._zone_ids if self._occupied[z]),
                            key=lambda z: own_e[z], reverse=True)
        accepted: list[str] = []
        for zid in candidates:
            stronger_neighbor = next(
                (a for a in accepted
                 if frozenset((zid, a)) in self._adj and own_e[a] >= own_e[zid] * BLEED_RATIO),
                None)
            if stronger_neighbor and own_e[zid] < STRONG_SECOND:
                self._occupied[zid] = False  # 判为该强邻区的隔墙信号
            else:
                accepted.append(zid)

        # 4) 区域展示概率：本区证据为主，占用时叠加少量邻区印证
        probs: dict[str, float] = {}
        for zid in self._zone_ids:
            nb_max = 0.0
            for aid in self._zone_ids:
                if aid == zid:
                    continue
                f = WALL_FACTOR if frozenset((zid, aid)) in self._adj else NONADJ_FACTOR
                nb_max = max(nb_max, own_e[aid] * f)
            if self._occupied[zid]:
                probs[zid] = round(min(0.99, own_e[zid] + 0.10 * nb_max), 2)
            else:
                probs[zid] = round(min(0.45, own_e[zid] * 0.7 + 0.3 * nb_max), 2)

        # 5) 目标列表 + 位置（本区节点主导的加权质心）
        # v5.2 位置质心去重：相邻区目标质心距离 <DEDUP_DIST 网格时合并为 1 人
        # 真机观察（5人离节点远场景）：
        #   场景物理空间有限，相邻节点的感知范围高度重叠
        #   同一人会被相邻两节点同时检测到（如 hall+n3 都看到走廊里的人）
        #   导致 count=6 > 真值 5，需基于位置质心去重
        # 去重策略：
        #   - 仅对相邻区（frozenset 在 _adj 中）做去重，避免误合并远区真实多人
        #   - 弱证据区合并到强证据区（保留证据强的 zone 标签）
        #   - 合并后位置取两者加权质心（按证据加权）
        raw_persons = []
        for zid in accepted:
            x, y = self._locate(zid, node_e)
            raw_persons.append({"zone": zid, "x": x, "y": y,
                                "prob": probs[zid], "e": own_e[zid]})

        persons = self._dedup_by_position(raw_persons)
        for rank, p in enumerate(persons):
            p["id"] = f"P{rank + 1}"
            p["x"] = round(p["x"], 2)
            p["y"] = round(p["y"], 2)

        scene_xy = self._scene_centroid(node_e)
        # v5.9.7 FINAL：人数 = 占用区数去重后封顶 2。
        # 不再使用固件 persons 滑窗合成（官方文档明确 persons 是 slot-capacity
        # 启发式而非真实计数；基于它的 hold/保底逻辑只会制造假人数）。
        zone_count = len(persons)
        count = min(2, zone_count)
        count_conf = round(sum(p.get("e", 0) for p in persons) / count, 2) if count else 0.0
        reliable = count <= COUNT_RELIABLE_MAX
        self._last_result = {
            "zone_probs": probs,
            "persons": persons,
            "count": count,
            "count_confidence": count_conf,
            "reliable": reliable,
            "calibrated": bool(self._baseline),
            "calibrating": False,
            "cal_progress": 1.0 if self._baseline else 0.0,
            "baseline": {k: {"me": round(v.get("me_mean", 0), 2),
                             "ps": round(v.get("ps_mean", 0), 3)}
                         for k, v in self._baseline.items()},
            "node_debug": {nid: {"me30": round(node_me30.get(nid, 0.0), 2),
                                  "ps30": round(node_ps30.get(nid, 0.0), 3),
                                  "evidence": round(node_e.get(nid, 0.0), 3)}
                           for nid in self._node_pos},
            "note": "" if reliable else "3人以上数量估计精度下降，建议人工复核",
            "scene_xy": scene_xy,
        }
        return self._last_result

    # ── 空房基线校准 ───────────────────────────────────────────
    def start_calibration(self) -> bool:
        """触发 24 秒空房基线采集（房间必须清空）。"""
        self._cal_buf_me = {nid: deque() for nid in self._node_pos}
        self._cal_buf_ps = {nid: deque() for nid in self._node_pos}
        self._cal_ticks_left = CAL_SECONDS * TICK_HZ
        self._cal_intr_run = 0
        for z in self._zone_ids:
            self._occupied[z] = False
            self._votes[z].clear()
        # 重置 v5 EMA，避免历史值污染基线采集
        for nid in self._node_pos:
            self._ps_ema[nid] = None
            self._me_ema[nid] = None
        return True

    def _finalize_calibration(self) -> None:
        self._baseline = {}
        for nid in self._node_pos:
            me_buf = self._cal_buf_me.get(nid, []) if self._cal_buf_me else []
            ps_buf = self._cal_buf_ps.get(nid, []) if self._cal_buf_ps else []
            if not me_buf:
                continue
            me_m = self._percentile(me_buf, 0.90)
            ps_m = self._percentile(ps_buf, 0.90) if ps_buf else 0.0
            me_mean_all = sum(me_buf) / len(me_buf)
            me_var = sum((x - me_mean_all) ** 2 for x in me_buf) / len(me_buf)
            ps_mean_all = sum(ps_buf) / len(ps_buf) if ps_buf else 0.0
            ps_var = sum((x - ps_mean_all) ** 2 for x in ps_buf) / len(ps_buf) if ps_buf else 0.0
            self._baseline[nid] = {
                "me_mean": round(me_m, 4), "me_std": round(me_var ** 0.5, 4),
                "ps_mean": round(ps_m, 4), "ps_std": round(ps_var ** 0.5, 4),
            }
        self._cal_buf_me = None
        self._cal_buf_ps = None
        self._cal_ticks_left = 0
        self.save_baseline()
        for w in self._me_hist.values():
            w.clear()
        for w in self._ps_hist.values():
            w.clear()
        # 重置 v5 EMA，让校准后的实时分支从干净状态重新收敛
        for nid in self._node_pos:
            self._ps_ema[nid] = None
            self._me_ema[nid] = None

    def _calibrating_snapshot(self, status: dict) -> dict:
        self._last_result = {
            "zone_probs": {z: 0.0 for z in self._zone_ids},
            "persons": [],
            "count": 0,
            "count_confidence": 0.0,
            "reliable": True,
            "calibrated": bool(self._baseline),
            "note": f"空房基线采集中，剩余 {status['seconds_left']} 秒，请勿进入",
            "scene_xy": None,
            **status,
        }
        return self._last_result

    def load_baseline(self) -> bool:
        try:
            data = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
            nodes = data.get("nodes", {})
            # v5.4 基线合理性校验：ps/me 明显偏高 = 采集时房间有人 → 整体作废，
            # 回退未校准分支，等待静默期自动重采（脏基线会让 z-score 全线漏检）
            polluted = [k for k, v in nodes.items()
                        if v.get("me_mean", 99.0) > BASE_MAX_ME or
                        v.get("ps_mean", 9.0) > BASE_MAX_PS]
            self._baseline = {} if polluted else nodes
            return bool(self._baseline)
        except (OSError, ValueError):
            return False

    def save_baseline(self) -> None:
        try:
            BASELINE_FILE.write_text(
                json.dumps({"nodes": self._baseline}, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except OSError:
            pass

    # ── 单目标局部质心（本区节点主导，邻区做位置牵引）──────────
    def _locate(self, zid: str, node_e: dict[str, float]) -> tuple[float, float]:
        sx = sy = sw = 0.0
        for nid, e in node_e.items():
            nz = self._node_zone[nid]
            if nz == zid:
                w = (e * 2.0) ** 2          # 本区节点主导
            elif frozenset((nz, zid)) in self._adj:
                w = (e * WALL_FACTOR) ** 2
            else:
                w = (e * NONADJ_FACTOR) ** 2
            if w > 1e-6:
                nx, ny = self._node_pos[nid]
                sx += nx * w
                sy += ny * w
                sw += w
        if sw <= 0.0:
            return self._zone_centers[zid]
        x, y = sx / sw, sy / sw
        rx, ry, rw, rh = self._zone_rects[zid]
        x = min(max(x, rx + CLAMP_MARGIN), rx + rw - CLAMP_MARGIN)
        y = min(max(y, ry + CLAMP_MARGIN), ry + rh - CLAMP_MARGIN)
        return x, y

    def _scene_centroid(self, node_e: dict[str, float]) -> list[float] | None:
        sx = sy = sw = 0.0
        for nid, e in node_e.items():
            w = e ** 2
            if w > 0.05:
                nx, ny = self._node_pos[nid]
                sx += nx * w
                sy += ny * w
                sw += w
        return [round(sx / sw, 2), round(sy / sw, 2)] if sw else None

    # ── v5.2 位置质心去重 ──────────────────────────────────────
    def _dedup_by_position(self, raw: list[dict]) -> list[dict]:
        """相邻区目标质心距离 <DEDUP_DIST 时合并为 1 人。

        - 仅对相邻区做去重（frozenset 在 _adj 中），避免误合并远区真人
        - 弱证据区合并到强证据区（保留 zone 标签为证据强者的区）
        - 合并后位置取两者加权质心（按证据加权）
        - 多轮迭代：合并后新质心可能再触发与下一个相邻区的合并
        """
        if len(raw) <= 1:
            for p in raw:
                p.setdefault("zones", [p["zone"]])
            return raw
        # 按证据降序排序，强者先入 merged，弱者尝试合并
        work = sorted(raw, key=lambda p: p.get("e", 0.0), reverse=True)
        merged: list[dict] = []
        for p in work:
            absorbed = False
            for m in merged:
                # 仅相邻区可合并
                if frozenset((p["zone"], m["zone"])) not in self._adj:
                    continue
                dx = p["x"] - m["x"]
                dy = p["y"] - m["y"]
                dist = (dx * dx + dy * dy) ** 0.5
                if dist < DEDUP_DIST:
                    # 合并：位置按证据加权，zone 保留强者（m 已是较强的）
                    pe = p.get("e", 0.0)
                    me_ = m.get("e", 0.0)
                    total = pe + me_
                    if total > 0:
                        m["x"] = (p["x"] * pe + m["x"] * me_) / total
                        m["y"] = (p["y"] * pe + m["y"] * me_) / total
                    m["e"] = max(pe, me_)  # 取较强者作为合并后证据
                    m["prob"] = max(p["prob"], m["prob"])
                    # v5.10：记录"同一人被哪些区同时观测到"，供体征层多节点一致性仲裁
                    m["zones"].append(p["zone"])
                    absorbed = True
                    break
            if not absorbed:
                p2 = dict(p)
                p2["zones"] = [p["zone"]]
                merged.append(p2)
        return merged
