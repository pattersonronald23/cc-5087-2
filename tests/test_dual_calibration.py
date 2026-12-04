"""双方案校准原型的核心测试：线性/分位曲线、分方向错判、实测选型矩阵、
换设备衔接、带拍位的散点记录、听辨反馈相符，以及低灵敏度半量程的
时间/力度分别计分复查。

用法：python tests/test_dual_calibration.py
"""
import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from velocity_notes.audio import CuePlayer, RecordingCuePlayer, cue_for_result, render_wav  # noqa: E402
from velocity_notes.calibration import (  # noqa: E402
    AccentEvent,
    HardMapping,
    HardwareCalibration,
    HardwareLinearMapping,
    LinearMapping,
    QuantileMapping,
    SampleAdequacy,
    audit_accent_errors,
    audit_scatter_velocity_errors,
    select_calibration,
)
from velocity_notes.chart import DATA_DIR, load_scenario  # noqa: E402
from velocity_notes.devices import (  # noqa: E402
    CalibrationHandoff,
    DecisionLog,
    add_hard_supplement,
    build_new_narrow_session,
    build_old_soft_session,
    build_weak_soft_session,
    false_reward_probe,
    histogram_similarity,
    run_condition,
)
from velocity_notes.evidence import build_evidence  # noqa: E402
from velocity_notes.game import Game, HitResult  # noqa: E402
from velocity_notes.pads import Pad  # noqa: E402
from velocity_notes.replay import (  # noqa: E402
    build_scatter_record,
    compare_two_curves,
    dual_rule_check,
    load_scatter_record,
    replay_recording,
    save_scatter_record,
)
from velocity_notes.scatter import ScatterPoint  # noqa: E402

SCENARIOS = DATA_DIR / "scenarios"
RECORDING = DATA_DIR / "recordings" / "round_001.json"


def load_common_chart():
    return load_scenario(SCENARIOS / "alternating_basic.json")[0]


def load_recording():
    return json.loads(RECORDING.read_text(encoding="utf-8"))


class TestLinearCurves(unittest.TestCase):
    def test_default_hard_mapping_is_fixed_physical_threshold(self):
        m = HardMapping()
        self.assertIsInstance(m, LinearMapping)
        self.assertEqual(m.name, "hard")
        self.assertAlmostEqual(m.calibrate(108), 108 / 127)
        self.assertEqual(m.calibrate(200), 1.0)
        self.assertEqual(m.calibrate(-5), 0.0)

    def test_hardware_calibration_scales_narrow_pad_to_unified(self):
        cal = HardwareCalibration(full_scale_raw=64, device="new_pad_narrow")
        m = HardwareLinearMapping(cal)
        pad = Pad(sensitivity=0.5)
        soft_raw = pad.strike(0.30)   # 19
        loud_raw = pad.strike(0.85)   # 54
        self.assertEqual(pad.strike(1.0), 64)
        self.assertAlmostEqual(m.calibrate(soft_raw), soft_raw / 64, places=6)
        self.assertAlmostEqual(m.calibrate(loud_raw), loud_raw / 64, places=6)
        # 换算后正好落在谱面目标 0.3 / 0.85 附近
        self.assertLess(abs(m.calibrate(soft_raw) - 0.3), 0.02)
        self.assertLess(abs(m.calibrate(loud_raw) - 0.85), 0.02)
        self.assertAlmostEqual(cal.convert(64), 1.0)


