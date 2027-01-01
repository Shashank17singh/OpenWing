import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Camera,
  Download,
  EyeOff,
  FileText,
  KeyRound,
  Maximize2,
  MessageSquare,
  Mic,
  MicOff,
  Minimize2,
  Minus,
  MoreHorizontal,
  Send,
  Settings,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { AnswerItem, AppConfig, AudioDevice, TranscriptEntry } from "./types";
import { SettingsModal } from "./components/SettingsModal";
import { ContextModal } from "./components/ContextModal";
import { ApiKeysModal } from "./components/ApiKeysModal";
import { MarkdownAnswer } from "./components/MarkdownAnswer";
import logoUrl from "../build/icon.png";

const PROVIDER_LABELS: Record<string, string> = {
  ollama: "Ollama",
  groq: "Groq",
  gemini: "Gemini",
  openai: "OpenAI",
  anthropic: "Anthropic Claude",
  openrouter: "OpenRouter",
  openai_compatible: "OpenAI-Compatible",
};

const API_BASE = "http://127.0.0.1:8765";
const WS_URL = "ws://127.0.0.1:8765/ws";
const STORAGE_KEY = "openwing_config_v1";

const DEFAULT_CONFIG: AppConfig = {
  audio_source: "loopback",
  loopback_device_index: null,
  mic_device_index: null,
  vad_threshold: 0.012,
  silence_duration_ms: 900,
  min_speech_ms: 450,
  max_chunk_seconds: 18.0,
  whisper_model: "base.en",
  whisper_device: "auto",
  whisper_language: "en",
  llm_provider: "ollama",
  llm_model: "llama3.2",
  llm_base_url: "http://localhost:11434",
  llm_api_key: "",
  api_keys: {},
  auto_answer: true,
  smart_question_filter: true,
  auto_fallback: true,
  fallback_provider: "ollama",
  fallback_model: "llama3.2",
  fallback_base_url: "http://localhost:11434",
  resume_text: "",
  job_description: "",
  custom_instructions: "",
};

