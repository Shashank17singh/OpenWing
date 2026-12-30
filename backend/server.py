from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any

import numpy as np
from audio_capture import AudioCaptureService, list_audio_devices
from config import AppConfig
from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from llm_engine import (
    looks_like_question_or_prompt,
    stream_answer_with_fallback,
    test_llm_connection,
)
from pydantic import BaseModel
from storage import get_data_dir, load_config, load_session, save_config, save_session
from transcriber import WhisperTranscriber

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("openwing.server")


class AnswerRequest(BaseModel):
    question: str = ""
    image_base64: str = ""


class PdfParseRequest(BaseModel):
    pdf_base64: str


class AppState:
    def __init__(self) -> None:
        self.config = load_config()
        self.transcriber = WhisperTranscriber(
            model_name=self.config.whisper_model,
            device=self.config.whisper_device,
        )
        saved_session = load_session()
        self.transcript: list[dict[str, Any]] = saved_session["transcript"]
        self.answers: list[dict[str, Any]] = saved_session["answers"]
        self.clients: set[WebSocket] = set()
        self.capture: AudioCaptureService | None = None
        self.segment_queue: asyncio.Queue | None = None
        self.worker_task: asyncio.Task | None = None
        self.answer_task: asyncio.Task | None = None
        self.answer_lock = asyncio.Lock()
        self.config_lock = asyncio.Lock()
        self.transcript_generation = 0
        self.listening: bool = False

    async def broadcast(self, event: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self.clients):
            try:
                await ws.send_json(event)
            except Exception:
                logging.getLogger(__name__).debug("Server operation failed", exc_info=True)
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


state = AppState()


async def _transcription_worker() -> None:
    assert state.segment_queue is not None
    loop = asyncio.get_running_loop()

    while True:
        speaker, audio_16k = await state.segment_queue.get()
        generation = state.transcript_generation
        try:
            text = await loop.run_in_executor(
                None,
                state.transcriber.transcribe,
                audio_16k,
                state.config.whisper_language,
            )
            if not text:
                continue

            entry = {
                "id": str(uuid.uuid4())[:8],
                "speaker": speaker,
                "text": text,
                "timestamp": time.time(),
            }
            async with state.answer_lock:
                if generation != state.transcript_generation:
                    continue
                state.transcript.append(entry)
                if len(state.transcript) > 200:
                    state.transcript = state.transcript[-200:]
                save_session(state.transcript, state.answers)
                await state.broadcast({"type": "transcript", "entry": entry})

            if state.config.auto_answer and speaker == "Interviewer" and (
                not state.config.smart_question_filter or looks_like_question_or_prompt(text)
            ):
                await trigger_answer(transcript_generation=generation)
        except Exception as exc:
            logger.exception("Transcription error")
            await state.broadcast({"type": "error", "message": str(exc)})


async def _cancel_answer() -> None:
    if state.answer_task and not state.answer_task.done():
        state.answer_task.cancel()
        try:
            await state.answer_task
        except asyncio.CancelledError:
            pass
    state.answer_task = None


async def trigger_answer(
    explicit_question: str = "",
    image_base64: str = "",
    *,
    transcript_generation: int | None = None,
) -> None:
    async def _run() -> None:
        answer_id = str(uuid.uuid4())[:8]
        await state.broadcast({"type": "answer_start", "id": answer_id})
        loop = asyncio.get_running_loop()

        def _notify_fallback(notice: str) -> None:
            loop.create_task(state.broadcast({"type": "error", "message": notice}))

        answer_chunks: list[str] = []
        try:
            async for chunk in stream_answer_with_fallback(
                state.config,
                state.transcript,
                explicit_question=explicit_question,
                on_fallback=_notify_fallback,
                image_base64=image_base64,
            ):
                answer_chunks.append(chunk)
                await state.broadcast(
                    {"type": "answer_chunk", "id": answer_id, "chunk": chunk}
                )
            if answer_chunks:
                state.answers.append(
                    {
                        "id": answer_id,
                        "text": "".join(answer_chunks),
                        "streaming": False,
                    }
                )
                if len(state.answers) > 100:
                    state.answers = state.answers[-100:]
                save_session(state.transcript, state.answers)
            await state.broadcast({"type": "answer_done", "id": answer_id})
        except asyncio.CancelledError:
            await state.broadcast({"type": "answer_done", "id": answer_id})
            raise
        except Exception as exc:
            logger.exception("LLM answer error")
            await state.broadcast({"type": "error", "message": str(exc)})
            await state.broadcast({"type": "answer_done", "id": answer_id})

    async with state.answer_lock:
        if transcript_generation is not None and transcript_generation != state.transcript_generation:
            return
        await _cancel_answer()
        state.answer_task = asyncio.create_task(_run())


