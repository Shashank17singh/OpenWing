import asyncio
import runpy

import pytest
import uvicorn
from fastapi.testclient import TestClient

import server
from config import AppConfig
from server import app
from storage import load_config, load_session, save_session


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