class TestHistogramPair(unittest.TestCase):
    def test_two_histograms_are_nearly_identical_but_metadata_differs(self):
        a = build_new_narrow_session()
        b = build_old_soft_session()
        self.assertEqual(len(a.raws), 40)
        self.assertEqual(len(b.raws), 40)
        sim = histogram_similarity(a.histogram(), b.histogram())
        self.assertGreaterEqual(sim, 0.9)
        self.assertIsNotNone(a.hardware_cal)
        self.assertEqual(a.hardware_cal.full_scale_raw, 64)
        self.assertIsNone(b.hardware_cal)
        # 两份直方图都只落在低原始码区间（形状陷阱）
        self.assertLess(max(a.raws), 64)
        self.assertLess(max(b.raws), 64)

    def test_hard_supplement_anchors_top_range(self):
        b = build_old_soft_session()
        self.assertEqual(b.hard_supplement, [])
        samples = add_hard_supplement(b)
        self.assertGreaterEqual(len(samples), 6)
        self.assertGreaterEqual(min(samples), 85)
        self.assertEqual(max(samples), 127)
        self.assertTrue(b.adequacy().sufficient)
        self.assertFalse(build_old_soft_session().adequacy().sufficient)

    def test_naive_quantile_on_soft_only_histogram_false_rewards(self):
        b = build_old_soft_session()
        probe = false_reward_probe(b)
        # 把弱音直方图直接做分位，顶部弱音被顶到最高档 → 轻击误奖
        self.assertGreater(probe["soft_false_rewards"], 0)
        self.assertEqual(probe["soft_total"], 40)


class TestDirectionalAudit(unittest.TestCase):
    def test_half_range_hard_mapping_misses_all_loud(self):
        chart = load_common_chart()
        pad = Pad(sensitivity=0.5)
        from velocity_notes.report import perfect_play_events

        events = perfect_play_events(chart, pad)
        audit = audit_accent_errors(events, HardMapping())
        self.assertEqual(audit.heavy_total, 8)
        self.assertEqual(audit.heavy_misses, 8)
        self.assertEqual(audit.heavy_miss_rate, 1.0)

    def test_audits_keep_two_error_directions_separate(self):
        # 构造“分位把弱音顶成重音”的样本：错误方向是 soft_false_reward
        soft_events = [AccentEvent(raw=r, accent="soft") for r in (20, 25, 30, 35, 40)]
        q = QuantileMapping([20, 25, 30, 35, 40])
        audit = audit_accent_errors(soft_events, q)
        self.assertGreater(audit.soft_false_rewards, 0)
        self.assertEqual(audit.heavy_misses, 0)
        # 散点容差审计同样分方向
        points = [
            ScatterPoint(0, 0.3, 0.95, 0.65, 0.0),   # 轻目标却严重偏高
            ScatterPoint(1, 0.85, 0.30, -0.55, 0.0),  # 重目标却严重偏低
        ]
        checked = audit_scatter_velocity_errors(points, 0.2)
        self.assertEqual(checked["soft_false_rewards"], 1)
        self.assertEqual(checked["heavy_velocity_misses"], 1)

    def test_selector_never_offsets_errors_against_each_other(self):
        # 线性曲线在该样本上重击全漏；分位虽然救了重击却制造轻击误奖 → 不能选分位
        events = [AccentEvent(raw=108, accent="loud"), AccentEvent(raw=108, accent="loud")]
        choice = select_calibration(
            events,
            linear_mapping=HardMapping(),
            quantile_mapping=QuantileMapping([108]),
            adequacy=SampleAdequacy(soft_count=10, hard_count=10),
            max_soft_false_rate=0.0,
        )
        # QuantileMapping([108]) 把 raw108 映到 1.0：loud 正确；但这里没有 soft 事件，
        # 因此按预算仍可选分位——改用含弱音误奖的场景验证拒绝逻辑：
        events2 = [
            AccentEvent(raw=108, accent="loud"),
            AccentEvent(raw=40, accent="soft"),
            AccentEvent(raw=42, accent="soft"),
        ]
        q_bad = QuantileMapping([40, 42, 108])  # 40→1/3≈.333 一档边界；42→2/3
        choice2 = select_calibration(
            events2,
            linear_mapping=HardMapping(),
            quantile_mapping=q_bad,
            adequacy=SampleAdequacy(soft_count=10, hard_count=10),
        )
        self.assertIn(choice2.status, ("selected", "undecided"))
        if choice2.status == "selected":
            self.assertEqual(choice2.scheme, "linear")


