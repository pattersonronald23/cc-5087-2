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
    def focus_set(self): pass

    def config(self, **kw):
        self._cfg.update(kw)

    configure = config

    def cget(self, key):
        return self._cfg.get(key)

    def create_line(self, *a, **kw): return 0
    create_oval = create_rectangle = create_text = create_line


class _Tk(_Widget):
    def __init__(self, *args, **kwargs):
        super().__init__()
        self.after_callback = None

    def title(self, *_a): pass

    def after(self, _ms, callback=None):
        self.after_callback = callback
        return None

    def mainloop(self): pass


fake_tk = types.ModuleType("tkinter")
fake_tk.Tk = _Tk
fake_tk.Frame = _Widget
fake_tk.Canvas = _Widget
fake_tk.Label = _Widget
fake_tk.Button = _Widget
fake_tk.Scale = _Widget
fake_tk.Checkbutton = _Widget
fake_tk.OptionMenu = _Widget
fake_tk.Entry = type("Entry", (_Widget,), {})
fake_tk.Spinbox = type("Spinbox", (_Widget,), {})
fake_tk.DoubleVar = _Var
fake_tk.StringVar = _Var
fake_tk.BooleanVar = _Var
fake_tk.TclError = type("TclError", (Exception,), {})
sys.modules["tkinter"] = fake_tk

from velocity_notes.app import SCENARIO_DIR, VelocityNotesApp  # noqa: E402
from velocity_notes.calibration import QuantileMapping  # noqa: E402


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

    # 游戏循环与绘制可执行
    app._tick()
    assert callable(root.after_callback)

    print("SMOKE OK：构造、敲击、暂停、重试、音量独立、场景与映射切换均正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
