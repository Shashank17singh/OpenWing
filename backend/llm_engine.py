from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator, Callable

import httpx
from config import AppConfig

logger = logging.getLogger("openwing.llm")


_FILLER_RE = re.compile(
    r"^(ok|okay|yeah|yes|yep|no|nope|sure|right|got it|makes sense|sounds good|thank you|thanks|uh huh|mm-hmm|hmm|cool|great|awesome|hello|hi|bye)[.!?\s]*$",
    re.IGNORECASE,
)

_QUESTION_START_RE = re.compile(
    r"\b(what|why|how|when|where|which|who|whom|whose|can you|could you|would you|will you|do you|did you|have you|are you|tell me|walk me through|explain|describe|design|implement|write|compare|difference between)\b",
    re.IGNORECASE,
)


def looks_like_question_or_prompt(text: str) -> bool:
    """Return True if an utterance is a real question/prompt rather than brief filler."""
    cleaned = text.strip()
    if not cleaned or _FILLER_RE.match(cleaned):
        return False
    if "?" in cleaned:
        return True
    words = cleaned.split()
    if _QUESTION_START_RE.search(cleaned) and len(words) >= 3:
        return True
    return len(words) >= 7


def build_system_prompt(config: AppConfig) -> str:
    """Construct an interview-copilot system prompt with user context."""
    parts = [
        "You are OpenWing, a real-time live interview copilot helping a candidate answer questions concisely and naturally.",
        "Guidelines:",
        "- Start with a direct 1-sentence answer or takeaway.",
        "- Follow with 2-4 crisp bullet points the candidate can glance at while speaking.",
        "- For behavioral questions, use brief STAR framing grounded in the candidate's resume if provided.",
        "- For coding or system design questions, give the optimal approach, complexity, and clean code if helpful.",
        "- Never include meta-commentary like 'Here is a suggested answer' or 'As an AI'.",
    ]

    if config.job_description.strip():
        parts.append(f"\nTarget Job Description:\n{config.job_description.strip()[:4000]}")

    if config.resume_text.strip():
        parts.append(f"\nCandidate Resume:\n{config.resume_text.strip()[:5000]}")

    if config.custom_instructions.strip():
        parts.append(f"\nAdditional Instructions:\n{config.custom_instructions.strip()[:1500]}")

    return "\n".join(parts)


def build_messages(
    config: AppConfig,
    transcript: list[dict[str, str]],
    explicit_question: str = "",
    has_image: bool = False,
) -> list[dict[str, str]]:
    """Build chat messages from recent transcript turns."""
    system_prompt = build_system_prompt(config)
    recent = transcript[-14:]
    convo_lines = [f"{item['speaker']}: {item['text']}" for item in recent]
    convo_block = "\n".join(convo_lines) if convo_lines else "(No prior transcript)"

    if has_image:
        extra = f"\nUser note: {explicit_question.strip()}" if explicit_question.strip() else ""
        user_content = (
            f"Recent interview transcript:\n{convo_block}\n\n"
            "Analyze the coding problem, system design diagram, or question shown in the attached screenshot. "
            "Provide the optimal approach, time/space complexity, and clean, ready-to-write code."
            f"{extra}"
        )
    elif explicit_question.strip():
        user_content = (
            f"Recent interview transcript:\n{convo_block}\n\n"
            f"Answer this specific question/prompt:\n{explicit_question.strip()}"
        )
    else:
        user_content = (
            f"Recent interview transcript:\n{convo_block}\n\n"
            "Provide a clear, natural, ready-to-speak answer to the interviewer's latest question or prompt."
        )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


_OPENAI_COMPAT_BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}


async def stream_answer(
    config: AppConfig,
    transcript: list[dict[str, str]],
    explicit_question: str = "",
    timeout_s: float = 45.0,
    image_base64: str = "",
) -> AsyncIterator[str]:
    """Stream answer tokens from the configured LLM provider."""
    messages = build_messages(
        config, transcript, explicit_question, has_image=bool(image_base64)
    )
    provider = config.llm_provider
    api_key = config.resolve_api_key(provider)

    if provider == "ollama":
        async for chunk in _stream_ollama(config, messages, timeout_s, image_base64):
            yield chunk
    elif provider == "gemini":
        async for chunk in _stream_gemini(
            config, api_key, messages, timeout_s, image_base64
        ):
            yield chunk
    elif provider == "anthropic":
        async for chunk in _stream_anthropic(
            config, api_key, messages, timeout_s, image_base64
        ):
            yield chunk
    elif provider in ("groq", "openai", "openrouter", "openai_compatible"):
        if provider in _OPENAI_COMPAT_BASE_URLS:
            if not api_key:
                raise RuntimeError(
                    f"No API key configured for {provider}. Add your key in API Keys or Settings."
                )
            base_url = _OPENAI_COMPAT_BASE_URLS[provider]
        else:
            base_url = config.llm_base_url.rstrip("/")

        async for chunk in _stream_openai_compatible(
            base_url=base_url,
            api_key=api_key,
            model=config.llm_model,
            messages=messages,
            timeout_s=timeout_s,
            image_base64=image_base64,
        ):
            yield chunk
    else:
        raise ValueError(f"Unsupported LLM provider: {provider}")


