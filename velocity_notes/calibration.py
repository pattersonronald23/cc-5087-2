"""把设备原始力度映射到可校准区间 [0,1] 的两种力度曲线，以及实测选型。

两条候选曲线：
- LinearMapping / HardMapping：线性（固定物理阈值）曲线。默认按设备标称量程
  raw/RAW_MAX（127）换算；带硬件标定的设备可用 HardwareCalibration 给出的
  实际满量程（例如窄压感新垫只有 64 个原始码）换算到统一尺度。超出即截断（饱和）。
- QuantileMapping：留出/参考力度的分位估计，用参考样本的经验分布重排原始力度，
  能适配无标定的低灵敏度鼓垫，但样本偏倚（例如只有轻击记录）会把弱音顶到满刻度，
  也可能掩盖硬件饱和——必须分方向核对错误后再选。

选型不使用把两类错误加总抵消的单一分数，而是分别核对：
- heavy_miss：意图重音却未判到最高档（重击漏判 / 重音连击丢失）；
- soft_false_reward：意图轻音却被判到最高档（轻击误奖 / 假重音连击）。
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field

from .pads import RAW_MAX, TIERS


@dataclass(frozen=True)
class HardwareCalibration:
    """设备自带的硬件标定：物理满量程（strength=1.0）对应的原始码值。

    带此记录的设备换设备/换尺度时可直接线性换算到统一 [0,1] 尺度，
    不需要再用演奏样本估计分位。
    """

    full_scale_raw: int = RAW_MAX
    zero_raw: int = 0
    device: str = ""

    def convert(self, raw: int) -> float:
        span = max(1, self.full_scale_raw - self.zero_raw)
        return min(1.0, max(0.0, (raw - self.zero_raw) / span))

    def as_dict(self) -> dict:
        return {
            "kind": "hardware_linear",
            "full_scale_raw": self.full_scale_raw,
            "zero_raw": self.zero_raw,
            "device": self.device,
        }


class LinearMapping:
    """线性力度曲线：calibrated = clamp((raw - offset) / scale, 0, 1)。"""

    name = "linear"

    def __init__(self, scale: float = RAW_MAX, offset: float = 0.0):
        self.scale = float(scale) if scale else float(RAW_MAX)
        self.offset = float(offset)

    def calibrate(self, raw: int) -> float:
        return min(1.0, max(0.0, (raw - self.offset) / self.scale))

    def as_dict(self) -> dict:
        return {"name": self.name, "scale": self.scale, "offset": self.offset}


class HardMapping(LinearMapping):
    """固定物理阈值线性曲线：一律按标称 127 满量程换算。"""

    name = "hard"

    def __init__(self):
        super().__init__(scale=RAW_MAX, offset=0.0)


class HardwareLinearMapping(LinearMapping):
    """按设备硬件标定尺度换算的线性曲线（窄压感新垫等）。"""

    name = "hardware_linear"

    def __init__(self, calibration: HardwareCalibration):
        super().__init__(
            scale=calibration.full_scale_raw - calibration.zero_raw,
            offset=calibration.zero_raw,
        )
        self.calibration = calibration


class QuantileMapping:
    name = "quantile"

    def __init__(self, samples=()):
        self.samples = sorted(samples)

    def calibrate(self, raw: int) -> float:
        if not self.samples:
            return HardMapping().calibrate(raw)
        return bisect_right(self.samples, raw) / len(self.samples)

    def as_dict(self) -> dict:
        return {"name": self.name, "sample_count": len(self.samples)}


def level_of(calibrated: float, levels: int = TIERS) -> int:
    return min(levels - 1, max(0, int(calibrated * levels)))


def expected_tier(accent: str, levels: int = TIERS) -> int:
    return 0 if accent == "soft" else levels - 1


@dataclass(frozen=True)
class AccentEvent:
    raw: int
    accent: str  # 演奏者意图：soft / loud


def _held_out(events, fraction=0.3):
    k = max(1, round(len(events) * fraction))
    return events[:-k], events[-k:]


def distinguishable_levels(events, mapping, max_levels=4, min_accuracy=0.75):
    """用留出重音决定可辨等级：校准不接触重音事件，只用最后一段留出事件评估。

    返回 (可辨档数, {档数: 留出准确率})。
    """
    _, held = _held_out(events)
    accuracies = {}
    for levels in range(2, max_levels + 1):
        hits = sum(
            1
            for e in held
            if level_of(mapping.calibrate(e.raw), levels) == expected_tier(e.accent, levels)
        )
        accuracies[levels] = hits / len(held)
    best = 1
    for levels, acc in accuracies.items():
        if acc >= min_accuracy:
            best = levels
    return best, accuracies


def accent_hit_rate(events, mapping, levels=TIERS):
    """校准后的重音命中率：每个意图类别被映射到期望档位的比例。"""
    totals: dict[str, int] = {}
    hits: dict[str, int] = {}
    for e in events:
        totals[e.accent] = totals.get(e.accent, 0) + 1
        if level_of(mapping.calibrate(e.raw), levels) == expected_tier(e.accent, levels):
            hits[e.accent] = hits.get(e.accent, 0) + 1
    return {accent: hits.get(accent, 0) / n for accent, n in totals.items()}


def held_out_events(events, fraction=0.3):
    """取最后一段作为留出评估事件（校准/拟合不接触这段）。"""
    return _held_out(events, fraction)[1]


@dataclass(frozen=True)
class ErrorAudit:
    """两个方向的错判分别计数，绝不合并成一个可互相抵消的总分。

    heavy_misses：意图 loud 但没有进入最高档（重击漏判，重音连击丢失）。
    soft_false_rewards：意图 soft 却进入最高档（轻击误奖，假重音连击）。
    """

    scheme: str
    heavy_total: int = 0
    heavy_misses: int = 0
    soft_total: int = 0
    soft_false_rewards: int = 0

    @property
    def heavy_miss_rate(self) -> float:
        return self.heavy_misses / self.heavy_total if self.heavy_total else 0.0

    @property
    def soft_false_reward_rate(self) -> float:
        return (
            self.soft_false_rewards / self.soft_total if self.soft_total else 0.0
        )

    def as_dict(self) -> dict:
        return {
            "scheme": self.scheme,
            "heavy_total": self.heavy_total,
            "heavy_misses": self.heavy_misses,
            "heavy_miss_rate": round(self.heavy_miss_rate, 6),
            "soft_total": self.soft_total,
            "soft_false_rewards": self.soft_false_rewards,
            "soft_false_reward_rate": round(self.soft_false_reward_rate, 6),
        }


def audit_accent_errors(events, mapping, levels=TIERS, scheme=None) -> ErrorAudit:
    """按连击档位规则分方向核对错判。"""
    audit = ErrorAudit(scheme=scheme or getattr(mapping, "name", "mapping"))
    heavy_total = heavy_misses = soft_total = soft_false = 0
    top = levels - 1
    for e in events:
        tier = level_of(mapping.calibrate(e.raw), levels)
        if e.accent == "loud":
            heavy_total += 1
            if tier != top:
                heavy_misses += 1
        elif e.accent == "soft":
            soft_total += 1
            if tier == top:
                soft_false += 1
    return ErrorAudit(
        scheme=audit.scheme,
        heavy_total=heavy_total,
        heavy_misses=heavy_misses,
        soft_total=soft_total,
        soft_false_rewards=soft_false,
    )


def audit_scatter_velocity_errors(points, velocity_tolerance: float) -> dict:
    """从力度误差散点核对容差规则下的两个方向错误（与时间计分正交）。

    重音目标（target>=0.5）实际偏低超出容差 → 重击力度漏判；
    轻音目标（target<0.5）实际偏高超出容差 → 轻击被误奖成重力度。
    """
    heavy = [p for p in points if p.expected >= 0.5]
    soft = [p for p in points if p.expected < 0.5]
    heavy_misses = sum(1 for p in heavy if p.error < -velocity_tolerance)
    soft_false = sum(1 for p in soft if p.error > velocity_tolerance)
    return {
        "heavy_total": len(heavy),
        "heavy_velocity_misses": heavy_misses,
        "heavy_miss_rate": heavy_misses / len(heavy) if heavy else 0.0,
        "soft_total": len(soft),
        "soft_false_rewards": soft_false,
        "soft_false_reward_rate": soft_false / len(soft) if soft else 0.0,
        "velocity_ok": sum(1 for p in points if abs(p.error) <= velocity_tolerance),
    }


@dataclass(frozen=True)
class SampleAdequacy:
    """校准样本充分性：硬件标定可替代样本；否则轻/重两类样本都要够。"""

    soft_count: int = 0
    hard_count: int = 0
    hardware_calibrated: bool = False
    min_soft: int = 6
    min_hard: int = 6

    def missing(self) -> tuple[str, ...]:
        if self.hardware_calibrated:
            return ()
        missing = []
        if self.soft_count < self.min_soft:
            missing.append("soft_samples")
        if self.hard_count < self.min_hard:
            missing.append("hard_supplement")
        return tuple(missing)

    @property
    def sufficient(self) -> bool:
        return not self.missing()

    def as_dict(self) -> dict:
        return {
            "soft_count": self.soft_count,
            "hard_count": self.hard_count,
            "hardware_calibrated": self.hardware_calibrated,
            "min_soft": self.min_soft,
            "min_hard": self.min_hard,
            "missing": list(self.missing()),
            "sufficient": self.sufficient,
        }


@dataclass
class CalibrationChoice:
    """实测选型结果。status=undecided 时 mapping 为 None，调用方应保持未定并回退保守曲线。"""

    status: str  # "selected" | "undecided"
    scheme: str  # "linear" | "quantile" | "undecided"
    mapping: object | None
    reason: str
    conditions: dict = field(default_factory=dict)
    linear_audit: ErrorAudit | None = None
    quantile_audit: ErrorAudit | None = None
    adequacy: SampleAdequacy | None = None
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "scheme": self.scheme,
            "mapping": getattr(self.mapping, "name", None),
            "reason": self.reason,
            "conditions": self.conditions,
            "linear_audit": self.linear_audit.as_dict() if self.linear_audit else None,
            "quantile_audit": self.quantile_audit.as_dict() if self.quantile_audit else None,
            "adequacy": self.adequacy.as_dict() if self.adequacy else None,
            "warnings": list(self.warnings),
        }


def _within_budget(audit: ErrorAudit | None, max_soft_false_rate: float,
                   max_heavy_miss_rate: float) -> bool:
    return (
        audit is not None
        and audit.soft_false_reward_rate <= max_soft_false_rate
        and audit.heavy_miss_rate <= max_heavy_miss_rate
    )


def select_calibration(
    events,
    *,
    linear_mapping=None,
    quantile_mapping=None,
    adequacy: SampleAdequacy | None = None,
    conditions: dict | None = None,
    max_soft_false_rate: float = 0.0,
    max_heavy_miss_rate: float = 0.2,
    prefer: str = "linear",
) -> CalibrationChoice:
    """据实测在固定物理阈值线性曲线与留出分位曲线之间选型。

    选型规则刻意不做误差抵消：
    1. 样本充分性闸门：无硬件标定且轻/重样本不足 → 保持 undecided；
    2. 每条曲线必须同时满足轻击误奖预算（默认零容忍）与重击漏判预算；
    3. 两条都合格时按 prefer（默认线性：更简单、物理尺度可解释）；
    4. 只有一条合格时选合格的那条；都不合格 → undecided 并保留两份审计。
    """
    conditions = dict(conditions or {})
    linear_mapping = linear_mapping or HardMapping()
    linear_audit = audit_accent_errors(events, linear_mapping, scheme="linear")
    quantile_audit = (
        audit_accent_errors(events, quantile_mapping, scheme="quantile")
        if quantile_mapping is not None
        else None
    )

    if adequacy is not None and not adequacy.sufficient:
        missing = "、".join(adequacy.missing())
        return CalibrationChoice(
            status="undecided",
            scheme="undecided",
            mapping=None,
            reason=(
                f"校准样本不足（缺少 {missing}）：无标定记录须先完成独立重击补样"
                "（或补足弱音样本）再用于连击判定，当前保持未定。"
            ),
            conditions=conditions,
            linear_audit=linear_audit,
            quantile_audit=quantile_audit,
            adequacy=adequacy,
        )

    linear_ok = _within_budget(linear_audit, max_soft_false_rate, max_heavy_miss_rate)
    quantile_ok = _within_budget(
        quantile_audit, max_soft_false_rate, max_heavy_miss_rate
    )

    if linear_ok and quantile_ok:
        if prefer == "quantile" and quantile_mapping is not None:
            return CalibrationChoice(
                status="selected",
                scheme="quantile",
                mapping=quantile_mapping,
                reason="两条曲线双向错误都在预算内；按指定偏好选用留出分位估计。",
                conditions=conditions,
                linear_audit=linear_audit,
                quantile_audit=quantile_audit,
                adequacy=adequacy,
            )
        return CalibrationChoice(
            status="selected",
            scheme="linear",
            mapping=linear_mapping,
            reason=(
                "线性与分位曲线在留出样本上的重击漏判/轻击误奖均在预算内；"
                "优先选用固定物理阈值线性曲线（尺度可解释、不随样本偏倚变形），"
                "分位曲线保留供对照。"
            ),
            conditions=conditions,
            linear_audit=linear_audit,
            quantile_audit=quantile_audit,
            adequacy=adequacy,
        )

    if linear_ok:
        return CalibrationChoice(
            status="selected",
            scheme="linear",
            mapping=linear_mapping,
            reason="分位曲线未通过双向错误核对（出现轻击误奖或重击漏判），选定线性曲线。",
            conditions=conditions,
            linear_audit=linear_audit,
            quantile_audit=quantile_audit,
            adequacy=adequacy,
        )

    if quantile_ok:
        return CalibrationChoice(
            status="selected",
            scheme="quantile",
            mapping=quantile_mapping,
            reason=(
                "固定物理阈值线性曲线的重击漏判超出预算（设备量程被压缩或最高档缺失）；"
                "留出分位估计同时压住两类方向错误，据实测选定分位曲线。"
            ),
            conditions=conditions,
            linear_audit=linear_audit,
            quantile_audit=quantile_audit,
            adequacy=adequacy,
        )

    return CalibrationChoice(
        status="undecided",
        scheme="undecided",
        mapping=None,
        reason="两条曲线都未通过双向错误核对：需补充轻/重样本或检查硬件饱和后再选。",
        conditions=conditions,
        linear_audit=linear_audit,
        quantile_audit=quantile_audit,
        adequacy=adequacy,
    )
