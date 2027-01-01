export type AudioSource = "loopback" | "mic" | "both";
export type LLMProvider =
  | "ollama"
  | "groq"
  | "gemini"
  | "openai"
  | "anthropic"
  | "openrouter"
  | "openai_compatible";

export interface AppConfig {
  audio_source: AudioSource;
  loopback_device_index: number | null;
  mic_device_index: number | null;
  vad_threshold: number;
  silence_duration_ms: number;
  min_speech_ms: number;
  max_chunk_seconds: number;
  whisper_model: string;
  whisper_device: string;
  whisper_language: string;
  llm_provider: LLMProvider;
  llm_model: string;
  llm_base_url: string;
  llm_api_key: string;
  api_keys: Record<string, string>;
  auto_answer: boolean;
  smart_question_filter: boolean;
  auto_fallback: boolean;
  fallback_provider: LLMProvider | null;
  fallback_model: string;
  fallback_base_url: string;
  resume_text: string;
  job_description: string;
  custom_instructions: string;
}

export interface AudioDevice {
  index: number;
  name: string;
  is_loopback: boolean;
  channels: number;
  sample_rate: number;
}

export interface TranscriptEntry {
  id: string;
  speaker: string;
  text: string;
  timestamp: number;
}

export interface AnswerItem {
  nextChunk?: number;
  id: string;
  text: string;
  streaming: boolean;
}

declare global {
  interface Window {
    openwing?: {
      getAuthToken: () => Promise<string>;
      captureScreen: () => Promise<string>;
      setStealth: (enabled: boolean) => Promise<boolean>;
      setClickThrough: (enabled: boolean) => Promise<boolean>;
      setHudMode: (enabled: boolean) => Promise<boolean>;
      setAlwaysOnTop: (enabled: boolean) => Promise<boolean>;
      setOpacity: (opacity: number) => Promise<number>;
      minimizeWindow: () => Promise<void>;
      closeWindow: () => Promise<void>;
      onShortcut: (
        callback: (payload: {
          action:
            | "stealth-toggled"
            | "trigger-answer"
            | "toggle-listening"
            | "solve-screen"
            | "click-through-toggled";
          stealth?: boolean;
          clickThrough?: boolean;
        }) => void
      ) => () => void;
    };
  }
}
