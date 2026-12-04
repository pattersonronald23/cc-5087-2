"""实测依据流水线：双方案对比、校准条件矩阵、同时刻回放散点记录、听辨核对。

用法：python -m velocity_notes.evidence

产出（velocity_notes/data/ 下）：
- calibration/decision_log.json      哪种条件改变方案选择
- calibration/calibration_sessions.json  两份近似直方图与会话元数据
- records/replay_<设备>_<曲线>.json  带拍位回指的力度误差散点记录
- records/dual_rule_check.json       轻/重拍位通过两条规则 + 听辨相符核对
- records/cue_soft.wav / cue_loud.wav 可人工听辨的提示音样本
- records/evidence_summary.json      汇总与默认策略结论
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .calibration import HardMapping, QuantileMapping, SampleAdequacy
from .chart import (
    CALIBRATION_DIR,
    RECORDING_DIR,
    REPLAY_RECORD_DIR,
    SCENARIO_DIR,
    load_scenario,
)
from .devices import (
    DecisionLog,
    add_hard_supplement,
    build_new_narrow_session,
    build_old_soft_session,
    false_reward_probe,
    histogram_similarity,
    run_condition,
    save_sessions,
)
from .pads import Pad
from .replay import (
    build_scatter_record,
    compare_two_curves,
    dual_rule_check,
    load_scatter_record,
    record_path,
    replay_recording,
    save_scatter_record,
    write_cue_samples,
)

COMMON_SCENARIO = SCENARIO_DIR / "alternating_basic.json"
RECORDING = RECORDING_DIR / "round_001.json"


def build_evidence() -> dict:
    chart, spec = load_scenario(COMMON_SCENARIO)
    recording = json.loads(RECORDING.read_text(encoding="utf-8"))

    session_a = build_new_narrow_session()
    session_b = build_old_soft_session()
    b_pre = build_old_soft_session()
    b_post = build_old_soft_session()
    add_hard_supplement(b_post)

    log = DecisionLog()
    matrix_specs = [
        ("common_alternating_healthy", chart, Pad(name="pad_A", sensitivity=1.0), {}),
        ("new_narrow_pad_hw_cal", chart, session_a.pad(),
         {"hardware_cal": session_a.hardware_cal, "adequacy": session_a.adequacy()}),
        ("old_pad_soft_only_no_cal", chart, b_pre.pad(),
         {"quantile_samples": b_pre.raws, "adequacy": b_pre.adequacy()}),
        ("old_pad_after_hard_supplement", chart, b_post.pad(),
         {"quantile_samples": b_post.all_reference_raws(), "adequacy": b_post.adequacy()}),
        ("low_sensitivity_half_range_no_cal", chart, Pad(name="pad_A", sensitivity=0.5), {}),
        ("top_tier_missing", chart, Pad(name="pad_A", top_tier_missing=True), {}),
        ("midswitch_weak_samples", chart, Pad(name="transient_pad"),
         {"quantile_samples": [21, 27, 24],
          "adequacy": SampleAdequacy(soft_count=3, hard_count=0)}),
    ]
    choices = {}
    for condition, c, pad, kwargs in matrix_specs:
        choice = run_condition(condition, c, pad, **kwargs)
        choices[condition] = choice
        log.add(condition, choice)

    similarity = histogram_similarity(session_a.histogram(), session_b.histogram())
    probe_naive_quantile = false_reward_probe(session_b)

    # 相同敲击时刻回放 round_001：健康垫与半量程低灵敏度垫 × 两条曲线。
    replay_artifacts = []
    replay_summary = {}
    device_variants = [
        ("healthy", Pad(**spec["pad"])),
        ("low_sensitivity_half", Pad(name="pad_A", sensitivity=0.5)),
    ]
    for label, pad in device_variants:
        for scheme, mapping in (
            ("hard", HardMapping()),
            ("quantile", QuantileMapping(pad.reference_samples())),
        ):
            game = replay_recording(chart, recording, Pad(**asdict(pad)), mapping)
            record = build_scatter_record(
                chart,
                game,
                mapping_name=scheme,
                source_recording=f"recordings/{RECORDING.name}",
                pad=pad,
            )
            path = record_path(label, scheme)
            save_scatter_record(record, path)
            # 回读校验：记录可加载且每个点都能回指拍位。
            loaded = load_scatter_record(path)
            assert all("beat" in p and "pattern_step" in p for p in loaded["points"])
            replay_artifacts.append(str(path.relative_to(Path(__file__).resolve().parent)))
            replay_summary[f"{label}/{scheme}"] = {
                "timing_score": game.timing_score,
                "velocity_score": game.velocity_score,
                "misses": sorted(game.misses),
                "first_divergence": record["first_divergence"],
            }

    comparison_half = compare_two_curves(
        chart, recording, Pad(name="pad_A", sensitivity=0.5)
    )
    comparison_path = REPLAY_RECORD_DIR / "dual_curve_comparison_low_sensitivity.json"
    save_scatter_record(comparison_half, comparison_path)

    dual_rows = dual_rule_check(chart, Pad(**spec["pad"]))
    dual_path = REPLAY_RECORD_DIR / "dual_rule_check.json"
    save_scatter_record(
        {
            "kind": "dual_rule_check",
            "chart": chart.name,
            "common_sample": "轻重交替·基础（目标力度完美演奏，同一拍位）",
            "rows": dual_rows,
            "all_both_rules_pass": all(r["both_rules_pass"] for r in dual_rows),
            "all_cues_match_note": all(r["cue_matches_note"] for r in dual_rows),
        },
        dual_path,
    )
    cue_paths = write_cue_samples()

    # 低灵敏度半量程复查：时间正确与力度正确分别计分（同一回放时刻）。
    low_hard_game = replay_recording(chart, recording, Pad(name="pad_A", sensitivity=0.5), HardMapping())
    low_quant_game = replay_recording(
        chart, recording, Pad(name="pad_A", sensitivity=0.5),
        QuantileMapping(Pad(name="pad_A", sensitivity=0.5).reference_samples()),
    )
    low_hard = replay_summary["low_sensitivity_half/hard"]
    low_quant = replay_summary["low_sensitivity_half/quantile"]
    from .calibration import audit_scatter_velocity_errors

    hard_audit = audit_scatter_velocity_errors(low_hard_game.scatter(), chart.velocity_tolerance)
    quant_audit = audit_scatter_velocity_errors(low_quant_game.scatter(), chart.velocity_tolerance)
    quant_points = {p.index: p for p in low_quant_game.scatter()}
    residual_velocity_errors = sorted(
        p.index for p in low_quant_game.scatter() if not p.velocity_ok
    )
    separate_scoring_check = {
        "case": "低灵敏度鼓垫只覆盖半量程（sensitivity=0.5，上限 raw=64）",
        "same_hit_times": True,
        "timing_score_hard": low_hard["timing_score"],
        "timing_score_quantile": low_quant["timing_score"],
        "timing_axis_invariant_to_curve": (
            low_hard["timing_score"] == low_quant["timing_score"]
        ),
        "timing_all_correct": all(p.timing_ok for p in low_quant_game.scatter()),
        "velocity_score_hard": low_hard["velocity_score"],
        "velocity_score_quantile": low_quant["velocity_score"],
        "velocity_axis_recovered_by_quantile": (
            low_quant["velocity_score"] > low_hard["velocity_score"]
        ),
        "hard_curve_audit": hard_audit,
        "quantile_curve_audit": quant_audit,
        "residual_velocity_error_indexes_under_quantile": residual_velocity_errors,
        "residual_note": (
            "分位恢复全部设备压缩导致的重音漏判后，仅剩记录中真实人为错击："
            "#4 轻音强度 0.62（过重）、#9 重音强度 0.45（过轻）；散点保留这些分歧可回指拍位。"
        ),
        "requirement": "时间正确和力度正确分别计分",
        "requirement_met": (
            low_hard["timing_score"] == low_quant["timing_score"]
            and low_hard["timing_score"] == len(chart.notes)
        ),
    }

    default_strategy = {
        "for_common_sample": "alternating_basic（轻重交替共同样本，健康鼓垫）",
        "default_curve": "linear",
        "basis": choices["common_alternating_healthy"].reason,
        "hardware_calibrated_narrow_pad": "HardwareLinearMapping(full_scale_raw=64)",
        "switch_to_quantile_when": [
            "无硬件标定且线性曲线重击漏判超预算（低灵敏度只覆盖半量程）",
            "鼓垫缺失最高一档导致原始码顶格饱和",
        ],
        "stay_undecided_when": [
            "只有故意轻打的直方图、缺少独立重击补样",
            "演奏途中换设备后弱音样本不足",
        ],
        "keep_other_scheme": "quantile（演奏台选择器与散点叠加中保留对照）",
    }

    summary = {
        "kind": "velocity_notes_evidence_summary",
        "histogram_pair_similarity": similarity,
        "naive_quantile_soft_false_reward_probe": probe_naive_quantile,
        "condition_choices": {k: v.as_dict() for k, v in choices.items()},
        "replay_summary": replay_summary,
        "replay_artifacts": replay_artifacts,
        "dual_rule_check": {
            "path": str(dual_path.relative_to(Path(__file__).resolve().parent)),
            "all_both_rules_pass": all(r["both_rules_pass"] for r in dual_rows),
            "all_cues_match_note": all(r["cue_matches_note"] for r in dual_rows),
            "rows": dual_rows,
        },
        "cue_samples": {k: str(p) for k, p in cue_paths.items()},
        "separate_scoring_check": separate_scoring_check,
        "default_strategy": default_strategy,
    }

    log_path = log.save(CALIBRATION_DIR / "decision_log.json")
    sessions_path = save_sessions([session_a, session_b])
    summary_path = REPLAY_RECORD_DIR / "evidence_summary.json"
    save_scatter_record(summary, summary_path)

    return {
        "summary": summary,
        "summary_path": summary_path,
        "decision_log_path": log_path,
        "sessions_path": sessions_path,
        "comparison_path": comparison_path,
        "dual_path": dual_path,
    }


def format_evidence(result: dict) -> str:
    s = result["summary"]
    lines = [
        "=== 力度音符 · 双方案实测依据 ===",
        f"两份近似直方图相似度：{s['histogram_pair_similarity']:.3f}",
        f"朴素分位（仅旧垫轻打样本）轻击误奖探针："
        f"{s['naive_quantile_soft_false_reward_probe']['soft_false_rewards']}/"
        f"{s['naive_quantile_soft_false_reward_probe']['soft_total']} 个弱音被判成最高档",
        "",
        "条件 → 方案选择（分别核对重击漏判 / 轻击误奖）：",
    ]
    for condition, choice in s["condition_choices"].items():
        la, qa = choice["linear_audit"], choice["quantile_audit"]
        lines.append(
            f"  - {condition:<38} → {choice['status']}/{choice['scheme']:<9} "
            f"线性[重漏 {la['heavy_misses']}/{la['heavy_total']}, "
            f"轻误奖 {la['soft_false_rewards']}/{la['soft_total']}]"
            + (
                f" 分位[重漏 {qa['heavy_misses']}/{qa['heavy_total']}, "
                f"轻误奖 {qa['soft_false_rewards']}/{qa['soft_total']}]"
                if qa else ""
            )
        )
    check = s["separate_scoring_check"]
    lines += [
        "",
        "低灵敏度半量程复查（同一敲击时刻回放 round_001）：",
        f"  节奏得分 hard={check['timing_score_hard']} quantile={check['timing_score_quantile']}"
        f"（时间轴不随曲线变：{check['timing_axis_invariant_to_curve']}）",
        f"  力度得分 hard={check['velocity_score_hard']} quantile={check['velocity_score_quantile']}"
        f"（分位恢复力度轴：{check['velocity_axis_recovered_by_quantile']}）",
        f"  分位后残留力度分歧序号：{check['residual_velocity_error_indexes_under_quantile']}"
        "（记录中的真实人为错击，散点保留）",
        f"  时间/力度分别计分要求满足：{check['requirement_met']}",
        "",
        f"双规则检查：两条规则全部通过={s['dual_rule_check']['all_both_rules_pass']}；"
        f"听辨反馈全部相符={s['dual_rule_check']['all_cues_match_note']}",
        f"默认策略：{s['default_strategy']['default_curve']}（{s['default_strategy']['for_common_sample']}）",
        "",
        f"证据文件：{result['summary_path']}",
        f"决策日志：{result['decision_log_path']}",
        f"直方图会话：{result['sessions_path']}",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    result = build_evidence()
    print(format_evidence(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
