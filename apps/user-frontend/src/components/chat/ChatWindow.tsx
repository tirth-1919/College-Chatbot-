"use client";

import { useEffect, useRef, useState } from "react";
import {
  ChatMessageData,
  SimilarConversationSuggestionData,
  chatService,
  hasDuplicateUserQuestion,
} from "@/services/chat-service";
import en from "@/locales/en.json";
import hi from "@/locales/hi.json";
import gu from "@/locales/gu.json";
import { ChatHeader } from "./ChatHeader";
import { ChatMessage } from "./ChatMessage";
import { ChatInput } from "./ChatInput";
import { TypingIndicator } from "./TypingIndicator";
import { FollowUpSuggestions } from "./FollowUpSuggestions";
import { SupportedLanguage } from "@/hooks/use-translation";

interface ChatWindowProps {
  collegeId: string;
  collegeName: string;
  messages: ChatMessageData[];
  conversationSummary?: string | null;
  isLoading: boolean;
  onSendMessage: (text: string) => void;
  onRegenerateAnswer?: () => void;
  onClearSession: () => void;
  currentLang: SupportedLanguage;
  onLanguageChange: (lang: SupportedLanguage) => void;
  onOpenSupport?: () => void;
  onOpenSwitchCollege?: () => void;
  onConfirmSwitch?: (targetCollegeId: string, pendingQuestion: string, messageId: string) => void;
  onStayWithCollege?: (messageId: string, currentCollegeName: string) => void;
  canSaveAnswers?: boolean;
  onToggleSavedAnswer?: (messageId: string, isSaved: boolean) => void;
  similarConversationSuggestions?: SimilarConversationSuggestionData[];
  similarConversationCheckLoading?: boolean;
  similarConversationCheckError?: boolean;
  onOpenSimilarConversation?: (suggestion: SimilarConversationSuggestionData) => void;
  onOpenMenu?: () => void;
  desktopCollapsed?: boolean;
  onToggleDesktopSidebar?: () => void;
}

type GreetingKey = "greetingMorning" | "greetingAfternoon" | "greetingEvening" | "greetingLateNight";

