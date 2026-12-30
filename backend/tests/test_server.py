import asyncio
import runpy
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest
import pytest_asyncio
import uvicorn
from fastapi.testclient import TestClient

import audio_capture
import llm_engine
import server
from config import AppConfig
from server import app
from storage import load_config, load_session, save_session


@pytest_asyncio.fixture
async def mock_microphone(monkeypatch):
    ready = asyncio.Event()
    loop = asyncio.get_running_loop()
    mic = AudioCaptureTestMicrophone()

    class InputStream:
        def __init__(self, *, callback, **kwargs):
            mic.callback = callback

        def __enter__(self):
            loop.call_soon_threadsafe(ready.set)
            return self

        def __exit__(self, *_):
            pass

    def no_wasapi(*_):
        raise RuntimeError("Use the simulated sounddevice stream")

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(InputStream=InputStream))
    monkeypatch.setattr(audio_capture.AudioCaptureService, "_capture_pyaudiowpatch", no_wasapi)
    device = audio_capture.AudioDeviceInfo(0, "Microphone", False, 1, 16000)
    monkeypatch.setattr(audio_capture, "list_audio_devices", lambda: [device])
    return mic, ready


class AudioCaptureTestMicrophone:
    def feed(self, amplitude):
        self.callback(np.full((8000, 1), amplitude, dtype=np.float32), 8000, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("clear_before_stop", [False, True])
async def test_stop_flushes_only_audio_since_clear(monkeypatch, mock_microphone, clear_before_stop):
    mic, ready = mock_microphone
    state = server.AppState()
    state.config = AppConfig(audio_source="mic", silence_duration_ms=300)
    monkeypatch.setattr(server, "state", state)
    monkeypatch.setattr(state.transcriber, "warmup", lambda: None)
    persisted = asyncio.Event()

    async def broadcast(event):
        if event["type"] == "transcript":
            persisted.set()

    monkeypatch.setattr(state, "broadcast", broadcast)
    monkeypatch.setattr(
        state.transcriber, "transcribe", lambda audio, _: "fresh" if audio.max() > 0.15 else "old"
    )
    async with server.lifespan(app):
        await server.start_listening()
        await asyncio.wait_for(ready.wait(), timeout=2)
        if clear_before_stop:
            mic.feed(0.1)
            await server.clear_transcript()
            mic.feed(0.0)
        mic.feed(0.2)
        if clear_before_stop:
            mic.feed(0.0)
        await server.stop_listening()
        await asyncio.wait_for(persisted.wait(), timeout=2)

    assert [entry["text"] for entry in load_session()["transcript"]] == ["fresh"]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", [server.update_config, server.warmup_stt])
async def test_model_configuration_keeps_event_loop_responsive(monkeypatch, operation):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    release = threading.Event()
    observed = []
    loop = asyncio.get_running_loop()

    def configure(**_):
        loop.call_soon_threadsafe(release.set)
        observed.append(release.wait(1))

    monkeypatch.setattr(state.transcriber, "configure", configure)
    monkeypatch.setattr(state.transcriber, "warmup", lambda: None)
    await operation(AppConfig())
    assert observed == [True]


@pytest.mark.asyncio
@pytest.mark.parametrize("chunks", [[], [" ", "\n"]])
async def test_connection_check_rejects_empty_output(monkeypatch, chunks):
    async def empty_stream(*args, **kwargs):
        for chunk in chunks:
            yield chunk

    monkeypatch.setattr(llm_engine, "stream_answer", empty_stream)
    result = await server.test_llm(AppConfig())
    assert result["ok"] is False
    assert "empty response" in result["error"].lower()


def test_backend_entry_point_passes_app_directly(monkeypatch):
    def run(application, **kwargs):
        assert isinstance(application, type(app))

    monkeypatch.setattr(uvicorn, "run", run)
    runpy.run_path(server.__file__, run_name="__main__")


@pytest.mark.asyncio
async def test_clear_discards_an_in_progress_answer(monkeypatch):
    monkeypatch.setattr(server, "state", server.AppState())
    started = asyncio.Event()
    finish = asyncio.Event()

    async def stream_answer(*args, **kwargs):
        started.set()
        await finish.wait()
        yield "Previous answer"

    monkeypatch.setattr(server, "stream_answer_with_fallback", stream_answer)
    await server.trigger_answer("Previous question")
    await asyncio.wait_for(started.wait(), timeout=1)
    pending = server.state.answer_task
    await server.clear_transcript()
    finish.set()
    await asyncio.gather(pending, return_exceptions=True)
    assert load_session()["answers"] == []


@pytest.mark.asyncio
async def test_clear_discards_transcribing_and_queued_audio(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()
    fresh = asyncio.Event()

    def transcribe(audio, _language):
        if audio[0] == 1:
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(3)
        return str(audio[0])

    async def broadcast(event):
        if event["type"] == "transcript" and event["entry"]["text"] == "3":
            fresh.set()

    monkeypatch.setattr(state.transcriber, "transcribe", transcribe)
    monkeypatch.setattr(state, "broadcast", broadcast)
    async with server.lifespan(app):
        state.segment_queue.put_nowait(("You", np.array([1])))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            state.segment_queue.put_nowait(("You", np.array([2])))
            await server.clear_transcript()
            state.segment_queue.put_nowait(("You", np.array([3])))
        finally:
            release.set()
        await asyncio.wait_for(fresh.wait(), timeout=2)

    assert [entry["text"] for entry in load_session()["transcript"]] == ["3"]


@pytest.mark.asyncio
async def test_device_error_resets_listening_and_notifies_clients(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    monkeypatch.setattr(state.transcriber, "warmup", lambda: None)
    monkeypatch.setattr(threading, "excepthook", lambda _: None)
    device = audio_capture.AudioDeviceInfo(1, "System audio", True, 2, 48000)
    monkeypatch.setattr(audio_capture, "list_audio_devices", lambda: [device])

    def fail(*_):
        raise RuntimeError("Device unavailable")

    monkeypatch.setattr(audio_capture.AudioCaptureService, "_capture_pyaudiowpatch", fail)
    monkeypatch.setattr(audio_capture.AudioCaptureService, "_capture_sounddevice", fail)
    events = []
    reported = asyncio.Event()

    async def broadcast(event):
        events.append(event)
        if event["type"] == "error":
            reported.set()

    monkeypatch.setattr(state, "broadcast", broadcast)
    async with server.lifespan(app):
        await server.start_listening()
        await asyncio.wait_for(reported.wait(), timeout=2)
        assert not (await server.health())["listening"]
        assert {"type": "status", "listening": False} in events
        assert "Device unavailable" in events[-1]["message"]


def test_health_and_config_roundtrip():
    with TestClient(app) as client:
        res = client.get("/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "ok"
        assert data["listening"] is False

        cfg_res = client.get("/config")
        assert cfg_res.status_code == 200
        cfg = cfg_res.json()
        cfg["llm_provider"] = "groq"
        cfg["llm_model"] = "llama-3.3-70b-versatile"

        upd_res = client.post("/config", json=cfg)
        assert upd_res.status_code == 200
        assert upd_res.json()["config"]["llm_provider"] == "groq"

        # Testing cloud provider without key returns a clear ok=False response
        test_res = client.post("/llm/test", json=cfg)
        assert test_res.status_code == 200
        body = test_res.json()
        assert body["ok"] is False
        assert "No API key configured" in body["error"]


def test_auth_token_blocks_unauthorized_requests(monkeypatch):
    monkeypatch.setattr(server, "_AUTH_TOKEN", "secret-session-token")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/config").status_code == 401
        assert (
            client.get(
                "/config", headers={"X-OpenWing-Token": "secret-session-token"}
            ).status_code
            == 200
        )


def test_parse_pdf_rejects_invalid_data(monkeypatch):
    monkeypatch.setattr(server, "_AUTH_TOKEN", "")
    with TestClient(app) as client:
        res = client.post("/context/parse-pdf", json={"pdf_base64": "bm90LWEtcGRm"})
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is False


def test_config_and_session_persist_to_disk(monkeypatch):
    monkeypatch.setattr(server, "_AUTH_TOKEN", "")
    with TestClient(app) as client:
        cfg = AppConfig(
            llm_provider="gemini",
            llm_model="gemini-2.5-flash",
            resume_text="Built distributed systems",
            api_keys={"gemini": "AIza_local_test"},
        )
        res = client.post("/config", json=cfg.model_dump())
        assert res.status_code == 200

        loaded = load_config()
        assert loaded.llm_provider == "gemini"
        assert loaded.resume_text == "Built distributed systems"
        assert loaded.api_keys["gemini"] == "AIza_local_test"

        save_session(
            [{"id": "1", "speaker": "Interviewer", "text": "Hello", "timestamp": 1.0}],
            [{"id": "a1", "text": "Hi there!", "streaming": False}],
        )
        session = load_session()
        assert len(session["transcript"]) == 1
        assert session["answers"][0]["text"] == "Hi there!"
