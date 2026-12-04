"""力度音符的独立图形入口：python -m velocity_notes [--scenario 场景.json]

布局：左侧为音符时间线，中间是操作区域（敲击强度、设备音量、鼓垫条件、
力度曲线选择器、校准页入口、暂停/重试），操作区域旁边是本轮的力度误差散点
（可叠加另一方案曲线做前后差别对照，点选散点可回指拍位，可导出含拍位记录）。
"""
from __future__ import annotations

import argparse
import time
import tkinter as tk
from pathlib import Path

from .audio import WavCuePlayer, cue_for_result
from .calibration import (
    HardMapping,
    LinearMapping,
    QuantileMapping,
)
from .chart import REPLAY_RECORD_DIR, SCENARIO_DIR, load_scenario
from .devices import CalibrationHandoff, DeviceSession, choose_for_chart
from .game import Game
from .pads import Pad
from .replay import build_scatter_record, save_scatter_record
from .scatter import first_divergence

SOFT_COLOR = "#3b7dd8"
LOUD_COLOR = "#d84a4a"
OK_COLOR = "#4caf50"
BAD_COLOR = "#e0a030"
HIT_LINE_X = 90
PX_PER_SEC = 160
TIMELINE_H = 240
SCATTER_W = 280
SCATTER_H = 240


