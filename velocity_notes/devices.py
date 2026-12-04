"""设备记录、校准页的两份近似直方图，以及演奏途中换设备的校准衔接。

校准页要对比的两份直方图形状几乎相同，但来源与可换算性完全不同：

- session_new_narrow：压感范围窄的新鼓垫（满量程只有 64 个原始码），
  记录附带 HardwareCalibration，可直接线性换算到统一尺度；
- session_old_soft：旧鼓垫（标称 127 满量程），演奏者故意轻打，
  直方图同样落在低原始码区间，但没有任何硬件标定；朴素分位会把这批
  弱音重排到满刻度造成轻击误奖，必须先做独立重击补样才能进入连击判定。
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .calibration import (
    CalibrationChoice,
    HardMapping,
    HardwareCalibration,
    HardwareLinearMapping,
    QuantileMapping,
    SampleAdequacy,
    held_out_events,
    select_calibration,
)
from .chart import CALIBRATION_DIR, Chart
from .pads import RAW_MAX, Pad


HIST_BIN_WIDTH = 8
HIST_BINS = (RAW_MAX + 1) // HIST_BIN_WIDTH  # 16 个固定 bin，覆盖 0..127


def _lcg_shape(n: int = 40, lo: int = 20, hi: int = 46, seed: int = 20261204) -> list[int]:
    """确定性伪随机形状：保证两份演示直方图可复现且几乎相同。"""
    x = seed & 0x7FFFFFFF
    out = []
    for _ in range(n):
        x = (1103515245 * x + 12345) & 0x7FFFFFFF
        u = x / 0x7FFFFFFF
        out.append(int(round(lo + (hi - lo) * u)))
    return out


def histogram_counts(raws, bins: int = HIST_BINS, width: int = HIST_BIN_WIDTH) -> list[int]:
    """把原始力度样本分桶为直方图计数（默认每 8 个原始码一桶）。"""
    counts = [0] * bins
    for raw in raws:
        idx = min(bins - 1, max(0, int(raw) // width))
        counts[idx] += 1
    return counts


def histogram_similarity(counts_a, counts_b) -> float:
    """两份直方图的分布相似度：1 - 0.5*总变差距离，取值 [0,1]。"""
    total_a = sum(counts_a) or 1
    total_b = sum(counts_b) or 1
    pa = [c / total_a for c in counts_a]
    pb = [c / total_b for c in counts_b]
    tv = 0.5 * sum(abs(a - b) for a, b in zip(pa, pb))
    return round(1.0 - tv, 6)


@dataclass
class DeviceSession:
    """一次设备校准录制：原始力度直方图 + 可选硬件标定 + 独立重击补样。"""

    key: str
    label: str
    device_name: str
    raws: list[int] = field(default_factory=list)
    sensitivity: float = 1.0
    top_tier_missing: bool = False
    hardware_cal: HardwareCalibration | None = None
    hard_supplement: list[int] = field(default_factory=list)
    capture_intent: str = "soft"   # 录制时的演奏意图说明
    recorded_at: str = ""
    note: str = ""

    def pad(self) -> Pad:
        return Pad(
            name=self.device_name,
            sensitivity=self.sensitivity,
            top_tier_missing=self.top_tier_missing,
        )

    def histogram(self) -> list[int]:
        return histogram_counts(self.raws)

    def all_reference_raws(self) -> list[int]:
        """用于分位曲线拟合的全部参考样本：直方图录制 + 独立重击补样。"""
        return sorted(self.raws + self.hard_supplement)

    def adequacy(self, min_soft: int = 6, min_hard: int = 6) -> SampleAdequacy:
        return SampleAdequacy(
            soft_count=len(self.raws),
            hard_count=len(self.hard_supplement),
            hardware_calibrated=self.hardware_cal is not None,
            min_soft=min_soft,
            min_hard=min_hard,
        )

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "device_name": self.device_name,
            "raws": list(self.raws),
            "histogram": self.histogram(),
            "sensitivity": self.sensitivity,
            "top_tier_missing": self.top_tier_missing,
            "hardware_cal": self.hardware_cal.as_dict() if self.hardware_cal else None,
            "hard_supplement": list(self.hard_supplement),
            "capture_intent": self.capture_intent,
            "recorded_at": self.recorded_at,
            "note": self.note,
        }


def build_new_narrow_session() -> DeviceSession:
    """新鼓垫：压感范围窄（满量程 64 码），但带硬件标定记录。"""
    shape = _lcg_shape()
    return DeviceSession(
        key="new_narrow_hw_cal",
        label="新鼓垫·窄压感范围（带硬件标定）",
        device_name="new_pad_narrow",
        raws=shape,
        sensitivity=0.5,
        hardware_cal=HardwareCalibration(full_scale_raw=64, device="new_pad_narrow"),
        capture_intent="normal_capture",
        recorded_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        note="窄量程硬件：物理满击对应原始码 64，标定记录可换算到统一尺度。",
    )


def build_old_soft_session() -> DeviceSession:
    """旧鼓垫：全量程 127，但演奏者故意轻打，只留下低码直方图，无标定。"""
    shape = _lcg_shape()
    # 与新垫直方图几乎相同：仅 6 个样本做 ±2 码的录制抖动，其中 3 个跨过桶界，
    # 直方图分布相似度约 0.95——形状不足以区分两种来源。
    plus = {3, 17, 29}
    minus = {8, 22, 35}
    raws = [
        max(0, min(RAW_MAX, r + (2 if i in plus else -2 if i in minus else 0)))
        for i, r in enumerate(shape)
    ]
    return DeviceSession(
        key="old_pad_soft_only",
        label="旧鼓垫·演奏者故意轻打（无硬件标定）",
        device_name="old_pad",
        raws=raws,
        sensitivity=1.0,
        hardware_cal=None,
        capture_intent="deliberate_soft",
        recorded_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        note="直方图与新窄垫几乎相同，但低码来自故意轻打；无标定，须重击补样。",
    )


def add_hard_supplement(session: DeviceSession, count: int = 13) -> list[int]:
    """在旧鼓垫上做独立重击补样（强度 0.70..1.00 扫过最高段）。"""
    pad = Pad(name=session.device_name, sensitivity=session.sensitivity,
              top_tier_missing=session.top_tier_missing)
    supplement = [pad.strike(0.70 + 0.30 * i / max(1, count - 1)) for i in range(count)]
    session.hard_supplement = supplement
    return supplement


def build_weak_soft_session() -> DeviceSession:
    """演奏途中切到一台设备、只攒到 3 个弱音样本的情形：样本不足，允许未定。"""
    return DeviceSession(
        key="midswitch_weak_samples",
        label="中途换设备·弱音样本不足（仅 3 击）",
        device_name="transient_pad",
        raws=[21, 27, 24],
        sensitivity=1.0,
        hardware_cal=None,
        capture_intent="deliberate_soft",
        note="切换后样本太少，分位曲线无法稳定估计弱音边界，保持未定。",
    )


def sessions_pair() -> tuple[DeviceSession, DeviceSession]:
    return build_new_narrow_session(), build_old_soft_session()


def false_reward_probe(session: DeviceSession, mapping=None) -> dict:
    """把该会话录制的弱音样本全部按意图 soft 核对：朴素分位是否把它们误奖成重音。"""
    from .calibration import AccentEvent, audit_accent_errors

    mapping = mapping or QuantileMapping(session.raws)
    events = [AccentEvent(raw=r, accent="soft") for r in session.raws]
    audit = audit_accent_errors(events, mapping, scheme=getattr(mapping, "name", "probe"))
    return audit.as_dict()


def adequacy_for_pad(pad: Pad, *, min_soft: int = 6, min_hard: int = 6) -> SampleAdequacy:
    """评估一次完整参考扫描对轻/重两端的覆盖是否充分。

    注意必须以设备自身输出量程为参照：半量程垫的满击只有 64 个原始码，
    不能用标称 127 的绝对阈值去找“重击样本”，否则会把一台已经扫满自身
    量程的低灵敏度垫误判成样本不足。
    """
    samples = pad.reference_samples()
    ceiling = max(samples) if samples else 0
    soft_cut = max(1.0, ceiling * 0.35)
    hard_cut = ceiling * 0.8
    soft_count = sum(1 for r in samples if r <= soft_cut)
    hard_count = sum(1 for r in samples if r >= hard_cut)
    return SampleAdequacy(
        soft_count=soft_count,
        hard_count=hard_count,
        hardware_calibrated=False,
        min_soft=min_soft,
        min_hard=min_hard,
    )


def run_condition(
    condition: str,
    chart: Chart,
    pad: Pad,
    *,
    hardware_cal: HardwareCalibration | None = None,
    quantile_samples=(),
    adequacy: SampleAdequacy | None = None,
    eval_events=None,
    use_held_out: bool = True,
) -> CalibrationChoice:
    """对一个设备条件运行双曲线实测选型；共同样本是轻重交替鼓点的带标签事件。"""
    from .report import perfect_play_events

    events = eval_events if eval_events is not None else perfect_play_events(chart, pad)
    evaluated = held_out_events(events) if use_held_out and len(events) >= 8 else events

    if hardware_cal is not None:
        linear = HardwareLinearMapping(hardware_cal)
        adequacy = adequacy or SampleAdequacy(
            hardware_calibrated=True, soft_count=len(events), hard_count=len(events)
        )
    else:
        linear = HardMapping()
        adequacy = adequacy or adequacy_for_pad(pad)

    q_samples = list(quantile_samples) if quantile_samples else pad.reference_samples()
    quantile = QuantileMapping(q_samples)

    conditions = {
        "condition": condition,
        "pad": asdict(pad),
        "hardware_calibration": hardware_cal.as_dict() if hardware_cal else None,
        "quantile_sample_count": len(quantile.samples),
        "eval_events": len(evaluated),
        "held_out": use_held_out and len(events) >= 8,
    }
    return select_calibration(
        evaluated,
        linear_mapping=linear,
        quantile_mapping=quantile,
        adequacy=adequacy,
        conditions=conditions,
    )


def choose_for_chart(chart: Chart, pad: Pad) -> CalibrationChoice:
    """演奏台 auto 选择器：按当前谱面与鼓垫实测决定曲线。"""
    return run_condition("stage_auto", chart, pad)


@dataclass
class HandoffEntry:
    seq: int
    at_game_time: float
    beat: int | None
    from_device: str
    to_device: str
    scheme: str
    status: str
    reason: str

    def as_dict(self) -> dict:
        return asdict(self)


class CalibrationHandoff:
    """演奏途中切换设备的校准衔接记录（不重置本轮成绩）。"""

    def __init__(self):
        self.entries: list[HandoffEntry] = []
        self.current_device: str | None = None
        self.current_status = "undecided"

    def record(
        self,
        *,
        at_game_time: float,
        beat: int | None,
        from_device: str | None,
        session: DeviceSession,
        choice: CalibrationChoice,
    ) -> HandoffEntry:
        entry = HandoffEntry(
            seq=len(self.entries) + 1,
            at_game_time=round(at_game_time, 3),
            beat=beat,
            from_device=from_device or self.current_device or "unknown",
            to_device=session.device_name,
            scheme=choice.scheme,
            status=choice.status,
            reason=choice.reason,
        )
        self.entries.append(entry)
        self.current_device = session.device_name
        self.current_status = choice.status
        return entry

    def as_list(self) -> list[dict]:
        return [e.as_dict() for e in self.entries]


class DecisionLog:
    """记录“哪种条件会改变方案选择”的实测决策日志（可 JSON 落盘）。"""

    def __init__(self):
        self.records: list[dict] = []

    def add(self, condition: str, choice: CalibrationChoice, *, changed: bool | None = None,
            extra: dict | None = None) -> dict:
        prev_scheme = self.records[-1]["choice"]["scheme"] if self.records else None
        record = {
            "seq": len(self.records) + 1,
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "condition": condition,
            "choice": choice.as_dict(),
            "scheme_changed_from_previous": (
                (choice.scheme != prev_scheme) if changed is None else changed
            ),
            **(extra or {}),
        }
        self.records.append(record)
        return record

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"kind": "calibration_decision_log", "records": self.records},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path | str) -> "DecisionLog":
        log = cls()
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        log.records = data.get("records", [])
        return log


def save_sessions(sessions, path: Path | str | None = None) -> Path:
    path = Path(path) if path else CALIBRATION_DIR / "calibration_sessions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "kind": "calibration_histogram_sessions",
                "pair_similarity": histogram_similarity(
                    sessions[0].histogram(), sessions[1].histogram()
                )
                if len(sessions) == 2
                else None,
                "sessions": [s.to_dict() for s in sessions],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return path
