import React, { useState } from "react";
import { CheckCircle2, Eye, EyeOff, KeyRound, X, AlertCircle } from "lucide-react";
import { AppConfig, LLMProvider } from "../types";

interface ApiKeysModalProps {
  config: AppConfig;
  apiBase: string;
  authToken: string;
  onSave: (updated: AppConfig) => Promise<void>;
  onClose: () => void;
}

const PROVIDERS: Array<{
  id: LLMProvider;
  label: string;
  defaultModel: string;
  defaultBaseUrl: string;
  needsKey: boolean;
  placeholder: string;
  hint: string;
}> = [
  {
    id: "groq",
    label: "Groq (Free Tier)",
    defaultModel: "llama-3.3-70b-versatile",
    defaultBaseUrl: "https://api.groq.com/openai/v1",
    needsKey: true,
    placeholder: "gsk_...",
    hint: "Get a free key at console.groq.com",
  },
  {
    id: "gemini",
    label: "Google Gemini (Free Tier)",
    defaultModel: "gemini-2.5-flash",
    defaultBaseUrl: "",
    needsKey: true,
    placeholder: "AIza...",
    hint: "Get a free key at aistudio.google.com",
  },
  {
    id: "openai",
    label: "OpenAI",
    defaultModel: "gpt-4o-mini",
    defaultBaseUrl: "https://api.openai.com/v1",
    needsKey: true,
    placeholder: "sk-...",
    hint: "Uses your OpenAI API key",
  },
  {
    id: "anthropic",
    label: "Anthropic Claude",
    defaultModel: "claude-sonnet-4-20250514",
    defaultBaseUrl: "",
    needsKey: true,
    placeholder: "sk-ant-...",
    hint: "Get a key at console.anthropic.com",
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    defaultModel: "meta-llama/llama-3.3-70b-instruct:free",
    defaultBaseUrl: "https://openrouter.ai/api/v1",
    needsKey: true,
    placeholder: "sk-or-...",
    hint: "Supports free & paid models at openrouter.ai",
  },
  {
    id: "ollama",
    label: "Ollama (Local, No Key)",
    defaultModel: "llama3.2",
    defaultBaseUrl: "http://localhost:11434",
    needsKey: false,
    placeholder: "",
    hint: "Runs 100% locally via Ollama",
  },
  {
    id: "openai_compatible",
    label: "Custom OpenAI-Compatible",
    defaultModel: "local-model",
    defaultBaseUrl: "http://localhost:1234/v1",
    needsKey: true,
    placeholder: "Optional API key",
    hint: "LM Studio, vLLM, or any OpenAI-compatible server",
  },
];

export const ApiKeysModal: React.FC<ApiKeysModalProps> = ({
  config,
  apiBase,
  authToken,
  onSave,
  onClose,
}) => {
  const [draft, setDraft] = useState<AppConfig>({
    ...config,
    api_keys: { ...(config.api_keys || {}) },
  });
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const [saveError, setSaveError] = useState("");
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{
    ok: boolean;
    message: string;
  } | null>(null);

  const activeProviderMeta =
    PROVIDERS.find((p) => p.id === draft.llm_provider) ?? PROVIDERS[0];

  const handleSelectProvider = (provider: LLMProvider) => {
    const meta = PROVIDERS.find((p) => p.id === provider);
    setTestResult(null);
    setDraft((prev) => ({
      ...prev,
      llm_provider: provider,
      llm_model: meta?.defaultModel ?? prev.llm_model,
      llm_base_url: meta?.defaultBaseUrl ?? prev.llm_base_url,
      llm_api_key: prev.api_keys?.[provider] || "",
    }));
  };

  const updateKey = (providerId: string, value: string) => {
    setDraft((prev) => ({
      ...prev,
      llm_api_key: providerId === prev.llm_provider ? value : prev.llm_api_key,
      api_keys: {
        ...prev.api_keys,
        [providerId]: value,
      },
    }));
  };

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["X-OpenWing-Token"] = authToken;
      const res = await fetch(`${apiBase}/llm/test`, {
        method: "POST",
        headers,
        body: JSON.stringify(draft),
      });
      const data = await res.json();
      if (data.ok) {
        setTestResult({
          ok: true,
          message: `Connected (${activeProviderMeta.label} · ${draft.llm_model})`,
        });
      } else {
        setTestResult({
          ok: false,
          message: data.error || "Connection test failed",
        });
      }
    } catch (err) {
      setTestResult({
        ok: false,
        message: err instanceof Error ? err.message : "Backend unreachable",
      });
    } finally {
      setTesting(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaveError("");
    setSaving(true);
    try {
      await onSave(draft);
      onClose();
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : "Save failed. Please try again.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop">
      <form className="modal" onSubmit={handleSubmit}>
        <div className="modal-header">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
            <KeyRound size={16} color="#38bdf8" />
            Bring Your Own API Key (BYOK)
          </span>
          <button type="button" className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <p className="muted-note">
            Keys are stored locally on your machine and sent only to the provider you choose.
          </p>

          <div className="field-row">
            <div className="field">
              <label>Active LLM Provider</label>
              <select
                value={draft.llm_provider}
                onChange={(e) => handleSelectProvider(e.target.value as LLMProvider)}
              >
                {PROVIDERS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label>Active Model</label>
              <input
                value={draft.llm_model}
                onChange={(e) => setDraft({ ...draft, llm_model: e.target.value })}
                placeholder={activeProviderMeta.defaultModel}
              />
            </div>
          </div>

          {(draft.llm_provider === "ollama" ||
            draft.llm_provider === "openai_compatible") && (
            <div className="field">
              <label>Base URL</label>
              <input
                value={draft.llm_base_url}
                onChange={(e) => setDraft({ ...draft, llm_base_url: e.target.value })}
                placeholder={activeProviderMeta.defaultBaseUrl}
              />
            </div>
          )}

          {PROVIDERS.filter((p) => p.needsKey).map((p) => {
            const val =
              draft.api_keys?.[p.id] ??
              (draft.llm_provider === p.id ? draft.llm_api_key : "");
            const isShown = Boolean(revealed[p.id]);
            const isActive = draft.llm_provider === p.id;
            return (
              <div
                key={p.id}
                className={`field key-card ${isActive ? "active" : ""}`}
              >
                <div className="key-card-header">
                  <label>
                    {p.label} {isActive && <span className="badge live">Active</span>}
                  </label>
                  <span className="muted-note">{p.hint}</span>
                </div>
                <div className="key-input-row">
                  <input
                    type={isShown ? "text" : "password"}
                    value={val}
                    onChange={(e) => updateKey(p.id, e.target.value)}
                    placeholder={p.placeholder}
                  />
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={() =>
                      setRevealed((prev) => ({ ...prev, [p.id]: !prev[p.id] }))
                    }
                    title={isShown ? "Hide key" : "Show key"}
                  >
                    {isShown ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </div>
            );
          })}

          {testResult && (
            <div
              className={`test-result ${testResult.ok ? "ok" : "err"}`}
            >
              {testResult.ok ? (
                <CheckCircle2 size={15} />
              ) : (
                <AlertCircle size={15} />
              )}
              <span>{testResult.message}</span>
            </div>
          )}
        </div>

        {saveError && <div className="error-banner" role="alert">{saveError}</div>}
        <div className="modal-footer">
          <button type="button" onClick={handleTest} disabled={testing}>
            {testing ? "Testing..." : "Test Connection"}
          </button>
          <div style={{ flex: 1 }} />
          <button type="button" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={saving}>
            {saving ? "Saving..." : "Save Keys"}
          </button>
        </div>
      </form>
    </div>
  );
};