@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()
    state.segment_queue = asyncio.Queue()

    def _on_segment(speaker: str, segment: np.ndarray) -> None:
        if state.segment_queue is not None:
            state.segment_queue.put_nowait((speaker, segment))

    async def _broadcast_capture_error(message: str) -> None:
        await state.broadcast({"type": "status", "listening": state.listening})
        await state.broadcast({"type": "error", "message": message})

    def _on_capture_error(message: str) -> None:
        state.listening = False
        loop.create_task(_broadcast_capture_error(message))

    state.capture = AudioCaptureService(
        loop=loop, on_segment=_on_segment, on_error=_on_capture_error
    )
    state.worker_task = asyncio.create_task(_transcription_worker())
    yield
    if state.capture:
        state.capture.stop()
    if state.worker_task:
        state.worker_task.cancel()
    if state.answer_task:
        state.answer_task.cancel()


app = FastAPI(title="OpenWing Backend", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "null",
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-OpenWing-Token"],
)

_AUTH_TOKEN = os.getenv("OPENWING_TOKEN", "").strip()


def require_token(x_openwing_token: str | None = Header(default=None)) -> None:
    """Enforce per-session token when OPENWING_TOKEN is configured."""
    if _AUTH_TOKEN and not secrets.compare_digest(x_openwing_token or "", _AUTH_TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "listening": state.listening,
        "provider": state.config.llm_provider,
        "whisper_model": state.config.whisper_model,
    }


@app.get("/audio/devices", dependencies=[Depends(require_token)])
async def audio_devices() -> dict[str, Any]:
    devices = [asdict(d) for d in list_audio_devices()]
    return {"devices": devices}


@app.get("/config", dependencies=[Depends(require_token)])
async def get_config() -> AppConfig:
    return state.config


@app.post("/config", dependencies=[Depends(require_token)])
async def update_config(new_config: AppConfig) -> dict[str, Any]:
    async with state.config_lock:
        was_listening = state.listening
        if was_listening:
            await stop_listening()

        await asyncio.to_thread(
            state.transcriber.configure,
            model_name=new_config.whisper_model,
            device=new_config.whisper_device,
        )
        state.config = new_config
        save_config(new_config)

        if was_listening:
            await start_listening()

        return {"status": "updated", "config": state.config.model_dump()}


@app.post("/start", dependencies=[Depends(require_token)])
async def start_listening() -> dict[str, Any]:
    if state.capture is None:
        raise RuntimeError("Audio capture service not initialized")
    try:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, state.transcriber.warmup)
        state.capture.start(
            source=state.config.audio_source,
            loopback_device_index=state.config.loopback_device_index,
            mic_device_index=state.config.mic_device_index,
            vad_threshold=state.config.vad_threshold,
            silence_duration_ms=state.config.silence_duration_ms,
            min_speech_ms=state.config.min_speech_ms,
            max_chunk_seconds=state.config.max_chunk_seconds,
        )
        state.listening = True
        await state.broadcast({"type": "status", "listening": True})
        return {"listening": True}
    except Exception as exc:
        logging.getLogger(__name__).debug("Server operation failed", exc_info=True)
        state.listening = False
        await state.broadcast({"type": "status", "listening": False})
        await state.broadcast({"type": "error", "message": str(exc)})
        return {"listening": False, "error": str(exc)}


@app.post("/stop", dependencies=[Depends(require_token)])
async def stop_listening() -> dict[str, Any]:
    if state.capture:
        state.capture.stop()
    state.listening = False
    await state.broadcast({"type": "status", "listening": False})
    return {"listening": False}


@app.post("/answer", dependencies=[Depends(require_token)])
async def manual_answer(req: AnswerRequest) -> dict[str, Any]:
    await trigger_answer(
        explicit_question=req.question, image_base64=req.image_base64
    )
    return {"status": "generating"}


