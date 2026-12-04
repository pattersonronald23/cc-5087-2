"""用相同的敲击时刻回放轻重交替鼓点，生成可回指拍位的力度误差散点记录。

记录文件是自描述 JSON：每个散点带 index / beat / pattern_step / note_time /
accent 以及两项判定，既能在散点图上画前后差别，也能从任一点找回谱面拍位。
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .audio import cue_for_result, render_wav
from .calibration import HardMapping, QuantileMapping
from .chart import REPLAY_RECORD_DIR, Chart
from .game import Game
from .pads import Pad
from .scatter import first_divergence


def replay_recording(chart: Chart, recording: dict, pad: Pad, mapping) -> Game:
    """按记录里的同一时间/强度逐击回放；不使用项目外的重算公式。"""
    game = Game(chart, pad, mapping)
    game.start()
    for hit in recording["hits"]:
        game.strike(float(hit["strength"]), float(hit["time"]))
    return game


def replay_chart_perfect(chart: Chart, pad: Pad, mapping) -> Game:
    """按谱面应击时刻、以目标力度完美演奏一遍（双方案共同样本）。"""
    game = Game(chart, pad, mapping)
    game.start()
    for note in chart.notes:
        game.strike(note.target, note.time)
    return game


def build_scatter_record(
    chart: Chart,
    game: Game,
    *,
    mapping_name: str,
    source_recording: str | None = None,
    pad: Pad | None = None,
    extra: dict | None = None,
) -> dict:
    notes = {n.index: n for n in chart.notes}
    result_by_index = {r.note_index: r for r in game.results}
    points = []
    for p in game.scatter():
        note = notes[p.index]
        r = result_by_index.get(p.index)
        points.append(
            {
                "index": p.index,
                "beat": p.beat,
                "pattern_step": p.pattern_step,
                "note_time": p.note_time,
                "hit_time": round(note.time + (r.timing_error if r else p.timing_error), 4),
                "accent": p.accent,
                "target": p.expected,
                "raw": r.raw if r else None,
                "calibrated": p.actual,
                "velocity_error": p.error,
                "timing_error": p.timing_error,
                "timing_ok": p.timing_ok,
                "velocity_ok": p.velocity_ok,
                "cue": cue_for_result(r, note).as_dict() if r is not None else None,
            }
        )
    record = {
        "kind": "velocity_error_scatter_record",
        "chart": chart.name,
        "scenario": getattr(chart, "_scenario_file", None),
        "mapping": mapping_name,
        "source_recording": source_recording,
        "pad": asdict(pad) if pad is not None else None,
        "timing_window": chart.timing_window,
        "velocity_tolerance": chart.velocity_tolerance,
        "timing_score": game.timing_score,
        "velocity_score": game.velocity_score,
        "misses": sorted(game.misses),
        "first_divergence": first_divergence(game.scatter(), chart.velocity_tolerance),
        "points": points,
    }
    if extra:
        record.update(extra)
    return record


def save_scatter_record(record: dict, path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_scatter_record(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def record_path(label: str, mapping_name: str, directory: Path | str = REPLAY_RECORD_DIR) -> Path:
    return Path(directory) / f"replay_{label}_{mapping_name}.json"


def compare_two_curves(chart: Chart, recording: dict, pad: Pad) -> dict:
    """同一份敲击时刻/强度分别过线性与分位两条曲线，返回逐拍对照。"""
    mappings = {
        "hard": HardMapping(),
        "quantile": QuantileMapping(pad.reference_samples()),
    }
    games = {
        name: replay_recording(chart, recording, Pad(**asdict(pad)), mapping)
        for name, mapping in mappings.items()
    }
    rows = []
    for i, note in enumerate(chart.notes):
        row = {"index": note.index, "beat": chart.beat_slot(note),
               "pattern_step": chart.pattern_step(note), "time": note.time,
               "accent": note.accent, "target": note.target}
        for name, game in games.items():
            r = next((r for r in game.results if r.note_index == note.index), None)
            row[name] = None if r is None else {
                "raw": r.raw,
                "calibrated": r.calibrated,
                "velocity_error": r.velocity_error,
                "timing_error": r.timing_error,
                "timing_ok": r.timing_ok,
                "velocity_ok": r.velocity_ok,
            }
        rows.append(row)
    return {
        "kind": "dual_curve_replay_comparison",
        "chart": chart.name,
        "pad": asdict(pad),
        "rows": rows,
        "scores": {
            name: {"timing": g.timing_score, "velocity": g.velocity_score}
            for name, g in games.items()
        },
    }


def dual_rule_check(chart: Chart, pad: Pad) -> list[dict]:
    """相同拍位的轻击与重击同时通过两条规则检查，并核对听辨反馈类别。

    对谱面每个拍位用目标力度完美演奏，分别交给 hard / quantile 两条规则，
    再用与判定一致的提示音类别核对“听辨反馈是否相符”。
    """
    hard_game = replay_chart_perfect(chart, Pad(**asdict(pad)), HardMapping())
    quant_game = replay_chart_perfect(
        chart, Pad(**asdict(pad)), QuantileMapping(pad.reference_samples())
    )
    hard_by_index = {r.note_index: r for r in hard_game.results}
    quant_by_index = {r.note_index: r for r in quant_game.results}
    rows = []
    for note in chart.notes:
        hr, qr = hard_by_index[note.index], quant_by_index[note.index]
        cue = cue_for_result(hr, note)
        rows.append(
            {
                "index": note.index,
                "beat": chart.beat_slot(note),
                "accent": note.accent,
                "time": note.time,
                "hard": {"calibrated": hr.calibrated, "velocity_ok": hr.velocity_ok,
                         "timing_ok": hr.timing_ok},
                "quantile": {"calibrated": qr.calibrated, "velocity_ok": qr.velocity_ok,
                              "timing_ok": qr.timing_ok},
                "both_rules_pass": hr.velocity_ok and qr.velocity_ok
                and hr.timing_ok and qr.timing_ok,
                "cue_category": cue.category,
                "cue_matches_note": cue.matches_note,
                "audio_wav": None,
            }
        )
    return rows


def write_cue_samples(directory: Path | str = REPLAY_RECORD_DIR) -> dict[str, Path]:
    """写出轻/重两种提示音 WAV，供有桌面/声卡的环境人工听辨核对。"""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {}
    for category, accent, freq, dur, gain, noise in (
        ("soft", "soft", 190.0, 0.14, 0.35, 0.05),
        ("loud", "loud", 95.0, 0.30, 0.8, 0.5),
    ):
        from .audio import Cue

        cue = Cue(category=category, accent=accent, frequency=freq, duration=dur,
                  gain=gain, noise=noise, matches_note=True)
        path = directory / f"cue_{category}.wav"
        path.write_bytes(render_wav(cue, volume=1.0))
        paths[category] = path
    return paths
