# OpenWing

**OpenWing** is a free, open-source (MIT) desktop alternative to Parakeet AI — a real-time AI interview copilot that runs locally or with your own free-tier API keys.

## Features

- **Live System Audio + Mic Capture**: Captures interviewer audio directly via Windows WASAPI loopback (`pyaudiowpatch`) or microphone (`sounddevice`) without joining calls as a bot.
- **100% Free Local Speech-to-Text**: Uses `faster-whisper` with energy-based VAD segmentation for fast, offline transcription.
- **Pluggable Free / BYOK LLM Engine**:
  - **Ollama** (100% local & offline, e.g. `llama3.2`, `qwen2.5`)
  - **Groq** (free-tier API key, ultra-low latency)
  - **Google Gemini** (free-tier API key, `gemini-2.5-flash`)
  - **OpenAI-Compatible** (LM Studio, vLLM, OpenRouter, etc.)
- **Stealth Overlay Mode**: Always-on-top window with OS-level screen-capture protection (`setContentProtection`) and opacity control.
- **Resume & Job Description Context**: Tailor live answers to your background and target role.
- **Global Hotkeys**:
  - `Ctrl+Shift+M` — Start / Stop listening
  - `Ctrl+Shift+Space` — Answer Now
  - `Ctrl+Shift+S` — Toggle Stealth Mode
  - `Ctrl+Shift+H` — Hide / Show window

## Project Structure

```text
OpenWing/
├── backend/                # Python FastAPI + WebSocket + faster-whisper + WASAPI audio
│   ├── audio_capture.py
│   ├── config.py
│   ├── llm_engine.py
│   ├── server.py
│   ├── transcriber.py
│   ├── requirements.txt
│   └── tests/
└── app/                    # Electron + React + TypeScript desktop UI
    ├── electron/
    │   ├── main.ts
    │   └── preload.ts
    └── src/
        ├── App.tsx
        └── components/
```

## Quick Start

### 1. Backend Setup (Python 3.12+)

```powershell
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

### 2. Frontend / Electron Setup (Node 20+)

```powershell
cd app
npm install
```

### 3. Run in Development

```powershell
cd app
npm run dev
```

Electron automatically starts the Python backend on `127.0.0.1:8765` and opens the OpenWing overlay.

### 4. Run Backend Tests

```powershell
cd backend
.venv\Scripts\pytest.exe
```
