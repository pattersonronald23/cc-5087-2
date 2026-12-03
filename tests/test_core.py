"""核心逻辑测试：python tests/test_core.py 或 python -m unittest tests.test_core"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from velocity_notes.calibration import (  # noqa: E402
    HardMapping,
    QuantileMapping,
    accent_hit_rate,
    distinguishable_levels,
)
from velocity_notes.chart import Chart, Note, PadSpec, load_scenario  # noqa: E402
from velocity_notes.game import Game  # noqa: E402
from velocity_notes.pads import Pad, TOP_TIER_MIN  # noqa: E402
from velocity_notes.report import build_report, perfect_play_events  # noqa: E402
from velocity_notes.scatter import ScatterPoint, first_divergence  # noqa: E402

DATA = ROOT / "velocity_notes" / "data"
SCENARIOS = DATA / "scenarios"


def make_chart(n=5, bpm=120.0, timing_window=0.15, velocity_tolerance=0.2) -> Chart:
    beat = 60.0 / bpm
    targets = {"soft": 0.3, "loud": 0.85}
    notes = tuple(
        Note(index=i, time=2.0 + i * beat, accent="soft" if i % 2 == 0 else "loud",
             target=targets["soft" if i % 2 == 0 else "loud"])
        for i in range(n)
    )
    return Chart(
        name="test", bpm=bpm, notes=notes,
        timing_window=timing_window, velocity_tolerance=velocity_tolerance,
        pad=PadSpec(), mapping="hard",
    )


class TestPad(unittest.TestCase):
    def test_low_sensitivity_pad_covers_half_range(self):
        """低灵敏度鼓垫只覆盖半量程：全力一击也只有约 127/2。"""
        pad = Pad(sensitivity=0.5)
        self.assertEqual(pad.strike(1.0), 64)  # round(127 * 0.5)
        self.assertEqual(Pad().strike(1.0), 127)
        self.assertLessEqual(max(pad.reference_samples()), 64)

    def test_top_tier_missing_caps_raw(self):
        pad = Pad(top_tier_missing=True)
        self.assertEqual(pad.strike(1.0), TOP_TIER_MIN - 1)
        self.assertEqual(Pad().strike(1.0), 127)


class TestVolumeSeparation(unittest.TestCase):
    def test_volume_does_not_change_velocity_judgement(self):
        """设备音量与输入力度分开调：响度变小不能自动判成轻击。"""
        chart = make_chart()
        results = []
        for volume in (1.0, 0.05):
            game = Game(chart, Pad(volume=volume), HardMapping())
            game.start()
            results.append(game.strike(0.85, 2.0))
        loud, quiet = results
        self.assertEqual(loud.raw, quiet.raw)
        self.assertEqual(loud.calibrated, quiet.calibrated)
        self.assertEqual(loud.velocity_ok, quiet.velocity_ok)
        self.assertEqual(quiet.raw, 108)  # round(127 * 0.85)，与音量无关


class TestSeparateScoring(unittest.TestCase):
    def test_timing_and_velocity_scored_separately(self):
        """时间正确和力度正确分别计分。"""
        chart = make_chart(n=5)
        game = Game(chart, Pad(), HardMapping())
        game.start()
        r0 = game.strike(0.30, 2.00)  # 时间对、力度对
        r1 = game.strike(0.30, 2.51)  # 时间对、力度错（应为重）
        r2 = game.strike(0.30, 3.20)  # 时间错（偏晚 0.20s）、力度对
        r3 = game.strike(0.30, 3.70)  # 时间错、力度错
        game.update(4.0 + 0.16)       # #4 漏击

        self.assertTrue(r0.timing_ok and r0.velocity_ok)
        self.assertTrue(r1.timing_ok and not r1.velocity_ok)
        self.assertTrue(r2.velocity_ok and not r2.timing_ok)
        self.assertFalse(r3.timing_ok or r3.velocity_ok)
        self.assertEqual(game.timing_score, 2)    # #0 #1
        self.assertEqual(game.velocity_score, 2)  # #0 #2
        self.assertEqual(game.misses, frozenset({4}))
        self.assertEqual(game.state, "finished")


class TestSaturation(unittest.TestCase):
    def test_top_tier_missing_saturates_hard_mapping(self):
        """失去最高一档的鼓垫：硬校准重音命中率归零，分位映射掩盖饱和，原事件顶格。"""
        chart, _ = load_scenario(SCENARIOS / "control_top_tier_missing.json")
        pad = Pad(sensitivity=1.0, top_tier_missing=True)
        report = build_report(chart, pad)
        rows = {r["mapping"]: r for r in report["rows"]}

        self.assertEqual(rows["hard"]["accent_hit_rate"]["loud"], 0.0)
        self.assertEqual(rows["quantile"]["accent_hit_rate"]["loud"], 1.0)
        self.assertEqual(rows["hard"]["distinguishable_levels"], 2)
        self.assertEqual(rows["quantile"]["distinguishable_levels"], 3)

        events = report["events"]
        self.assertEqual(len(events), len(chart.notes))  # 原事件完整保留
        self.assertEqual(max(e.raw for e in events), TOP_TIER_MIN - 1)
        self.assertTrue(all(e.raw == TOP_TIER_MIN - 1 for e in events if e.accent == "loud"))

    def test_low_sensitivity_pad_under_hard_mapping(self):
        """半量程鼓垫：硬校准连轻重两档都保不住，分位映射恢复三档。"""
        chart, _ = load_scenario(SCENARIOS / "control_low_sensitivity.json")
        pad = Pad(sensitivity=0.5)
        events = perfect_play_events(chart, pad)
        hard, quant = HardMapping(), QuantileMapping(pad.reference_samples())

        self.assertLess(hard.calibrate(pad.strike(1.0)), 0.51)
        self.assertEqual(quant.calibrate(pad.strike(1.0)), 1.0)
        self.assertEqual(accent_hit_rate(events, hard)["loud"], 0.0)
        self.assertEqual(accent_hit_rate(events, quant)["loud"], 1.0)
        self.assertEqual(distinguishable_levels(events, hard)[0], 1)
        self.assertEqual(distinguishable_levels(events, quant)[0], 3)


class TestDistinguishableLevels(unittest.TestCase):
    def test_held_out_accents_decide_levels_on_healthy_pad(self):
        """健康鼓垫：两种映射都能由留出重音判出三档，四档不可辨。"""
        chart, _ = load_scenario(SCENARIOS / "alternating_basic.json")
        events = perfect_play_events(chart, Pad())
        for mapping in (HardMapping(), QuantileMapping(Pad().reference_samples())):
            best, accuracies = distinguishable_levels(events, mapping)
            self.assertEqual(best, 3)
            self.assertGreaterEqual(accuracies[3], 0.75)
            self.assertLess(accuracies[4], 0.75)


class TestScatter(unittest.TestCase):
    def test_first_divergence(self):
        points = [
            ScatterPoint(0, 0.3, 0.31, 0.01, 0.0),
            ScatterPoint(1, 0.85, 0.80, -0.05, 0.0),
            ScatterPoint(2, 0.3, 0.62, 0.32, 0.0),
            ScatterPoint(3, 0.85, 0.40, -0.45, 0.0),
        ]
        self.assertEqual(first_divergence(points, 0.2), 2)
        self.assertIsNone(first_divergence(points[:2], 0.2))


class TestPauseRetry(unittest.TestCase):
    def test_pause_blocks_strikes_and_retry_resets_round(self):
        chart = make_chart()
        game = Game(chart, Pad(), HardMapping())
        game.start()
        game.strike(0.3, 2.0)
        game.pause()
        self.assertIsNone(game.strike(0.3, 2.5))
        game.resume()
        self.assertIsNotNone(game.strike(0.85, 2.5))
        self.assertEqual(len(game.scatter()), 2)

        game.retry()
        self.assertEqual(game.state, "running")
        self.assertEqual(game.results, [])
        self.assertEqual(game.timing_score, 0)
        self.assertEqual(game.velocity_score, 0)
        self.assertEqual(game.scatter(), [])


class TestControlScenarios(unittest.TestCase):
    def test_controls_change_exactly_one_condition(self):
        """对照场景与练习场景相比，一次只改一个条件（场景名除外）。"""
        base = json.loads((SCENARIOS / "alternating_basic.json").read_text(encoding="utf-8"))
        expected = {
            "control_low_sensitivity.json": ("pad", "sensitivity"),
            "control_top_tier_missing.json": ("pad", "top_tier_missing"),
        }
        for filename, changed_path in expected.items():
            control = json.loads((SCENARIOS / filename).read_text(encoding="utf-8"))
            diffs = sorted(_diff_paths(base, control))
            self.assertEqual(diffs, [changed_path], filename)

    def test_recording_matches_base_scenario(self):
        recording = json.loads((DATA / "recordings" / "round_001.json").read_text(encoding="utf-8"))
        chart, _ = load_scenario(SCENARIOS / f"{recording['scenario']}.json")
        self.assertEqual(len(recording["hits"]), len(chart.notes))
        for hit in recording["hits"]:
            note = chart.notes[hit["index"]]
            self.assertLessEqual(abs(hit["time"] - note.time), chart.timing_window)


def _diff_paths(a, b, prefix=()):
    if isinstance(a, dict) and isinstance(b, dict):
        for key in a.keys() | b.keys():
            if key == "name":  # 场景名只是标签，不算条件
                continue
            yield from _diff_paths(a.get(key), b.get(key), prefix + (key,))
    elif a != b:
        yield prefix


if __name__ == "__main__":
    unittest.main(verbosity=2)
