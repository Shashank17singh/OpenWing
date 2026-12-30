import asyncio

import audio_capture
import numpy as np
import pytest
from audio_capture import (
    AudioCaptureService,
    AudioDeviceInfo,
    SpeechSegmenter,
    resample_to_16k_mono,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("mic_index", [None, 1])
async def test_both_requires_a_microphone_before_starting_capture(monkeypatch, mic_index):
    loopback = AudioDeviceInfo(1, "System audio", True, 2, 48000)
    monkeypatch.setattr(audio_capture, "list_audio_devices", lambda: [loopback])
    service = AudioCaptureService(asyncio.get_running_loop(), lambda *_: None)
    captures = []
    monkeypatch.setattr(service, "_capture_loop", lambda *args: captures.append(args))

    try:
        with pytest.raises(RuntimeError, match="No microphone input device"):
            service.start("both", None, mic_index, 0.01, 500, 200, 5)
        assert not service.running
    finally:
        service.stop()
    assert captures == []


def test_resample_to_16k_mono_stereo_downmix():
    # 48 kHz stereo for 0.1s -> 4800 frames * 2 channels
    frames = 4800
    stereo = np.ones((frames, 2), dtype=np.float32) * 0.5
    out = resample_to_16k_mono(stereo, orig_sr=48000, channels=2)
    assert out.ndim == 1
    assert len(out) == 1600
    assert np.allclose(out, 0.5, atol=1e-4)


def test_speech_segmenter_emits_after_silence():
    seg = SpeechSegmenter(
        sample_rate=16000,
        vad_threshold=0.01,
        silence_duration_ms=300,
        min_speech_ms=200,
        max_chunk_seconds=5.0,
    )
    # 300 ms of voiced signal (RMS = 0.1)
    voiced = np.full(4800, 0.1, dtype=np.float32)
    assert seg.push(voiced) is None

    # 300 ms of silence -> triggers flush
    silence = np.zeros(4800, dtype=np.float32)
    out = seg.push(silence)
    assert out is not None
    assert len(out) == 9600


def test_speech_segmenter_ignores_short_noise():
    seg = SpeechSegmenter(
        sample_rate=16000,
        vad_threshold=0.01,
        silence_duration_ms=200,
        min_speech_ms=400,
        max_chunk_seconds=5.0,
    )
    # Only 100 ms of voiced signal (below min_speech_ms)
    short_click = np.full(1600, 0.2, dtype=np.float32)
    assert seg.push(short_click) is None

    silence = np.zeros(3200, dtype=np.float32)
    assert seg.push(silence) is None
