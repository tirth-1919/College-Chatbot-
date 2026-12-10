"use client";

import { useState, useRef, useEffect } from "react";
import { Send, CornerDownLeft } from "lucide-react";
import { VoiceInput } from "./VoiceInput";
import { SupportedLanguage } from "@/hooks/use-translation";
import en from "@/locales/en.json";
import hi from "@/locales/hi.json";
import gu from "@/locales/gu.json";
import {
  detectTypedLanguage,
  DetectedTypingLanguage,
} from "@/services/language-detection";

interface ChatInputProps {
  onSendMessage: (text: string) => void;
  onUserActivity?: () => void;
  isLoading: boolean;
  lang: SupportedLanguage;
  placeholder?: string;
}

export function ChatInput({
  onSendMessage,
  onUserActivity,
  isLoading,
  lang,
  placeholder = "Ask a question about your college...",
}: ChatInputProps) {
  const [text, setText] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const typedLanguage = detectTypedLanguage(text);
  const chatLabels = lang === "hi" ? hi.chat : lang === "gu" ? gu.chat : en.chat;
  const languageLabels: Record<DetectedTypingLanguage, string> = {
    en: chatLabels.detectedEnglish,
    hi: chatLabels.detectedHindi,
    gu: chatLabels.detectedGujarati,
    hinglish: chatLabels.detectedHinglish,
  };

  const handleSubmit = (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    const submission = text.trim();
    if (!submission || isLoading) return;

    onSendMessage(submission);
    setText("");
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const handleVoiceTranscript = (transcript: string) => {
    setText((prev) => (prev ? `${prev} ${transcript}` : transcript));
    onUserActivity?.();
  };

  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
      textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 160)}px`;
    }
  }, [text]);

  return (
    <div className="px-3 pt-3 sm:px-4 sm:pt-3.5 safe-pb border-t border-[var(--border-color)] bg-[var(--bg-main)] shrink-0">
      <form
        onSubmit={handleSubmit}
        className="max-w-3xl mx-auto flex items-end gap-2 rounded-2xl border border-[var(--border-color)] bg-[var(--bg-input)] p-1.5 sm:p-2 shadow-sm focus-within:border-indigo-500 transition"
      >
        <div className="shrink-0">
          <VoiceInput onTranscript={handleVoiceTranscript} lang={lang} />
        </div>

        <div className="relative flex-1 min-w-0">
          <textarea
            ref={textareaRef}
            rows={1}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              onUserActivity?.();
            }}
            onKeyDown={handleKeyDown}
            placeholder={placeholder}
            disabled={isLoading}
            aria-label={placeholder}
            className={`w-full px-2.5 sm:px-3 py-2.5 bg-transparent text-sm text-[var(--text-primary)] placeholder-[var(--text-muted)] resize-none focus:outline-none max-h-40 ${
              typedLanguage ? "pb-6" : ""
            }`}
          />
          {typedLanguage && (
            <div
              className="absolute left-2.5 sm:left-3 bottom-1 text-[10px] text-[var(--text-muted)]"
              aria-live="polite"
            >
              {chatLabels.typingLanguage}: {languageLabels[typedLanguage]}
            </div>
          )}
          <div className="absolute right-2 bottom-2.5 text-[10px] text-[var(--text-muted)] hidden sm:flex items-center gap-1 opacity-60 pointer-events-none">
            <span>Enter</span>
            <CornerDownLeft className="h-3 w-3" />
          </div>
        </div>

        <button
          type="submit"
          disabled={!text.trim() || isLoading}
          aria-label="Send question"
          className="h-11 w-11 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-35 disabled:cursor-not-allowed transition flex items-center justify-center shrink-0 shadow-sm"
          title="Send question"
        >
          <Send className="h-4 w-4" />
        </button>
      </form>
      <div className="text-center text-[11px] text-[var(--text-muted)] mt-2 px-2">
        AI FAQ Chat Bot provides verified college facts. Verify official fee payments with your college office.
      </div>
    </div>
  );
}
