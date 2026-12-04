#!/usr/bin/env python3
"""GUI 冒烟测试：用假 tkinter 构造应用，走一遍主要交互路径。

本环境没有显示服务器，这里注入假的 tkinter 模块来捕捉界面代码中的
属性/方法错误；真实显示效果仍需在有桌面的机器上人工确认。

用法：python tests/smoke_app.py
"""
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class _Var:
    def __init__(self, value=None, **_kw):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class _Widget:
    def __init__(self, *args, **kwargs):
        self._cfg = dict(kwargs)

    def pack(self, *a, **kw): pass
    def grid(self, *a, **kw): pass
    def bind(self, *a, **kw): pass
    def delete(self, *a, **kw): pass
    def insert(self, *a, **kw): pass
    def see(self, *a, **kw): pass
    def get(self, *a, **kw): return ""
    def focus_set(self): pass
    def title(self, *_a): pass
    def geometry(self, *_a): pass

    def config(self, **kw):
        self._cfg.update(kw)

    configure = config

    def cget(self, key):
        return self._cfg.get(key)

    def create_line(self, *a, **kw): return 0
    create_oval = create_rectangle = create_text = create_line


class _Tk(_Widget):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.after_callback = None

    def after(self, _ms, callback=None):
        self.after_callback = callback
        return None

    def mainloop(self): pass


fake_tk = types.ModuleType("tkinter")
fake_tk.Tk = _Tk
fake_tk.Toplevel = _Widget
fake_tk.Frame = _Widget
fake_tk.Canvas = _Widget
fake_tk.Label = _Widget
fake_tk.Button = _Widget
fake_tk.Scale = _Widget
fake_tk.Checkbutton = _Widget
fake_tk.OptionMenu = _Widget
fake_tk.LabelFrame = _Widget
fake_tk.Text = _Widget
fake_tk.Entry = type("Entry", (_Widget,), {})
fake_tk.Spinbox = type("Spinbox", (_Widget,), {})
fake_tk.DoubleVar = _Var
fake_tk.StringVar = _Var
fake_tk.BooleanVar = _Var
fake_tk.TclError = type("TclError", (Exception,), {})
sys.modules["tkinter"] = fake_tk

from velocity_notes.app import SCENARIO_DIR, VelocityNotesApp  # noqa: E402
from velocity_notes.audio import RecordingCuePlayer  # noqa: E402
from velocity_notes.calibration import HardMapping, HardwareLinearMapping, QuantileMapping  # noqa: E402
from velocity_notes.calib_page import CalibrationPage  # noqa: E402


def main() -> int:
    root = _Tk()
    app = VelocityNotesApp(root, SCENARIO_DIR / "alternating_basic.json")
    assert app.game.state == "running"

    # 快进到第一个音符（t=2.0s）并以强度 30 敲击
    app._origin -= 2.0
    app.strength_var.set(30)
    app.on_strike()
    assert len(app.game.results) == 1, "敲击未被记录"
    assert app.game.results[0].note_index == 0
    assert app.feedback.cget("text"), "反馈文本为空"

    # 暂停阻挡敲击，继续后恢复
    app.on_pause_toggle()
    assert app.game.state == "paused"
    frozen = app._now()
    app.on_strike()
    assert len(app.game.results) == 1, "暂停时不应判定"
    assert app._now() == frozen, "暂停时游戏时钟应冻结"
    app.on_pause_toggle()
    assert app.game.state == "running"

    # 重试清空本轮
    app.retry()
    assert app.game.results == [] and app.game.state == "running"

    # 音量调小不影响原始力度
    app.volume_var.set(5)
    app._on_volume()
    assert app.pad.volume == 0.05
    app._origin -= 2.0
    app.strength_var.set(100)
    app.on_strike()
    assert app.game.results[0].raw == 127, "音量不应改变原始力度"

    # 切换对照场景：一次只改一个条件（灵敏度）
    app._on_scenario("control_low_sensitivity.json")
    assert "低灵敏度" in app.chart.name
    assert app.pad.sensitivity == 0.5

    # 切换分位映射
    app.mapping_var.set("quantile")
    app.retry()
    assert isinstance(app.mapping, QuantileMapping)

    # 回到共同样本（轻重交替基础），准备校准页走查
    app._on_scenario("alternating_basic.json")
    assert app.chart.pattern_length == 2

    # 校准页：两份近似直方图 + 双曲线实测矩阵
    page = CalibrationPage(app)
    assert page.pair_similarity() >= 0.9, page.pair_similarity()
    assert len(page.session_a.raws) == 40 and len(page.session_b.raws) == 40
    choices = page.run_matrix()
    assert choices["common_alternating_healthy"].scheme == "linear"
    assert choices["new_narrow_pad_hw_cal"].scheme == "linear"
    assert choices["old_pad_soft_only_no_cal"].status == "undecided"
    assert choices["low_sensitivity_half_range_no_cal"].scheme == "quantile"
    assert choices["top_tier_missing"].scheme == "quantile"

    # 旧垫独立重击补样后，样本充分，条件转为可选定
    page.supplement_b()
    assert len(page.session_b.hard_supplement) >= 6
    page.run_matrix()
    assert page.choices["old_pad_after_hard_supplement"].status == "selected"
    log_path, sessions_path = page.save_records()
    assert log_path.exists() and sessions_path.exists()

    # 演奏途中切换到带硬件标定的新窄垫：衔接不重置本轮
    before_results = len(app.game.results)
    page.handoff_a()
    assert app.pad.sensitivity == 0.5
    assert isinstance(app.game.mapping, HardwareLinearMapping)
    assert len(app.game.results) == before_results
    assert len(app.handoff_log) >= 1

    # 弱音样本不足的设备切换：保持未定，回退保守线性
    page.handoff_weak()
    assert app.game.calibration_status.startswith("undecided")
    assert isinstance(app.game.mapping, HardMapping)

    # 音频反馈录制器：完美轻击/重击的听辨类别必须与谱面意图相符
    app.retry()
    app.cue_player = RecordingCuePlayer()
    app._origin -= 2.0
    app.strength_var.set(30)
    app.on_strike()
    app._origin -= 0.5
    app.strength_var.set(85)
    app.on_strike()
    cues = app.cue_player.cues
    assert len(cues) == 2
    assert cues[0].category == "soft" and cues[0].matches_note
    assert cues[1].category == "loud" and cues[1].matches_note

    # 散点叠加另一曲线（前后差别）+ 点选回指拍位 + 导出含拍位记录
    app.compare_var.set(True)
    app._draw_scatter()
    assert len(app._scatter_hits) == 2
    hx, hy, hp = app._scatter_hits[0]
    assert hp.beat == app.chart.beat_slot(app.chart.notes[hp.index])
    app._on_scatter_click(types.SimpleNamespace(x=hx, y=hy))
    assert "拍位" in app.feedback.cget("text")
    app.on_export_scatter()
    assert app.last_export_path is not None and app.last_export_path.exists()
    app.last_export_path.unlink()

    # auto 选择器在健康共同样本上实测选定线性，并给出依据标签
    app.mapping_var.set("auto")
    app.retry()
    assert isinstance(app.mapping, HardMapping)
    assert app.cur_choice is not None and app.cur_choice.status == "selected"
    assert "auto 实测" in app.choice_label.cget("text")

    # 游戏循环与绘制可执行
    app._tick()
    assert callable(root.after_callback)

    print("SMOKE OK：构造、敲击、暂停、重试、音量独立、场景与映射切换、"
          "校准页双直方图/实测矩阵/补样/中途衔接/未定、音频相符、"
          "散点叠加/拍位回指/导出、auto 选型均正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
