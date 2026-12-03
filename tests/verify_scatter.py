#!/usr/bin/env python3
"""独立检验：从场景 + 记录输入重算力度误差散点，并与项目实现逐点对照。

独立之处：不调用项目内的映射代码，而是用公开公式手工重算——
    raw        = round(127 * strength)     （健康鼓垫，灵敏度 1.0）
    calibrated = raw / 127                 （硬校准）
    error      = calibrated - target
再把重算结果与项目实现（Game -> scatter）比较，并输出至少一项
带全部中间值、可用计算器人工核对的结果。

用法：python tests/verify_scatter.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from velocity_notes.chart import load_scenario  # noqa: E402
from velocity_notes.calibration import HardMapping  # noqa: E402
from velocity_notes.game import Game  # noqa: E402
from velocity_notes.pads import Pad  # noqa: E402
from velocity_notes.scatter import first_divergence  # noqa: E402

SCENARIO = ROOT / "velocity_notes" / "data" / "scenarios" / "alternating_basic.json"
RECORDING = ROOT / "velocity_notes" / "data" / "recordings" / "round_001.json"


def main() -> int:
    chart, spec = load_scenario(SCENARIO)
    recording = json.loads(RECORDING.read_text(encoding="utf-8"))
    pad_spec = spec["pad"]
    assert pad_spec["sensitivity"] == 1.0 and not pad_spec["top_tier_missing"], (
        "该记录基于健康鼓垫，独立公式才成立"
    )

    # 项目实现：游戏逻辑推进整轮，得到本轮力度误差散点
    game = Game(chart, Pad(**pad_spec), HardMapping())
    game.start()
    for hit in recording["hits"]:
        game.strike(hit["strength"], hit["time"])
    project_points = {p.index: p for p in game.scatter()}

    # 独立重算：只从输入 JSON 出发
    rows = []
    failures = []
    for hit in recording["hits"]:
        note = chart.notes[hit["index"]]
        raw = round(127 * hit["strength"])
        calibrated = min(1.0, raw / 127)
        error = calibrated - note.target
        rows.append((hit["index"], raw, calibrated, note.target, error))
        p = project_points[hit["index"]]
        if abs(p.actual - calibrated) > 1e-12 or abs(p.error - error) > 1e-12:
            failures.append(hit["index"])

    print("序号  原始力度  校准值     目标   误差")
    for idx, raw, cal, target, err in rows:
        print(f"#{idx:<3} raw={raw:<4} cal={cal:.6f} target={target:.2f} error={err:+.6f}")

    # 可人工核对的一项：#7，strength 0.9 -> raw 114 -> 114/127 - 0.85
    row7 = next(r for r in rows if r[0] == 7)
    hand = 114 / 127 - 0.85
    print(f"\n人工核对 #7：0.9*127=114.3→raw 114；114/127={114 / 127:.6f}；"
          f"误差=114/127-0.85={hand:+.6f}")
    assert abs(row7[4] - hand) < 1e-12

    divergence = first_divergence(list(project_points.values()), chart.velocity_tolerance)
    print(f"最早分歧位置：#{divergence}（力度容差 ±{chart.velocity_tolerance}）")
    assert divergence == 4, divergence

    if failures:
        print(f"对照失败，序号：{failures}")
        return 1
    print(f"OK：{len(rows)} 个散点与项目实现一致；#7 可人工核对；最早分歧 #4。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
