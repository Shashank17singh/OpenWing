from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np

logger = logging.getLogger("openwing.audio")

TARGET_SAMPLE_RATE = 16000


@dataclass
class AudioDeviceInfo:
    index: int
    name: str
    is_loopback: bool
    channels: int
    sample_rate: int
    backend: Literal["wasapi", "sounddevice"]
    is_default: bool = False


def resample_to_16k_mono(
    audio: np.ndarray, orig_sr: int, channels: int = 1
) -> np.ndarray:
    """Convert interleaved or multi-channel float32 audio to 16 kHz mono."""
    if audio.size == 0:
        return np.array([], dtype=np.float32)

    data = np.asarray(audio, dtype=np.float32)
    if channels > 1:
        if data.ndim == 1:
            frames = len(data) // channels
            data = data[: frames * channels].reshape(frames, channels)
        data = data.mean(axis=1)
    elif data.ndim > 1:
        data = data.mean(axis=1)

    if orig_sr == TARGET_SAMPLE_RATE:
        return data.astype(np.float32, copy=False)

    duration = len(data) / float(orig_sr)
    target_len = max(1, round(duration * TARGET_SAMPLE_RATE))
    old_idx = np.linspace(0.0, len(data) - 1, num=len(data), dtype=np.float64)
    new_idx = np.linspace(0.0, len(data) - 1, num=target_len, dtype=np.float64)
    return np.interp(new_idx, old_idx, data).astype(np.float32)


class SpeechSegmenter:
    """Energy-based VAD that segments 16 kHz mono PCM frames into utterances."""

    def __init__(
        self,
        sample_rate: int = TARGET_SAMPLE_RATE,
        vad_threshold: float = 0.012,
        silence_duration_ms: int = 900,
        min_speech_ms: int = 450,
        max_chunk_seconds: float = 18.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.vad_threshold = vad_threshold
        self.silence_samples = int(sample_rate * silence_duration_ms / 1000)
        self.min_speech_samples = int(sample_rate * min_speech_ms / 1000)
        self.max_samples = int(sample_rate * max_chunk_seconds)

        self._buffer: list[np.ndarray] = []
        self._buffered_samples = 0
        self._speech_samples = 0
        self._trailing_silence = 0
        self._in_speech = False

    def push(self, chunk: np.ndarray) -> np.ndarray | None:
        """Push a 16 kHz mono float32 chunk; returns a completed utterance or None."""
        if chunk.size == 0:
            return None

        rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float32))))
        is_voiced = rms >= self.vad_threshold

        if is_voiced:
            self._in_speech = True
            self._trailing_silence = 0
            self._speech_samples += len(chunk)
            self._buffer.append(chunk)
            self._buffered_samples += len(chunk)
        elif self._in_speech:
            self._trailing_silence += len(chunk)
            self._buffer.append(chunk)
            self._buffered_samples += len(chunk)

            if self._trailing_silence >= self.silence_samples:
                return self._flush()
        else:
            return None

        if self._buffered_samples >= self.max_samples:
            return self._flush()

        return None

    def flush(self) -> np.ndarray | None:
        """Force-flush any buffered speech."""
        if not self._in_speech:
            return None
        return self._flush()

    def _flush(self) -> np.ndarray | None:
        if not self._buffer:
            self.reset()
            return None

        if self._speech_samples < self.min_speech_samples:
            self.reset()
            return None

        audio = np.concatenate(self._buffer).astype(np.float32, copy=False)
        self.reset()
        return audio

    def reset(self) -> None:
        """Discard speech that has not yet been emitted."""
        self._buffer.clear()
        self._buffered_samples = 0
        self._speech_samples = 0
        self._trailing_silence = 0
        self._in_speech = False