@app.post("/clear", dependencies=[Depends(require_token)])
async def clear_transcript() -> dict[str, Any]:
    async with state.answer_lock:
        await _cancel_answer()
        state.transcript_generation += 1
        if state.capture is not None:
            state.capture.discard_buffered_audio()
        if state.segment_queue is not None:
            while not state.segment_queue.empty():
                state.segment_queue.get_nowait()
        state.transcript.clear()
        state.answers.clear()
        save_session(state.transcript, state.answers)
        await state.broadcast({"type": "cleared"})
    return {"status": "cleared"}


@app.get("/storage/info", dependencies=[Depends(require_token)])
async def storage_info() -> dict[str, str]:
    return {"data_dir": str(get_data_dir())}


@app.post("/llm/test", dependencies=[Depends(require_token)])
async def test_llm(cfg: AppConfig | None = None) -> dict[str, Any]:
    target = cfg or state.config
    try:
        reply = await test_llm_connection(target)
        return {"ok": True, "reply": reply}
    except Exception as exc:
        logging.getLogger(__name__).debug("Server operation failed", exc_info=True)
        return {"ok": False, "error": str(exc)}


@app.get("/llm/ollama-models", dependencies=[Depends(require_token)])
async def list_ollama_models(base_url: str = "http://localhost:11434") -> dict[str, Any]:
    import httpx

    url = f"{base_url.rstrip('/')}/api/tags"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            models = [
                {
                    "name": m.get("name", ""),
                    "size_gb": round(float(m.get("size", 0)) / (1024**3), 1),
                }
                for m in data.get("models", [])
                if m.get("name")
            ]
            return {"ok": True, "models": models}
    except Exception as exc:
        logging.getLogger(__name__).debug("Server operation failed", exc_info=True)
        return {"ok": False, "models": [], "error": str(exc)}


@app.post("/stt/warmup", dependencies=[Depends(require_token)])
async def warmup_stt(cfg: AppConfig | None = None) -> dict[str, Any]:
    async with state.config_lock:
        try:
            if cfg is not None:
                await asyncio.to_thread(
                    state.transcriber.configure,
                    model_name=cfg.whisper_model,
                    device=cfg.whisper_device,
                )
            await asyncio.to_thread(state.transcriber.warmup)
            return {"ok": True, "model": state.transcriber.model_name}
        except Exception as exc:
            logging.getLogger(__name__).debug("Server operation failed", exc_info=True)
            return {"ok": False, "error": str(exc)}


@app.post("/context/parse-pdf", dependencies=[Depends(require_token)])
async def parse_resume_pdf(req: PdfParseRequest) -> dict[str, Any]:
    try:
        raw_b64 = req.pdf_base64.split(",", 1)[-1]
        pdf_bytes = base64.b64decode(raw_b64)
        if len(pdf_bytes) > 8 * 1024 * 1024:
            return {"ok": False, "error": "PDF exceeds 8 MB limit."}
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf_bytes))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n\n".join(p.strip() for p in pages if p.strip())
        return {"ok": True, "text": text}
    except Exception as exc:
        logging.getLogger(__name__).debug("Server operation failed", exc_info=True)
        return {"ok": False, "error": str(exc)}


@app.websocket("/ws")
async def websocket_endpoint(
    ws: WebSocket, token: str | None = Query(default=None)
) -> None:
    if _AUTH_TOKEN and not secrets.compare_digest(token or "", _AUTH_TOKEN):
        await ws.close(code=1008)
        return
    await ws.accept()
    state.clients.add(ws)
    await ws.send_json(
        {
            "type": "init",
            "listening": state.listening,
            "transcript": state.transcript,
            "answers": state.answers,
            "config": state.config.model_dump(),
        }
    )
    try:
        while True:
            msg = await ws.receive_json()
            action = msg.get("type")
            if action == "start":
                await start_listening()
            elif action == "stop":
                await stop_listening()
            elif action == "answer":
                await trigger_answer(explicit_question=msg.get("question", ""))
            elif action == "clear":
                await clear_transcript()
    except WebSocketDisconnect:
        state.clients.discard(ws)
    except Exception:
        logging.getLogger(__name__).debug("Server operation failed", exc_info=True)
        state.clients.discard(ws)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765, reload=False)
