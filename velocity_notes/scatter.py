"""力度误差散点：每个音符的实际力度减去目标力度。

散点记录携带拍位信息（beat / pattern_step / note_time / accent），
保存为记录后可以从任一散点回指到谱面的对应拍位。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScatterPoint:
    index: int
    expected: float
    actual: float
    error: float         # actual - expected
    timing_error: float
    note_time: float = 0.0   # 谱面应击时刻（秒）
    beat: int = 0            # 绝对拍位序号（含入场拍）
    pattern_step: int = 0    # 轻重循环内位置
    accent: str = ""         # soft | loud
    timing_ok: bool = False
    velocity_ok: bool = False


def velocity_error_scatter(chart, hits) -> list[ScatterPoint]:
    """hits: {note_index: (calibrated, timing_error)}，按谱面顺序生成散点。"""
    points = []
    for note in chart.notes:
        if note.index in hits:
            actual, timing_error = hits[note.index]
            points.append(
                ScatterPoint(
                    note.index,
                    note.target,
                    actual,
                    actual - note.target,
                    timing_error,
                    note_time=note.time,
                    beat=chart.beat_slot(note),
                    pattern_step=chart.pattern_step(note),
                    accent=note.accent,
                    timing_ok=abs(timing_error) <= chart.timing_window,
                    velocity_ok=abs(actual - note.target) <= chart.velocity_tolerance,
                )
            )
    return points


def first_divergence(points, tolerance) -> int | None:
    """散点中最早超出力度容差的音符序号；没有则返回 None。"""
    for p in points:
        if abs(p.error) > tolerance:
            return p.index
    return None
