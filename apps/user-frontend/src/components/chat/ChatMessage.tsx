"use client";

import { useState } from "react";
import { resolveApiAssetUrl } from "@/lib/api-client";
import { ChatMessageData } from "@/services/chat-service";
import { VerificationBadge } from "./VerificationBadge";
import { SourceCitation } from "./SourceCitation";
import { FeedbackModal } from "./FeedbackModal";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { useVoice } from "@/hooks/use-voice";
import { SupportedLanguage } from "@/hooks/use-translation";
import en from "@/locales/en.json";
import hi from "@/locales/hi.json";
import gu from "@/locales/gu.json";
import {
  Copy,
  Check,
  Volume2,
  VolumeX,
  RotateCcw,
  ThumbsUp,
  Sparkles,
  ArrowLeftRight,
  Bookmark,
  BookmarkCheck,
} from "lucide-react";

interface ChatMessageProps {
  message: ChatMessageData;
  onRegenerate?: () => void;
  lang: SupportedLanguage;
  onConfirmSwitch?: (targetCollegeId: string, pendingQuestion: string, messageId: string) => void;
  onStayWithCollege?: (messageId: string, currentCollegeName: string) => void;
  onToggleSaved?: (messageId: string, isSaved: boolean) => void;
}

export function ChatMessage({
  message,
  onRegenerate,
  lang,
  onConfirmSwitch,
  onStayWithCollege,
  onToggleSaved,
}: ChatMessageProps) {
  const isUser = message.sender_role === "user";
  const chatLabels = lang === "hi" ? hi.chat : lang === "gu" ? gu.chat : en.chat;
  const [copied, setCopied] = useState(false);
  const [isFeedbackOpen, setIsFeedbackOpen] = useState(false);
  const { isSpeaking, speak, stopSpeaking } = useVoice();

  const handleCopy = () => {
    navigator.clipboard.writeText(message.message_text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleToggleSpeak = () => {
    if (isSpeaking) {
      stopSpeaking();
    } else {
      const cleanText = message.message_text
        .replace(/[*_#`~>]/g, "")
        .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
        .trim();
      speak(cleanText, lang);
    }
  };

  const formattedTime = new Date(message.created_at).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });

  return (
    <div className={`flex gap-2.5 sm:gap-3.5 my-4 ${isUser ? "justify-end" : "justify-start"}`}>
      {!isUser && (
        <div className="h-8 w-8 rounded-full bg-indigo-500/10 border border-indigo-500/25 flex items-center justify-center text-indigo-500 dark:text-indigo-400 shrink-0 mt-1">
          <Sparkles className="h-4 w-4" />
        </div>
      )}

      <div
        className={`min-w-0 rounded-2xl p-3.5 sm:p-4 text-sm leading-relaxed ${
          isUser
            ? "max-w-[85%] sm:max-w-xl bg-indigo-600 text-white rounded-br-sm shadow-sm"
            : "w-full max-w-3xl bg-[var(--bg-panel)] border border-[var(--border-color)] text-[var(--text-primary)] rounded-bl-sm shadow-sm"
        }`}
      >
        {/* Verification Status Header for Assistant */}
        {!isUser && (
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5 pb-2 border-b border-[var(--border-color)]">
            <VerificationBadge
              sourceType={message.answer_source_type}
              isVerified={message.is_verified}
            />
            {message.model_used && (
              <span className="text-[10px] text-[var(--text-muted)] font-mono truncate max-w-[160px]">
                {message.model_used}
              </span>
            )}
          </div>
        )}

        {/* Message Content */}
        {!isUser && message.answer_mode === "REUSED_VERIFIED" && (
          <p className="mb-2 text-xs text-[var(--text-secondary)]" role="status">
            {chatLabels.reusedVerifiedAnswer}
          </p>
        )}
        {!isUser && message.is_verified && message.evidence_confidence != null && message.evidence_confidence >= 0.7 && (
          <p
            className="mb-2 text-xs text-[var(--text-secondary)]"
            title={chatLabels.evidenceConfidenceExplanation}
            aria-label={chatLabels.evidenceConfidenceExplanation}
          >
            {chatLabels.evidenceConfidenceLabel.replace(
              "{score}",
              String(Math.round(message.evidence_confidence * 100))
            )}
          </p>
        )}
        {isUser ? (
          <div className="whitespace-pre-wrap break-words">{message.message_text}</div>
        ) : (
          <MarkdownRenderer content={message.message_text} />
        )}

        {!isUser && message.source_citations?.some((citation) => citation.image_url) && (
          <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-3">
            {message.source_citations.filter((citation) => citation.image_url).map((image, index) => (
              <a key={`${image.image_url}-${index}`} href={resolveApiAssetUrl(image.image_url)} target="_blank" rel="noreferrer" className="group overflow-hidden rounded-xl border border-[#2A2A30] bg-[#1F1F23]">
                <img src={resolveApiAssetUrl(image.image_url)} alt={image.title} loading="lazy" className="w-full aspect-[4/3] object-cover group-hover:scale-[1.02] transition-transform" />
                <div className="p-2.5">
                  <div className="text-xs font-semibold">{image.title}</div>
                  {image.image_category && <div className="mt-1 text-[10px] uppercase tracking-wide text-[#A1A1AA]">{image.image_category.replaceAll("_", " ")}</div>}
                  {image.image_description && <div className="mt-1 text-xs text-[#A1A1AA]">{image.image_description}</div>}
                  {image.event_name && <div className="mt-1 text-xs text-[#A1A1AA]">{image.event_name}{image.event_date ? ` · ${image.event_date}` : ""}</div>}
                  {image.url && <div className="mt-1 text-[10px] text-[#818CF8]">Source</div>}
                </div>
              </a>
            ))}
          </div>
        )}

        {/* In-Chat College Switch Confirmation Card */}
        {message.switch_action && (
          <div className="mt-3 p-3.5 rounded-xl border border-[#6366F1]/30 bg-[#6366F1]/5">
            <div className="flex items-start gap-2.5 mb-3">
              <ArrowLeftRight className="h-4 w-4 text-[#6366F1] mt-0.5 shrink-0" />
              <p className="text-xs text-[#F5F5F5] leading-relaxed">
                You are currently connected to{" "}
                <strong className="text-white font-semibold">
                  {message.switch_action.currentCollegeName}
                </strong>
                . This question is about{" "}
                <strong className="text-white font-semibold">
                  {message.switch_action.targetCollegeName}
                </strong>
                . Would you like to switch?
              </p>
            </div>

            {message.switch_action.status === "switched" ? (
              <div className="inline-flex items-center gap-1.5 text-xs text-[#10B981] font-medium bg-[#10B981]/10 px-2.5 py-1 rounded-lg border border-[#10B981]/20">
                <Check className="h-3.5 w-3.5" />
                Switched to {message.switch_action.targetCollegeName}
              </div>
            ) : message.switch_action.status === "stayed" ? (
              <div className="inline-flex items-center gap-1.5 text-xs text-[#A1A1AA] font-medium bg-[#1F1F23] px-2.5 py-1 rounded-lg border border-[#2A2A30]">
                Stayed with {message.switch_action.currentCollegeName}
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  onClick={() =>
                    onConfirmSwitch?.(
                      message.switch_action!.targetCollegeId,
                      message.switch_action!.pendingQuestion,
                      message.id
                    )
                  }
                  className="px-3 py-1.5 rounded-lg bg-[#6366F1] hover:bg-[#4F46E5] text-white text-xs font-semibold transition flex items-center gap-1.5 shadow-sm"
                >
                  <ArrowLeftRight className="h-3.5 w-3.5" />
                  Switch to {message.switch_action.targetCollegeName}
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onStayWithCollege?.(
                      message.id,
                      message.switch_action!.currentCollegeName
                    )
                  }
                  className="px-3 py-1.5 rounded-lg border border-[#2A2A30] bg-[#1F1F23] hover:bg-[#2A2A30] text-[#A1A1AA] hover:text-[#F5F5F5] text-xs font-medium transition"
                >
                  Stay with {message.switch_action.currentCollegeName}
                </button>
              </div>
            )}
          </div>
        )}

        {/* Source Citations */}
        {!isUser && message.source_citations && message.source_citations.length > 0 && (
          <SourceCitation citations={message.source_citations} />
        )}

        {/* Message Footer & Action Toolbar */}
        <div
          className={`flex items-center justify-between gap-3 mt-3 pt-2 text-[11px] ${
            isUser
              ? "text-white/75"
              : "text-[var(--text-secondary)] border-t border-[var(--border-color)]"
          }`}
        >
          <span>{formattedTime}</span>

          {!isUser && (
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={handleCopy}
                className="p-1.5 rounded-md bg-transparent text-[var(--text-secondary)] hover:bg-[var(--hover-subtle)] hover:text-[var(--text-primary)] transition cursor-pointer"
                title="Copy response"
                aria-label="Copy response"
              >
                {copied ? <Check className="h-3.5 w-3.5 text-[#10B981]" /> : <Copy className="h-3.5 w-3.5" />}
              </button>

              <button
                type="button"
                onClick={handleToggleSpeak}
                className={`flex items-center gap-1 px-1.5 py-1 rounded-md transition cursor-pointer ${
                  isSpeaking
                    ? "bg-[#6366F1]/20 text-[#6366F1] font-medium"
                    : "bg-transparent text-[var(--text-secondary)] hover:bg-[var(--hover-subtle)] hover:text-[var(--text-primary)]"
                }`}
                title={isSpeaking ? "Stop reading" : "Read aloud"}
                aria-label={isSpeaking ? "Stop reading" : "Read aloud"}
              >
                {isSpeaking ? (
                  <>
                    <VolumeX className="h-3.5 w-3.5 animate-pulse text-[#6366F1]" />
                    <span className="text-[10px] text-[#6366F1]">Playing</span>
                  </>
                ) : (
                  <Volume2 className="h-3.5 w-3.5" />
                )}
              </button>

              {onRegenerate && (
                <button
                  type="button"
                  onClick={onRegenerate}
                  className="p-1.5 rounded-md bg-transparent text-[var(--text-secondary)] hover:bg-[var(--hover-subtle)] hover:text-[var(--text-primary)] transition cursor-pointer"
                  title="Regenerate response"
                  aria-label="Regenerate response"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                </button>
              )}

              <button
                type="button"
                onClick={() => setIsFeedbackOpen(true)}
                className="p-1.5 rounded-md bg-transparent text-[var(--text-secondary)] hover:bg-[var(--hover-subtle)] hover:text-[var(--text-primary)] transition cursor-pointer"
                title="Give feedback"
                aria-label="Give feedback"
              >
                <ThumbsUp className="h-3.5 w-3.5" />
              </button>

              {onToggleSaved && (
                <button
                  type="button"
                  onClick={() => onToggleSaved(message.id, Boolean(message.is_saved))}
                  className="p-1.5 rounded-md bg-transparent text-[var(--text-secondary)] hover:bg-[var(--hover-subtle)] hover:text-[var(--text-primary)] transition cursor-pointer"
                  title={message.is_saved ? "Remove saved answer" : "Save answer"}
                  aria-label={message.is_saved ? "Remove saved answer" : "Save answer"}
                  aria-pressed={Boolean(message.is_saved)}
                >
                  {message.is_saved
                    ? <BookmarkCheck className="h-3.5 w-3.5 text-[#818CF8]" />
                    : <Bookmark className="h-3.5 w-3.5" />}
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {isFeedbackOpen && (
        <FeedbackModal
          messageId={message.id}
          sessionId={message.session_id}
          isOpen={isFeedbackOpen}
          onClose={() => setIsFeedbackOpen(false)}
        />
      )}
    </div>
  );
}
