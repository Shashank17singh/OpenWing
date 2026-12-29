import pytest

import llm_engine
from config import AppConfig
from llm_engine import (
    build_messages,
    build_system_prompt,
    looks_like_question_or_prompt,
    stream_answer_with_fallback,
)


def test_build_system_prompt_includes_context():
    cfg = AppConfig(
        resume_text="Senior Python Engineer at Acme",
        job_description="Looking for FastAPI and distributed systems",
        custom_instructions="Keep answers under 30 seconds",
    )
    prompt = build_system_prompt(cfg)
    assert "Senior Python Engineer at Acme" in prompt
    assert "FastAPI and distributed systems" in prompt
    assert "Keep answers under 30 seconds" in prompt


def test_build_messages_uses_explicit_question():
    cfg = AppConfig()
    transcript = [{"speaker": "Interviewer", "text": "Tell me about yourself."}]
    msgs = build_messages(cfg, transcript, explicit_question="Explain CAP theorem")
    assert len(msgs) == 2
    assert msgs[0]["role"] == "system"
    assert "Explain CAP theorem" in msgs[1]["content"]
    assert "Tell me about yourself." in msgs[1]["content"]


def test_resolve_api_key_prefers_provider_map_and_falls_back_to_env(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_from_env")
    cfg = AppConfig(
        llm_provider="groq",
        api_keys={"gemini": "AIza_saved"},
    )
    assert cfg.resolve_api_key("gemini") == "AIza_saved"
    assert cfg.resolve_api_key("groq") == "gsk_from_env"


@pytest.mark.asyncio
async def test_stream_answer_with_fallback_switches_on_primary_error(monkeypatch):
    async def fake_stream_answer(cfg, transcript, explicit_question="", image_base64=""):
        if cfg.llm_provider == "groq":
            raise RuntimeError("LLM API error 429: rate limit exceeded")
        yield "Fallback answer"

    monkeypatch.setattr(llm_engine, "stream_answer", fake_stream_answer)

    cfg = AppConfig(
        llm_provider="groq",
        llm_model="llama-3.3-70b-versatile",
        auto_fallback=True,
        fallback_provider="ollama",
        fallback_model="llama3.2",
    )
    notices = []
    chunks = []
    async for chunk in stream_answer_with_fallback(
        cfg, [], explicit_question="Hi", on_fallback=notices.append
    ):
        chunks.append(chunk)

    assert "".join(chunks) == "Fallback answer"
    assert len(notices) == 1
    assert "Switched to fallback (ollama" in notices[0]


def test_looks_like_question_or_prompt_filters_filler():
    assert looks_like_question_or_prompt("Okay") is False
    assert looks_like_question_or_prompt("Sounds good.") is False
    assert looks_like_question_or_prompt("Um, yeah") is False
    assert looks_like_question_or_prompt("Tell me about your last project") is True
    assert looks_like_question_or_prompt("How does consistent hashing work?") is True
    assert (
        looks_like_question_or_prompt(
            "Let us talk about how you would scale this service to ten million users"
        )
        is True
    )


def test_build_messages_includes_screenshot_instruction_when_has_image():
    cfg = AppConfig()
    msgs = build_messages(cfg, [], explicit_question="Use Python", has_image=True)
    assert "attached screenshot" in msgs[1]["content"]
    assert "Use Python" in msgs[1]["content"]

