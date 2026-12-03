"""把设备原始力度映射到可校准区间 [0,1] 的两种方案，以及可辨等级分析。

- HardMapping：硬校准，固定线性阈值 raw/RAW_MAX，超出即截断（饱和）。
- QuantileMapping：基于分位的映射，用鼓垫参考样本的经验分布重排原始力度，
  能适配低灵敏度鼓垫，但也可能掩盖硬件饱和——需要对照原事件判断。
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from .pads import RAW_MAX, TIERS


class HardMapping:
    name = "hard"

    def calibrate(self, raw: int) -> float:
        return min(1.0, max(0.0, raw / RAW_MAX))


class QuantileMapping:
    name = "quantile"

    def __init__(self, samples=()):
        self.samples = sorted(samples)

    def calibrate(self, raw: int) -> float:
        if not self.samples:
            return HardMapping().calibrate(raw)
        return bisect_right(self.samples, raw) / len(self.samples)


def level_of(calibrated: float, levels: int = TIERS) -> int:
    return min(levels - 1, max(0, int(calibrated * levels)))


def expected_tier(accent: str, levels: int = TIERS) -> int:
    return 0 if accent == "soft" else levels - 1


@dataclass(frozen=True)
class AccentEvent:
    raw: int
    accent: str  # 演奏者意图：soft / loud


def _held_out(events, fraction=0.3):
    k = max(1, round(len(events) * fraction))
    return events[:-k], events[-k:]


def distinguishable_levels(events, mapping, max_levels=4, min_accuracy=0.75):
    """用留出重音决定可辨等级：校准不接触重音事件，只用最后一段留出事件评估。

    返回 (可辨档数, {档数: 留出准确率})。
    """
    _, held = _held_out(events)
    accuracies = {}
    for levels in range(2, max_levels + 1):
        hits = sum(
            1
            for e in held
            if level_of(mapping.calibrate(e.raw), levels) == expected_tier(e.accent, levels)
        )
        accuracies[levels] = hits / len(held)
    best = 1
    for levels, acc in accuracies.items():
        if acc >= min_accuracy:
            best = levels
    return best, accuracies


def accent_hit_rate(events, mapping, levels=TIERS):
    """校准后的重音命中率：每个意图类别被映射到期望档位的比例。"""
    totals: dict[str, int] = {}
    hits: dict[str, int] = {}
    for e in events:
        totals[e.accent] = totals.get(e.accent, 0) + 1
        if level_of(mapping.calibrate(e.raw), levels) == expected_tier(e.accent, levels):
            hits[e.accent] = hits.get(e.accent, 0) + 1
    return {accent: hits.get(accent, 0) / n for accent, n in totals.items()}
