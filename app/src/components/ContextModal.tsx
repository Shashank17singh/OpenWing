import React, { useState } from "react";
import { X } from "lucide-react";
import { AppConfig } from "../types";

interface ContextModalProps {
  config: AppConfig;
  onSave: (updated: AppConfig) => Promise<void>;
  onClose: () => void;
}

export const ContextModal: React.FC<ContextModalProps> = ({
  config,
  onSave,
  onClose,
}) => {
  const [resumeText, setResumeText] = useState(config.resume_text);
  const [jobDescription, setJobDescription] = useState(config.job_description);
  const [customInstructions, setCustomInstructions] = useState(config.custom_instructions);
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await onSave({
        ...config,
        resume_text: resumeText,
        job_description: jobDescription,
        custom_instructions: customInstructions,
      });
      onClose();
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
            <label>Your Resume / Background</label>
            <textarea
              rows={6}
              value={resumeText}
              onChange={(e) => setResumeText(e.target.value)}
              placeholder="Paste your resume text, key projects, and metrics..."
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
