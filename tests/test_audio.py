"""系统音频感知的纯计算回归：不打开声卡，只验证波形到结论的边界。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from project_pet.application.runtime import PetRuntime
from project_pet.environment.audio import AudioPulse, AudioSensor


def _tone(frequency: float, seconds: float = 0.1, amplitude: float = 0.4):
    numpy = pytest.importorskip("numpy")
    frames = int(16_000 * seconds)
    t = numpy.arange(frames, dtype=numpy.float32) / 16_000
    return (numpy.sin(2 * math.pi * frequency * t) * amplitude).astype(numpy.float32)


def test_audio_pulse_validates_and_describes() -> None:
    pulse = AudioPulse(level=0.5, bass=0.6, beat=True, active=True)
    assert pulse.music_like is True
    assert "节拍" in pulse.describe()
    assert AudioPulse(available=False).describe() == "暂时听不到系统声音"
    with pytest.raises(ValueError):
        AudioPulse(level=1.2)
    with pytest.raises(TypeError):
        AudioPulse(beat=1)  # type: ignore[arg-type]


def test_silence_is_not_music() -> None:
    numpy = pytest.importorskip("numpy")
    sensor = AudioSensor()
    pulse = sensor._analyze(numpy.zeros(1600, dtype=numpy.float32), source="test")
    assert pulse.active is False
    assert pulse.music_like is False
    assert pulse.level == 0.0


def test_bass_heavy_tone_is_detected_and_beat_holds() -> None:
    sensor = AudioSensor()
    pulse = sensor._analyze(_tone(100.0), source="test")
    assert pulse.available is True
    assert pulse.level > 0.5
    assert pulse.bass > 0.2
    assert pulse.beat is True
    assert pulse.music_like is True


def test_high_frequency_tone_has_little_bass() -> None:
    sensor = AudioSensor()
    pulse = sensor._analyze(_tone(4200.0, amplitude=0.25), source="test")
    assert pulse.active is True
    assert pulse.bass < 0.2


def test_disabled_sensor_never_starts_a_thread() -> None:
    sensor = AudioSensor(enabled=False)
    sensor.start()
    assert sensor._thread is None
    assert sensor.poll().available is False
    sensor.close()


def _runtime_with_audio(pulse: AudioPulse, *, kind: str | None):
    calls: list[dict] = []

    class Window:
        def set_music_pulse(self, **kwargs) -> None:
            calls.append(kwargs)

    runtime = PetRuntime.__new__(PetRuntime)
    runtime.window = Window()
    runtime.state = SimpleNamespace(paused=False)
    runtime._audio_probe = lambda: pulse
    runtime.user_activity = SimpleNamespace(
        tracker=SimpleNamespace(current=None if kind is None else SimpleNamespace(kind=kind))
    )
    return runtime, calls


def test_runtime_only_dances_in_media_scenes() -> None:
    pulse = AudioPulse(level=0.8, bass=0.7, beat=True, active=True)
    runtime, calls = _runtime_with_audio(pulse, kind="video")
    runtime._follow_audio()
    assert calls[-1]["active"] is True

    runtime, calls = _runtime_with_audio(pulse, kind="meeting")
    runtime._follow_audio()
    assert calls[-1]["active"] is False

    runtime, calls = _runtime_with_audio(AudioPulse(available=False), kind="video")
    runtime._follow_audio()
    assert calls[-1]["active"] is False
