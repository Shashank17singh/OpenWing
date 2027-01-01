from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from config import AppConfig

logger = logging.getLogger("openwing.storage")


def get_data_dir() -> Path:
    """Return the per-user local data directory for OpenWing."""
    override = os.getenv("OPENWING_DATA_DIR", "").strip()
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        path = Path(appdata) / "OpenWing"
    else:
        path = Path.home() / ".openwing"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_config() -> AppConfig:
    """Load saved AppConfig from disk, or return defaults if absent/corrupt."""
    cfg_file = get_data_dir() / "config.json"
    if not cfg_file.exists():
        return AppConfig()
    try:
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
        return AppConfig.model_validate(data)
    except Exception as exc:
        logging.getLogger(__name__).debug("Storage operation failed", exc_info=True)
        logger.warning("Failed to load config from %s: %s", cfg_file, exc)
        return AppConfig()


def save_config(cfg: AppConfig) -> Path:
    """Persist AppConfig to disk."""
    cfg_file = get_data_dir() / "config.json"
    _write_json_atomically(cfg_file, cfg.model_dump())
    return cfg_file


def _write_json_atomically(path: Path, payload: dict[str, Any]) -> None:
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
        ) as temp:
            temp_path = Path(temp.name)
            json.dump(payload, temp, indent=2, ensure_ascii=False)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def load_session() -> dict[str, list[dict[str, Any]]]:
    """Load the latest saved transcript and answers from disk."""
    session_file = get_data_dir() / "latest_session.json"
    if not session_file.exists():
        return {"transcript": [], "answers": []}
    try:
        data = json.loads(session_file.read_text(encoding="utf-8"))
        return {
            "transcript": list(data.get("transcript", [])),
            "answers": list(data.get("answers", [])),
        }
    except Exception as exc:
        logging.getLogger(__name__).debug("Storage operation failed", exc_info=True)
        logger.warning("Failed to load session from %s: %s", session_file, exc)
        return {"transcript": [], "answers": []}


def save_session(
    transcript: list[dict[str, Any]], answers: list[dict[str, Any]]
) -> Path:
    """Persist the current transcript and answers to disk."""
    session_file = get_data_dir() / "latest_session.json"
    payload = {
        "transcript": transcript,
        "answers": answers,
    }
    _write_json_atomically(session_file, payload)
    return session_file
