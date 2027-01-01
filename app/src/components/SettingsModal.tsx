import React, { useState } from "react";
import { X } from "lucide-react";
import { AppConfig, AudioDevice, LLMProvider } from "../types";

interface SettingsModalProps {
  config: AppConfig;
  apiBase: string;
  authToken: string;
  devices: AudioDevice[];
  stealth: boolean;
  alwaysOnTop: boolean;
  opacity: number;
  onChangeStealth: (val: boolean) => void;
  onChangeAlwaysOnTop: (val: boolean) => void;
  onChangeOpacity: (val: number) => void;
  onSave: (updated: AppConfig) => Promise<void>;
  onClose: () => void;
}

const PROVIDER_DEFAULTS: Record<LLMProvider, { model: string; baseUrl: string }> = {
  ollama: { model: "llama3.2", baseUrl: "http://localhost:11434" },
  groq: { model: "llama-3.3-70b-versatile", baseUrl: "https://api.groq.com/openai/v1" },
  gemini: { model: "gemini-2.5-flash", baseUrl: "" },
  openai: { model: "gpt-4o-mini", baseUrl: "https://api.openai.com/v1" },
  anthropic: { model: "claude-sonnet-4-20250514", baseUrl: "" },
  openrouter: {
    model: "meta-llama/llama-3.3-70b-instruct:free",
    baseUrl: "https://openrouter.ai/api/v1",
  },
  openai_compatible: { model: "gpt-4o-mini", baseUrl: "http://localhost:1234/v1" },
};