export const App: React.FC = () => {
  const [config, setConfig] = useState<AppConfig>(() => {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      return saved ? { ...DEFAULT_CONFIG, ...JSON.parse(saved) } : DEFAULT_CONFIG;
    } catch {
      return DEFAULT_CONFIG;
    }
  });
  const [devices, setDevices] = useState<AudioDevice[]>([]);
  const [listening, setListening] = useState(false);
  const [connected, setConnected] = useState(false);
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [answers, setAnswers] = useState<AnswerItem[]>([]);
  const [manualPrompt, setManualPrompt] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [stealth, setStealth] = useState(true);
  const [clickThrough, setClickThrough] = useState(false);
  const [hudMode, setHudMode] = useState(false);
  const [alwaysOnTop, setAlwaysOnTop] = useState(true);
  const [opacity, setOpacity] = useState(0.94);
  const [showTranscript, setShowTranscript] = useState(true);
  const [showControls, setShowControls] = useState(false);

  const [showSettings, setShowSettings] = useState(false);
  const [showContext, setShowContext] = useState(false);
  const [showApiKeys, setShowApiKeys] = useState(false);
  const [authToken, setAuthToken] = useState("");

  const wsRef = useRef<WebSocket | null>(null);
  const authTokenRef = useRef<string>("");
  const configRef = useRef<AppConfig>(config);
  const transcriptEndRef = useRef<HTMLDivElement | null>(null);
  const answersEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    configRef.current = config;
  }, [config]);

  const authHeaders = useCallback(
    (extra: Record<string, string> = {}) => {
      const tok = authTokenRef.current;
      return tok ? { ...extra, "X-OpenWing-Token": tok } : extra;
    },
    []
  );

  const syncConfigToBackend = useCallback(async (cfg: AppConfig) => {
    const res = await fetch(`${API_BASE}/config`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(cfg),
    });
    if (!res.ok) {
      throw new Error(`Failed to save config (${res.status})`);
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(cfg));
    setConfig(cfg);
  }, [authHeaders]);

  const refreshDevices = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/audio/devices`, {
        headers: authHeaders(),
      });
      if (res.ok) {
        const data = await res.json();
        setDevices(data.devices || []);
      }
    } catch {
      // Backend might still be booting
    }
  }, [authHeaders]);

  useEffect(() => {
    let cancelled = false;
    let reconnectTimer: number | undefined;

    const connect = async () => {
      if (cancelled) return;
      if (!authTokenRef.current && window.openwing?.getAuthToken) {
        try {
          const tok = await window.openwing.getAuthToken();
          authTokenRef.current = tok;
          setAuthToken(tok);
        } catch {
          // Ignore outside Electron
        }
      }
      if (cancelled) return;
      const wsUrl = authTokenRef.current
        ? `${WS_URL}?token=${encodeURIComponent(authTokenRef.current)}`
        : WS_URL;
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        setConnected(true);
        setError(null);
        refreshDevices();
      };

      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        switch (msg.type) {
          case "init":
            setListening(Boolean(msg.listening));
            setTranscript(msg.transcript || []);
            setAnswers(msg.answers || []);
            if (msg.config) {
              const merged = { ...DEFAULT_CONFIG, ...msg.config };
              setConfig(merged);
              localStorage.setItem(STORAGE_KEY, JSON.stringify(merged));
            }
            break;
          case "status":
            setListening(Boolean(msg.listening));
            break;
          case "transcript":
            setTranscript((prev) => [...prev, msg.entry]);
            break;
          case "answer_start":
            setAnswers((prev) => prev.some((a) => a.id === msg.id) ? prev : [
              ...prev,
              { id: msg.id, text: "", streaming: true },
            ]);
            break;
          case "answer_chunk":
            setAnswers((prev) =>
              prev.map((a) => {
                const nextChunk = a.nextChunk ?? 0;
                const index = msg.index ?? nextChunk;
                if (a.id !== msg.id || index < nextChunk) return a;
                return { ...a, text: a.text + msg.chunk, nextChunk: index + 1 };
              })
            );
            break;
          case "answer_done":
            setAnswers((prev) =>
              prev
                .filter((a) => a.id !== msg.id || a.text.trim())
                .map((a) => (a.id === msg.id ? { ...a, streaming: false } : a))
            );
            break;
          case "cleared":
            setTranscript([]);
            setAnswers([]);
            break;
          case "error":
            setError(msg.message || "Unknown backend error");
            break;
        }
      };

      ws.onclose = () => {
        setConnected(false);
        setListening(false);
        if (!cancelled) {
          reconnectTimer = window.setTimeout(connect, 1500);
        }
      };
    };

    connect();
    return () => {
      cancelled = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      wsRef.current?.close();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [transcript]);

  useEffect(() => {
    answersEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [answers]);

  const sendWs = useCallback((payload: Record<string, unknown>) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(payload));
    }
  }, []);

  const toggleListening = useCallback(() => {
    const nextListening = !listening;
    sendWs({ type: listening ? "stop" : "start" });
    if (nextListening) {
      setHudMode(true);
      setShowTranscript(false);
    }
  }, [listening, sendWs]);

  useEffect(() => {
    const needsLargeWindow = showSettings || showContext || showApiKeys || showTranscript;
    const targetHud = hudMode && !needsLargeWindow;
    window.openwing?.setHudMode(targetHud);
  }, [hudMode, showSettings, showContext, showApiKeys, showTranscript]);

  const triggerAnswer = useCallback(
    (question = "") => {
      setError(null);
      sendWs({ type: "answer", question });
    },
    [sendWs]
  );

  const clearAll = useCallback(() => {
    sendWs({ type: "clear" });
  }, [sendWs]);

  const exportSessionMarkdown = useCallback(() => {
    const lines: string[] = [
      `# OpenWing Interview Session (${new Date().toLocaleString()})`,
      "",
      "## Transcript",
      "",
    ];
    if (transcript.length === 0) {
      lines.push("_No transcript recorded._");
    } else {
      for (const t of transcript) {
        const ts = new Date(t.timestamp * 1000).toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        });
        lines.push(`- **[${ts}] ${t.speaker}:** ${t.text}`);
      }
    }
    lines.push("", "## AI Copilot Answers", "");
    if (answers.length === 0) {
      lines.push("_No answers generated._");
    } else {
      answers.forEach((a, idx) => {
        lines.push(`### Answer ${idx + 1}`, "", a.text || "", "");
      });
    }
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `openwing-session-${new Date().toISOString().slice(0, 10)}.md`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }, [transcript, answers]);

  const solveScreen = useCallback(
    async (note = "") => {
      if (!window.openwing?.captureScreen) {
        setError("Screen capture is only available in the Electron desktop app.");
        return;
      }
      setError(null);
      try {
        setHudMode(true);
        setShowTranscript(false);
        const image_base64 = await window.openwing.captureScreen();
        const res = await fetch(`${API_BASE}/answer`, {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ question: note, image_base64 }),
        });
        if (!res.ok) {
          throw new Error(`Solve Screen failed (${res.status})`);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Screen capture failed");
      }
    },
    [authHeaders]
  );

  useEffect(() => {
    if (!window.openwing) return;
    return window.openwing.onShortcut((payload) => {
      if (payload.action === "stealth-toggled" && typeof payload.stealth === "boolean") {
        setStealth(payload.stealth);
      } else if (
        payload.action === "click-through-toggled" &&
        typeof payload.clickThrough === "boolean"
      ) {
        setClickThrough(payload.clickThrough);
      } else if (payload.action === "trigger-answer") {
        triggerAnswer();
      } else if (payload.action === "toggle-listening") {
        toggleListening();
      } else if (payload.action === "solve-screen") {
        solveScreen();
      }
    });
  }, [toggleListening, triggerAnswer, solveScreen]);

  const handleManualSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!manualPrompt.trim()) {
      triggerAnswer();
      return;
    }
    triggerAnswer(manualPrompt);
    setManualPrompt("");
  };

  const lastInterviewerQuestion = [...transcript]
    .reverse()
    .find((t) => t.speaker === "Interviewer")?.text;

  const audioSourceLabel =
    config.audio_source === "loopback"
      ? "Loopback"
      : config.audio_source === "mic"
        ? "Mic"
        : "Both";

  return (
    <div className="app-shell">
      <div className="titlebar">
        <div className="titlebar-left">
          <img
            src={logoUrl}
            width={18}
            height={18}
            alt=""
            className={`wing-logo ${listening ? "live" : ""}`}
            aria-hidden="true"
          />
          <strong className="brand-title">OpenWing</strong>
          {listening && <span className="badge live">Live</span>}
          {stealth && (
            <EyeOff
              size={13}
              className="accent-icon"
              aria-label="Stealth Mode ON"
            >
              <title>Stealth Mode ON (hidden from screen share)</title>
            </EyeOff>
          )}
        </div>

        <div className="titlebar-actions">
          <button
            type="button"
            className={`icon-btn ${hudMode ? "active-icon" : ""}`}
            onClick={() => {
              const next = !hudMode;
              setHudMode(next);
              setShowTranscript(!next);
              window.openwing?.setHudMode(next);
            }}
            title={hudMode ? "Switch to Full Dashboard (920×640)" : "Switch to Compact Meeting HUD (420×480)"}
            aria-label="Toggle Compact Meeting HUD"
          >
            {hudMode ? <Maximize2 size={14} aria-hidden="true" /> : <Minimize2 size={14} aria-hidden="true" />}
          </button>
          <button
            type="button"
            className={`icon-btn ${showTranscript ? "active-icon" : ""}`}
            onClick={() => setShowTranscript((v) => !v)}
            title="Toggle Transcript"
            aria-label="Toggle Transcript"
          >
            <MessageSquare size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-btn"
            onClick={() => setShowApiKeys(true)}
            title="API Keys"
            aria-label="API Keys"
          >
            <KeyRound size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-btn"
            onClick={() => setShowContext(true)}
            title="Resume & Job Description"
            aria-label="Resume and Job Description"
          >
            <FileText size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className={`icon-btn ${showControls ? "active-icon" : ""}`}
            onClick={() => setShowControls((v) => !v)}
            title="Quick Controls & Export"
            aria-label="Quick Controls"
          >
            <MoreHorizontal size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-btn"
            onClick={() => {
              refreshDevices();
              setShowSettings(true);
            }}
            title="Settings"
            aria-label="Settings"
          >
            <Settings size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-btn"
            onClick={() => window.openwing?.minimizeWindow()}
            title="Minimize"
            aria-label="Minimize window"
          >
            <Minus size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-btn"
            onClick={() => window.openwing?.closeWindow()}
            title="Close"
            aria-label="Close window"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      {error && (
        <div className="error-banner">
          <span>{error}</span>
          <button type="button" className="icon-btn" onClick={() => setError(null)}>
            <X size={14} />
          </button>
        </div>
      )}

      {showControls && (
        <div className="status-strip controls-drawer">
          <button
            type="button"
            className={`status-pill ${config.auto_answer ? "on" : "off"}`}
            onClick={() =>
              syncConfigToBackend({ ...config, auto_answer: !config.auto_answer }).catch(
                (err) => setError(err instanceof Error ? err.message : "Could not save Auto-answer.")
              )
            }
          >
            Auto: {config.auto_answer ? "ON" : "OFF"}
          </button>
          <button
            type="button"
            className={`status-pill ${stealth ? "on" : "off"}`}
            onClick={() => {
              const next = !stealth;
              setStealth(next);
              window.openwing?.setStealth(next);
            }}
            title="Toggle Stealth Mode (Ctrl+Shift+S)"
          >
            Stealth: {stealth ? "ON" : "OFF"}
          </button>
          <button
            type="button"
            className={`status-pill ${clickThrough ? "on" : "off"}`}
            onClick={() => {
              const next = !clickThrough;
              setClickThrough(next);
              window.openwing?.setClickThrough(next);
            }}
            title="Toggle Click-Through Mode (Ctrl+Shift+T)"
          >
            Click-Through: {clickThrough ? "ON" : "OFF"}
          </button>
          <span className="status-pill neutral">
            Audio: {audioSourceLabel}
          </span>
          <button
            type="button"
            className="status-pill neutral"
            disabled={!connected}
            onClick={clearAll}
          >
            <Trash2 size={11} /> Clear
          </button>
          <button
            type="button"
            className="status-pill neutral"
            disabled={transcript.length === 0 && answers.length === 0}
            onClick={exportSessionMarkdown}
          >
            <Download size={11} /> Export
          </button>
        </div>
      )}

      {!showTranscript && lastInterviewerQuestion && (
        <div className="live-caption-bar" title={lastInterviewerQuestion}>
          <span className="caption-label">Q:</span>
          <span className="caption-text">{lastInterviewerQuestion}</span>
        </div>
      )}

      <div className={`main-grid ${showTranscript ? "" : "hud-single"}`}>
        {showTranscript && (
          <div className="pane">
            <div className="pane-header">
              <span>Transcript</span>
              <span>{audioSourceLabel}</span>
            </div>
            <div className="scroll-area">
              {transcript.length === 0 ? (
                <div className="empty-state">
                  Listening for speech...
                </div>
              ) : (
                transcript.map((item) => (
                  <div
                    key={item.id}
                    className={`transcript-item ${
                      item.speaker === "Interviewer" ? "interviewer" : "you"
                    }`}
                  >
                    <div className="transcript-meta">
                      <strong>{item.speaker}</strong>
                      <span>
                        {new Date(item.timestamp * 1000).toLocaleTimeString([], {
                          hour: "2-digit",
                          minute: "2-digit",
                          second: "2-digit",
                        })}
                      </span>
                    </div>
                    <div>{item.text}</div>
                  </div>
                ))
              )}
              <div ref={transcriptEndRef} />
            </div>
          </div>
        )}

        <div className="pane">
          <div className="scroll-area" aria-live="polite">
            {answers.length === 0 ? (
              <div className="empty-state empty-guide">
                <p>
                  Click <strong>Listen</strong> to answer questions automatically, or{" "}
                  <strong>Solve</strong> to read your screen.
                </p>
                <div className="empty-shortcuts">
                  <span><kbd>Ctrl+Shift+M</kbd> Listen</span>
                  <span><kbd>Ctrl+Shift+X</kbd> Solve Screen</span>
                  <span><kbd>Ctrl+Shift+Space</kbd> Answer</span>
                  <span><kbd>Ctrl+Shift+S</kbd> Stealth</span>
                  <span><kbd>Ctrl+Shift+T</kbd> Click-Through</span>
                  <span><kbd>Ctrl+Shift+H</kbd> Hide / Show</span>
                </div>
                <p className="muted-note">
                  {PROVIDER_LABELS[config.llm_provider] || config.llm_provider} ({config.llm_model}) · Stealth{" "}
                  {stealth ? "ON" : "OFF"}
                </p>
              </div>
            ) : (
              answers.map((ans) => (
                <div
                  key={ans.id}
                  className={`answer-card ${ans.streaming ? "streaming" : ""}`}
                >
                  {ans.text ? <MarkdownAnswer text={ans.text} /> : "Thinking..."}
                </div>
              ))
            )}
            <div ref={answersEndRef} />
          </div>

          <form className="prompt-bar" onSubmit={handleManualSubmit}>
            <button
              type="button"
              className={listening ? "danger" : "primary"}
              disabled={!connected}
              onClick={toggleListening}
              title="Start / Stop listening (Ctrl+Shift+M)"
            >
              {listening ? <MicOff size={14} /> : <Mic size={14} />}
              {listening ? "Stop" : "Listen"}
            </button>
            <button
              type="button"
              disabled={!connected}
              onClick={() => solveScreen()}
              title="Solve screen (Ctrl+Shift+X)"
            >
              <Camera size={14} />
              Solve
            </button>
            <input
              value={manualPrompt}
              onChange={(e) => setManualPrompt(e.target.value)}
              placeholder="Ask or follow up..."
              disabled={!connected}
            />
            <button
              type="submit"
              className="icon-btn"
              disabled={!connected}
              title="Send / Answer Now (Ctrl+Shift+Space)"
              aria-label="Send"
            >
              {manualPrompt.trim() ? <Send size={14} /> : <Sparkles size={14} />}
            </button>
          </form>
        </div>
      </div>

      {showControls && (
        <div className="hotkey-bar">
          <span>
            <kbd>Ctrl+Shift+M</kbd> Listen
          </span>
          <span>
            <kbd>Ctrl+Shift+Space</kbd> Answer
          </span>
          <span>
            <kbd>Ctrl+Shift+X</kbd> Solve
          </span>
          <span>
            <kbd>Ctrl+Shift+S</kbd> Stealth
          </span>
          <span>
            <kbd>Ctrl+Shift+H</kbd> Hide
          </span>
          <span>
            <kbd>Ctrl+Shift+T</kbd> Click-Through
          </span>
        </div>
      )}

      {showSettings && (
        <SettingsModal
          config={config}
          apiBase={API_BASE}
          authToken={authToken}
          devices={devices}
          stealth={stealth}
          alwaysOnTop={alwaysOnTop}
          opacity={opacity}
          onChangeStealth={(val) => {
            setStealth(val);
            window.openwing?.setStealth(val);
          }}
          onChangeAlwaysOnTop={(val) => {
            setAlwaysOnTop(val);
            window.openwing?.setAlwaysOnTop(val);
          }}
          onChangeOpacity={(val) => {
            setOpacity(val);
            window.openwing?.setOpacity(val);
          }}
          onSave={syncConfigToBackend}
          onClose={() => setShowSettings(false)}
        />
      )}

      {showContext && (
        <ContextModal
          config={config}
          apiBase={API_BASE}
          authToken={authToken}
          onSave={syncConfigToBackend}
          onClose={() => setShowContext(false)}
        />
      )}

      {showApiKeys && (
        <ApiKeysModal
          config={config}
          apiBase={API_BASE}
          authToken={authToken}
          onSave={syncConfigToBackend}
          onClose={() => setShowApiKeys(false)}
        />
      )}
    </div>
  );
};
