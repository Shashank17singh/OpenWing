from __future__ import annotations

import logging
import threading

import numpy as np

logger = logging.getLogger("openwing.transcriber")


class WhisperTranscriber:
    """Thread-safe wrapper around faster-whisper for local offline STT."""

    def __init__(self, model_name: str = "base.en", device: str = "auto") -> None:
        self.model_name = model_name
        self.device = device
        self._model = None
        self._lock = threading.Lock()

    def configure(self, model_name: str, device: str) -> None:
        with self._lock:
            if model_name != self.model_name or device != self.device:
                self.model_name = model_name
                self.device = device
                self._model = None

    def _ensure_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            compute_type = "int8" if self.device == "cpu" else "default"
            logger.info(
                "Loading faster-whisper model=%s device=%s",
                self.model_name,
                self.device,
            )
            self._model = WhisperModel(
                self.model_name,
                device=self.device,
                compute_type=compute_type,
            )
        return self._model

    def warmup(self) -> None:
        """Pre-download and load the configured Whisper model into memory."""
        with self._lock:
            self._ensure_model()

    def transcribe(self, audio_16k: np.ndarray, language: str = "en") -> str:
        """Transcribe a 16 kHz mono float32 numpy array to text."""
        if audio_16k.size == 0:
            return ""
        lang_arg = None if not language or language == "auto" else language
        with self._lock:
            model = self._ensure_model()
            segments, _ = model.transcribe(
                audio_16k,
                language=lang_arg,
                beam_size=1,
                vad_filter=True,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text.strip())
            return text.strip()
