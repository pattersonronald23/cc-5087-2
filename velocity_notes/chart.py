"""谱面与练习场景：轻重交替鼓点的制作数据加载。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


DATA_DIR = Path(__file__).resolve().parent / "data"
SCENARIO_DIR = DATA_DIR / "scenarios"
RECORDING_DIR = DATA_DIR / "recordings"
CALIBRATION_DIR = DATA_DIR / "calibration"
REPLAY_RECORD_DIR = DATA_DIR / "records"


@dataclass(frozen=True)
class Note:
    index: int
    time: float      # 应击时刻（秒）
    accent: str      # "soft" | "loud"
    target: float    # 目标力度（校准区间 0..1）


@dataclass(frozen=True)
class PadSpec:
    name: str = "pad_A"
    sensitivity: float = 1.0
    top_tier_missing: bool = False
    volume: float = 0.8


@dataclass(frozen=True)
class Chart:
    name: str
    bpm: float
    notes: tuple[Note, ...]
    timing_window: float       # 节奏容差（秒）
    velocity_tolerance: float  # 力度容差（校准区间）
    pad: PadSpec
    mapping: str = "hard"
    pattern_length: int = 2    # 一个轻重循环的拍数（用于回指拍位）

    @property
    def beat(self) -> float:
        return 60.0 / self.bpm

    @property
    def duration(self) -> float:
        return self.notes[-1].time + 2 * self.beat

    def beat_slot(self, note: Note) -> int:
        """音符对应的绝对拍位序号（含入场拍）。"""
        return int(round(note.time / self.beat))

    def pattern_step(self, note: Note) -> int:
        """音符在轻重循环内的位置（0 起）。"""
        return note.index % self.pattern_length


def load_scenario(path) -> tuple[Chart, dict]:
    """从 JSON 制作数据展开轻重交替鼓点。"""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    beat = 60.0 / spec["bpm"]
    pattern = spec["pattern"]
    targets = spec["targets"]
    lead = spec.get("lead_in_beats", 4)
    notes = []
    for i in range(spec["repeats"] * len(pattern)):
        accent = pattern[i % len(pattern)]
        notes.append(
            Note(index=i, time=(lead + i) * beat, accent=accent, target=targets[accent])
        )
    chart = Chart(
        name=spec["name"],
        bpm=spec["bpm"],
        notes=tuple(notes),
        timing_window=spec["timing_window"],
        velocity_tolerance=spec["velocity_tolerance"],
        pad=PadSpec(**spec["pad"]),
        mapping=spec.get("mapping", "hard"),
        pattern_length=len(pattern),
    )
    return chart, spec