class TestConditionMatrix(unittest.TestCase):
    def _choice(self, condition, **kw):
        chart = load_common_chart()
        return run_condition(condition, chart, Pad(name="pad_A"), **kw)

    def test_healthy_common_sample_prefers_linear(self):
        choice = self._choice("common_alternating_healthy")
        self.assertEqual(choice.status, "selected")
        self.assertEqual(choice.scheme, "linear")
        self.assertIsInstance(choice.mapping, HardMapping)
        self.assertEqual(choice.linear_audit.heavy_misses, 0)
        self.assertEqual(choice.linear_audit.soft_false_rewards, 0)

    def test_hardware_calibrated_narrow_pad_uses_hardware_linear(self):
        session = build_new_narrow_session()
        choice = run_condition(
            "new_narrow_pad_hw_cal", load_common_chart(), session.pad(),
            hardware_cal=session.hardware_cal, adequacy=session.adequacy(),
        )
        self.assertEqual(choice.status, "selected")
        self.assertEqual(choice.scheme, "linear")
        self.assertIsInstance(choice.mapping, HardwareLinearMapping)
        self.assertEqual(choice.mapping.scale, 64)

    def test_soft_only_uncalibrated_stays_undecided(self):
        session = build_old_soft_session()
        choice = run_condition(
            "old_pad_soft_only_no_cal", load_common_chart(), session.pad(),
            quantile_samples=session.raws, adequacy=session.adequacy(),
        )
        self.assertEqual(choice.status, "undecided")
        self.assertIsNone(choice.mapping)
        self.assertIn("hard_supplement", choice.adequacy.missing())

    def test_after_hard_supplement_condition_becomes_selectable(self):
        session = build_old_soft_session()
        add_hard_supplement(session)
        choice = run_condition(
            "old_pad_after_hard_supplement", load_common_chart(), session.pad(),
            quantile_samples=session.all_reference_raws(), adequacy=session.adequacy(),
        )
        self.assertEqual(choice.status, "selected")

    def test_half_range_no_calibration_flips_to_quantile(self):
        choice = run_condition(
            "low_sensitivity_half_range_no_cal", load_common_chart(),
            Pad(name="pad_A", sensitivity=0.5),
        )
        self.assertEqual(choice.status, "selected")
        self.assertEqual(choice.scheme, "quantile")
        self.assertIsInstance(choice.mapping, QuantileMapping)
        self.assertGreater(choice.linear_audit.heavy_miss_rate, 0.2)
        self.assertEqual(choice.quantile_audit.heavy_misses, 0)
        self.assertEqual(choice.quantile_audit.soft_false_rewards, 0)

    def test_top_tier_missing_flips_to_quantile(self):
        choice = run_condition(
            "top_tier_missing", load_common_chart(),
            Pad(name="pad_A", top_tier_missing=True),
        )
        self.assertEqual(choice.scheme, "quantile")
        self.assertEqual(choice.linear_audit.heavy_misses, 3)  # 留出 3 个重音全漏

    def test_insufficient_soft_samples_allows_undecided(self):
        session = build_weak_soft_session()
        choice = run_condition(
            "midswitch_weak_samples", load_common_chart(), session.pad(),
            quantile_samples=session.raws, adequacy=session.adequacy(),
        )
        self.assertEqual(choice.status, "undecided")
        self.assertIn("soft_samples", choice.adequacy.missing())


class TestHandoffAndLog(unittest.TestCase):
    def test_swap_device_preserves_round(self):
        chart = load_common_chart()
        game = Game(chart, Pad(), HardMapping())
        game.start()
        r0 = game.strike(0.30, 2.0)
        self.assertIsNotNone(r0)
        game.swap_device(Pad(sensitivity=0.5), QuantileMapping(Pad(sensitivity=0.5).reference_samples()),
                         status="selected:quantile")
        self.assertEqual(len(game.results), 1)
        self.assertEqual(game.timing_score, 1)
        self.assertEqual(game.velocity_score, 1)
        r1 = game.strike(0.85, 2.5)  # #1 重音，新曲线判定
        self.assertIsNotNone(r1)
        self.assertEqual(r1.note_index, 1)
        self.assertEqual(len(game.results), 2)
        self.assertEqual(game.calibration_status, "selected:quantile")

    def test_handoff_and_decision_log_roundtrip(self):
        handoff = CalibrationHandoff()
        session = build_new_narrow_session()
        choice = run_condition(
            "new_narrow_pad_hw_cal", load_common_chart(), session.pad(),
            hardware_cal=session.hardware_cal, adequacy=session.adequacy(),
        )
        entry = handoff.record(at_game_time=3.5, beat=11, from_device="pad_A",
                               session=session, choice=choice)
        self.assertEqual(entry.beat, 11)
        self.assertEqual(len(handoff.entries), 1)

        log = DecisionLog()
        log.add("condition_x", choice)
        with tempfile.TemporaryDirectory() as tmp:
            path = log.save(Path(tmp) / "decision_log.json")
            loaded = DecisionLog.load(path)
            self.assertEqual(loaded.records[0]["condition"], "condition_x")
            self.assertEqual(loaded.records[0]["choice"]["scheme"], "linear")


