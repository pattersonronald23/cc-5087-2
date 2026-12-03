"""力度误差散点：每个音符的实际力度减去目标力度。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScatterPoint:
    index: int
    expected: float
    actual: float
    error: float         # actual - expected
    timing_error: float


def velocity_error_scatter(chart, hits) -> list[ScatterPoint]:
    """hits: {note_index: (calibrated, timing_error)}，按谱面顺序生成散点。"""
    points = []
    for note in chart.notes:
        if note.index in hits:
            actual, timing_error = hits[note.index]
            points.append(
                ScatterPoint(note.index, note.target, actual, actual - note.target, timing_error)
            )
    return points


def first_divergence(points, tolerance) -> int | None:
    """散点中最早超出力度容差的音符序号；没有则返回 None。"""
    for p in points:
        if abs(p.error) > tolerance:
            return p.index
    return None
