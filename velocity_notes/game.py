"""游戏逻辑：推进轻重交替鼓点，节奏（时间）与动态（力度）分别计分。

Game 不持有时钟，所有方法显式接收 now（秒），GUI 与测试各自提供时间源。
音量不在本模块出现：判定只使用鼓垫原始力度经校准后的值。
"""
from __future__ import annotations

from dataclasses import dataclass

from .scatter import ScatterPoint


@dataclass(frozen=True)
class HitResult:
    note_index: int
    raw: int
    calibrated: float
    timing_error: float
    velocity_error: float
    timing_ok: bool
    velocity_ok: bool


class Game:
    def __init__(self, chart, pad, mapping):
        self.chart = chart
        self.pad = pad
        self.mapping = mapping
        self.state = "ready"  # ready | running | paused | finished
        self.results: list[HitResult] = []
        self.timing_score = 0    # 节奏得分：只数时间正确的击打
        self.velocity_score = 0  # 动态得分：只数力度正确的击打
        self._judged: set[int] = set()
        self._misses: set[int] = set()
        # 校准衔接状态：active | selected:<scheme> | undecided | manual
        self.calibration_status = "manual"
        self.calibration_reason = ""

    @property
    def misses(self) -> frozenset[int]:
        return frozenset(self._misses)

    def start(self):
        if self.state == "ready":
            self.state = "running"

    def pause(self):
        if self.state == "running":
            self.state = "paused"

    def resume(self):
        if self.state == "paused":
            self.state = "running"

    def retry(self):
        self.__init__(self.chart, self.pad, self.mapping)
        self.state = "running"

    def swap_device(self, pad, mapping, *, status: str = "active", reason: str = ""):
        """演奏途中切换设备/曲线：保留本轮已判结果与两项得分，只替换后续判定路径。

        切换前后的结果都留在 results/scatter 中，可在同一张散点上做前后差别对照。
        """
        self.pad = pad
        self.mapping = mapping
        self.calibration_status = status
        self.calibration_reason = reason

    def strike(self, strength: float, now: float) -> HitResult | None:
        """一次敲击：strength 为物理强度 0..1，now 为当前游戏时间。"""
        if self.state != "running":
            return None
        note = self._nearest_unjudged(now)
        if note is None:
            return None  # 空挥：附近没有可判定的音符
        raw = self.pad.strike(strength)
        calibrated = self.mapping.calibrate(raw)
        timing_error = now - note.time
        velocity_error = calibrated - note.target
        timing_ok = abs(timing_error) <= self.chart.timing_window
        velocity_ok = abs(velocity_error) <= self.chart.velocity_tolerance
        self.timing_score += int(timing_ok)
        self.velocity_score += int(velocity_ok)
        self._judged.add(note.index)
        result = HitResult(
            note.index, raw, calibrated, timing_error, velocity_error, timing_ok, velocity_ok
        )
        self.results.append(result)
        return result

    def update(self, now: float):
        """推进谱面：越过判定窗仍未击中的音符记为漏击。"""
        if self.state != "running":
            return
        for note in self.chart.notes:
            if note.index not in self._judged and now - note.time > self.chart.timing_window:
                self._judged.add(note.index)
                self._misses.add(note.index)
        if len(self._judged) == len(self.chart.notes):
            self.state = "finished"

    def scatter(self) -> list[ScatterPoint]:
        """本轮的力度误差散点（每个点可回指谱面拍位）。"""
        notes = {n.index: n for n in self.chart.notes}
        return [
            ScatterPoint(
                r.note_index,
                notes[r.note_index].target,
                r.calibrated,
                r.velocity_error,
                r.timing_error,
                note_time=notes[r.note_index].time,
                beat=self.chart.beat_slot(notes[r.note_index]),
                pattern_step=self.chart.pattern_step(notes[r.note_index]),
                accent=notes[r.note_index].accent,
                timing_ok=r.timing_ok,
                velocity_ok=r.velocity_ok,
            )
            for r in self.results
        ]

    def _nearest_unjudged(self, now: float):
        best = None
        best_dt = self.chart.beat / 2
        for note in self.chart.notes:
            if note.index in self._judged:
                continue
            dt = abs(now - note.time)
            if dt <= best_dt:
                best, best_dt = note, dt
        return best
