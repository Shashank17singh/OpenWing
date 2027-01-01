import React, { useState } from "react";
import { Upload, X } from "lucide-react";
import { AppConfig } from "../types";

interface ContextModalProps {
  config: AppConfig;
  apiBase: string;
  authToken: string;
  onSave: (updated: AppConfig) => Promise<void>;
  onClose: () => void;
}

export const ContextModal: React.FC<ContextModalProps> = ({
  config,
  apiBase,
  authToken,
  onSave,
  onClose,
}) => {
  const [resumeText, setResumeText] = useState(config.resume_text);
  const [jobDescription, setJobDescription] = useState(config.job_description);
  const [customInstructions, setCustomInstructions] = useState(config.custom_instructions);
  const [saveError, setSaveError] = useState("");
  const [saving, setSaving] = useState(false);
  const [pdfStatus, setPdfStatus] = useState<string | null>(null);

  const handlePdfUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setPdfStatus("Extracting text from PDF...");
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const headers: Record<string, string> = { "Content-Type": "application/json" };
        if (authToken) headers["X-OpenWing-Token"] = authToken;
        const res = await fetch(`${apiBase}/context/parse-pdf`, {
          method: "POST",
          headers,
          body: JSON.stringify({ pdf_base64: String(reader.result || "") }),
        });
        const data = await res.json();
        if (data.ok) {
          setResumeText(data.text || "");
          setPdfStatus(`Loaded ${file.name}`);
        } else {
          setPdfStatus(data.error || "Failed to parse PDF");
        }
      } catch (err) {
        setPdfStatus(err instanceof Error ? err.message : "PDF upload failed");
      }
    };
    reader.readAsDataURL(file);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaveError("");
    setSaving(true);
    try {
      await onSave({
        ...config,
        resume_text: resumeText,
        job_description: jobDescription,
        custom_instructions: customInstructions,
      });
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
          <span>Interview Context (Resume &amp; Job Description)</span>
          <button type="button" className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="field">
            <div className="key-card-header">
              <label>Your Resume / Background</label>
              <label className="upload-pdf-label">
                <Upload size={13} />
                Upload PDF
                <input
                  type="file"
                  accept="application/pdf,.pdf"
                  onChange={handlePdfUpload}
                  hidden
                />
              </label>
            </div>
            {pdfStatus && <span className="muted-note">{pdfStatus}</span>}
            <textarea
              rows={6}
              value={resumeText}
              onChange={(e) => setResumeText(e.target.value)}
              placeholder="Paste your resume text or upload a PDF..."
            />
          </div>

          <div className="field">
            <label>Target Job Description</label>
            <textarea
              rows={5}
              value={jobDescription}
              onChange={(e) => setJobDescription(e.target.value)}
              placeholder="Paste the role requirements and tech stack..."
            />
          </div>

          <div className="field">
            <label>Custom Instructions (Optional)</label>
            <textarea
              rows={3}
              value={customInstructions}
              onChange={(e) => setCustomInstructions(e.target.value)}
              placeholder="e.g. Keep Python examples concise, emphasize distributed systems experience..."
            />
          </div>
        </div>

        {saveError && <div className="error-banner" role="alert">{saveError}</div>}
        <div className="modal-footer">
          <button type="button" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={saving}>
            {saving ? "Saving..." : "Save Context"}
          </button>
        </div>
      </form>
    </div>
  );
};
