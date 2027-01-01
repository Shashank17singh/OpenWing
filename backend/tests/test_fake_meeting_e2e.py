import base64
import time

import llm_engine
import numpy as np
import server
from audio_capture import SpeechSegmenter, resample_to_16k_mono
from fastapi.testclient import TestClient
from server import app


def test_fake_meeting_end_to_end(monkeypatch):
    """Simulate a live meeting: audio -> VAD -> STT -> filler filter -> auto-answer -> fallback -> screenshot."""
    monkeypatch.setattr(server, "_AUTH_TOKEN", "meeting-test-token")
    headers = {"X-OpenWing-Token": "meeting-test-token"}

    # Fake STT that maps voiced segments in sequence
    utterances = iter(
        [
            "Okay, sounds good.",
            "How would you design a distributed rate limiter?",
        ]
    )
    monkeypatch.setattr(
        server.state.transcriber,
        "transcribe",
        lambda audio, language="en": next(utterances, ""),
    )

    # Fake LLM: primary Groq hits 429 rate limit, fallback Ollama answers; also handles screenshot
    async def fake_stream_answer(cfg, transcript, explicit_question="", image_base64=""):
        if image_base64:
            yield "Use a hash map for Two Sum in O(n) time."
            return
        if cfg.llm_provider == "groq":
            raise RuntimeError("LLM API error 429: rate limit exceeded")
        yield "Use a token bucket backed by Redis with Lua scripts."

    monkeypatch.setattr(llm_engine, "stream_answer", fake_stream_answer)

    with TestClient(app) as client:
        # Configure Groq primary + Ollama fallback + auto_answer + smart_question_filter
        cfg = client.get("/config", headers=headers).json()
        cfg["llm_provider"] = "groq"
        cfg["llm_model"] = "llama-3.3-70b-versatile"
        cfg["auto_answer"] = True
        cfg["smart_question_filter"] = True
        cfg["auto_fallback"] = True
        cfg["fallback_provider"] = "ollama"
        cfg["fallback_model"] = "llama3.2"
        assert client.post("/config", json=cfg, headers=headers).status_code == 200

        with client.websocket_connect("/ws?token=meeting-test-token") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "init"

            # 1) Simulate 48kHz stereo interviewer audio -> 16kHz mono -> VAD segmenter
            seg = SpeechSegmenter(
                sample_rate=16000,
                vad_threshold=0.01,
                silence_duration_ms=200,
                min_speech_ms=200,
            )
            voiced_48k = np.full((48000 // 2, 2), 0.15, dtype=np.float32)  # 500ms speech
            silence_48k = np.zeros((48000 // 3, 2), dtype=np.float32)  # 333ms silence

            # First utterance: filler ("Okay, sounds good.")
            assert seg.push(resample_to_16k_mono(voiced_48k, 48000, 2)) is None
            chunk1 = seg.push(resample_to_16k_mono(silence_48k, 48000, 2))
            assert chunk1 is not None
            server.state.segment_queue.put_nowait(("Interviewer", chunk1))

            msg1 = ws.receive_json()
            assert msg1["type"] == "transcript"
            assert msg1["entry"]["text"] == "Okay, sounds good."

            # Second utterance: real question ("How would you design a distributed rate limiter?")
            assert seg.push(resample_to_16k_mono(voiced_48k, 48000, 2)) is None
            chunk2 = seg.push(resample_to_16k_mono(silence_48k, 48000, 2))
            assert chunk2 is not None
            server.state.segment_queue.put_nowait(("Interviewer", chunk2))

            events = []
            deadline = time.time() + 5.0
            while time.time() < deadline:
                ev = ws.receive_json()
                events.append(ev)
                if ev.get("type") == "answer_done":
                    break

            types = [e["type"] for e in events]
            assert "transcript" in types
            assert "answer_start" in types
            assert "answer_chunk" in types
            assert "answer_done" in types
            # Filler did NOT trigger an answer; only the real question did
            assert types.count("answer_start") == 1
            answer_text = "".join(
                e["chunk"] for e in events if e["type"] == "answer_chunk"
            )
            assert "token bucket" in answer_text
            # Verify fallback notice was broadcast on 429
            assert any(
                e["type"] == "error" and "Switched to fallback" in e["message"]
                for e in events
            )

            # 3) Simulate Solve Screen (1x1 PNG screenshot)
            tiny_png = base64.b64encode(
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
            ).decode("ascii")
            res = client.post(
                "/answer",
                json={"question": "", "image_base64": tiny_png},
                headers=headers,
            )
            assert res.status_code == 200

            screen_events = []
            deadline = time.time() + 5.0
            while time.time() < deadline:
                ev = ws.receive_json()
                screen_events.append(ev)
                if ev.get("type") == "answer_done":
                    break

            screen_answer = "".join(
                e["chunk"] for e in screen_events if e["type"] == "answer_chunk"
            )
            assert "Two Sum" in screen_answer