def list_audio_devices() -> list[AudioDeviceInfo]:
    """List available loopback (system audio) and microphone devices."""
    devices: list[AudioDeviceInfo] = []

    if sys.platform == "win32":
        try:
            import pyaudiowpatch as pyaudio  # type: ignore

            pa = pyaudio.PyAudio()
            try:
                wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                wasapi_idx = wasapi_info["index"]
                default_mic = wasapi_info.get("defaultInputDevice")
                try:
                    default_loopback = pa.get_default_wasapi_loopback()["index"]
                except (OSError, LookupError):
                    default_loopback = None
                for i in range(pa.get_device_count()):
                    dev = pa.get_device_info_by_index(i)
                    if dev.get("hostApi") != wasapi_idx:
                        continue
                    max_in = int(dev.get("maxInputChannels", 0))
                    is_loopback = bool(dev.get("isLoopbackDevice", False))
                    if max_in > 0:
                        devices.append(
                            AudioDeviceInfo(
                                index=int(dev["index"]),
                                name=str(dev["name"]),
                                is_loopback=is_loopback,
                                channels=max_in,
                                sample_rate=int(dev.get("defaultSampleRate", 48000)),
                                backend="wasapi",
                                is_default=dev["index"] == (
                                    default_loopback if is_loopback else default_mic
                                ),
                            )
                        )
            finally:
                pa.terminate()
            if devices:
                return devices
        except Exception as exc:
            logging.getLogger(__name__).debug("Audio capture operation failed", exc_info=True)
            logger.warning("pyaudiowpatch enumeration failed, falling back: %s", exc)

    try:
        import sounddevice as sd  # type: ignore

        try:
            default_mic = sd.query_devices(kind="input")["index"]
        except (ValueError, sd.PortAudioError):
            default_mic = None
        for idx, dev in enumerate(sd.query_devices()):
            max_in = int(dev.get("max_input_channels", 0))
            if max_in > 0:
                devices.append(
                    AudioDeviceInfo(
                        index=idx,
                        name=str(dev["name"]),
                        is_loopback=False,
                        channels=max_in,
                        sample_rate=int(dev.get("default_samplerate", 16000)),
                        backend="sounddevice",
                        is_default=idx == default_mic,
                    )
                )
    except Exception as exc:
        logging.getLogger(__name__).debug("Audio capture operation failed", exc_info=True)
        logger.warning("sounddevice enumeration failed: %s", exc)

    return devices


