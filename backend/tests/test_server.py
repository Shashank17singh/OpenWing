from fastapi.testclient import TestClient

import server
from server import app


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
