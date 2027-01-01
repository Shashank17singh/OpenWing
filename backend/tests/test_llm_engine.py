from contextlib import asynccontextmanager
from types import SimpleNamespace

import llm_engine
import pytest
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
@pytest.mark.parametrize("fallback_provider", ["ollama", "groq"])
async def test_stream_answer_with_fallback_switches_on_primary_error(monkeypatch, fallback_provider):
    async def fake_stream_answer(cfg, transcript, explicit_question="", image_base64=""):
        if cfg.llm_model == "llama-3.3-70b-versatile":
            raise RuntimeError("LLM API error 429: rate limit exceeded")
        yield "Fallback answer"

    monkeypatch.setattr(llm_engine, "stream_answer", fake_stream_answer)

    cfg = AppConfig(
        llm_provider="groq",
        llm_model="llama-3.3-70b-versatile",
        auto_fallback=True,
        fallback_provider=fallback_provider,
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
    assert f"Switched to fallback ({fallback_provider}" in notices[0]


def mock_stream_client(monkeypatch, response_lines, routes):
    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        @asynccontextmanager
        async def stream(self, method, url, **kwargs):
            routes.append(url)
            yield SimpleNamespace(status_code=200, aiter_lines=lambda: response_lines(url))

    monkeypatch.setattr(llm_engine.httpx, "AsyncClient", Client)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,frame,end", [
    ("openai", '{"choices":[{"delta":{"content":"Partial answer"}}]}', "[DONE]"),
    ("gemini", '{"candidates":[{"content":{"parts":[{"text":"Partial answer"}]}}]}',
     '{"candidates":[{"finishReason":"STOP"}]}'),
    ("anthropic", '{"type":"content_block_delta","delta":{"type":"text_delta","text":"Partial answer"}}',
     '{"type":"message_stop"}'),
])
@pytest.mark.parametrize("complete", [False, True])
async def test_stream_completion(monkeypatch, provider, frame, end, complete):
    async def lines(url):
        if url.startswith("http://backup.invalid"):
            yield 'data: {"choices":[{"delta":{"content":"Backup"}}]}'
            yield "data: [DONE]"
        else:
            yield "data: " + frame
            if complete:
                yield "data: " + end

    mock_stream_client(monkeypatch, lines, [])
    config = AppConfig(llm_provider=provider, api_keys={provider: "test"},
                       fallback_provider="openai_compatible", fallback_base_url="http://backup.invalid")
    notices = []
    chunks = [item async for item in stream_answer_with_fallback(
        config, [], "Question", on_fallback=notices.append
    )]
    assert chunks[0] == "Partial answer"
    if complete:
        assert not notices and len(chunks) == 1
    else:
        assert chunks[-1] == "Backup"
        assert "ended early" in notices[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("truncated", [False, True])
async def test_ollama_stream_error_after_partial_answer_triggers_fallback(monkeypatch, truncated):
    routes = []

    async def response_lines(url):
        if url.endswith("/api/chat"):
            yield '{"message":{"content":"Partial answer"},"done":false}'
            if truncated:
                return
            yield '{"error":"Model failed during generation"}'
        else:
            yield 'data: {"choices":[{"delta":{"content":"Backup answer"}}]}'
            yield "data: [DONE]"

    mock_stream_client(monkeypatch, response_lines, routes)
    config = AppConfig(
        llm_provider="ollama", fallback_provider="openai_compatible",
        fallback_base_url="http://backup.invalid",
    )
    notices = []
    chunks = [chunk async for chunk in stream_answer_with_fallback(
        config, [], "Question", on_fallback=notices.append
    )]
    assert chunks[0] == "Partial answer"
    assert chunks[-1] == "Backup answer"
    assert routes[-1] == "http://backup.invalid/chat/completions"
    assert ("ended early" if truncated else "Model failed during generation") in notices[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("backup", ["  backup", "   "])
async def test_empty_model_response_triggers_fallback(monkeypatch, backup):
    routes = []

    async def fake_stream(cfg, *args, **kwargs):
        routes.append(cfg.llm_provider)
        if cfg.llm_provider == "ollama":
            yield backup[:2]
            yield backup[2:]

    monkeypatch.setattr(llm_engine, "stream_answer", fake_stream)
    cfg = AppConfig(llm_provider="groq", fallback_provider="ollama")
    stream = stream_answer_with_fallback(cfg, [])
    if backup.strip():
        assert "".join([chunk async for chunk in stream]) == backup
    else:
        with pytest.raises(RuntimeError, match="empty response"):
            _ = [chunk async for chunk in stream]
    assert routes == ["groq", "ollama"]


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

