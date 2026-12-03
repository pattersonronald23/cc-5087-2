"""鼓垫设备模型：把物理敲击强度转换为设备原始力度（0..127）。

音量（volume）只是监听响度，永远不进入力度判定路径；
响度调小不会改变 strike() 的输出，因此不会被误判成轻击。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

RAW_MAX = 127   # 设备原始力度量程
TIERS = 3       # 力度档位数：轻 / 中 / 重

# 硬校准下进入最高一档所需的最小原始力度
TOP_TIER_MIN = math.ceil(RAW_MAX * (TIERS - 1) / TIERS)  # 85


@dataclass
class Pad:
    name: str = "pad_A"
    sensitivity: float = 1.0        # 灵敏度 0..1；0.5 表示低灵敏度鼓垫，只覆盖半量程
    top_tier_missing: bool = False  # 失去最高一档：原始力度被截断到 TOP_TIER_MIN - 1
    volume: float = 0.8             # 监听响度，与输入力度相互独立

    def strike(self, strength: float) -> int:
        """物理强度 0..1 -> 设备原始力度 0..127。"""
        s = min(1.0, max(0.0, strength))
        raw = round(RAW_MAX * s * self.sensitivity)
        if self.top_tier_missing:
            raw = min(raw, TOP_TIER_MIN - 1)
        return raw

    def reference_samples(self, count: int = 40) -> list[int]:
        """均匀扫一遍敲击强度得到的原始力度样本，供分位校准使用。"""
        return [self.strike((i + 1) / count) for i in range(count)]
