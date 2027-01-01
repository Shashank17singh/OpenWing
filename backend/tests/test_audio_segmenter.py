import asyncio
import sys
import threading
from types import SimpleNamespace

import audio_capture
import numpy as np
import pytest
from audio_capture import (
    AudioCaptureService,
    AudioDeviceInfo,
    SpeechSegmenter,
    resample_to_16k_mono,
)


def test_automatic_wasapi_selection_respects_default_devices(monkeypatch):
    devices = [
        {
            "index": index, "name": name, "hostApi": 2,
            "maxInputChannels": 2, "defaultSampleRate": 48000,
            "isLoopbackDevice": loopback,
        }
        for index, name, loopback in [
            (0, "Other speaker", True), (1, "Default speaker", True),
            (2, "Other microphone", False), (3, "Default microphone", False),
        ]
    ]
    fake = SimpleNamespace(
        get_host_api_info_by_type=lambda _: {"index": 2, "defaultInputDevice": 3},
        get_device_count=lambda: len(devices),
        get_device_info_by_index=lambda index: devices[index],
        get_default_wasapi_loopback=lambda: devices[1],
        terminate=lambda: None,
    )
    monkeypatch.setattr(audio_capture.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", SimpleNamespace(PyAudio=lambda: fake, paWASAPI=13))

    available = audio_capture.list_audio_devices()
    resolve = AudioCaptureService._resolve_device
    assert resolve(available, None, want_loopback=True).index == 1
    assert resolve(available, None, want_loopback=False).index == 3
    assert resolve(available, 0, want_loopback=True).index == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("mic_index", [None, 1])
async def test_both_requires_a_microphone_before_starting_capture(monkeypatch, mic_index):
    loopback = AudioDeviceInfo(1, "System audio", True, 2, 48000, "wasapi")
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


@pytest.mark.asyncio
async def test_wasapi_failure_does_not_open_same_index_with_sounddevice(monkeypatch):
    loopback = AudioDeviceInfo(4, "System audio", True, 1, 16000, "wasapi")
    monkeypatch.setattr(audio_capture, "list_audio_devices", lambda: [loopback])
    wrong_devices = []
    errors = []
    failed = asyncio.Event()

    def wasapi_unavailable(*_):
        raise RuntimeError("Loopback unavailable")

    def unexpected_sounddevice(device, *_):
        wrong_devices.append(device.index)
        raise RuntimeError("Wrong audio driver")

    def report_error(message):
        errors.append(message)
        failed.set()

    service = AudioCaptureService(asyncio.get_running_loop(), lambda *_: None, report_error)
    monkeypatch.setattr(service, "_capture_pyaudiowpatch", wasapi_unavailable)
    monkeypatch.setattr(service, "_capture_sounddevice", unexpected_sounddevice)
    try:
        service.start("loopback", None, None, 0.01, 500, 200, 5)
        await asyncio.wait_for(failed.wait(), timeout=2)
        assert not service.running
    finally:
        service.stop()
    assert wrong_devices == []
    assert "Loopback unavailable" in errors[0]


@pytest.mark.asyncio
async def test_restart_blocks_late_audio_from_previous_capture(monkeypatch):
    loop = asyncio.get_running_loop()
    old_started = asyncio.Event()
    new_started = asyncio.Event()
    release_old = threading.Event()
    received = []
    service = AudioCaptureService(loop, lambda *args: received.append(args))
    devices = [
        AudioDeviceInfo(1, "Previous output", True, 1, 16000, "wasapi"),
        AudioDeviceInfo(2, "New output", True, 1, 16000, "wasapi"),
    ]
    monkeypatch.setattr(audio_capture, "list_audio_devices", lambda: devices)

    def driver(device, on_audio, stop_event):
        if device.index == 1:
            generation = service._capture_generation
            loop.call_soon_threadsafe(old_started.set)
            assert release_old.wait(5)
            on_audio(np.full(8000, 0.1, dtype=np.float32), generation)
        else:
            loop.call_soon_threadsafe(new_started.set)
            stop_event.wait(5)

    monkeypatch.setattr(service, "_capture_pyaudiowpatch", driver)
    service.start("loopback", 1, None, 0.01, 300, 200, 5)
    previous_worker = service._threads[0]
    try:
        await asyncio.wait_for(old_started.wait(), timeout=2)
        await service.stop_async()
        service.start("loopback", 2, None, 0.01, 300, 200, 5)
        await asyncio.wait_for(new_started.wait(), timeout=2)
        release_old.set()
        await asyncio.to_thread(previous_worker.join, 2)
        assert not previous_worker.is_alive()
        assert received == []
    finally:
        release_old.set()
        await service.stop_async()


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