class AudioCaptureService:
    """Manages background audio capture streams and emits segmented utterances."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        on_segment: Callable[[str, np.ndarray], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._loop = loop
        self._on_segment = on_segment
        self._on_error = on_error
        self._stop_event = threading.Event()
        self._capture_generation = 0
        self._threads: list[threading.Thread] = []
        self.running = False

    def start(
        self,
        source: str,
        loopback_device_index: int | None,
        mic_device_index: int | None,
        vad_threshold: float,
        silence_duration_ms: int,
        min_speech_ms: int,
        max_chunk_seconds: float,
    ) -> None:
        self.stop()
        devices = list_audio_devices()
        inputs: list[tuple[AudioDeviceInfo, str]] = []

        if source in ("loopback", "both"):
            dev = self._resolve_device(devices, loopback_device_index, want_loopback=True)
            if dev is None:
                raise RuntimeError(
                    "No system audio loopback device found. On Windows, ensure an active playback device exists."
                )
            inputs.append((dev, "Interviewer"))

        if source in ("mic", "both"):
            dev = self._resolve_device(devices, mic_device_index, want_loopback=False)
            if dev is None:
                raise RuntimeError("No microphone input device found.")
            inputs.append((dev, "You"))

        self._stop_event = threading.Event()
        try:
            for dev, speaker in inputs:
                thread = threading.Thread(
                    target=self._capture_loop,
                    args=(
                        dev,
                        speaker,
                        vad_threshold,
                        silence_duration_ms,
                        min_speech_ms,
                        max_chunk_seconds,
                        self._stop_event,
                    ),
                    daemon=True,
                )
                thread.start()
                self._threads.append(thread)
        except Exception:
            self.stop()
            raise
        self.running = True

    def stop(self) -> None:
        self._join_threads(self._signal_stop())

    async def stop_async(self) -> None:
        threads = self._signal_stop()
        if threads:
            joined = asyncio.create_task(asyncio.to_thread(self._join_threads, threads))
            try:
                await asyncio.shield(joined)
            except asyncio.CancelledError:
                await joined
                raise

    def _signal_stop(self) -> list[threading.Thread]:
        self._stop_event.set()
        threads, self._threads = self._threads, []
        self.running = False
        return threads

    @staticmethod
    def _join_threads(threads: list[threading.Thread]) -> None:
        for thread in threads:
            thread.join(timeout=1.5)

    def discard_buffered_audio(self) -> None:
        """Invalidate buffered speech and pending callbacks across capture streams."""
        self._capture_generation += 1

    def _deliver_segment(
        self, speaker: str, segment: np.ndarray, generation: int, stop_event: threading.Event
    ) -> None:
        if stop_event is self._stop_event and generation == self._capture_generation:
            self._on_segment(speaker, segment)

    @staticmethod
    def _resolve_device(
        devices: list[AudioDeviceInfo],
        preferred_index: int | None,
        want_loopback: bool,
    ) -> AudioDeviceInfo | None:
        matching = [device for device in devices if device.is_loopback == want_loopback]
        for device in matching:
            if device.index == preferred_index:
                return device
        default = next((device for device in matching if device.is_default), None)
        return default or (matching[0] if matching else None)

    def _capture_loop(
        self,
        dev: AudioDeviceInfo,
        speaker: str,
        vad_threshold: float,
        silence_duration_ms: int,
        min_speech_ms: int,
        max_chunk_seconds: float,
        stop_event: threading.Event,
    ) -> None:
        segmenter = SpeechSegmenter(
            vad_threshold=vad_threshold,
            silence_duration_ms=silence_duration_ms,
            min_speech_ms=min_speech_ms,
            max_chunk_seconds=max_chunk_seconds,
        )
        generation = self._capture_generation

        def emit(segment: np.ndarray | None) -> None:
            if segment is not None:
                self._loop.call_soon_threadsafe(
                    self._deliver_segment, speaker, segment, generation, stop_event
                )

        def push(audio: np.ndarray, captured_generation: int) -> None:
            nonlocal generation
            if stop_event is not self._stop_event or captured_generation != self._capture_generation:
                return
            if captured_generation != generation:
                segmenter.reset()
                generation = captured_generation
            emit(segmenter.push(audio))

        try:
            if dev.backend == "wasapi":
                self._capture_pyaudiowpatch(dev, push, stop_event)
            else:
                self._capture_sounddevice(dev, push, stop_event)
        except Exception as exc:
            logging.getLogger(__name__).debug("Audio capture operation failed", exc_info=True)
            if not stop_event.is_set():
                message = f"Audio capture failed for {dev.name}: {exc}"
                logger.error("%s", message)
                self._loop.call_soon_threadsafe(self._capture_failed, stop_event, message)
        finally:
            if stop_event is self._stop_event and generation == self._capture_generation:
                emit(segmenter.flush())

    def _capture_failed(self, stop_event: threading.Event, message: str) -> None:
        if stop_event is not self._stop_event or stop_event.is_set():
            return
        stop_event.set()
        self.running = False
        if self._on_error is not None:
            self._on_error(message)

    def _capture_pyaudiowpatch(
        self,
        dev: AudioDeviceInfo,
        on_audio: Callable[[np.ndarray, int], None],
        stop_event: threading.Event,
    ) -> None:
        import pyaudiowpatch as pyaudio  # type: ignore

        pa = pyaudio.PyAudio()
        frames_per_buffer = max(512, int(dev.sample_rate * 0.06))
        try:
            stream = pa.open(
                format=pyaudio.paFloat32,
                channels=dev.channels,
                rate=dev.sample_rate,
                input=True,
                input_device_index=dev.index,
                frames_per_buffer=frames_per_buffer,
            )
            try:
                while not stop_event.is_set():
                    generation = self._capture_generation
                    raw = stream.read(frames_per_buffer, exception_on_overflow=False)
                    pcm = np.frombuffer(raw, dtype=np.float32)
                    on_audio(resample_to_16k_mono(pcm, dev.sample_rate, dev.channels), generation)
            finally:
                stream.close()
        finally:
            pa.terminate()

    def _capture_sounddevice(
        self,
        dev: AudioDeviceInfo,
        on_audio: Callable[[np.ndarray, int], None],
        stop_event: threading.Event,
    ) -> None:
        import sounddevice as sd  # type: ignore

        blocksize = max(512, int(dev.sample_rate * 0.06))

        def callback(indata, frames, time_info, status):
            generation = self._capture_generation
            if stop_event.is_set():
                return
            mono_16k = resample_to_16k_mono(
                indata.copy(), dev.sample_rate, dev.channels
            )
            on_audio(mono_16k, generation)

        with sd.InputStream(
            device=dev.index,
            channels=dev.channels,
            samplerate=dev.sample_rate,
            dtype="float32",
            blocksize=blocksize,
            callback=callback,
        ):
            while not stop_event.is_set():
                time.sleep(0.1)