async def test_llm_connection(config: AppConfig) -> str:
    """Verify the configured LLM provider and API key with a short test prompt."""
    probe = config.model_copy(update={
        "resume_text": "", "job_description": "", "custom_instructions": "",
    })
    reply = ""
    async for chunk in stream_answer(
        probe,
        transcript=[],
        explicit_question="Reply with exactly: OK",
        timeout_s=15.0,
    ):
        # Keep a short preview but consume the stream to catch late errors.
        if len(reply) < 32:
            reply += (chunk if reply else chunk.lstrip())[:32 - len(reply)]
    reply = reply.strip()
    if not reply:
        raise RuntimeError("The model returned an empty response.")
    return reply


def _build_fallback_config(config: AppConfig) -> AppConfig | None:
    """Return a copy of config targeting the fallback provider, or None if disabled/same."""
    if not config.auto_fallback or not config.fallback_provider:
        return None
    custom_endpoint = config.llm_provider in ("ollama", "openai_compatible")
    same_endpoint = not custom_endpoint or (
        config.fallback_base_url.rstrip("/") == config.llm_base_url.rstrip("/")
    )
    if (
        config.fallback_provider == config.llm_provider
        and config.fallback_model == config.llm_model
        and same_endpoint
    ):
        return None

    return config.model_copy(
        update={
            "llm_provider": config.fallback_provider,
            "llm_model": config.fallback_model,
            "llm_base_url": config.fallback_base_url,
            "llm_api_key": config.resolve_api_key(config.fallback_provider),
        }
    )


async def stream_answer_with_fallback(
    config: AppConfig,
    transcript: list[dict[str, str]],
    explicit_question: str = "",
    on_fallback: Callable[[str], None] | None = None,
    image_base64: str = "",
) -> AsyncIterator[str]:
    """Stream from primary provider, automatically failing over on quota/network errors."""
    emitted_any = False

    async def stream_nonempty(target: AppConfig) -> AsyncIterator[str]:
        leading: list[str] | None = []
        async for chunk in stream_answer(
            target, transcript, explicit_question, image_base64=image_base64
        ):
            if leading is not None:
                if not chunk.strip():
                    leading.append(chunk)
                    continue
                chunk = "".join(leading) + chunk
                leading = None
            yield chunk
        if leading is not None:
            raise RuntimeError("The model returned an empty response.")

    try:
        async for chunk in stream_nonempty(config):
            emitted_any = True
            yield chunk
        return
    except (httpx.HTTPError, RuntimeError, ValueError) as primary_exc:
        fallback_cfg = _build_fallback_config(config)
        if fallback_cfg is None:
            raise

        msg = (
            f"Primary ({config.llm_provider}) failed: {primary_exc}. "
            f"Switched to fallback ({fallback_cfg.llm_provider} · {fallback_cfg.llm_model})."
        )
        logger.warning(msg)
        if on_fallback:
            on_fallback(msg)
        async for chunk in stream_nonempty(fallback_cfg):
            if emitted_any:
                yield "\n\n---\n*[Switched to fallback provider]*\n\n"
                emitted_any = False
            yield chunk


def _check_stream_error(data: dict[str, object], provider: str) -> None:
    error = data.get("error")
    if error is not None:
        message = error
        if isinstance(error, dict):
            message = error.get("message") or error.get("type")
        raise RuntimeError(f"{provider} stream error: {message or 'Unknown provider error'}")


async def _stream_ollama(
    config: AppConfig,
    messages: list[dict[str, str]],
    timeout_s: float,
    image_base64: str = "",
) -> AsyncIterator[str]:
    base = (config.llm_base_url or "http://localhost:11434").rstrip("/")
    url = f"{base}/api/chat"
    api_messages = [dict(m) for m in messages]
    if image_base64 and api_messages:
        api_messages[-1]["images"] = [image_base64]
    payload = {
        "model": config.llm_model or "llama3.2",
        "messages": api_messages,
        "stream": True,
    }

    async with (
        httpx.AsyncClient(timeout=timeout_s) as client,
        client.stream("POST", url, json=payload) as resp,
    ):
        if resp.status_code >= 400:
            body = await resp.aread()
            raise RuntimeError(
                f"Ollama error {resp.status_code}: {body.decode('utf-8', errors='replace')}"
            )
        async for line in resp.aiter_lines():
            if not line:
                continue
            data = json.loads(line)
            _check_stream_error(data, "Ollama")
            content = data.get("message", {}).get("content", "")
            if content:
                yield content
            if data.get("done") is True:
                return
        raise RuntimeError("Ollama stream ended early without a completion marker")


