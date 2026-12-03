"""力度音符的独立图形入口：python -m velocity_notes [--scenario 场景.json]

布局：左侧为音符时间线，中间是操作区域（敲击强度、设备音量、鼓垫条件、
暂停/重试），操作区域旁边是本轮的力度误差散点。
"""
from __future__ import annotations

import argparse
import time
import tkinter as tk
from pathlib import Path

from .calibration import HardMapping, QuantileMapping
from .chart import load_scenario
from .game import Game
from .pads import Pad
from .scatter import first_divergence

SCENARIO_DIR = Path(__file__).resolve().parent / "data" / "scenarios"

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

        tk.Label(controls, text="校准映射").pack(anchor="w", pady=(6, 0))
        tk.OptionMenu(controls, self.mapping_var, "hard", "quantile",
                      command=self.retry).pack(anchor="w")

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

        self.score_label = tk.Label(main, text="", anchor="w")
        self.score_label.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

    # ---------- 游戏装配 ----------

    def _build_mapping(self):
        if self.mapping_var.get() == "quantile":
            return QuantileMapping(self.pad.reference_samples())
        return HardMapping()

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
        self.feedback.config(
            text=(
                f"#{result.note_index} 应{accent}｜时机 {result.timing_error:+.3f}s {t_txt}\n"
                f"力度误差 {result.velocity_error:+.3f} {v_txt}"
                f"（原始力度 {result.raw} → 校准 {result.calibrated:.3f}）"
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

    def _draw_scatter(self):
        c = self.scatter_canvas
        c.delete("all")
        mid = SCATTER_H / 2
        scale = mid - 18
        tol = self.chart.velocity_tolerance
        c.create_rectangle(0, mid - tol * scale, SCATTER_W, mid + tol * scale,
                           fill="#2a3a2a", outline="")
        c.create_line(0, mid, SCATTER_W, mid, fill="#777777")
        c.create_text(6, 6, anchor="nw", text="力度误差散点（本轮）",
                      fill="#aaaaaa", font=("TkDefaultFont", 9))
        points = self.game.scatter()
        divergence = first_divergence(points, tol)
        n = max(1, len(self.chart.notes) - 1)
        for p in points:
            x = 14 + p.index * (SCATTER_W - 28) / n
            y = mid - max(-1.0, min(1.0, p.error)) * scale
            color = OK_COLOR if abs(p.error) <= tol else BAD_COLOR
            c.create_oval(x - 4, y - 4, x + 4, y + 4, fill=color, outline="")
            if p.index == divergence:
                c.create_oval(x - 8, y - 8, x + 8, y + 8, outline="#ff5555", width=2)
        if divergence is not None:
            c.create_text(6, SCATTER_H - 6, anchor="sw",
                          text=f"最早分歧：#{divergence}",
                          fill="#ff8888", font=("TkDefaultFont", 9))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="velocity_notes", description="力度音符：轻重交替鼓点训练")
    parser.add_argument("--scenario", type=Path,
                        default=SCENARIO_DIR / "alternating_basic.json",
                        help="练习场景 JSON（默认：轻重交替基础）")
    args = parser.parse_args(argv)
    root = tk.Tk()
    VelocityNotesApp(root, args.scenario)
    root.mainloop()