class TestScatterRecordsWithBeatRefs(unittest.TestCase):
    def test_replay_record_points_reference_beats(self):
        chart = load_common_chart()
        recording = load_recording()
        game = replay_recording(chart, recording, Pad(), HardMapping())
        record = build_scatter_record(
            chart, game, mapping_name="hard",
            source_recording="recordings/round_001.json", pad=Pad(),
        )
        self.assertEqual(len(record["points"]), 16)
        for point in record["points"]:
            note = chart.notes[point["index"]]
            self.assertEqual(point["beat"], chart.beat_slot(note))
            self.assertEqual(point["pattern_step"], chart.pattern_step(note))
            self.assertAlmostEqual(point["note_time"], note.time)
            self.assertIn(point["accent"], ("soft", "loud"))
        self.assertEqual(record["first_divergence"], 4)
        with tempfile.TemporaryDirectory() as tmp:
            path = save_scatter_record(record, Path(tmp) / "scatter.json")
            loaded = load_scatter_record(path)
            self.assertEqual(loaded["points"][4]["index"], 4)
            self.assertEqual(loaded["points"][4]["beat"], chart.beat_slot(chart.notes[4]))

    def test_game_scatter_carries_beat_fields(self):
        chart = load_common_chart()
        game = Game(chart, Pad(), HardMapping())
        game.start()
        game.strike(0.30, chart.notes[0].time)
        p = game.scatter()[0]
        self.assertEqual(p.beat, chart.beat_slot(chart.notes[0]))
        self.assertEqual(p.pattern_step, 0)
        self.assertTrue(p.timing_ok and p.velocity_ok)

    def test_dual_curve_comparison_keeps_timing_axis_fixed(self):
        chart = load_common_chart()
        comparison = compare_two_curves(chart, load_recording(), Pad(sensitivity=0.5))
        self.assertEqual(
            comparison["scores"]["hard"]["timing"],
            comparison["scores"]["quantile"]["timing"],
        )
        self.assertGreater(
            comparison["scores"]["quantile"]["velocity"],
            comparison["scores"]["hard"]["velocity"],
        )
        for row in comparison["rows"]:
            self.assertIn("beat", row)
            self.assertIn("hard", row) and self.assertIn("quantile", row)


class TestAudioConformance(unittest.TestCase):
    def _result(self, calibrated, accent_target_index=0):
        return HitResult(
            note_index=0, raw=round(calibrated * 127), calibrated=calibrated,
            timing_error=0.0, velocity_error=calibrated - 0.3,
            timing_ok=True, velocity_ok=abs(calibrated - 0.3) <= 0.2,
        )

    def test_cue_matches_perfect_soft_and_loud(self):
        chart = load_common_chart()
        soft_note = chart.notes[0]
        loud_note = chart.notes[1]
        soft_cue = cue_for_result(
            HitResult(0, 38, 38 / 127, 0.0, 38 / 127 - 0.3, True, True), soft_note)
        loud_cue = cue_for_result(
            HitResult(1, 108, 108 / 127, 0.0, 108 / 127 - 0.85, True, True), loud_note)
        self.assertEqual(soft_cue.category, "soft")
        self.assertTrue(soft_cue.matches_note)
        self.assertEqual(loud_cue.category, "loud")
        self.assertTrue(loud_cue.matches_note)
        self.assertGreater(loud_cue.gain, soft_cue.gain)

    def test_wav_render_is_valid_and_recorder_captures(self):
        chart = load_common_chart()
        cue = cue_for_result(
            HitResult(0, 38, 38 / 127, 0.0, 0.0, True, True), chart.notes[0])
        data = render_wav(cue)
        self.assertTrue(data.startswith(b"RIFF") and data[8:12] == b"WAVE")
        player = RecordingCuePlayer()
        self.assertIsInstance(player, CuePlayer)
        player.play(cue)
        self.assertEqual(player.cues, [cue])

    def test_dual_rule_check_passes_and_cues_match(self):
        rows = dual_rule_check(load_common_chart(), Pad())
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(r["both_rules_pass"] for r in rows))
        self.assertTrue(all(r["cue_matches_note"] for r in rows))
        categories = [r["cue_category"] for r in rows]
        self.assertEqual(categories[0], "soft")
        self.assertEqual(categories[1], "loud")