class VelocityNotesApp:
    def __init__(self, root: tk.Tk, scenario_path: Path):
        self.root = root
        root.title("力度音符 Velocity Notes")
        self.scenario_files = sorted(SCENARIO_DIR.glob("*.json"))
        self.chart, self.spec = load_scenario(scenario_path)

        self.strength_var = tk.DoubleVar(value=50.0)
        self.volume_var = tk.DoubleVar(value=self.chart.pad.volume * 100)
        self.sensitivity_var = tk.DoubleVar(value=self.chart.pad.sensitivity)
        self.tier_missing_var = tk.BooleanVar(value=self.chart.pad.top_tier_missing)
        self.mapping_var = tk.StringVar(value=self.chart.mapping)
        self.scenario_var = tk.StringVar(value=Path(scenario_path).name)
        self.compare_var = tk.BooleanVar(value=False)

        self.cue_player = WavCuePlayer()
        self.cue_player.volume = float(self.chart.pad.volume)
        self.handoff = CalibrationHandoff()
        self.handoff_log: list[dict] = []
        self.cur_choice = None
        self._scatter_hits: list[tuple[float, float, object]] = []
        self.last_export_path: Path | None = None
        self.calibration_page = None

        self._build_layout()
        self.retry()

        root.bind("<space>", lambda _e: self.on_strike())
        root.bind("p", lambda e: self._on_key(e, self.on_pause_toggle))
        root.bind("r", lambda e: self._on_key(e, self.retry))
        self._tick()

    def _on_key(self, event, action):
        # 在灵敏度输入框里打字时不触发快捷键
        if isinstance(event.widget, (tk.Entry, tk.Spinbox)):
            return
        action()

    # ---------- 界面 ----------

    def _build_layout(self):
        main = tk.Frame(self.root, padx=8, pady=8)
        main.pack(fill="both", expand=True)

        self.timeline = tk.Canvas(
            main, width=560, height=TIMELINE_H, bg="#1e1e1e", highlightthickness=0
        )
        self.timeline.grid(row=0, column=0, sticky="n", padx=(0, 8))

        controls = tk.Frame(main)
        controls.grid(row=0, column=1, sticky="n")

        tk.Label(controls, text="敲击强度").pack(anchor="w")
        tk.Scale(controls, from_=0, to=100, orient="horizontal", length=220,
                 variable=self.strength_var).pack(anchor="w")
        tk.Button(controls, text="敲击（空格）", command=self.on_strike).pack(anchor="w", pady=(0, 6))

        tk.Label(controls, text="设备音量（只改响度，不影响判定）").pack(anchor="w")
        tk.Scale(controls, from_=0, to=100, orient="horizontal", length=220,
                 variable=self.volume_var, command=self._on_volume).pack(anchor="w")
        self.loudness_label = tk.Label(controls, text="")
        self.loudness_label.pack(anchor="w")

        tk.Label(controls, text="鼓垫灵敏度（0.1–1.0）").pack(anchor="w", pady=(6, 0))
        sens = tk.Spinbox(controls, from_=0.1, to=1.0, increment=0.05, width=6,
                          textvariable=self.sensitivity_var, command=self.retry)
        sens.pack(anchor="w")
        sens.bind("<Return>", self.retry)
        sens.bind("<FocusOut>", self.retry)
        tk.Checkbutton(controls, text="缺失最高一档力度", variable=self.tier_missing_var,
                       command=self.retry).pack(anchor="w")

        tk.Label(controls, text="力度曲线（双方案原型 + 实测自动）").pack(anchor="w", pady=(6, 0))
        tk.OptionMenu(controls, self.mapping_var, "hard", "quantile", "auto",
                      command=self.retry).pack(anchor="w")
        tk.Label(controls, text="hard=线性固定物理阈值 raw/127｜quantile=留出分位｜auto=据实测选定",
                 justify="left", wraplength=230, fg="#777",
                 font=("TkDefaultFont", 8)).pack(anchor="w")
        self.choice_label = tk.Label(controls, text="", justify="left", wraplength=230,
                                      fg="#1b6e2f", font=("TkDefaultFont", 8))
        self.choice_label.pack(anchor="w")
        tk.Checkbutton(controls, text="散点叠加另一曲线（前后差别）",
                        variable=self.compare_var, command=self._draw_scatter).pack(anchor="w")
        tk.Button(controls, text="导出散点记录（含拍位回指）",
                  command=self.on_export_scatter).pack(anchor="w", pady=(2, 0))
        tk.Button(controls, text="校准页：双直方图 / 实测选型 / 换设备衔接",
                  command=self.open_calibration).pack(anchor="w", pady=(4, 0))

        tk.Label(controls, text="场景（练习 / 对照）").pack(anchor="w", pady=(6, 0))
        tk.OptionMenu(controls, self.scenario_var,
                      *[p.name for p in self.scenario_files],
                      command=self._on_scenario).pack(anchor="w")

        row = tk.Frame(controls)
        row.pack(anchor="w", pady=(8, 4))
        self.pause_button = tk.Button(row, text="暂停", command=self.on_pause_toggle)
        self.pause_button.pack(side="left")
        tk.Button(row, text="重试", command=self.retry).pack(side="left", padx=(6, 0))

        self.feedback = tk.Label(controls, text="", justify="left", wraplength=230, fg="#333")
        self.feedback.pack(anchor="w", pady=(4, 0))

        self.scatter_canvas = tk.Canvas(
            main, width=SCATTER_W, height=SCATTER_H, bg="#202020", highlightthickness=0
        )
        self.scatter_canvas.grid(row=0, column=2, sticky="n", padx=(8, 0))
        self.scatter_canvas.bind("<Button-1>", self._on_scatter_click)

        self.score_label = tk.Label(main, text="", anchor="w")
        self.score_label.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

    # ---------- 游戏装配 ----------

    def _mapping_key(self) -> str:
        mapping = self.mapping
        if isinstance(mapping, QuantileMapping):
            return "quantile"
        if isinstance(mapping, LinearMapping):
            return "hard" if mapping.name == "hard" else mapping.name
        return "unknown"

    def _build_mapping(self):
        scheme = self.mapping_var.get()
        if scheme == "quantile":
            self.cur_choice = None
            return QuantileMapping(self.pad.reference_samples())
        if scheme == "auto":
            choice = choose_for_chart(self.chart, self.pad)
            self.cur_choice = choice
            if choice.status == "selected" and choice.mapping is not None:
                return choice.mapping
            # 证据不足保持未定：演奏台仍用保守线性曲线兜底，但状态显式标记。
            return HardMapping()
        self.cur_choice = None
        return HardMapping()

    def _refresh_choice_label(self):
        if not hasattr(self, "choice_label"):
            return
        scheme = self.mapping_var.get()
        if scheme == "auto" and self.cur_choice is not None:
            c = self.cur_choice
            la, qa = c.linear_audit, c.quantile_audit
            self.choice_label.config(
                text=(
                    f"auto 实测→{c.status}/{c.scheme}："
                    f"线性重漏 {la.heavy_misses}/{la.heavy_total}、"
                    f"轻误奖 {la.soft_false_rewards}/{la.soft_total}"
                    + (
                        f"；分位重漏 {qa.heavy_misses}/{qa.heavy_total}、"
                        f"轻误奖 {qa.soft_false_rewards}/{qa.soft_total}"
                        if qa else ""
                    )
                ),
                fg="#1b6e2f" if c.status == "selected" else "#b06d10",
            )
        elif scheme == "quantile":
            self.choice_label.config(text="手动指定分位曲线（参考样本来自当前鼓垫均匀扫描）。",
                                     fg="#555")
        else:
            self.choice_label.config(text="手动指定线性曲线：固定物理阈值 raw/127。", fg="#555")

    def retry(self, *_args):
        try:
            sensitivity = float(self.sensitivity_var.get())
        except (tk.TclError, ValueError):
            sensitivity = self.chart.pad.sensitivity
        sensitivity = min(1.0, max(0.05, sensitivity))
        self.sensitivity_var.set(sensitivity)
        self.pad = Pad(
            name=self.chart.pad.name,
            sensitivity=sensitivity,
            top_tier_missing=bool(self.tier_missing_var.get()),
            volume=float(self.volume_var.get()) / 100,
        )
        self.mapping = self._build_mapping()
        self.game = Game(self.chart, self.pad, self.mapping)
        self.game.start()
        self._origin = time.monotonic()
        self._paused_at = None
        self.pause_button.config(text="暂停")
        self.feedback.config(text="新一轮开始：跟着节拍交替轻 / 重敲击。")
        self._on_volume()
        self._update_scores()
        self._refresh_choice_label()
        self._draw_scatter()

    def _on_scenario(self, name):
        self.chart, self.spec = load_scenario(SCENARIO_DIR / name)
        self.sensitivity_var.set(self.chart.pad.sensitivity)
        self.tier_missing_var.set(self.chart.pad.top_tier_missing)
        self.mapping_var.set(self.chart.mapping)
        self.volume_var.set(self.chart.pad.volume * 100)
        self.retry()

    def _on_volume(self, *_args):
        v = float(self.volume_var.get())
        if hasattr(self, "pad"):
            self.pad.volume = v / 100
        if hasattr(self, "cue_player"):
            self.cue_player.volume = v / 100
        self.loudness_label.config(text=f"监听响度 {v:.0f}%（调小不会判成轻击）")

    # ---------- 游戏循环 ----------

    def _now(self) -> float:
        if self.game.state == "paused" and self._paused_at is not None:
            return self._paused_at - self._origin  # 暂停时冻结游戏时钟
        return time.monotonic() - self._origin

    def on_pause_toggle(self):
        if self.game.state == "running":
            self.game.pause()
            self._paused_at = time.monotonic()
            self.pause_button.config(text="继续")
        elif self.game.state == "paused":
            self._origin += time.monotonic() - self._paused_at
            self._paused_at = None
            self.game.resume()
            self.pause_button.config(text="暂停")

    def on_strike(self):
        self.root.focus_set()  # 避免焦点留在按钮上导致空格触发两次
        if self.game.state != "running":
            return
        strength = float(self.strength_var.get()) / 100
        result = self.game.strike(strength, self._now())
        if result is None:
            self.feedback.config(text="空挥：附近没有可判定的音符。")
            return
        note = self.chart.notes[result.note_index]
        accent = "轻" if note.accent == "soft" else "重"
        t_txt = "准时" if result.timing_ok else ("偏早" if result.timing_error < 0 else "偏晚")
        v_txt = "合格" if result.velocity_ok else ("过轻" if result.velocity_error < 0 else "过重")
        cue = cue_for_result(result, note)
        self.cue_player.play(cue)
        self.feedback.config(
            text=(
                f"#{result.note_index} 拍位{self.chart.beat_slot(note)} 应{accent}｜"
                f"时机 {result.timing_error:+.3f}s {t_txt}\n"
                f"力度误差 {result.velocity_error:+.3f} {v_txt}"
                f"（原始力度 {result.raw} → 校准 {result.calibrated:.3f}）\n"
                f"听辨反馈：{cue.category} 音色"
                + ("（与谱面意图相符）" if cue.matches_note else "（与谱面意图不符，对照散点）")
            )
        )
        self._update_scores()
        self._draw_scatter()

    def _update_scores(self):
        n = len(self.chart.notes)
        self.score_label.config(
            text=(
                f"节奏得分 {self.game.timing_score}/{n}　"
                f"力度得分 {self.game.velocity_score}/{n}　"
                f"漏击 {len(self.game.misses)}"
            )
        )

    def _tick(self):
        if self.game.state == "running":
            now = self._now()
            self.game.update(now)
            if self.game.state == "finished":
                self._update_scores()
                self.feedback.config(
                    text="本轮结束：" + self.score_label.cget("text") + "。按 R 重试。"
                )
        self._draw_timeline()
        self.root.after(30, self._tick)

    # ---------- 绘制 ----------

    def _draw_timeline(self):
        c = self.timeline
        c.delete("all")
        now = self._now()
        c.create_line(HIT_LINE_X, 0, HIT_LINE_X, TIMELINE_H, fill="#888888")
        c.create_text(8, 8, anchor="nw",
                      text=f"{self.chart.name}｜t={now:5.1f}s｜{self.game.state}",
                      fill="#aaaaaa", font=("TkDefaultFont", 9))
        judged = {r.note_index: r for r in self.game.results}
        for note in self.chart.notes:
            x = HIT_LINE_X + (note.time - now) * PX_PER_SEC
            if x < -20 or x > 580:
                continue
            y = TIMELINE_H / 2
            r = 7 if note.accent == "soft" else 12
            color = SOFT_COLOR if note.accent == "soft" else LOUD_COLOR
            if note.index in self.game.misses:
                color = "#555555"
            elif note.index in judged:
                res = judged[note.index]
                color = OK_COLOR if (res.timing_ok and res.velocity_ok) else BAD_COLOR
            c.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="")
            label_y = y - 24 if note.accent == "soft" else y + 28
            c.create_text(x, label_y, text="轻" if note.accent == "soft" else "重",
                          fill="#cccccc", font=("TkDefaultFont", 9))

    def _scatter_xy(self, index: int, error: float) -> tuple[float, float]:
        mid = SCATTER_H / 2
        scale = mid - 18
        n = max(1, len(self.chart.notes) - 1)
        x = 14 + index * (SCATTER_W - 28) / n
        y = mid - max(-1.0, min(1.0, error)) * scale
        return x, y

    def _alt_mapping(self):
        """当前曲线的另一方案：当前是分位则对照线性，否则对照分位。"""
        if isinstance(self.mapping, QuantileMapping):
            return HardMapping()
        return QuantileMapping(self.pad.reference_samples())

    def _draw_scatter(self):
        c = self.scatter_canvas
        c.delete("all")
        mid = SCATTER_H / 2
        tol = self.chart.velocity_tolerance
        c.create_rectangle(0, mid - tol * (mid - 18), SCATTER_W, mid + tol * (mid - 18),
                           fill="#2a3a2a", outline="")
        c.create_line(0, mid, SCATTER_W, mid, fill="#777777")
        c.create_text(6, 6, anchor="nw", text="力度误差散点（本轮；点选查看拍位）",
                      fill="#aaaaaa", font=("TkDefaultFont", 9))
        points = self.game.scatter()
        divergence = first_divergence(points, tol)
        self._scatter_hits = []

        show_alt = bool(self.compare_var.get())
        alt = self._alt_mapping() if show_alt else None
        alt_ok = 0
        cur_ok = 0
        for p in points:
            x, y = self._scatter_xy(p.index, p.error)
            cur_good = abs(p.error) <= tol
            cur_ok += int(cur_good)
            color = OK_COLOR if cur_good else BAD_COLOR
            c.create_oval(x - 4, y - 4, x + 4, y + 4, fill=color, outline="")
            self._scatter_hits.append((x, y, p))
            c.create_text(x, SCATTER_H - 4, text=str(p.beat), fill="#777777",
                          font=("TkDefaultFont", 7))
            if p.index == divergence:
                c.create_oval(x - 8, y - 8, x + 8, y + 8, outline="#ff5555", width=2)
            if alt is not None:
                r = next((r for r in self.game.results if r.note_index == p.index), None)
                if r is not None:
                    alt_cal = alt.calibrate(r.raw)
                    alt_err = alt_cal - p.expected
                    ax, ay = self._scatter_xy(p.index, alt_err)
                    alt_good = abs(alt_err) <= tol
                    alt_ok += int(alt_good)
                    c.create_rectangle(ax - 4, ay - 4, ax + 4, ay + 4,
                                       outline="#66d9ef", width=1.5, fill="")
                    c.create_line(x, y, ax, ay, fill="#3a6a78", width=1)

        if divergence is not None:
            c.create_text(SCATTER_W - 6, 6, anchor="ne",
                          text=f"最早分歧：#{divergence}",
                          fill="#ff8888", font=("TkDefaultFont", 9))
        legend = f"● {self._mapping_key()} 合格 {cur_ok}/{len(points)}"
        if alt is not None:
            legend += f"　◇ {getattr(alt, 'name', 'alt')} 合格 {alt_ok}/{len(points)}"
        c.create_text(6, SCATTER_H - 16, anchor="sw", text=legend,
                      fill="#cccccc", font=("TkDefaultFont", 8))

    def _on_scatter_click(self, event):
        best = None
        best_d = 10.0
        for x, y, p in self._scatter_hits:
            d = ((x - event.x) ** 2 + (y - event.y) ** 2) ** 0.5
            if d < best_d:
                best, best_d = (x, y, p), d
        if best is None:
            return
        _, _, p = best
        self.feedback.config(
            text=(
                f"散点 #{p.index}｜拍位 {p.beat}（循环第 {p.pattern_step + 1} 拍）"
                f"｜{'轻' if p.accent == 'soft' else '重'}音\n"
                f"时刻 {p.note_time:.2f}s，时机误差 {p.timing_error:+.3f}s"
                f"（{'时间正确' if p.timing_ok else '时间错误'}）\n"
                f"目标 {p.expected:.2f} → 实际 {p.actual:.3f}，力度误差 {p.error:+.3f}"
                f"（{'力度正确' if p.velocity_ok else '力度错误'}）"
            )
        )

    # ---------- 校准页 / 设备衔接 / 记录导出 ----------

    def open_calibration(self):
        from .calib_page import CalibrationPage

        self.calibration_page = CalibrationPage(self)
        return self.calibration_page

    def handoff_swap(self, pad: Pad, mapping, choice=None, *, device_label: str = ""):
        """演奏途中换设备/曲线：保留本轮 results 与两项得分，只替换后续判定。"""
        status = choice.status if choice is not None else "manual"
        reason = choice.reason if choice is not None else ""
        self.pad = pad
        self.mapping = mapping
        self.game.swap_device(pad, mapping, status=f"{status}:{getattr(mapping, 'name', '?')}",
                              reason=reason)
        self.cur_choice = choice
        try:
            self.sensitivity_var.set(pad.sensitivity)
            self.tier_missing_var.set(pad.top_tier_missing)
        except Exception:
            pass
        now = self._now()
        beat = int(round(now / self.chart.beat))
        entry = {
            "seq": len(self.handoff_log) + 1,
            "at_game_time": round(now, 3),
            "beat": beat,
            "device": device_label or pad.name,
            "scheme": getattr(mapping, "name", str(mapping)),
            "status": status,
            "reason": reason,
        }
        self.handoff_log.append(entry)
        if choice is not None:
            self._refresh_choice_label()
        self.feedback.config(
            text=(
                f"演奏途中切换设备→{entry['device']}：校准衔接 {status}/{entry['scheme']}，"
                f"本轮成绩与已判散点保留。\n{reason}"
            )
        )
        self._update_scores()
        self._draw_scatter()
        return entry

    def handoff_session(self, session: DeviceSession, choice, handoff: CalibrationHandoff | None = None):
        handoff = handoff or self.handoff
        entry = handoff.record(
            at_game_time=self._now(),
            beat=int(round(self._now() / self.chart.beat)),
            from_device=self.pad.name,
            session=session,
            choice=choice,
        )
        self.handoff_log.append(entry.as_dict())
        mapping = choice.mapping if choice.status == "selected" and choice.mapping is not None \
            else HardMapping()
        self.handoff_swap(
            session.pad(), mapping, choice=choice, device_label=session.device_name
        )
        return entry

    def apply_choice(self, choice) -> bool:
        """把校准页某个条件的选定方案接到主窗口的曲线选择器。"""
        if choice is None or choice.status != "selected" or choice.mapping is None:
            self.feedback.config(text="该条件实测结果为未定：不自动应用曲线，保持保守线性兜底。")
            return False
        mapping = choice.mapping
        if isinstance(mapping, QuantileMapping):
            self.mapping_var.set("quantile")
            self.retry()
            return True
        if isinstance(mapping, LinearMapping) and mapping.name == "hard":
            self.mapping_var.set("hard")
            self.retry()
            return True
        # 硬件标定线性等非标称尺度曲线：随对应设备一起中途衔接。
        self.handoff_swap(self.pad, mapping, choice=choice,
                          device_label=f"{getattr(mapping, 'name', 'linear')}曲线")
        return True

    def on_export_scatter(self):
        record = build_scatter_record(
            self.chart,
            self.game,
            mapping_name=self._mapping_key(),
            source_recording="live_play",
            pad=self.pad,
            extra={"handoff": self.handoff_log[-10:]},
        )
        stem = Path(self.chart.name).stem
        path = REPLAY_RECORD_DIR / f"live_{stem}_{self._mapping_key()}_{time.strftime('%Y%m%d_%H%M%S')}.json"
        save_scatter_record(record, path)
        self.last_export_path = path
        self.feedback.config(
            text=f"已导出力度误差散点记录（含拍位回指）：\n{path}"
        )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="velocity_notes", description="力度音符：轻重交替鼓点训练")
    parser.add_argument("--scenario", type=Path,
                        default=SCENARIO_DIR / "alternating_basic.json",
                        help="练习场景 JSON（默认：轻重交替基础）")
    args = parser.parse_args(argv)
    root = tk.Tk()
    VelocityNotesApp(root, args.scenario)
    root.mainloop()
