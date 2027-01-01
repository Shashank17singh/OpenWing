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

import httpx
import numpy as np
from anyio import CancelScope
from audio_capture import AudioCaptureService, list_audio_devices
from config import AppConfig
from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket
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
MAX_PENDING_AUDIO_SEGMENTS = 16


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
        self.preview_transcriber: WhisperTranscriber | None = None
        saved_session = load_session()
        self.transcript: list[dict[str, Any]] = saved_session["transcript"]
        self.answers: list[dict[str, Any]] = saved_session["answers"]
        self.clients: dict[WebSocket, tuple[asyncio.Queue, asyncio.Task]] = {}
        self.capture: AudioCaptureService | None = None
        self.segment_queue: asyncio.Queue | None = None
        self.audio_backlog_warned = False
        self.capture_warmup_task: asyncio.Task | None = None
        self.worker_task: asyncio.Task | None = None
        self.answer_task: asyncio.Task | None = None
        self.active_answer: dict[str, Any] | None = None
        self.answer_lock = asyncio.Lock()
        self.config_lock = asyncio.Lock()
        self.capture_lock = asyncio.Lock()
        self.transcript_generation = 0
        self.listening: bool = False
        self.listening_revision = 0

    async def broadcast(self, event: dict[str, Any]) -> None:
        self.enqueue_event(event)

    def enqueue_event(self, event: dict[str, Any]) -> None:
        for ws, (outgoing, sender) in list(self.clients.items()):
            try:
                outgoing.put_nowait(event)
            except asyncio.QueueFull:
                self.clients.pop(ws, None)
                sender.cancel()


state = AppState()


def _save_live_session() -> None:
    try:
        save_session(state.transcript, state.answers)
    except OSError as exc:
        logger.exception("Session save failed")
        state.enqueue_event({"type": "error", "message": f"Session changes are unsaved: {exc}"})


async def _transcription_worker() -> None:
    queue = state.segment_queue
    assert queue is not None
    loop = asyncio.get_running_loop()

    while True:
        speaker, audio_16k = await queue.get()
        if queue.qsize() <= queue.maxsize // 2:
            state.audio_backlog_warned = False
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
                _save_live_session()
                await state.broadcast({"type": "transcript", "entry": entry})

            if (
                state.config.auto_answer
                and speaker == "Interviewer"
                and (not state.config.smart_question_filter or looks_like_question_or_prompt(text))
            ):
                await trigger_answer(transcript_generation=generation)
        except Exception as exc:
            logger.exception("Transcription error")
            await state.broadcast({"type": "error", "message": str(exc)})
        finally:
            queue.task_done()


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
        active = {"id": answer_id, "text": "", "streaming": True, "nextChunk": 0}
        state.active_answer = active
        complete = False

        def _notify_fallback(notice: str) -> None:
            state.enqueue_event({"type": "error", "message": notice})

        try:
            await state.broadcast({"type": "answer_start", "id": answer_id})
            async for chunk in stream_answer_with_fallback(
                state.config,
                state.transcript,
                explicit_question=explicit_question,
                on_fallback=_notify_fallback,
                image_base64=image_base64,
            ):
                chunk_index = active["nextChunk"]
                active["text"] += chunk
                active["nextChunk"] += 1
                await state.broadcast(
                    {"type": "answer_chunk", "id": answer_id, "chunk": chunk, "index": chunk_index}
                )
                # Buffered provider output can yield chunks without scheduling the socket writers.
                await asyncio.sleep(0)
            complete = True
        except Exception as exc:
            logger.exception("LLM answer error")
            await state.broadcast({"type": "error", "message": str(exc)})
        finally:
            if state.active_answer is active and active["nextChunk"]:
                if not complete:
                    marker = "\n\n*[Interrupted]*"
                    active["text"] += marker
                    state.enqueue_event({
                        "type": "answer_chunk", "id": answer_id,
                        "chunk": marker, "index": active["nextChunk"],
                    })
                state.answers.append({"id": answer_id, "text": active["text"], "streaming": False})
                _save_live_session()
            state.active_answer = None
            await state.broadcast({"type": "answer_done", "id": answer_id})

    async with state.answer_lock:
        if transcript_generation is not None and transcript_generation != state.transcript_generation:
            return
        await _cancel_answer()
        state.answer_task = asyncio.create_task(_run())


