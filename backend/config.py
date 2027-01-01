from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel, Field

AudioSource = Literal["loopback", "mic", "both"]
LLMProvider = Literal[
    "ollama", "groq", "gemini", "openai", "anthropic", "openrouter", "openai_compatible"
]

_ENV_KEY_MAP: dict[str, tuple[str, ...]] = {
    "groq": ("OPENWING_GROQ_API_KEY", "GROQ_API_KEY"),
    "gemini": ("OPENWING_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENWING_OPENAI_API_KEY", "OPENAI_API_KEY"),
    "anthropic": ("OPENWING_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
    "openrouter": ("OPENWING_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"),
    "openai_compatible": ("OPENWING_API_KEY",),
}


class AppConfig(BaseModel):
    """Runtime configuration for OpenWing backend."""

    # Audio & VAD
    audio_source: AudioSource = "loopback"
    loopback_device_index: int | None = None
    mic_device_index: int | None = None
    vad_threshold: float = Field(default=0.012, ge=0.001, le=0.5)
    silence_duration_ms: int = Field(default=900, ge=250, le=5000)
    min_speech_ms: int = Field(default=450, ge=100, le=3000)
    max_chunk_seconds: float = Field(default=18.0, ge=3.0, le=60.0)

    # Speech-to-Text (faster-whisper)
    whisper_model: str = "base.en"
    whisper_device: str = "auto"
    whisper_language: str = "en"

    # LLM Engine
    llm_provider: LLMProvider = "ollama"
    llm_model: str = "llama3.2"
    llm_base_url: str = "http://localhost:11434"
    llm_api_key: str = ""
    api_keys: dict[str, str] = Field(default_factory=dict)
    auto_answer: bool = True
    smart_question_filter: bool = True

    # Automatic Fallback (used if primary hits rate limit / quota / network error)
    auto_fallback: bool = True
    fallback_provider: LLMProvider | None = "ollama"
    fallback_model: str = "llama3.2"
    fallback_base_url: str = "http://localhost:11434"

    # Interview Context
    resume_text: str = ""
    job_description: str = ""
    custom_instructions: str = ""

    def resolve_api_key(self, provider: str | None = None) -> str:
        """Resolve the API key for a provider from per-provider map, legacy field, or env."""
        target = provider or self.llm_provider
        key = (self.api_keys.get(target) or "").strip()
        if key:
            return key
        if target == self.llm_provider and self.llm_api_key.strip():
            return self.llm_api_key.strip()
        for env_name in _ENV_KEY_MAP.get(target, ()):
            env_val = os.getenv(env_name, "").strip()
            if env_val:
                return env_val
        return ""

