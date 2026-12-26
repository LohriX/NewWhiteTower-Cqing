"""系统回环音频感知：只算音量、低频与节拍，不录音、不落盘、不上传。

这一层回答的是"现在有没有声音、低音重不重、是不是踩着拍子"，而不是
"在放什么歌"。它刻意不保存波形、不做语音识别，也不把音频送到模型；
声卡不可用、权限被拒或依赖缺失时，``AudioSensor.poll()`` 永远返回
``available=False``，桌宠继续按本地节奏生活。
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
BLOCK_FRAMES = 1_600  # 0.1 秒；足够算节拍，又不会让线程占住 CPU。
_BASS_MIN_HZ = 40.0
_BASS_MAX_HZ = 180.0
_BEAT_HOLD_SECONDS = 0.35
_BEAT_COOLDOWN_SECONDS = 0.20
_HISTORY_BLOCKS = 32


@dataclass(frozen=True)
class AudioPulse:
    """一次音频采样的结论；所有数值都在 0..1 之间。"""

    level: float = 0.0
    bass: float = 0.0
    beat: bool = False
    active: bool = False
    available: bool = True
    source: str = "system"

    def __post_init__(self) -> None:
        for name in ("level", "bass"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{name} 必须是数字")
            if not math.isfinite(float(value)) or not 0.0 <= float(value) <= 1.0:
                raise ValueError(f"{name} 必须在 0 到 1 之间")
        for name in ("beat", "active", "available"):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"{name} 必须是布尔值")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("source 必须是非空字符串")

    @property
    def music_like(self) -> bool:
        """有持续音量、低频明显或正在踩拍，才当作"像音乐"。"""

        return bool(self.available and self.active and (self.beat or self.bass >= 0.45))

    def describe(self) -> str:
        if not self.available:
            return "暂时听不到系统声音"
        if not self.active:
            return "系统很安静"
        mood = "有明显节拍" if self.beat else "有低频"
        return f"系统正在出声（{mood}）"


class AudioSensor:
    """后台采集系统回环音频，主线程只读最新结论。

    线程只在 ``start()`` 后创建；没有声卡、没有依赖或用户关闭时不会启动。
    读取失败一次后停掉，不会在每个心跳里反复抛异常。
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        samplerate: int = SAMPLE_RATE,
        block_frames: int = BLOCK_FRAMES,
    ) -> None:
        if isinstance(samplerate, bool) or not isinstance(samplerate, int) or samplerate <= 0:
            raise ValueError("samplerate 必须是正整数")
        if isinstance(block_frames, bool) or not isinstance(block_frames, int) or block_frames <= 0:
            raise ValueError("block_frames 必须是正整数")
        self._enabled = bool(enabled)
        self._samplerate = samplerate
        self._block_frames = block_frames
        self._lock = threading.Lock()
        self._pulse = AudioPulse(available=self._enabled, source="system")
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._failed = False
        self._bass_history: deque[float] = deque(maxlen=_HISTORY_BLOCKS)
        self._last_bass = 0.0
        self._last_beat_at = 0.0

    @property
    def enabled(self) -> bool:
        return self._enabled

    def start(self) -> None:
        """启动后台线程；关闭或已在运行时什么都不做。"""

        if not self._enabled or self._failed:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="pet-audio-loopback", daemon=True
        )
        self._thread.start()

    def poll(self) -> AudioPulse:
        """返回最近一次结论；线程未启动或还来不及采样时返回"安静"。"""

        with self._lock:
            pulse = self._pulse
        if not self._enabled:
            return AudioPulse(available=False, source="disabled")
        return pulse

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        self._thread = None

    # ------------------------------------------------------------------ 采集线程

    def _run(self) -> None:
        try:
            import numpy as np  # noqa: F401
            import soundcard as sc
        except Exception:
            self._failed = True
            logger.info("系统音频感知不可用：缺少 numpy/soundcard；按无音频信号运行")
            self._set_pulse(AudioPulse(available=False, source="unavailable"))
            return
        try:
            speaker = sc.default_speaker()
            if speaker is None:
                raise RuntimeError("没有默认扬声器")
            microphone = sc.get_microphone(speaker.id, include_loopback=True)
            if microphone is None:
                raise RuntimeError("没有可用的回环设备")
            source = _short_source(str(getattr(speaker, "name", "system")))
            with microphone.recorder(
                samplerate=self._samplerate,
                channels=1,
                blocksize=self._block_frames,
            ) as recorder:
                while not self._stop.is_set():
                    data = recorder.record(numframes=self._block_frames)
                    self._set_pulse(self._analyze(data, source=source))
        except Exception:
            self._failed = True
            logger.info("系统音频感知已停止；按无音频信号继续运行", exc_info=True)
            self._set_pulse(AudioPulse(available=False, source="unavailable"))

    def _set_pulse(self, pulse: AudioPulse) -> None:
        with self._lock:
            self._pulse = pulse

    # ------------------------------------------------------------------ 纯计算

    def _analyze(self, data: Any, *, source: str) -> AudioPulse:
        """把一段单声道波形压成音量、低频比例与节拍；不保留波形。"""

        import numpy as np

        samples = np.asarray(data, dtype=np.float32)
        if samples.ndim > 1:
            samples = samples.mean(axis=1)
        samples = samples.reshape(-1)
        if samples.size == 0:
            return AudioPulse(source=source)
        rms = float(np.sqrt(np.mean(np.square(samples))))
        level = min(1.0, rms * 8.0)
        windowed = samples * np.hanning(samples.size)
        spectrum = np.abs(np.fft.rfft(windowed))
        frequencies = np.fft.rfftfreq(samples.size, d=1.0 / self._samplerate)
        audible = frequencies >= _BASS_MIN_HZ
        bass_band = audible & (frequencies <= _BASS_MAX_HZ)
        total = float(spectrum[audible].sum()) + 1e-9
        bass_ratio = float(spectrum[bass_band].sum()) / total
        bass = min(1.0, bass_ratio * 2.2)

        flux = max(0.0, bass - self._last_bass)
        self._last_bass = bass
        self._bass_history.append(bass)
        baseline = (
            sum(self._bass_history) / len(self._bass_history)
            if self._bass_history
            else 0.0
        )
        now = time.monotonic()
        beat_now = (
            level >= 0.06
            and flux >= 0.055
            and bass >= max(0.18, baseline * 0.85)
            and now - self._last_beat_at >= _BEAT_COOLDOWN_SECONDS
        )
        if beat_now:
            self._last_beat_at = now
        beat = now - self._last_beat_at < _BEAT_HOLD_SECONDS
        active = level >= 0.05
        return AudioPulse(
            level=round(level, 4),
            bass=round(bass, 4),
            beat=bool(beat),
            active=bool(active),
            available=True,
            source=source,
        )


def _short_source(name: str) -> str:
    cleaned = " ".join(name.split())
    return cleaned[:40] or "system"