@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()
    state.segment_queue = asyncio.Queue(maxsize=MAX_PENDING_AUDIO_SEGMENTS)
    state.audio_backlog_warned = False

    def _on_segment(speaker: str, segment: np.ndarray) -> None:
        queue = state.segment_queue
        if queue is None:
            return
        if queue.full():
            queue.get_nowait()
            queue.task_done()
            if not state.audio_backlog_warned:
                state.audio_backlog_warned = True
                state.enqueue_event({
                    "type": "error",
                    "message": "Transcription fell behind. Older audio was discarded to keep recent speech.",
                })
        queue.put_nowait((speaker, segment))

    async def _broadcast_capture_error(message: str) -> None:
        await state.broadcast({"type": "status", "listening": state.listening})
        await state.broadcast({"type": "error", "message": message})

    def _on_capture_error(message: str) -> None:
        state.listening = False
        _cancel_capture_warmup()
        loop.create_task(_broadcast_capture_error(message))

    state.capture = AudioCaptureService(
        loop=loop, on_segment=_on_segment, on_error=_on_capture_error
    )
    state.worker_task = asyncio.create_task(_transcription_worker())
    yield
    _cancel_capture_warmup()
    if state.capture:
        await state.capture.stop_async()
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
        await asyncio.to_thread(save_config, new_config)
        preview = state.preview_transcriber
        if preview and (preview.model_name, preview.device) == (
            new_config.whisper_model, new_config.whisper_device
        ):
            state.transcriber = preview
        else:
            await asyncio.to_thread(
                state.transcriber.configure,
                model_name=new_config.whisper_model,
                device=new_config.whisper_device,
            )
        state.preview_transcriber = None
        state.config = new_config

        if state.listening:
            revision = state.listening_revision
            await _stop_capture()
            if revision == state.listening_revision:
                await start_listening()

        return {"status": "updated", "config": state.config.model_dump()}


@app.post("/start", dependencies=[Depends(require_token)])
async def start_listening() -> dict[str, Any]:
    state.listening_revision += 1
    async with state.capture_lock:
        return await _start_capture()


async def _start_capture() -> dict[str, Any]:
    if state.capture is None:
        raise RuntimeError("Audio capture service not initialized")
    try:
        _cancel_capture_warmup()
        await state.capture.stop_async()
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
        state.capture_warmup_task = asyncio.create_task(_warmup_capture(state.transcriber))
        await state.broadcast({"type": "status", "listening": True})
        return {"listening": True}
    except Exception as exc:
        logger.exception("Failed to start audio capture")
        state.listening = False
        await state.broadcast({"type": "status", "listening": False})
        await state.broadcast({"type": "error", "message": str(exc)})
        return {"listening": False, "error": str(exc)}


@app.post("/stop", dependencies=[Depends(require_token)])
async def stop_listening() -> dict[str, Any]:
    state.listening_revision += 1
    return await _stop_capture()


async def _stop_capture() -> dict[str, Any]:
    async with state.capture_lock:
        await _stop_capture_locked()
        return {"listening": False}


def _cancel_capture_warmup() -> None:
    task, state.capture_warmup_task = state.capture_warmup_task, None
    if task is not None and task is not asyncio.current_task():
        task.cancel()


async def _stop_capture_locked() -> None:
    state.listening = False
    _cancel_capture_warmup()
    try:
        if state.capture:
            await state.capture.stop_async()
    finally:
        await state.broadcast({"type": "status", "listening": False})


