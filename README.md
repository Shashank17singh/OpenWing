<div align="center">

# OpenWing - Local-First Desktop AI Interview Copilot

**Local-first desktop AI interview copilot with faster-whisper speech-to-text, WASAPI loopback, pluggable LLMs with failover, and stealth overlay**

![Electron](https://img.shields.io/badge/Electron-Stealth%20Overlay-47848F?style=for-the-badge&logo=electron&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-WebSocket%20Core-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Whisper](https://img.shields.io/badge/Whisper-Local%20STT-412991?style=for-the-badge&logo=openai&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-Local%20%2B%20BYOK-000000?style=for-the-badge&logo=ollama&logoColor=white)

</div>

---

![OpenWing System Architecture](OpenWing.jpg)

---

## Verified scope and validation

- **Functional / data scope:** Implements **4 audio/vision capture & processing stages** (WASAPI loopback + mic capture, RMS energy VAD segmentation, `faster-whisper` local STT, and Electron `desktopCapturer` screen capture) and **6 LLM provider routes** (`ollama`, `groq`, `gemini`, `openai`, `openrouter`, and `openai_compatible`) with automatic failover; see [the FastAPI server](backend/server.py) and [the LLM engine](backend/llm_engine.py).
- **Automated validation:** 13 pytest tests passed locally (`13 passed in 1.43s`) covering audio resampling/VAD, fake-meeting WebSocket end-to-end flow (with mocked STT/LLM), BYOK + environment key resolution, automatic fallback, smart question filtering, screenshot prompts, per-session token auth, and PDF parsing; see [backend tests](backend/tests/). Frontend and Electron TypeScript builds (`vite build` + `tsc -p tsconfig.electron.json`) passed with exit code 0, and Windows `GetWindowDisplayAffinity` verified `0x11` (`WDA_EXCLUDEFROMCAPTURE`) on the live window. No measured statement or branch coverage percentage was verified.
- **Measurement limits:** The fake-meeting E2E test mocks `faster-whisper` and external LLM HTTP streams for deterministic offline validation; real-world transcription latency and answer time depend on local CPU/GPU hardware or external API response times.

## Overview

OpenWing is a lightweight, local-first desktop interview copilot built as an extensible alternative to paid subscription tools. Rather than joining calls as a third-party bot or locking features behind credits, OpenWing taps system audio passively on your machine, transcribes speech locally with `faster-whisper`, filters out brief interviewer filler, and streams concise, Markdown-formatted answers into a compact, semi-transparent overlay.

By default, Electron enables `setContentProtection(true)` (`WDA_EXCLUDEFROMCAPTURE` on Windows 10/11 and `NSWindowSharingNone` on macOS) to exclude the overlay from screen shares, persists settings and session history locally on your device (`%APPDATA%\OpenWing\` or `~/.openwing/`), and enforces a per-session random token (`OPENWING_TOKEN`) on all local HTTP and WebSocket endpoints.

---

## Architecture Overview

```mermaid
graph TD
    subgraph "Capture & Context"
    A[System Audio WASAPI Loopback / Mic] -->|48kHz -> 16kHz Mono| B(Energy VAD Segmenter)
    C[One-Click Screen Capture Ctrl+Shift+X] -->|PNG Base64| D[FastAPI /answer]
    E[Resume PDF / JD] -->|pypdf| F[Prompt Context]
    end

    subgraph "Local Engine"
    B -->|Speech Utterance| G(faster-whisper Local STT)
    G -->|Transcript| H{Smart Question Filter}
    H -->|Real Question| D
    end

    subgraph "LLM & Stealth Overlay"
    D --> I{Primary LLM: Ollama / Groq / Gemini / OpenAI}
    I -->|429 / Network Error| J[Auto-Fallback Provider]
    I -->|SSE Stream| K[Electron Stealth HUD]
    J -->|SSE Stream| K
    end

    classDef io fill:#f9f0ff,stroke:#8a2be2,stroke-width:2px,color:#000;
    classDef core fill:#e1f5fe,stroke:#0288d1,stroke-width:2px,color:#000;
    classDef logic fill:#e8f5e9,stroke:#388e3c,stroke-width:2px,color:#000;

    class A,C,E,K io;
    class B,G,D,F core;
    class H,I,J logic;
```

---

## Features

| Feature | Description |
| ------- | ----------- |
| **WASAPI System Audio & Mic** | Captures interviewer audio via Windows WASAPI loopback (`pyaudiowpatch`) or microphone (`sounddevice`) without joining calls as a bot |
| **Local Offline STT** | Runs `faster-whisper` (`tiny.en` to `large-v3-turbo`) with multi-language selection, background warmup, and configurable VAD silence hangover |
| **Hands-Free Smart Filter** | Automatically answers interviewer questions while ignoring brief filler (*"Okay"*, *"Sounds good"*) so your current answer stays on screen |
| **BYOK + Auto-Fallback** | Supports **Ollama** (local, with auto-detection), **Groq**, **Gemini**, **OpenAI**, **Anthropic Claude**, **OpenRouter**, and custom OpenAI-compatible endpoints, with automatic failover on `429`/network errors |
| **One-Click Solve Screen** | Captures the primary display (`Ctrl+Shift+X`) and solves coding or system design problems using vision-capable LLMs |
| **Stealth & Click-Through HUD** | Compact `420×480` translucent overlay (`0.92` opacity) with `setContentProtection(true)`, `ON/OFF` feature pills, and click-through mode (`Ctrl+Shift+T`) |
| **Markdown & PDF Support** | Renders answers with fenced code blocks + one-click **Copy**, extracts text from Resume PDFs (`pypdf`), and exports sessions to `.md` |

---

## Technology Stack

| Component | Technology |
| --------- | ---------- |
| Desktop Shell | Electron 33, TypeScript |
| Frontend UI | React 19, Vite, `react-markdown`, `lucide-react` |
| Backend Server | Python 3.12+, FastAPI, Uvicorn, WebSockets, `httpx` |
| Speech-to-Text | `faster-whisper`, `numpy`, `pyaudiowpatch`, `sounddevice` |
| PDF Parsing | `pypdf` |
| Testing | `pytest`, `pytest-asyncio`, FastAPI `TestClient` |

---

## Project Structure

```text
OpenWing/
├── backend/
│   ├── audio_capture.py      # WASAPI loopback / mic capture, resampling, and RMS VAD
│   ├── config.py             # Pydantic config, per-provider BYOK keys, and fallback settings
│   ├── llm_engine.py         # Streaming Ollama/Groq/Gemini/OpenAI client, fallback, and vision
│   ├── server.py             # FastAPI REST + WebSocket server with per-session token auth
│   ├── transcriber.py        # Thread-safe faster-whisper wrapper and model warmup
│   ├── requirements.txt      # Python dependencies
│   └── tests/                # Unit and fake-meeting end-to-end tests
├── app/
│   ├── electron/
│   │   ├── main.ts           # Stealth window, global hotkeys, screen capture, backend spawn
│   │   └── preload.ts        # Sandboxed contextBridge IPC API
│   ├── scripts/
│   │   └── run-electron.js   # Clears ELECTRON_RUN_AS_NODE before launching Electron
│   ├── src/
│   │   ├── App.tsx           # Compact Meeting HUD, live caption bar, status strip, export
│   │   └── components/       # ApiKeysModal, SettingsModal, ContextModal, MarkdownAnswer
│   └── package.json          # Vite/Electron build and electron-builder scripts
├── OpenWing.bat              # Double-click build & launch script (Windows)
├── OpenWing.vbs              # Silent double-click launcher (Windows)
├── OpenWing.jpg              # Architecture diagram
└── README.md
```

---

## Setup and Installation

### Option 1: Direct Desktop Installer (Recommended)

Download the latest Windows installer (`OpenWing-Setup.exe`) from [GitHub Releases](https://github.com/Shashank17singh/OpenWing/releases/latest) and run it (no Python, Node.js, or `git clone` required). The installer adds **OpenWing** to your Desktop and Start Menu automatically.

### Option 2: Build from Source

#### Prerequisites

- **Node.js 20+** and `npm`
- **Python 3.12+** (recommended via [`uv`](https://docs.astral.sh/uv/))
- **Ollama** (for 100% local offline LLM inference) or a free-tier **Groq** / **Google Gemini** API key

### 1. Clone the repository

```powershell
git clone https://github.com/Shashank17singh/OpenWing.git
cd OpenWing
```

### 2. Backend Setup

```powershell
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

### 3. Frontend & Electron Setup

```powershell
cd ..\app
npm install
npm run build
```

### 4. Run the application

Double-click `OpenWing.bat` (or `OpenWing.vbs` for silent launch) in the root folder, or run from terminal:

```powershell
cd c:\Storage\Projects\OpenWing\app
npm start
```

From `app`, install PyInstaller in the backend virtual environment. Run the build on the target operating system with Python and Node.js for the same architecture.

```powershell
uv pip install --python ..\backend\.venv\Scripts\python.exe pyinstaller
```

On macOS, use `uv pip install --python ../backend/.venv/bin/python pyinstaller`.

From `app`, build the installer for your platform:

```powershell
npm run dist:win   # Windows NSIS installer
npm run dist:mac   # macOS DMG
```

Both commands bundle the Python backend. Installers appear in `app/release/`.

---

## Using the Application

1. **Configure LLM / API Keys:** Click **API Keys** to choose **Ollama (Local)** or paste your own **Groq**, **Gemini**, **OpenAI**, or **OpenRouter** key, then click **Test Connection**.
2. **Add Resume & JD:** Click **Resume & JD** to upload a Resume PDF or paste your background and target job description.
3. **Warmup Whisper:** Open **Settings** and click **Warmup** before your call so the Whisper model is pre-loaded in RAM.
4. **Go Live:** Click **Start Listening** (`Ctrl+Shift+M`). Answers stream automatically when the interviewer finishes a question.

### Global Hotkeys

| Shortcut | Action |
| -------- | ------ |
| `Ctrl+Shift+M` | Start / Stop listening |
| `Ctrl+Shift+Space` | Force Answer Now |
| `Ctrl+Shift+X` | Capture & Solve Screen (Visual / Coding) |
| `Ctrl+Shift+S` | Toggle Stealth Mode (`setContentProtection`) |
| `Ctrl+Shift+T` | Toggle Click-Through Mode |
| `Ctrl+Shift+H` | Hide / Show overlay |

---

## REST & WebSocket API Reference

All endpoints except `/health` require `X-OpenWing-Token` (HTTP) or `?token=` (WebSocket) when `OPENWING_TOKEN` is set.

| Method | Endpoint | Description |
| ------ | -------- | ----------- |
| `GET` | `/health` | Check backend status, listening state, and active models |
| `GET` | `/audio/devices` | List available WASAPI loopback and microphone devices |
| `GET` / `POST` | `/config` | Read or update runtime audio, STT, LLM, and context config |
| `POST` | `/start` / `/stop` | Start or stop audio capture |
| `POST` | `/answer` | Trigger a text or multimodal screenshot (`image_base64`) answer |
| `POST` | `/clear` | Clear live transcript history |
| `POST` | `/llm/test` | Verify configured LLM provider and API key |
| `POST` | `/stt/warmup` | Pre-download and load the configured Whisper model |
| `POST` | `/context/parse-pdf` | Extract text from an uploaded base64 Resume PDF |
| `WS` | `/ws` | Bi-directional real-time stream for transcripts and answer chunks |

---

## Running the Tests

Run the Python backend unit and fake-meeting end-to-end test suite:

```powershell
cd c:\Storage\Projects\OpenWing\backend
.venv\Scripts\pytest.exe -v
```

Build and type-check the React renderer and Electron main process:

```powershell
cd c:\Storage\Projects\OpenWing\app
npm run build
```

---

## Operational Considerations & Limitations

- **Screen-Share & Proctoring Scope:** `WDA_EXCLUDEFROMCAPTURE` hides the overlay from standard Windows 10 (2004+)/11 screen shares (Google Meet, Zoom, Teams), and `NSWindowSharingNone` does the same on macOS. It is not enforced on most Linux compositors, and native desktop proctoring/MDM agents with OS permissions can still inspect running processes or window affinities.
- **Browser Focus Events:** Coding platforms listen for `blur` / `visibilitychange`. Use global hotkeys or **Click-Through Mode** (`Ctrl+Shift+T`) so the browser or IDE keeps focus.
- **Audio Echo on `both`:** Wear headphones if capturing `both` system audio and mic simultaneously so speaker output is not transcribed twice.

---

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
