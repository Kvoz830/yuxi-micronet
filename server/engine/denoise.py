"""生命体征时序降噪（项目工程约定）。

输入全部为节点真实读数，本模块只做统计滤波，不生成、不外推任何体征值：

  1. 生理区间门控：呼吸 6~30 BPM、心率 40~120 BPM 之外的读数视为受
     多径/体动瞬态污染，不送入滤波器，沿用上一帧有效值（"保持"而非插值）；
     持续 HOLD_SECONDS 秒没有任何有效值后才归零（人员真的离开）。
  2. 滑动中值：MEDIAN_WIN 样本窗口取中值，压制单点跳变。
  3. 指数平滑：中值输出再做 EMA(α)，保证大屏数字平稳、曲线不抖。
"""
from __future__ import annotations

from collections import deque

# 项目约定的有效生理区间
BREATH_RANGE = (6.0, 30.0)
HEART_RANGE = (40.0, 120.0)

MEDIAN_WIN = 8      # 8 样本滑动窗口（管线 4Hz 节拍 ≈ 2 秒窗口）
HOLD_SECONDS = 8.0  # 无效读数持续多久后归零
EMA_ALPHA = 0.4     # 中值之后的指数平滑系数


class _Channel:
    """单个体征通道（呼吸或心率）的中值+EMA滤波器。"""

    def __init__(self, valid_range: tuple[float, float]):
        self.lo, self.hi = valid_range
        self.win: deque[float] = deque(maxlen=MEDIAN_WIN)
        self.ema: float = 0.0
        self.invalid_seconds: float = 0.0

    def update(self, value: float, dt: float) -> float:
        if self.lo <= value <= self.hi:
            self.win.append(value)
            self.invalid_seconds = 0.0
        else:
            # 无效读数：保持上一帧，不污染窗口
            self.invalid_seconds += dt
            if self.invalid_seconds > HOLD_SECONDS:
                self.reset()
                return 0.0
        if not self.win:
            return 0.0
        ordered = sorted(self.win)
        median = ordered[len(ordered) // 2]
        self.ema = median if not self.ema else self.ema * (1 - EMA_ALPHA) + median * EMA_ALPHA
        return self.ema

    def reset(self) -> None:
        self.win.clear()
        self.ema = 0.0
        self.invalid_seconds = 0.0


class VitalsDenoiser:
    """呼吸 + 心率双通道降噪，每区域一个实例。"""

    def __init__(self):
        self._breath = _Channel(BREATH_RANGE)
        self._heart = _Channel(HEART_RANGE)

    def update(self, breath: float, heart: float, dt: float) -> tuple[float, float]:
        return self._breath.update(breath, dt), self._heart.update(heart, dt)

    def reset(self) -> None:
        self._breath.reset()
        self._heart.reset()
