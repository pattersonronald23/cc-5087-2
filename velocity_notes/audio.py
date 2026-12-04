"""听辨反馈：把判定结果合成为轻/重鼓点提示音。

音量（监听响度）只影响播放增益，永远不进入力度判定路径（见 pads.py）。
无声卡/无播放后端的环境下 WavCuePlayer.play 静默跳过；测试与证据脚本使用
RecordingCuePlayer 核对“听到的类别”与规则判定是否相符。
"""
from __future__ import annotations

import io
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass

from .calibration import TIERS, expected_tier, level_of

SAMPLE_RATE = 22050


@dataclass(frozen=True)
class Cue:
    category: str        # soft | mid | loud（按校准力度落入的档位）
    accent: str          # 谱面期望 accent：soft | loud
    frequency: float
    duration: float
    gain: float
    noise: float         # 噪声成分比例 0..1
    matches_note: bool   # 实际力度档位是否与谱面意图一致

    def as_dict(self) -> dict:
        return {
            "category": self.category,
            "accent": self.accent,
            "frequency": self.frequency,
            "duration": self.duration,
            "gain": self.gain,
            "noise": self.noise,
            "matches_note": self.matches_note,
        }


def cue_for_result(result, note) -> Cue:
    """根据一次 HitResult 与对应 Note 生成听辨提示音。

    提示音类别由校准后力度的档位决定：完美轻击→soft 音色，完美重击→loud 音色；
    力度与意图不符时音色也会落在中间/另一档，听感与散点误差互相印证。
    """
    tier = level_of(result.calibrated, TIERS)
    category = ("soft", "mid", "loud")[tier]
    expected = expected_tier(note.accent, TIERS)
    matches = tier == expected
    if category == "soft":
        return Cue("soft", note.accent, 190.0, 0.14, 0.32, 0.05, matches)
    if category == "mid":
        return Cue("mid", note.accent, 150.0, 0.20, 0.5, 0.25, matches)
    return Cue("loud", note.accent, 92.0, 0.32, 0.85, 0.55, matches)


def render_wav(cue: Cue, volume: float = 1.0) -> bytes:
    """用标准库合成一段鼓点 WAV（低频 thump + 指数衰减 + 可选噪声击弦）。"""
    n = int(SAMPLE_RATE * cue.duration)
    amp = max(0.0, min(1.0, cue.gain * volume))
    frames = bytearray()
    for i in range(n):
        t = i / SAMPLE_RATE
        decay = math.exp(-t * (18.0 if cue.category == "soft" else 11.0))
        pitch_drop = 1.0 + 2.2 * math.exp(-t * 45.0)
        thump = math.sin(2.0 * math.pi * cue.frequency * pitch_drop * t) * decay
        noise_env = math.exp(-t * 34.0)
        noise = (
            ((i * 1103515245 + 12345) & 0x7FFF) / 0x7FFF * 2.0 - 1.0
        ) * noise_env
        sample = amp * (thump * (1.0 - cue.noise) + noise * cue.noise)
        value = int(max(-1.0, min(1.0, sample)) * 32767)
        frames += struct.pack("<h", value)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class CuePlayer:
    volume: float = 0.8

    def play(self, cue: Cue) -> None:  # pragma: no cover - 接口
        raise NotImplementedError


class RecordingCuePlayer(CuePlayer):
    """测试/证据用：记录所有提示音，不发声。"""

    def __init__(self):
        self.cues: list[Cue] = []
        self.played: list[tuple[Cue, float]] = []

    def play(self, cue: Cue) -> None:
        self.cues.append(cue)
        self.played.append((cue, self.volume))


class WavCuePlayer(CuePlayer):
    """桌面环境播放合成 WAV；找不到后端或无声卡时静默降级。"""

    def __init__(self):
        self.backend = self._detect_backend()

    @staticmethod
    def _detect_backend():
        if sys.platform == "win32":
            try:
                import winsound  # noqa: F401

                return "winsound"
            except ImportError:
                return None
        for name in ("paplay", "aplay", "afplay"):
            if shutil.which(name):
                return name
        return None

    def play(self, cue: Cue) -> None:
        try:
            data = render_wav(cue, self.volume)
            if self.backend == "winsound":  # pragma: no cover - Windows 专用
                import winsound

                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
                    fh.write(data)
                    path = fh.name
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
                return
            if self.backend is None:
                return
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
                fh.write(data)
                path = fh.name
            subprocess.Popen(
                [self.backend, path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            # 音频反馈是辅助通道：任何播放失败都不得影响判定与界面。
            pass