export function ChatWindow({
  collegeId,
  collegeName,
  messages,
  conversationSummary,
  isLoading,
  onSendMessage,
  onRegenerateAnswer,
  onClearSession,
  currentLang,
  onLanguageChange,
  onOpenSupport,
  onOpenSwitchCollege,
  onConfirmSwitch,
  onStayWithCollege,
  canSaveAnswers,
  onToggleSavedAnswer,
  similarConversationSuggestions = [],
  similarConversationCheckLoading = false,
  similarConversationCheckError = false,
  onOpenSimilarConversation,
  onOpenMenu,
  desktopCollapsed = false,
  onToggleDesktopSidebar,
}: ChatWindowProps) {
  const bottomRef = useRef<HTMLDivElement>(null);
  const [greetingKey, setGreetingKey] = useState<GreetingKey | null>(null);
  const [starterQuestions, setStarterQuestions] = useState<string[]>([]);
  const [starterQuestionsLoading, setStarterQuestionsLoading] = useState(false);
  const [starterQuestionsError, setStarterQuestionsError] = useState(false);
  const [activityVersion, setActivityVersion] = useState(0);
  const [showInactivityNudge, setShowInactivityNudge] = useState(false);
  const [pendingDuplicateQuestion, setPendingDuplicateQuestion] = useState<string | null>(null);
  const localizedChat = currentLang === "hi" ? hi.chat : currentLang === "gu" ? gu.chat : en.chat;

  useEffect(() => {
    const updateGreeting = () => {
      const hour = new Date().getHours();
      setGreetingKey(
        hour >= 5 && hour < 12
          ? "greetingMorning"
          : hour >= 12 && hour < 17
            ? "greetingAfternoon"
            : hour >= 17 && hour < 22
              ? "greetingEvening"
              : "greetingLateNight"
      );
    };
    updateGreeting();
    const timer = window.setInterval(updateGreeting, 60_000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!collegeId) {
      setStarterQuestions([]);
      setStarterQuestionsLoading(false);
      setStarterQuestionsError(false);
      return;
    }

    let cancelled = false;
    setStarterQuestions([]);
    setStarterQuestionsLoading(true);
    setStarterQuestionsError(false);
    void chatService
      .getStarterQuestions(collegeId, currentLang)
      .then((result) => {
        if (cancelled) return;
        if (!result.success || !result.data) {
          setStarterQuestionsError(true);
          return;
        }
        setStarterQuestions(result.data.questions);
      })
      .catch(() => {
        if (!cancelled) setStarterQuestionsError(true);
      })
      .finally(() => {
        if (!cancelled) setStarterQuestionsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [collegeId, currentLang]);

  // Auto-scroll on new messages or loading state change
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isLoading, showInactivityNudge]);

  const noteUserActivity = () => {
    setShowInactivityNudge(false);
    setActivityVersion((version) => version + 1);
  };
  const sendMessage = (text: string) => {
    noteUserActivity();
    if (hasDuplicateUserQuestion(messages, text)) {
      setPendingDuplicateQuestion(text);
      return;
    }
    setPendingDuplicateQuestion(null);
    onSendMessage(text);
  };

  useEffect(() => {
    setPendingDuplicateQuestion(null);
  }, [collegeId, messages]);

  const resendDuplicateQuestion = () => {
    if (!pendingDuplicateQuestion) return;
    const question = pendingDuplicateQuestion;
    setPendingDuplicateQuestion(null);
    noteUserActivity();
    onSendMessage(question);
  };
  const hasAssistantMessage = messages.some((message) => message.sender_role === "assistant");

  useEffect(() => {
    if (!hasAssistantMessage || isLoading || starterQuestions.length === 0) {
      setShowInactivityNudge(false);
      return;
    }

    const timer = window.setTimeout(() => setShowInactivityNudge(true), 180_000);
    return () => window.clearTimeout(timer);
  }, [activityVersion, hasAssistantMessage, isLoading, starterQuestions.length]);

  // Find the last assistant message that has follow-up suggestions
  const lastAssistantIdx = messages.reduceRight(
    (found, msg, idx) =>
      found === -1 && msg.sender_role === "assistant" ? idx : found,
    -1
  );
  const lastAssistantMsg = lastAssistantIdx !== -1 ? messages[lastAssistantIdx] : null;
  const followUpSuggestions =
    lastAssistantMsg?.follow_up_suggestions ?? [];

  return (
    <div className="flex-1 min-w-0 flex flex-col h-full bg-[var(--bg-main)] overflow-hidden">
      {/* Chat Header - only rendered when a college is connected */}
      <ChatHeader
        collegeName={collegeName}
        currentLang={currentLang}
        onLanguageChange={onLanguageChange}
        onClearSession={onClearSession}
        onOpenSupport={onOpenSupport}
        onOpenSwitchCollege={onOpenSwitchCollege}
        onOpenMenu={onOpenMenu}
        desktopCollapsed={desktopCollapsed}
        onToggleDesktopSidebar={onToggleDesktopSidebar}
      />

      {conversationSummary && (
        <details className="mx-auto mt-3 w-[calc(100%-2rem)] max-w-4xl rounded-xl border border-[var(--border-color)] bg-[var(--bg-panel)] px-4 py-3 text-sm text-[var(--text-primary)]">
          <summary className="cursor-pointer font-medium text-[var(--text-primary)]">
            {localizedChat.conversationSummary}
          </summary>
          <p className="mt-2 whitespace-pre-wrap leading-relaxed text-[var(--text-secondary)]">{conversationSummary}</p>
        </details>
      )}

      {/* Messages Scroll View or Centered Welcome Screen */}
      <div className="flex-1 overflow-y-auto px-3 sm:px-4 py-4 sm:py-6 max-w-4xl w-full mx-auto flex flex-col">
        {messages.length === 0 ? (
          <div className="flex-1 flex flex-col items-center justify-center text-center my-auto py-10 px-4">
            {/* Professional Education Illustration: Graduation Cap & Open Book */}
            <div className="relative mb-6 flex items-center justify-center">
              {/* Soft radial backdrop glow */}
              <div className="absolute w-36 h-36 rounded-full bg-gradient-to-tr from-[#6366F1]/20 to-[#8B5CF6]/20 blur-2xl pointer-events-none" />

              <svg
                width="140"
                height="140"
                viewBox="0 0 160 160"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
                className="relative drop-shadow-md"
              >
                <defs>
                  <linearGradient id="capGrad" x1="20" y1="30" x2="140" y2="70" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#818CF8" />
                    <stop offset="100%" stopColor="#6366F1" />
                  </linearGradient>
                  <linearGradient id="bookLeft" x1="24" y1="85" x2="80" y2="135" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#A5B4FC" />
                    <stop offset="100%" stopColor="#6366F1" />
                  </linearGradient>
                  <linearGradient id="bookRight" x1="80" y1="85" x2="136" y2="135" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#818CF8" />
                    <stop offset="100%" stopColor="#4F46E5" />
                  </linearGradient>
                  <linearGradient id="accentGrad" x1="0" y1="0" x2="1" y2="1">
                    <stop offset="0%" stopColor="#C7D2FE" />
                    <stop offset="100%" stopColor="#818CF8" />
                  </linearGradient>
                </defs>

                {/* Subtle decorative sparkle stars */}
                <path d="M28 42L30 36L36 34L30 32L28 26L26 32L20 34L26 36L28 42Z" fill="#818CF8" opacity="0.6" />
                <path d="M136 50L137.5 45L142 43.5L137.5 42L136 37L134.5 42L130 43.5L134.5 45L136 50Z" fill="#A5B4FC" opacity="0.6" />

                {/* Graduation Cap (Mortarboard) */}
                {/* Cap base skull */}
                <path
                  d="M52 54C52 64 64 71 80 71C96 71 108 64 108 54V60C108 70 96 77 80 77C64 77 52 70 52 60V54Z"
                  fill="#4338CA"
                />

                {/* Cap top diamond */}
                <path
                  d="M80 30L134 50L80 70L26 50L80 30Z"
                  fill="url(#capGrad)"
                />

                {/* Cap center button */}
                <ellipse cx="80" cy="50" rx="4.5" ry="3" fill="#EEF2FF" />

                {/* Tassel cord & band */}
                <path
                  d="M80 50C95 52 118 60 120 72"
                  stroke="#C7D2FE"
                  strokeWidth="2.5"
                  strokeLinecap="round"
                />
                {/* Tassel fringe */}
                <path
                  d="M117 72L123 72L124 84L116 84L117 72Z"
                  fill="#EEF2FF"
                />

                {/* Open Book Below Cap */}
                {/* Book back cover / spine shadows */}
                <path
                  d="M26 127C50 120 75 125 80 134C85 125 110 120 134 127V129C110 122 85 127 80 136C75 127 50 122 26 129V127Z"
                  fill="#312E81"
                />

                {/* Left Page (Curved Open) */}
                <path
                  d="M28 92C52 86 74 91 80 100V131C74 123 52 118 28 124V92Z"
                  fill="url(#bookLeft)"
                />
                {/* Right Page (Curved Open) */}
                <path
                  d="M80 100C86 91 108 86 132 92V124C108 118 86 123 80 131V100Z"
                  fill="url(#bookRight)"
                />

                {/* Spine Center Line */}
                <path
                  d="M80 100V131"
                  stroke="#312E81"
                  strokeWidth="2"
                  strokeLinecap="round"
                />

                {/* Text Lines on Left Page */}
                <path d="M38 100C50 97 64 99 70 103" stroke="#EEF2FF" strokeWidth="1.8" strokeLinecap="round" opacity="0.75" />
                <path d="M38 108C50 105 64 107 70 111" stroke="#EEF2FF" strokeWidth="1.8" strokeLinecap="round" opacity="0.75" />
                <path d="M38 116C48 113 58 115 66 118" stroke="#EEF2FF" strokeWidth="1.8" strokeLinecap="round" opacity="0.6" />

                {/* Text Lines on Right Page */}
                <path d="M90 103C96 99 110 97 122 100" stroke="#EEF2FF" strokeWidth="1.8" strokeLinecap="round" opacity="0.75" />
                <path d="M90 111C96 107 110 105 122 108" stroke="#EEF2FF" strokeWidth="1.8" strokeLinecap="round" opacity="0.75" />
                <path d="M94 118C102 115 112 113 122 116" stroke="#EEF2FF" strokeWidth="1.8" strokeLinecap="round" opacity="0.6" />
              </svg>
            </div>

            {/* Exact Required Welcome Heading */}
            {greetingKey && (
              <p className="text-sm font-medium text-[#A5B4FC] mb-2">
                {localizedChat.greetingWithCollege
                  .replace("{greeting}", localizedChat[greetingKey])
                  .replace("{college}", collegeName)}
              </p>
            )}
            <h1 className="text-2xl sm:text-3xl font-bold text-[#F5F5F5] tracking-tight mb-2">
              Which college information do you want?
            </h1>

            {/* Exact Required Welcome Subtitle */}
            <p className="text-sm text-[#A1A1AA] max-w-lg mx-auto leading-relaxed">
              Ask anything about your college, like fees, admission, facilities and more.
            </p>
            {collegeName && collegeId && (
              <div className="mt-6 max-w-2xl">
                <p className="text-xs text-[#A1A1AA] mb-2">{localizedChat.starterQuestionsTitle}</p>
                {starterQuestionsLoading && (
                  <p className="text-xs text-[#A1A1AA]" role="status">
                    {localizedChat.starterQuestionsLoading}
                  </p>
                )}
                {starterQuestionsError && (
                  <p className="text-xs text-red-300" role="alert">
                    {localizedChat.starterQuestionsLoadError}
                  </p>
                )}
                {!starterQuestionsLoading && !starterQuestionsError && starterQuestions.length === 0 && (
                  <p className="text-xs text-[#A1A1AA]" role="status">
                    {localizedChat.starterQuestionsUnavailable}
                  </p>
                )}
                <div className="flex flex-wrap justify-center gap-2">
                  {starterQuestions.map((question) => (
                    <button
                      key={question}
                      type="button"
                      onClick={() => sendMessage(question)}
                      disabled={isLoading}
                      className="rounded-full border border-[#6366F1]/30 bg-[#6366F1]/10 px-3 py-1.5 text-xs text-[#C7D2FE] hover:bg-[#6366F1]/20 disabled:opacity-50 transition"
                    >
                      {question}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="flex-1">
            {(similarConversationCheckLoading ||
              similarConversationCheckError ||
              similarConversationSuggestions.length > 0) && (
              <aside
                className="mb-4 rounded-xl border border-[#6366F1]/25 bg-[#6366F1]/10 p-4"
                aria-live="polite"
                role={similarConversationCheckError ? "alert" : "status"}
              >
                <p className="mb-2 text-sm font-medium text-[#C7D2FE]">
                  {localizedChat.previousTopicsTitle}
                </p>
                {similarConversationCheckLoading && (
                  <p className="text-xs text-[#A1A1AA]">
                    {localizedChat.checkingPreviousTopics}
                  </p>
                )}
                {similarConversationCheckError && (
                  <p className="text-xs text-amber-200">
                    {localizedChat.previousTopicsCheckError}
                  </p>
                )}
                <div className="space-y-2">
                  {similarConversationSuggestions.map((suggestion) => (
                    <div
                      key={suggestion.session_id}
                      className="rounded-lg border border-[#2A2A30] bg-[#111114]/70 p-3"
                    >
                      <p className="mb-2 text-xs text-[#D4D4D8]">
                        {localizedChat.similarPreviousQuestion}: “{suggestion.matched_question}”
                      </p>
                      <button
                        type="button"
                        onClick={() => onOpenSimilarConversation?.(suggestion)}
                        className="text-left text-xs font-medium text-[#A5B4FC] underline decoration-[#6366F1]/50 underline-offset-2 hover:text-white"
                      >
                        {suggestion.session_title}
                        {suggestion.archived_at
                          ? ` · ${localizedChat.archivedConversationLabel}`
                          : ""}
                        {" · "}
                        {localizedChat.openPreviousConversation}
                      </button>
                    </div>
                  ))}
                </div>
              </aside>
            )}
            {messages.map((msg, idx) => (
              <div key={msg.id}>
                <ChatMessage
                  message={msg}
                  onRegenerate={onRegenerateAnswer}
                  lang={currentLang}
                  onConfirmSwitch={onConfirmSwitch}
                  onStayWithCollege={onStayWithCollege}
                  onToggleSaved={canSaveAnswers ? onToggleSavedAnswer : undefined}
                />
                {/* Show follow-up chips after the last assistant message, only when not loading */}
                {!isLoading &&
                  msg.sender_role === "assistant" &&
                  idx === messages.length - 1 &&
                  (msg.follow_up_suggestions ?? []).length > 0 && (
                    <FollowUpSuggestions
                      suggestions={msg.follow_up_suggestions!}
                      onSelect={sendMessage}
                      isLoading={isLoading}
                    />
                  )}
              </div>
            ))}
            {showInactivityNudge && (
              <div
                className="my-4 rounded-xl border border-[#6366F1]/30 bg-[#6366F1]/10 p-4"
                role="status"
              >
                <p className="mb-3 text-sm text-[#C7D2FE]">{localizedChat.inactivityNudge}</p>
                <div className="flex flex-wrap gap-2">
                  {starterQuestions.map((question) => (
                    <button
                      key={question}
                      type="button"
                      onClick={() => sendMessage(question)}
                      disabled={isLoading}
                      className="rounded-full border border-[#6366F1]/30 bg-[#6366F1]/10 px-3 py-1.5 text-xs text-[#C7D2FE] hover:bg-[#6366F1]/20 disabled:opacity-50 transition"
                    >
                      {question}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {isLoading && <TypingIndicator />}
            <div ref={bottomRef} />
          </div>
        )}
      </div>

      {/* Fixed Chat Input Form at Bottom */}
      {pendingDuplicateQuestion && (
        <div className="mx-auto flex w-full max-w-4xl items-center justify-between gap-3 px-4 py-3 text-sm" role="status">
          <span className="text-[#D4D4D8]">{localizedChat.duplicateQuestionPrompt}</span>
          <div className="flex shrink-0 gap-2">
            <button
              type="button"
              onClick={resendDuplicateQuestion}
              disabled={isLoading}
              className="rounded-lg bg-[#6366F1] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#4F46E5] disabled:opacity-50"
            >
              {localizedChat.sendAgain}
            </button>
            <button
              type="button"
              onClick={() => setPendingDuplicateQuestion(null)}
              className="rounded-lg border border-[#2A2A30] px-3 py-1.5 text-xs text-[#D4D4D8] hover:bg-[#1F1F23]"
            >
              {localizedChat.dismissDuplicate}
            </button>
          </div>
        </div>
      )}
      <ChatInput
        onSendMessage={sendMessage}
        onUserActivity={noteUserActivity}
        isLoading={isLoading}
        lang={currentLang}
        placeholder="Ask a question about your college..."
      />
    </div>
  );
}
