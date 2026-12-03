"""力度音符：轻重交替鼓点的力度训练与校准分析。"""
from .calibration import (
    AccentEvent,
    HardMapping,
    QuantileMapping,
    accent_hit_rate,
    distinguishable_levels,
)
from .chart import Chart, Note, PadSpec, load_scenario
from .game import Game, HitResult
from .pads import Pad, RAW_MAX, TIERS, TOP_TIER_MIN
from .scatter import ScatterPoint, first_divergence, velocity_error_scatter

__all__ = [
    "AccentEvent",
    "Chart",
    "Game",
    "HardMapping",
    "HitResult",
    "Note",
    "Pad",
    "PadSpec",
    "QuantileMapping",
    "RAW_MAX",
    "ScatterPoint",
    "TIERS",
    "TOP_TIER_MIN",
    "accent_hit_rate",
    "distinguishable_levels",
    "first_divergence",
    "load_scenario",
    "velocity_error_scatter",
]