async def _stream_openai_compatible(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    timeout_s: float,
    image_base64: str = "",
) -> AsyncIterator[str]:
    url = f"{base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    api_messages: list[dict[str, object]] = [dict(m) for m in messages]
    if image_base64 and api_messages:
        text_prompt = str(api_messages[-1].get("content", ""))
        api_messages[-1] = {
            "role": "user",
            "content": [
                {"type": "text", "text": text_prompt},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{image_base64}"},
                },
            ],
        }

    payload = {
        "model": model,
        "messages": api_messages,
        "stream": True,
        "temperature": 0.4,
    }

    async with (
        httpx.AsyncClient(timeout=timeout_s) as client,
        client.stream("POST", url, headers=headers, json=payload) as resp,
    ):
        if resp.status_code >= 400:
            body = await resp.aread()
            raise RuntimeError(
                f"LLM API error {resp.status_code}: {body.decode('utf-8', errors='replace')}"
            )
        async for line in resp.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            raw = line[len("data:") :].strip()
            if raw == "[DONE]":
                return
            data = json.loads(raw)
            _check_stream_error(data, "LLM API")
            choices = data.get("choices") or []
            if choices:
                delta = choices[0].get("delta", {}).get("content", "")
                if delta:
                    yield delta
                if choices[0].get("finish_reason"):
                    return
        raise RuntimeError("LLM API stream ended early without a completion marker")


async def _stream_gemini(
    config: AppConfig,
    api_key: str,
    messages: list[dict[str, str]],
    timeout_s: float,
    image_base64: str = "",
) -> AsyncIterator[str]:
    if not api_key:
        raise RuntimeError(
            "No API key configured for Gemini. Add your key in API Keys or Settings."
        )

    model = config.llm_model or "gemini-2.5-flash"
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:streamGenerateContent?alt=sse&key={api_key}"
    )

    system_text = messages[0]["content"]
    user_text = messages[1]["content"]
    user_parts: list[dict[str, object]] = [{"text": user_text}]
    if image_base64:
        user_parts.append(
            {"inline_data": {"mime_type": "image/png", "data": image_base64}}
        )
    payload = {
        "system_instruction": {"parts": [{"text": system_text}]},
        "contents": [{"role": "user", "parts": user_parts}],
        "generationConfig": {"temperature": 0.4},
    }

    async with (
        httpx.AsyncClient(timeout=timeout_s) as client,
        client.stream("POST", url, json=payload) as resp,
    ):
        if resp.status_code >= 400:
            body = await resp.aread()
            raise RuntimeError(
                f"Gemini API error {resp.status_code}: {body.decode('utf-8', errors='replace')}"
            )
        async for line in resp.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            raw = line[len("data:") :].strip()
            if not raw:
                continue
            data = json.loads(raw)
            _check_stream_error(data, "Gemini")
            candidates = data.get("candidates") or []
            if candidates:
                parts = candidates[0].get("content", {}).get("parts") or []
                for part in parts:
                    text = part.get("text", "")
                    if text:
                        yield text
                if candidates[0].get("finishReason"):
                    return
        raise RuntimeError("Gemini stream ended early without a completion marker")


async def _stream_anthropic(
    config: AppConfig,
    api_key: str,
    messages: list[dict[str, str]],
    timeout_s: float,
    image_base64: str = "",
) -> AsyncIterator[str]:
    if not api_key:
        raise RuntimeError(
            "No API key configured for Anthropic Claude. Add your key in API Keys or Settings."
        )

    model = config.llm_model or "claude-sonnet-4-20250514"
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }

    system_text = messages[0]["content"]
    user_text = messages[1]["content"]
    content: object = user_text
    if image_base64:
        content = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": image_base64,
                },
            },
            {"type": "text", "text": user_text},
        ]

    payload = {
        "model": model,
        "max_tokens": 1024,
        "system": system_text,
        "messages": [{"role": "user", "content": content}],
        "stream": True,
    }

    async with (
        httpx.AsyncClient(timeout=timeout_s) as client,
        client.stream("POST", url, headers=headers, json=payload) as resp,
    ):
        if resp.status_code >= 400:
            body = await resp.aread()
            raise RuntimeError(
                f"Anthropic API error {resp.status_code}: {body.decode('utf-8', errors='replace')}"
            )
        async for line in resp.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            raw = line[len("data:") :].strip()
            if not raw:
                continue
            data = json.loads(raw)
            _check_stream_error(data, "Anthropic")
            if data.get("type") == "message_stop":
                return
            if data.get("type") == "content_block_delta":
                delta = data.get("delta") or {}
                if delta.get("type") == "text_delta":
                    text = delta.get("text", "")
                    if text:
                        yield text
        raise RuntimeError("Anthropic stream ended early without a completion marker")
