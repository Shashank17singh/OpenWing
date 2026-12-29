import React, { useState } from "react";
import ReactMarkdown from "react-markdown";
import { Check, Copy } from "lucide-react";

interface MarkdownAnswerProps {
  text: string;
}

const CodeBlock: React.FC<{ className?: string; children?: React.ReactNode }> = ({
  className,
  children,
}) => {
  const [copied, setCopied] = useState(false);
  const code = String(children ?? "").replace(/\n$/, "");
  const isBlock = Boolean(className) || code.includes("\n");

  if (!isBlock) {
    return <code className="inline-code">{children}</code>;
  }

  const lang = (className || "").replace("language-", "") || "code";

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard may be unavailable
    }
  };

  return (
    <div className="code-block">
      <div className="code-block-header">
        <span>{lang}</span>
        <button
          type="button"
          className="copy-code-btn"
          onClick={handleCopy}
          aria-label="Copy code"
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
};

export const MarkdownAnswer: React.FC<MarkdownAnswerProps> = ({ text }) => {
  return (
    <div className="markdown-body">
      <ReactMarkdown
        components={{
          code: ({ className, children }) => (
            <CodeBlock className={className}>{children}</CodeBlock>
          ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
};