export const SettingsModal: React.FC<SettingsModalProps> = ({
  config,
  apiBase,
  authToken,
  devices,
  stealth,
  alwaysOnTop,
  opacity,
  onChangeStealth,
  onChangeAlwaysOnTop,
  onChangeOpacity,
  onSave,
  onClose,
}) => {
  const [draft, setDraft] = useState<AppConfig>(config);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [warming, setWarming] = useState(false);
  const [warmupStatus, setWarmupStatus] = useState<string | null>(null);
  const [ollamaModels, setOllamaModels] = useState<Array<{ name: string; size_gb: number }>>([]);
  const [ollamaError, setOllamaError] = useState<string | null>(null);

  const fetchOllamaModels = async () => {
    setOllamaError(null);
    try {
      const headers: Record<string, string> = {};
      if (authToken) headers["X-OpenWing-Token"] = authToken;
      const base = encodeURIComponent(draft.llm_base_url || "http://localhost:11434");
      const res = await fetch(`${apiBase}/llm/ollama-models?base_url=${base}`, { headers });
      const data = await res.json();
      if (data.ok) {
        setOllamaModels(data.models || []);
        if ((data.models || []).length === 0) {
          setOllamaError("No Ollama models found locally.");
        }
      } else {
        setOllamaError(data.error || "Could not reach Ollama");
      }
    } catch (err) {
      setOllamaError(err instanceof Error ? err.message : "Backend unreachable");
    }
  };

  const loopbackDevices = devices.filter((d) => d.is_loopback);
  const micDevices = devices.filter((d) => !d.is_loopback);

  const handleProviderChange = (provider: LLMProvider) => {
    const preset = PROVIDER_DEFAULTS[provider];
    setDraft((prev) => ({
      ...prev,
      llm_provider: provider,
      llm_model: preset.model,
      llm_base_url: preset.baseUrl,
      llm_api_key: prev.api_keys?.[provider] || "",
    }));
  };

  const handleWarmup = async () => {
    setWarming(true);
    setWarmupStatus(null);
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["X-OpenWing-Token"] = authToken;
      const res = await fetch(`${apiBase}/stt/warmup`, {
        method: "POST",
        headers,
        body: JSON.stringify(draft),
      });
      const data = await res.json();
      setWarmupStatus(
        data.ok
          ? `Model "${data.model}" loaded in memory.`
          : `Warmup failed: ${data.error}`
      );
    } catch (err) {
      setWarmupStatus(err instanceof Error ? err.message : "Backend unreachable");
    } finally {
      setWarming(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSaveError(null);
    try {
      await onSave(draft);
      onClose();
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Could not save settings.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop">
      <form className="modal" onSubmit={handleSubmit}>
        <div className="modal-header">
          <span>Settings</span>
          <button type="button" className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="field-row">
            <div className="field">
              <label>Audio Source</label>
              <select
                value={draft.audio_source}
                onChange={(e) =>
                  setDraft({ ...draft, audio_source: e.target.value as AppConfig["audio_source"] })
                }
              >
                <option value="loopback">System Audio (Interviewer)</option>
                <option value="mic">Microphone (You)</option>
                <option value="both">Both System + Mic</option>
              </select>
            </div>

            <div className="field">
              <label>Whisper STT Model (Local)</label>
              <div style={{ display: "flex", gap: 6 }}>
                <select
                  style={{ flex: 1 }}
                  value={draft.whisper_model}
                  onChange={(e) => setDraft({ ...draft, whisper_model: e.target.value })}
                >
                  <option value="tiny.en">tiny.en (Fastest, ~1GB RAM)</option>
                  <option value="base.en">base.en (Balanced)</option>
                  <option value="small.en">small.en (Accurate)</option>
                  <option value="medium.en">medium.en (High Accuracy)</option>
                  <option value="large-v3-turbo">large-v3-turbo (Multilingual)</option>
                </select>
                <button type="button" onClick={handleWarmup} disabled={warming}>
                  {warming ? "Loading..." : "Warmup"}
                </button>
              </div>
              {warmupStatus && <span className="muted-note">{warmupStatus}</span>}
            </div>
          </div>

          <div className="field">
            <label>Transcription Language</label>
            <select
              value={draft.whisper_language}
              onChange={(e) => setDraft({ ...draft, whisper_language: e.target.value })}
            >
              <option value="en">English (en)</option>
              <option value="auto">Auto-detect (Multilingual model)</option>
              <option value="hi">Hindi (hi)</option>
              <option value="es">Spanish (es)</option>
              <option value="fr">French (fr)</option>
              <option value="de">German (de)</option>
              <option value="ja">Japanese (ja)</option>
              <option value="zh">Chinese (zh)</option>
            </select>
          </div>

          {(draft.audio_source === "loopback" || draft.audio_source === "both") && (
            <div className="field">
              <label>System Loopback Device</label>
              <select
                value={draft.loopback_device_index ?? ""}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    loopback_device_index: e.target.value ? Number(e.target.value) : null,
                  })
                }
              >
                <option value="">Auto-detect Default Loopback</option>
                {loopbackDevices.map((d) => (
                  <option key={d.index} value={d.index}>
                    {d.name} ({d.sample_rate} Hz)
                  </option>
                ))}
              </select>
            </div>
          )}

          {(draft.audio_source === "mic" || draft.audio_source === "both") && (
            <div className="field">
              <label>Microphone Device</label>
              <select
                value={draft.mic_device_index ?? ""}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    mic_device_index: e.target.value ? Number(e.target.value) : null,
                  })
                }
              >
                <option value="">Auto-detect Default Microphone</option>
                {micDevices.map((d) => (
                  <option key={d.index} value={d.index}>
                    {d.name} ({d.sample_rate} Hz)
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="field-row">
            <div className="field">
              <label>LLM Provider</label>
              <select
                value={draft.llm_provider}
                onChange={(e) => handleProviderChange(e.target.value as LLMProvider)}
              >
                <option value="ollama">Ollama (100% Local &amp; Free)</option>
                <option value="groq">Groq (Free Tier BYOK)</option>
                <option value="gemini">Google Gemini (Free Tier BYOK)</option>
                <option value="openai">OpenAI (BYOK)</option>
                <option value="anthropic">Anthropic Claude (BYOK)</option>
                <option value="openrouter">OpenRouter (BYOK)</option>
                <option value="openai_compatible">OpenAI-Compatible (LM Studio / vLLM)</option>
              </select>
            </div>

            <div className="field">
              <label>Model Name</label>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  style={{ flex: 1 }}
                  value={draft.llm_model}
                  onChange={(e) => setDraft({ ...draft, llm_model: e.target.value })}
                  placeholder="e.g. llama3.2, qwen2.5:14b"
                />
                {draft.llm_provider === "ollama" && (
                  <button type="button" onClick={fetchOllamaModels}>
                    Detect
                  </button>
                )}
              </div>
              {draft.llm_provider === "ollama" && ollamaModels.length > 0 && (
                <select
                  value={draft.llm_model}
                  onChange={(e) => setDraft({ ...draft, llm_model: e.target.value })}
                >
                  {ollamaModels.map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.name} ({m.size_gb} GB)
                    </option>
                  ))}
                </select>
              )}
              {ollamaError && <span className="muted-note">{ollamaError}</span>}
            </div>
          </div>

          {(draft.llm_provider === "ollama" || draft.llm_provider === "openai_compatible") && (
            <div className="field">
              <label>Base URL</label>
              <input
                value={draft.llm_base_url}
                onChange={(e) => setDraft({ ...draft, llm_base_url: e.target.value })}
                placeholder="http://localhost:11434"
              />
            </div>
          )}

          {draft.llm_provider !== "ollama" && (
            <div className="field">
              <label>API Key for {draft.llm_provider} (stored locally)</label>
              <input
                type="password"
                value={draft.api_keys?.[draft.llm_provider] ?? draft.llm_api_key}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    llm_api_key: e.target.value,
                    api_keys: {
                      ...(draft.api_keys || {}),
                      [draft.llm_provider]: e.target.value,
                    },
                  })
                }
                placeholder="Paste your API key"
              />
            </div>
          )}

          <div className="field">
            <label>
              Silence Hangover Before Answer ({draft.silence_duration_ms} ms)
            </label>
            <input
              type="range"
              min={400}
              max={2500}
              step={100}
              value={draft.silence_duration_ms}
              onChange={(e) =>
                setDraft({ ...draft, silence_duration_ms: Number(e.target.value) })
              }
            />
          </div>

          <div className="checkbox-row">
            <input
              id="auto-answer"
              type="checkbox"
              checked={draft.auto_answer}
              onChange={(e) => setDraft({ ...draft, auto_answer: e.target.checked })}
            />
            <label htmlFor="auto-answer">
              Auto-generate answer when the interviewer finishes speaking
            </label>
          </div>

          <div className="checkbox-row">
            <input
              id="smart-filter"
              type="checkbox"
              checked={draft.smart_question_filter}
              onChange={(e) =>
                setDraft({ ...draft, smart_question_filter: e.target.checked })
              }
            />
            <label htmlFor="smart-filter">
              Ignore brief filler (&ldquo;Okay&rdquo;, &ldquo;Sounds good&rdquo;) so the current answer stays visible
            </label>
          </div>

          <div className="checkbox-row">
            <input
              id="auto-fallback"
              type="checkbox"
              checked={draft.auto_fallback}
              onChange={(e) => setDraft({ ...draft, auto_fallback: e.target.checked })}
            />
            <label htmlFor="auto-fallback">
              Auto-fallback to backup provider if rate-limited or unreachable
            </label>
          </div>

          {draft.auto_fallback && (
            <div className="field-row">
              <div className="field">
                <label>Fallback Provider</label>
                <select
                  value={draft.fallback_provider || "ollama"}
                  onChange={(e) => {
                    const fp = e.target.value as LLMProvider;
                    const preset = PROVIDER_DEFAULTS[fp];
                    setDraft({
                      ...draft,
                      fallback_provider: fp,
                      fallback_model: preset.model,
                      fallback_base_url: preset.baseUrl,
                    });
                  }}
                >
                  <option value="ollama">Ollama (Local)</option>
                  <option value="gemini">Google Gemini</option>
                  <option value="groq">Groq</option>
                  <option value="openai">OpenAI</option>
                  <option value="anthropic">Anthropic Claude</option>
                  <option value="openrouter">OpenRouter</option>
                </select>
              </div>
              <div className="field">
                <label>Fallback Model</label>
                <input
                  value={draft.fallback_model}
                  onChange={(e) => setDraft({ ...draft, fallback_model: e.target.value })}
                  placeholder="llama3.2"
                />
              </div>
            </div>
          )}

          <div className="checkbox-row">
            <input
              id="stealth-mode"
              type="checkbox"
              checked={stealth}
              onChange={(e) => onChangeStealth(e.target.checked)}
            />
            <label htmlFor="stealth-mode">
              Stealth Mode (Hide window from screen share / capture)
            </label>
          </div>

          <div className="checkbox-row">
            <input
              id="always-on-top"
              type="checkbox"
              checked={alwaysOnTop}
              onChange={(e) => onChangeAlwaysOnTop(e.target.checked)}
            />
            <label htmlFor="always-on-top">Always on Top of Other Windows</label>
          </div>

          <div className="field">
            <label>Window Opacity ({Math.round(opacity * 100)}%)</label>
            <input
              type="range"
              min={0.4}
              max={1}
              step={0.05}
              value={opacity}
              onChange={(e) => onChangeOpacity(Number(e.target.value))}
            />
          </div>
        </div>

        {saveError && <div className="error-banner" role="alert">{saveError}</div>}
        <div className="modal-footer">
          <button type="button" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={saving}>
            {saving ? "Saving..." : "Save Settings"}
          </button>
        </div>
      </form>
    </div>
  );
};
