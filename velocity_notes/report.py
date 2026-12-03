"""对照报告：硬校准 vs 分位映射的重音命中率、可辨等级与原始事件。

用法：python -m velocity_notes.report <场景.json>
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path

from .calibration import (
    AccentEvent,
    HardMapping,
    QuantileMapping,
    accent_hit_rate,
    distinguishable_levels,
)
from .chart import load_scenario
from .pads import Pad, TOP_TIER_MIN


def perfect_play_events(chart, pad) -> list[AccentEvent]:
    """玩家按目标力度完美演奏时，鼓垫实际输出的原始事件。"""
    return [AccentEvent(pad.strike(note.target), note.accent) for note in chart.notes]


def build_report(chart, pad) -> dict:
    events = perfect_play_events(chart, pad)
    rows = []
    for mapping in (HardMapping(), QuantileMapping(pad.reference_samples())):
        best, accuracies = distinguishable_levels(events, mapping)
        rows.append(
            {
                "mapping": mapping.name,
                "accent_hit_rate": accent_hit_rate(events, mapping),
                "distinguishable_levels": best,
                "level_accuracy": accuracies,
            }
        )
    return {"pad": pad, "events": events, "rows": rows}


def format_report(chart, report) -> str:
    pad: Pad = report["pad"]
    events = report["events"]
    raw_max = max(e.raw for e in events)
    ceiling = pad.strike(1.0)  # 该鼓垫的输出上限
    at_cap = sum(1 for e in events if e.raw == ceiling)
    lines = [
        f"场景：{chart.name}",
        f"鼓垫：{pad.name}（灵敏度={pad.sensitivity}，缺失最高档={pad.top_tier_missing}，音量={pad.volume}）",
        f"原始事件 {len(events)} 个：最大原始力度 {raw_max}（鼓垫上限 {ceiling}，最高档门槛 {TOP_TIER_MIN}），顶格事件 {at_cap} 个",
        "前 6 个原事件：" + "  ".join(f"{e.accent}→{e.raw}" for e in events[:6]),
    ]
    for row in report["rows"]:
        rates = " ".join(f"{a}={r:.2f}" for a, r in sorted(row["accent_hit_rate"].items()))
        accs = " ".join(f"{k}档:{v:.2f}" for k, v in sorted(row["level_accuracy"].items()))
        lines.append(
            f"映射 {row['mapping']:<8}：重音命中率 {rates}｜可辨等级 {row['distinguishable_levels']}（留出重音 {accs}）"
        )
    hard = next(r for r in report["rows"] if r["mapping"] == "hard")
    quant = next(r for r in report["rows"] if r["mapping"] == "quantile")
    if hard["accent_hit_rate"].get("loud", 1.0) == 0.0 and raw_max < TOP_TIER_MIN:
        lines.append(
            f"提示：硬校准下重音档命中率为 0，且原始事件最大仅 {raw_max}（<{TOP_TIER_MIN}）→ 映射饱和；"
            f"分位映射显示可辨 {quant['distinguishable_levels']} 档，可能掩盖饱和，请对照上方原事件。"
        )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="velocity_notes.report", description="比较硬校准与分位映射，并检查映射饱和"
    )
    parser.add_argument("scenario", type=Path, help="练习场景 JSON")
    args = parser.parse_args(argv)
    chart, _ = load_scenario(args.scenario)
    pad = Pad(**asdict(chart.pad))
    print(format_report(chart, build_report(chart, pad)))


if __name__ == "__main__":
    main()
