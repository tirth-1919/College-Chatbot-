"use client";

import { useEffect, useState } from "react";
import { BookmarkX, X } from "lucide-react";
import {
  chatService,
  SavedChatAnswerData,
} from "@/services/chat-service";
import { SupportedLanguage } from "@/hooks/use-translation";
import en from "@/locales/en.json";
import hi from "@/locales/hi.json";
import gu from "@/locales/gu.json";

interface SavedAnswersPanelProps {
  collegeId: string;
  lang: SupportedLanguage;
  onClose: () => void;
  onUnsave: (messageId: string, sessionId: string) => void;
}

export function SavedAnswersPanel({
  collegeId,
  lang,
  onClose,
  onUnsave,
}: SavedAnswersPanelProps) {
  const [answers, setAnswers] = useState<SavedChatAnswerData[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const localizedChat = lang === "hi" ? hi.chat : lang === "gu" ? gu.chat : en.chat;

  useEffect(() => {
    let cancelled = false;
    void chatService.getSavedAnswers(collegeId).then((result) => {
      if (cancelled) return;
      if (!result.success || !result.data) {
        setError(result.error || localizedChat.savedAnswersLoadError);
        setIsLoading(false);
        return;
      }
      setAnswers(result.data);
      setIsLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [collegeId, localizedChat.savedAnswersLoadError]);

  const handleUnsave = async (messageId: string) => {
    const result = await chatService.unsaveAnswer(messageId, collegeId);
    if (!result.success) {
      setError(result.error || localizedChat.savedAnswersLoadError);
      return;
    }
    setAnswers((previous) => previous.filter((answer) => answer.message.id !== messageId));
    const savedAnswer = answers.find((answer) => answer.message.id === messageId);
    if (savedAnswer) onUnsave(messageId, savedAnswer.message.session_id);
  };

  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/70 p-4" role="presentation">
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="saved-answers-title"
        className="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-[var(--border-color)] bg-[var(--bg-elevated)] shadow-2xl"
      >
        <header className="flex items-center justify-between border-b border-[var(--border-color)] px-5 py-4">
          <h2 id="saved-answers-title" className="text-base font-semibold text-[var(--text-primary)]">
            {localizedChat.savedAnswersTitle}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg bg-transparent p-2 text-[var(--text-secondary)] hover:bg-[var(--hover-subtle)] hover:text-[var(--text-primary)] cursor-pointer"
            aria-label={localizedChat.closeSavedAnswers}
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="flex-1 space-y-3 overflow-y-auto p-4">
          {isLoading && <p className="text-sm text-[var(--text-secondary)]">{localizedChat.savedAnswersLoading}</p>}
          {error && <p className="text-sm text-red-400" role="alert">{error}</p>}
          {!isLoading && !error && answers.length === 0 && (
            <p className="text-sm text-[var(--text-secondary)]">{localizedChat.savedAnswersEmpty}</p>
          )}
          {answers.map(({ created_at, message }) => (
            <article key={message.id} className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-panel)] p-4">
              <div className="mb-2 flex items-start justify-between gap-3">
                <time className="text-xs text-[#A1A1AA]">
                  {new Date(created_at).toLocaleString()}
                </time>
                <button
                  type="button"
                  onClick={() => void handleUnsave(message.id)}
                  className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-[#A1A1AA] hover:bg-[#2A2A30] hover:text-white"
                >
                  <BookmarkX className="h-3.5 w-3.5" />
                  {localizedChat.removeSavedAnswer}
                </button>
              </div>
              <p className="whitespace-pre-wrap text-sm leading-relaxed text-[#E4E4E7]">
                {message.message_text}
              </p>
              {message.source_citations?.length > 0 && (
                <p className="mt-3 text-xs text-[#A5B4FC]">
                  {message.source_citations.map((citation) => citation.title).join(" · ")}
                </p>
              )}
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}
