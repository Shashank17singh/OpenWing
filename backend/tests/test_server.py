import asyncio
import runpy
import sys
import threading
from copy import deepcopy
from types import SimpleNamespace

import audio_capture
import llm_engine
import numpy as np
import pytest
import pytest_asyncio
import server
import uvicorn
from config import AppConfig
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient
from server import app
from storage import load_config, load_session, save_session


@pytest.mark.asyncio
async def test_warming_unsaved_model_keeps_current_model_until_save(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    active = state.transcriber
    warmed = []
    monkeypatch.setattr(type(active), "warmup", lambda model: warmed.append(model))

    proposed = AppConfig(whisper_model="tiny.en")
    assert await server.warmup_stt(proposed) == {"ok": True, "model": "tiny.en"}
    assert state.transcriber is active
    assert state.transcriber.model_name == state.config.whisper_model == "base.en"
    await server.update_config(proposed)
    assert state.transcriber is warmed[0]
    assert state.transcriber.model_name == "tiny.en"


@pytest.mark.asyncio
async def test_reconnect_receives_active_answer_and_later_chunks(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    monkeypatch.setattr(server, "_AUTH_TOKEN", "")
    first_chunk = asyncio.Event()
    finish = asyncio.Event()
    joined = asyncio.Event()
    delivered = asyncio.Event()
    disconnect = asyncio.Event()
    events = []

    async def stream(*args, **kwargs):
        yield "First "
        first_chunk.set()
        await finish.wait()
        yield "last"

    class ReconnectedSocket:
        async def accept(self):
            pass

        async def send_json(self, event):
            events.append(deepcopy(event))
            if event["type"] == "init":
                joined.set()
            if event["type"] == "answer_done":
                delivered.set()

        async def receive_json(self):
            await disconnect.wait()
            raise WebSocketDisconnect()

    monkeypatch.setattr(server, "stream_answer_with_fallback", stream)
    await server.trigger_answer("Question")
    await asyncio.wait_for(first_chunk.wait(), timeout=2)
    connection = asyncio.create_task(server.websocket_endpoint(ReconnectedSocket(), token=None))
    try:
        await asyncio.wait_for(joined.wait(), timeout=2)
        finish.set()
        await asyncio.wait_for(state.answer_task, timeout=2)
        await asyncio.wait_for(delivered.wait(), timeout=2)
    finally:
        finish.set()
        disconnect.set()
        await connection

    active, = events[0]["answers"]
    assert active["text"] == "First " and active["streaming"]
    assert events[1]["id"] == active["id"] and events[1]["chunk"] == "last"
    assert events[2]["type"] == "answer_done"
    assert state.answers[0]["text"] == "First last"


@pytest.mark.asyncio
async def test_slow_reconnect_does_not_block_other_clients(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    monkeypatch.setattr(server, "_AUTH_TOKEN", "")
    slow_snapshot = asyncio.Event()
    healthy_snapshot = asyncio.Event()
    healthy_update = asyncio.Event()
    release = asyncio.Event()

    class Socket:
        def __init__(self, slow):
            self.slow = slow

        async def accept(self):
            pass

        async def send_json(self, event):
            if event["type"] == "init":
                if self.slow:
                    slow_snapshot.set()
                    await release.wait()
                else:
                    healthy_snapshot.set()
            elif not self.slow:
                healthy_update.set()

        async def receive_json(self):
            await asyncio.Future()

    healthy = asyncio.create_task(server.websocket_endpoint(Socket(False), token=None))
    await asyncio.wait_for(healthy_snapshot.wait(), timeout=2)
    slow = asyncio.create_task(server.websocket_endpoint(Socket(True), token=None))
    try:
        await asyncio.wait_for(slow_snapshot.wait(), timeout=2)
        await asyncio.wait_for(state.broadcast({"type": "status", "listening": True}), timeout=1)
        await asyncio.wait_for(healthy_update.wait(), timeout=1)
    finally:
        release.set()
        for connection in (healthy, slow):
            connection.cancel()
        await asyncio.gather(healthy, slow, return_exceptions=True)


@pytest.mark.asyncio
async def test_fast_answer_keeps_a_healthy_websocket_connected(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    monkeypatch.setattr(server, "_AUTH_TOKEN", "")
    ready = asyncio.Event()
    done = asyncio.Event()
    chunks = []
    close_codes = []

    async def stream(*args, **kwargs):
        for _ in range(150):
            yield "token"

    class Socket:
        async def accept(self):
            pass

        async def send_json(self, event):
            if event["type"] == "init":
                ready.set()
            elif event["type"] == "answer_chunk":
                chunks.append(event["index"])
            elif event["type"] == "answer_done":
                done.set()

        async def receive_json(self):
            await asyncio.Future()

        async def close(self, code):
            close_codes.append(code)
            done.set()

    monkeypatch.setattr(server, "stream_answer_with_fallback", stream)
    client = asyncio.create_task(server.websocket_endpoint(Socket(), token=None))
    try:
        await asyncio.wait_for(ready.wait(), timeout=2)
        state.answers = [{"id": str(i)} for i in range(100)]
        await server.trigger_answer("Quick reply")
        await asyncio.wait_for(done.wait(), timeout=2)
        assert close_codes == []
        assert chunks == list(range(150))
        assert len(state.answers) == 101
        assert load_session()["answers"] == state.answers
    finally:
        client.cancel()
        await asyncio.gather(client, return_exceptions=True)


@pytest.mark.asyncio
async def test_audio_queue_stays_bounded_and_keeps_recent_speech(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    events = []
    monkeypatch.setattr(state, "enqueue_event", events.append)

    async def stalled_transcription():
        await asyncio.Future()

    monkeypatch.setattr(server, "_transcription_worker", stalled_transcription)
    async with server.lifespan(app):
        for number in range(100):
            state.capture._on_segment("You", np.array([number], dtype=np.float32))
        queue = state.segment_queue
        assert 0 < queue.qsize() == queue.maxsize < 100
        buffered = [queue.get_nowait()[1].item() for _ in range(queue.qsize())]
        assert buffered == list(range(100 - queue.maxsize, 100))
        warnings = [event for event in events if event["type"] == "error"]
        assert len(warnings) == 1
        assert "discarded" in warnings[0]["message"]


@pytest.mark.asyncio
async def test_whisper_warmup_failure_stops_listening_and_notifies_clients(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    stopped = []
    events = []
    failed = asyncio.Event()
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "call_exception_handler", lambda _: None)

    def warmup():
        raise RuntimeError("Could not load model")

    async def stop():
        stopped.append(True)

    async def broadcast(event):
        events.append(event)
        if event["type"] == "error":
            failed.set()

    state.capture = SimpleNamespace(start=lambda **_: None, stop_async=stop)
    monkeypatch.setattr(state.transcriber, "warmup", warmup)
    monkeypatch.setattr(state, "broadcast", broadcast)
    await server.start_listening()
    await asyncio.wait_for(failed.wait(), timeout=2)
    assert not (await server.health())["listening"]
    assert len(stopped) == 2
    assert {"type": "status", "listening": False} in events
    assert "Could not load model" in events[-1]["message"]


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
        pytest.fail("A sounddevice microphone must use its own driver")

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(InputStream=InputStream))
    monkeypatch.setattr(audio_capture.AudioCaptureService, "_capture_pyaudiowpatch", no_wasapi)
    device = audio_capture.AudioDeviceInfo(0, "Microphone", False, 1, 16000, "sounddevice")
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
    state.transcript = [{"text": "prior"} for _ in range(200)]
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

    assert [entry["text"] for entry in load_session()["transcript"]] == (["fresh"] if clear_before_stop else ["prior"] * 200 + ["fresh"])


@pytest.mark.asyncio
@pytest.mark.parametrize("operation, method", [
    (server.update_config, "configure"),
    (server.warmup_stt, "warmup"),
])
async def test_model_configuration_keeps_event_loop_responsive(monkeypatch, operation, method):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    release = threading.Event()
    observed = []
    loop = asyncio.get_running_loop()

    def model_work(**_):
        loop.call_soon_threadsafe(release.set)
        observed.append(release.wait(1))

    monkeypatch.setattr(state.transcriber, method, model_work)
    await operation(AppConfig())
    assert observed == [True]


@pytest.mark.asyncio
async def test_stop_during_settings_save_does_not_restart_capture(monkeypatch):
    state = server.AppState()
    starts = []
    async def stop():
        pass

    state.capture = SimpleNamespace(start=lambda **_: starts.append(True), stop_async=stop)
    state.listening = True
    monkeypatch.setattr(server, "state", state)
    monkeypatch.setattr(state.transcriber, "warmup", lambda: None)
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    resume = threading.Event()

    def configure(**_):
        loop.call_soon_threadsafe(entered.set)
        assert resume.wait(3)

    monkeypatch.setattr(state.transcriber, "configure", configure)
    saving = asyncio.create_task(server.update_config(AppConfig()))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        await server.stop_listening()
    finally:
        resume.set()
        await saving
    assert not (await server.health())["listening"]
    assert starts == []


@pytest.mark.asyncio
async def test_stop_waits_for_device_without_blocking_event_loop(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    loop = asyncio.get_running_loop()
    capture = audio_capture.AudioCaptureService(loop, lambda *_: None)
    state.capture = capture
    state.listening = True
    acknowledged = threading.Event()

    def device_shutdown():
        assert capture._stop_event.wait(3)
        loop.call_soon_threadsafe(acknowledged.set)
        acknowledged.wait(3)

    worker = threading.Thread(target=device_shutdown, daemon=True)
    capture._threads.append(worker)
    worker.start()
    try:
        assert await server.stop_listening() == {"listening": False}
        assert not worker.is_alive()
    finally:
        acknowledged.set()
        await asyncio.to_thread(worker.join, 3)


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
        yield "Partial answer"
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
    device = audio_capture.AudioDeviceInfo(1, "System audio", True, 2, 48000, "wasapi")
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


@pytest.mark.asyncio
async def test_superseded_answer_keeps_partial_text(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    ready = asyncio.Event()
    events = []
    monkeypatch.setattr(state, "enqueue_event", events.append)

    async def stream(*args, explicit_question, **kwargs):
        yield explicit_question
        if explicit_question == "partial":
            ready.set()
            await asyncio.Future()

    monkeypatch.setattr(server, "stream_answer_with_fallback", stream)
    await server.trigger_answer("partial")
    await asyncio.wait_for(ready.wait(), 2)
    await server.trigger_answer("next")
    await state.answer_task
    first, second = load_session()["answers"]
    assert "partial" in first["text"] and "interrupted" in first["text"].lower()
    assert not first["streaming"] and second["text"] == "next"
    assert first["text"] == "".join(e["chunk"] for e in events
                                    if e.get("id") == first["id"] and e["type"] == "answer_chunk")


def disk_full(*args):
    raise OSError("disk full")


@pytest.mark.asyncio
async def test_write_failure_keeps_transcript_and_auto_answer_live(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    monkeypatch.setattr(server, "save_session", disk_full)
    state.config = AppConfig(auto_answer=True, smart_question_filter=False)
    state.segment_queue = asyncio.Queue()
    events = []
    monkeypatch.setattr(state, "enqueue_event", events.append)
    monkeypatch.setattr(state.transcriber, "transcribe", lambda *_: "Question")

    async def stream(*args, **kwargs):
        yield "Reply"

    monkeypatch.setattr(server, "stream_answer_with_fallback", stream)
    worker = asyncio.create_task(server._transcription_worker())
    try:
        state.segment_queue.put_nowait(("Interviewer", None))
        await asyncio.wait_for(state.segment_queue.join(), 2)
        assert any(e["type"] == "transcript" for e in events)
        await state.answer_task
        assert state.answers[0]["text"] == "Reply"
        assert any(e["type"] == "error" and "disk full" in e["message"] for e in events)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.asyncio
async def test_failed_clear_retains_history(monkeypatch):
    save_session([{"text": "question"}], [{"text": "reply"}])
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    monkeypatch.setattr(server, "save_session", disk_full)
    with pytest.raises(server.HTTPException) as error:
        await server.clear_transcript()
    assert error.value.status_code == 500
    assert state.transcript == load_session()["transcript"]
    assert state.answers == load_session()["answers"]


@pytest.mark.asyncio
async def test_connection_probe_omits_private_context(monkeypatch):
    config = AppConfig(resume_text="resume", job_description="job", custom_instructions="notes")
    captured = []

    async def stream(cfg, transcript, **kwargs):
        captured.append((cfg.resume_text, cfg.job_description, cfg.custom_instructions, transcript))
        yield "OK"

    monkeypatch.setattr(llm_engine, "stream_answer", stream)
    assert (await server.test_llm(config))["ok"]
    assert captured == [("", "", "", [])]
    assert config.resume_text == "resume"


@pytest.mark.asyncio
async def test_connection_probe_requires_complete_stream(monkeypatch):
    async def stream(*args, **kwargs):
        yield "x" * 32
        raise RuntimeError("stream interrupted")

    monkeypatch.setattr(llm_engine, "stream_answer", stream)
    assert await server.test_llm(AppConfig()) == {"ok": False, "error": "stream interrupted"}


@pytest.mark.asyncio
async def test_failed_clear_allows_active_answer_to_finish(monkeypatch):
    state = server.AppState()
    monkeypatch.setattr(server, "state", state)
    ready, resume = asyncio.Event(), asyncio.Event()

    async def stream(*args, **kwargs):
        yield "first"
        ready.set()
        await resume.wait()
        yield " second"

    monkeypatch.setattr(server, "stream_answer_with_fallback", stream)
    await server.trigger_answer()
    await asyncio.wait_for(ready.wait(), 2)
    task = state.answer_task
    with monkeypatch.context() as patch:
        patch.setattr(server, "save_session", disk_full)
        with pytest.raises(server.HTTPException):
            await server.clear_transcript()
    resume.set()
    await asyncio.gather(task, return_exceptions=True)
    assert load_session()["answers"][0]["text"] == "first second"