async def _warmup_capture(transcriber: WhisperTranscriber) -> None:
    task = asyncio.current_task()
    try:
        await asyncio.to_thread(transcriber.warmup)
    except Exception as exc:
        async with state.capture_lock:
            if state.capture_warmup_task is task and state.listening:
                logger.exception("Whisper warmup failed while starting capture")
                await _stop_capture_locked()
                await state.broadcast({"type": "error", "message": f"Whisper warmup failed: {exc}"})
    finally:
        if state.capture_warmup_task is task:
            state.capture_warmup_task = None


@app.post("/answer", dependencies=[Depends(require_token)])
async def manual_answer(req: AnswerRequest) -> dict[str, Any]:
    await trigger_answer(
        explicit_question=req.question, image_base64=req.image_base64
    )
    return {"status": "generating"}


@app.post("/clear", dependencies=[Depends(require_token)])
async def clear_transcript() -> dict[str, Any]:
    async with state.answer_lock:
        try:
            save_session([], [])
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not clear session: {exc}") from exc
        # Detach before cancellation so finalization cannot restore cleared history.
        state.active_answer = None
        await _cancel_answer()
        state.transcript_generation += 1
        if state.capture is not None:
            state.capture.discard_buffered_audio()
        if state.segment_queue is not None:
            while not state.segment_queue.empty():
                state.segment_queue.get_nowait()
                state.segment_queue.task_done()
        state.audio_backlog_warned = False
        state.transcript.clear()
        state.answers.clear()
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
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}


@app.get("/llm/ollama-models", dependencies=[Depends(require_token)])
async def list_ollama_models(base_url: str = "http://localhost:11434") -> dict[str, Any]:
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
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        return {"ok": False, "models": [], "error": str(exc)}


@app.post("/stt/warmup", dependencies=[Depends(require_token)])
async def warmup_stt(cfg: AppConfig | None = None) -> dict[str, Any]:
    async with state.config_lock:
        try:
            requested = cfg or state.config
            selection = (requested.whisper_model, requested.whisper_device)
            active = state.transcriber
            target = active
            if (active.model_name, active.device) != selection:
                preview = state.preview_transcriber
                target = (
                    preview if preview and (preview.model_name, preview.device) == selection
                    else WhisperTranscriber(*selection)
                )
            await asyncio.to_thread(target.warmup)
            if target is not active:
                state.preview_transcriber = target
            return {"ok": True, "model": target.model_name}
        except Exception as exc:  # noqa: BLE001 - native model loaders raise vendor-specific errors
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
    except Exception as exc:  # noqa: BLE001 - malformed PDFs can raise parser-specific errors
        return {"ok": False, "error": str(exc)}


@app.websocket("/ws")
async def websocket_endpoint(
    ws: WebSocket, token: str | None = Query(default=None)
) -> None:
    if _AUTH_TOKEN and not secrets.compare_digest(token or "", _AUTH_TOKEN):
        await ws.close(code=1008)
        return
    await ws.accept()
    outgoing: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
    answers = list(state.answers)
    if state.active_answer is not None and not any(
        answer.get("id") == state.active_answer["id"] for answer in answers
    ):
        answers.append(state.active_answer.copy())
    outgoing.put_nowait(
        {
            "type": "init",
            "listening": state.listening,
            "transcript": list(state.transcript),
            "answers": answers,
            "config": state.config.model_dump(),
        }
    )

    async def send_events() -> None:
        while True:
            await ws.send_json(await outgoing.get())

    async def receive_commands() -> None:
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
                try:
                    await clear_transcript()
                except HTTPException as exc:
                    await state.broadcast({"type": "error", "message": exc.detail})
    sender = asyncio.create_task(send_events())
    receiver = asyncio.create_task(receive_commands())
    state.clients[ws] = (outgoing, sender)
    try:
        await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
        if ws not in state.clients:
            await ws.close(code=1013)
    finally:
        state.clients.pop(ws, None)
        sender.cancel()
        receiver.cancel()
        with CancelScope(shield=True):
            await asyncio.gather(sender, receiver, return_exceptions=True)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765, reload=False)
