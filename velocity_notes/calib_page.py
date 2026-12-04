"""校准页（Tk Toplevel）：录制两份近似直方图、双曲线实测对比与换设备衔接。

所有判定逻辑都在 calibration/devices/replay 中，本模块只负责采集触发、
结果展示与把选定方案/衔接动作回调到主演奏台。无显示环境下由
tests/smoke_app.py 注入假 tkinter 走查。
"""
from __future__ import annotations

import tkinter as tk

from .calibration import CalibrationChoice
from .chart import CALIBRATION_DIR, SCENARIO_DIR, load_scenario
from .devices import (
    CalibrationHandoff,
    DecisionLog,
    add_hard_supplement,
    build_new_narrow_session,
    build_old_soft_session,
    build_weak_soft_session,
    histogram_similarity,
    run_condition,
    save_sessions,
)

HIST_W = 640
HIST_H = 210


class CalibrationPage:
    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.win = tk.Toplevel(self.root)
        self.win.title("校准页 · 线性 vs 分位 双力度曲线实测")
        self.win.geometry("720x760") if hasattr(self.win, "geometry") else None

        self.session_a = build_new_narrow_session()
        self.session_b = build_old_soft_session()
        self.handoff = CalibrationHandoff()
        self.log = DecisionLog()
        self.choices: dict[str, CalibrationChoice] = {}
        self.common_chart, _ = load_scenario(SCENARIO_DIR / "alternating_basic.json")
        self.condition_var = tk.StringVar(value="low_sensitivity_half_range_no_cal")

        self._build()
        self.refresh_histograms()
        self.run_matrix()

    # ---------- 界面 ----------

    def _build(self):
        pad = tk.Frame(self.win, padx=10, pady=8)
        pad.pack(fill="both", expand=True)

        tk.Label(
            pad,
            text="在校准页录制两种几乎相同的力度直方图：差异不在形状，而在硬件标定与补样状态。",
            justify="left", wraplength=660, fg="#333",
        ).pack(anchor="w")

        self.badge_a = tk.Label(pad, text="", justify="left", wraplength=660,
                               fg="#1f5fa8", anchor="w")
        self.badge_a.pack(anchor="w", pady=(6, 0))
        self.badge_b = tk.Label(pad, text="", justify="left", wraplength=660,
                                 fg="#b06d10", anchor="w")
        self.badge_b.pack(anchor="w")

        self.hist_canvas = tk.Canvas(pad, width=HIST_W, height=HIST_H,
                                     bg="#202020", highlightthickness=0)
        self.hist_canvas.pack(anchor="w", pady=6)
        self.sim_label = tk.Label(pad, text="", fg="#333", anchor="w")
        self.sim_label.pack(anchor="w")

        btns = tk.Frame(pad)
        btns.pack(anchor="w", pady=4)
        tk.Button(btns, text="重新录制①新窄垫（带标定）",
                  command=self.record_a).pack(side="left", padx=(0, 6))
        tk.Button(btns, text="重新录制②旧垫轻打（无标定）",
                  command=self.record_b).pack(side="left", padx=(0, 6))
        tk.Button(btns, text="旧垫独立重击补样",
                  command=self.supplement_b).pack(side="left", padx=(0, 6))
        tk.Button(btns, text="运行双方案实测对比",
                  command=self.run_matrix).pack(side="left", padx=(0, 6))
        tk.Button(btns, text="保存校准记录",
                  command=self.save_records).pack(side="left")

        tk.Label(pad, text="实测对照表（共同样本：轻重交替鼓点；分别核对重击漏判与轻击误奖）",
                 anchor="w", font=("TkDefaultFont", 10, "bold")).pack(anchor="w", pady=(8, 2))
        self.table = tk.Text(pad, height=11, width=92, wrap="word")
        self.table.pack(anchor="w")

        apply_row = tk.Frame(pad)
        apply_row.pack(anchor="w", pady=(6, 0))
        tk.Label(apply_row, text="条件：").pack(side="left")
        tk.OptionMenu(
            apply_row, self.condition_var,
            "common_alternating_healthy",
            "new_narrow_pad_hw_cal",
            "old_pad_soft_only_no_cal",
            "old_pad_after_hard_supplement",
            "low_sensitivity_half_range_no_cal",
            "top_tier_missing",
        ).pack(side="left")
        tk.Button(apply_row, text="把该条件方案接到演奏台选择器",
                  command=self.apply_selected).pack(side="left", padx=8)
        self.recommend_label = tk.Label(pad, text="", justify="left", wraplength=680,
                                        fg="#1b6e2f", anchor="w")
        self.recommend_label.pack(anchor="w", pady=(4, 0))

        handoff_box = tk.LabelFrame(pad, text="演奏途中切换设备的校准衔接（保留本轮成绩）",
                                    padx=6, pady=6)
        handoff_box.pack(fill="x", pady=(8, 0))
        hb = tk.Frame(handoff_box)
        hb.pack(anchor="w")
        tk.Button(hb, text="切换到①新窄垫（硬件标定→线性）",
                  command=self.handoff_a).pack(side="left", padx=(0, 6))
        tk.Button(hb, text="切换到②旧垫（按当前补样状态）",
                  command=self.handoff_b).pack(side="left", padx=(0, 6))
        tk.Button(hb, text="模拟弱音样本不足→保持未定",
                  command=self.handoff_weak).pack(side="left")
        self.handoff_log = tk.Text(handoff_box, height=5, width=92, wrap="word")
        self.handoff_log.pack(anchor="w", pady=(6, 0))
        self.status_label = tk.Label(pad, text="", fg="#666", anchor="w")
        self.status_label.pack(anchor="w", pady=(4, 0))

    def _set_text(self, widget, text: str):
        try:
            widget.delete("1.0", "end")
            widget.insert("end", text)
        except Exception:
            pass

    def _append_log(self, line: str):
        try:
            self.handoff_log.insert("end", line + "\n")
        except Exception:
            pass

    # ---------- 录制与直方图 ----------

    def pair_similarity(self) -> float:
        return histogram_similarity(self.session_a.histogram(), self.session_b.histogram())

    def record_a(self):
        self.session_a = build_new_narrow_session()
        self.refresh_histograms()
        self._flash("已重新录制①：新窄垫直方图（附带硬件标定 full_scale=64）。")

    def record_b(self):
        self.session_b = build_old_soft_session()
        self.refresh_histograms()
        self._flash("已重新录制②：旧垫故意轻打直方图（无硬件标定）。")

    def supplement_b(self):
        samples = add_hard_supplement(self.session_b)
        self.refresh_histograms()
        self._flash(f"已对旧垫做独立重击补样 {len(samples)} 击（原始码 "
                    f"{samples[0]}..{samples[-1]}），可重新运行对比。")

    def refresh_histograms(self):
        a = self.session_a.histogram()
        b = self.session_b.histogram()
        sim = histogram_similarity(a, b)
        self.badge_a.config(
            text=f"① {self.session_a.label}｜设备 {self.session_a.device_name}｜"
                 f"灵敏度 {self.session_a.sensitivity}｜硬件标定："
                 f"{self.session_a.hardware_cal.as_dict() if self.session_a.hardware_cal else '无'}\n"
                 f"样本 {len(self.session_a.raws)}｜{self.session_a.note}"
        )
        self.badge_b.config(
            text=f"② {self.session_b.label}｜设备 {self.session_b.device_name}｜"
                 f"灵敏度 {self.session_b.sensitivity}｜硬件标定：无｜"
                 f"弱音录制 {len(self.session_b.raws)} 击｜重击补样 {len(self.session_b.hard_supplement)} 击\n"
                 f"{self.session_b.note}"
        )
        self.sim_label.config(text=f"两份直方图分布相似度 {sim:.3f}（形状几乎相同，"
                                  "但只有①带硬件标定；②未补重击前不得用于连击判定）")
        self._draw_histogram(a, b)

    def _draw_histogram(self, a, b):
        c = self.hist_canvas
        c.delete("all")
        c.create_text(8, 6, anchor="nw", fill="#aaaaaa", font=("TkDefaultFont", 9),
                      text="力度直方图（原始码分桶，桶宽 8）")
        max_count = max(max(a), max(b), 1)
        left, right, top, bottom = 40, HIST_W - 12, 24, HIST_H - 28
        plot_h = bottom - top
        slot = (right - left) / len(a)
        bar_w = slot / 2 - 1
        c.create_line(left, bottom, right, bottom, fill="#777777")
        for i, (ca, cb) in enumerate(zip(a, b)):
            x0 = left + i * slot
            ha = ca / max_count * plot_h
            hb = cb / max_count * plot_h
            c.create_rectangle(x0 + 1, bottom - ha, x0 + bar_w, bottom,
                               fill="#3b7dd8", outline="")
            c.create_rectangle(x0 + bar_w + 2, bottom - hb,
                               x0 + 2 * bar_w + 2, bottom, fill="#e0a030", outline="")
            if i % 2 == 0:
                c.create_text(x0 + slot / 2, bottom + 12,
                              text=f"{i * 8}", fill="#999999",
                              font=("TkDefaultFont", 7))
        c.create_rectangle(HIST_W - 150, 8, HIST_W - 138, 20, fill="#3b7dd8", outline="")
        c.create_text(HIST_W - 134, 14, anchor="w", text="①新窄垫+标定",
                      fill="#cccccc", font=("TkDefaultFont", 8))
        c.create_rectangle(HIST_W - 150, 26, HIST_W - 138, 38, fill="#e0a030", outline="")
        c.create_text(HIST_W - 134, 32, anchor="w", text="②旧垫轻打",
                      fill="#cccccc", font=("TkDefaultFont", 8))

    def _flash(self, text: str):
        self.status_label.config(text=text)

    # ---------- 实测矩阵与选型日志 ----------

    def _matrix_specs(self):
        b_pre = build_old_soft_session()
        b_post = build_old_soft_session()
        add_hard_supplement(b_post)
        return [
            ("common_alternating_healthy", self.common_chart,
             self.session_a.pad().__class__(name="pad_A", sensitivity=1.0), {}),
            ("new_narrow_pad_hw_cal", self.common_chart,
             self.session_a.pad(),
             {"hardware_cal": self.session_a.hardware_cal,
              "adequacy": self.session_a.adequacy()}),
            ("old_pad_soft_only_no_cal", self.common_chart,
             b_pre.pad(),
             {"quantile_samples": b_pre.raws, "adequacy": b_pre.adequacy()}),
            ("old_pad_after_hard_supplement", self.common_chart,
             b_post.pad(),
             {"quantile_samples": b_post.all_reference_raws(),
              "adequacy": b_post.adequacy()}),
            ("low_sensitivity_half_range_no_cal", self.common_chart,
             self._pad(sensitivity=0.5), {}),
            ("top_tier_missing", self.common_chart,
             self._pad(top_tier_missing=True), {}),
        ]

    @staticmethod
    def _pad(**kw):
        from .pads import Pad

        return Pad(name="pad_A", **kw)

    def run_matrix(self) -> dict[str, CalibrationChoice]:
        self.choices = {}
        self.log = DecisionLog()
        lines = []
        for condition, chart, pad, kwargs in self._matrix_specs():
            choice = run_condition(condition, chart, pad, **kwargs)
            self.choices[condition] = choice
            self.log.add(condition, choice)
            la, qa = choice.linear_audit, choice.quantile_audit
            lines.append(
                f"[{condition}]\n"
                f"  选定: {choice.status}/{choice.scheme}　{choice.reason}\n"
                f"  线性曲线 : 重击漏判 {la.heavy_misses}/{la.heavy_total} "
                f"({la.heavy_miss_rate:.0%})　轻击误奖 {la.soft_false_rewards}/{la.soft_total} "
                f"({la.soft_false_reward_rate:.0%})\n"
                + (
                    f"  分位曲线 : 重击漏判 {qa.heavy_misses}/{qa.heavy_total} "
                    f"({qa.heavy_miss_rate:.0%})　轻击误奖 {qa.soft_false_rewards}/{qa.soft_total} "
                    f"({qa.soft_false_reward_rate:.0%})\n"
                    if qa else "  分位曲线 : 未提供\n"
                )
            )
        self._set_text(self.table, "\n".join(lines))
        self.recommend_label.config(
            text=(
                "默认策略（据实测）：轻重交替共同样本在健康鼓垫与带硬件标定的新窄垫上，"
                "线性曲线双向错误均为 0，定为默认线性（窄垫使用硬件 64 码尺度换算）；"
                "无标定且只覆盖半量程/缺最高档时改选留出分位；仅弱音记录、补样不足时保持未定，"
                "演奏台保留另一方案供比较。"
            )
        )
        self._flash(f"实测对比完成：{len(self.choices)} 个条件已写入决策日志（可保存）。")
        return self.choices

    def save_records(self):
        log_path = self.log.save(CALIBRATION_DIR / "decision_log.json")
        sessions_path = save_sessions([self.session_a, self.session_b])
        self._flash(f"已保存：{log_path.name}、{sessions_path.name}")
        self._append_log(f"保存校准记录：{log_path} / {sessions_path}")
        return log_path, sessions_path

    # ---------- 接到主演奏台 ----------

    def apply_selected(self):
        key = self.condition_var.get()
        if key == "new_narrow_pad_hw_cal":
            # 硬件标定线性曲线的尺度是 64 码，必须连同新窄垫一起中途衔接。
            self.handoff_a()
            return True
        choice = self.choices.get(key)
        if choice is None:
            choice = self.run_matrix().get(key)
        ok = self.app.apply_choice(choice)
        self._append_log(
            f"应用条件 {key} → {choice.status}/{choice.scheme}；演奏台接收={ok}"
        )
        return ok

    def handoff_a(self):
        choice = self.choices.get("new_narrow_pad_hw_cal") or self.run_matrix()[
            "new_narrow_pad_hw_cal"
        ]
        entry = self.app.handoff_session(self.session_a, choice, self.handoff)
        self._append_log(
            f"#{entry.seq} t={entry.at_game_time}s 拍位={entry.beat} "
            f"{entry.from_device}→{entry.to_device}：{entry.status}/{entry.scheme}"
        )

    def handoff_b(self):
        key = (
            "old_pad_after_hard_supplement"
            if self.session_b.hard_supplement
            else "old_pad_soft_only_no_cal"
        )
        choice = self.choices.get(key) or self.run_matrix().get(key)
        entry = self.app.handoff_session(self.session_b, choice, self.handoff)
        self._append_log(
            f"#{entry.seq} t={entry.at_game_time}s 拍位={entry.beat} "
            f"{entry.from_device}→{entry.to_device}：{entry.status}/{entry.scheme}｜{entry.reason}"
        )

    def handoff_weak(self):
        session = build_weak_soft_session()
        choice = run_condition(
            "midswitch_weak_samples",
            self.common_chart,
            session.pad(),
            quantile_samples=session.raws,
            adequacy=session.adequacy(),
        )
        self.choices["midswitch_weak_samples"] = choice
        self.log.add("midswitch_weak_samples", choice)
        entry = self.app.handoff_session(session, choice, self.handoff)
        self._append_log(
            f"#{entry.seq} 弱音样本不足切换 → {entry.status}/{entry.scheme}｜{entry.reason}"
        )