class TestLowSensitivitySeparateScoring(unittest.TestCase):
    def test_scatter_recheck_timing_and_velocity_scored_separately(self):
        chart = load_common_chart()
        recording = load_recording()
        hard_game = replay_recording(chart, recording, Pad(sensitivity=0.5), HardMapping())
        quant_game = replay_recording(
            chart, recording, Pad(sensitivity=0.5),
            QuantileMapping(Pad(sensitivity=0.5).reference_samples()),
        )
        # 同一敲击时刻：时间判定只取决于时刻，两条曲线得分必须一致且很高
        self.assertEqual(hard_game.timing_score, quant_game.timing_score)
        self.assertEqual(hard_game.timing_score, 16)
        # 力度轴：硬线性在半量程垫上大量漏判，分位恢复
        self.assertLess(hard_game.velocity_score, quant_game.velocity_score)
        hard_audit = audit_scatter_velocity_errors(hard_game.scatter(), chart.velocity_tolerance)
        quant_audit = audit_scatter_velocity_errors(quant_game.scatter(), chart.velocity_tolerance)
        # 硬线性在半量程垫上把 8 个重音全部判漏（设备压缩，与玩家无关）
        self.assertEqual(hard_audit["heavy_velocity_misses"], 8)
        # 分位恢复 7 个被压缩的重音，只剩记录里真实错击 #9（强度 0.45）
        self.assertEqual(quant_audit["heavy_velocity_misses"], 1)
        q_points = {p.index: p for p in quant_game.scatter()}
        self.assertFalse(q_points[9].velocity_ok)  # #9 应重却只打 0.45
        self.assertFalse(q_points[4].velocity_ok)  # #4 应轻却打 0.62
        for idx in (1, 3, 5, 7, 11, 13, 15):
            self.assertTrue(q_points[idx].velocity_ok, f"#{idx} 应被分位恢复")
        # 时间轴：同一时刻回放，16 击全部时间正确，且不随曲线改变
        self.assertEqual(hard_game.timing_score, 16)
        self.assertTrue(all(p.timing_ok for p in quant_game.scatter()))


class TestEvidencePipeline(unittest.TestCase):
    def test_build_evidence_artifacts_and_conclusions(self):
        result = build_evidence()
        s = result["summary"]
        self.assertEqual(s["default_strategy"]["default_curve"], "linear")
        self.assertTrue(s["dual_rule_check"]["all_both_rules_pass"])
        self.assertTrue(s["dual_rule_check"]["all_cues_match_note"])
        self.assertTrue(s["separate_scoring_check"]["requirement_met"])
        self.assertTrue(s["separate_scoring_check"]["timing_axis_invariant_to_curve"])
        self.assertTrue(s["separate_scoring_check"]["velocity_axis_recovered_by_quantile"])
        choices = s["condition_choices"]
        self.assertEqual(choices["low_sensitivity_half_range_no_cal"]["scheme"], "quantile")
        self.assertEqual(choices["old_pad_soft_only_no_cal"]["status"], "undecided")
        self.assertGreaterEqual(s["histogram_pair_similarity"], 0.9)
        self.assertTrue(result["summary_path"].exists())
        self.assertTrue(result["decision_log_path"].exists())
        self.assertTrue(result["sessions_path"].exists())
        for rel in s["replay_artifacts"]:
            self.assertTrue((ROOT / "velocity_notes" / rel).exists(), rel)


if __name__ == "__main__":
    unittest.main(verbosity=2)
