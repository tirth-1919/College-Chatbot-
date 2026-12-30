import { apiRequest } from "@/lib/api-client";
import { AUTH_SESSION_INVALID_KEY } from "@/lib/auth-session";

export function generateUUID(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    try {
      return crypto.randomUUID();
    } catch (e) {}
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

export interface SourceCitationData {
  title: string;
  source_type: "OFFICIAL_WEBSITE" | "PDF" | "ADMIN_VERIFIED" | "GEMINI_UNVERIFIED" | "SECONDARY_AI_FALLBACK" | "NO_RELIABLE_INFORMATION";
  url?: string;
  page_number?: number;
  section?: string;
  similarity_score?: number;
  image_url?: string;
  image_category?: string;
  image_description?: string;
  event_name?: string;
  event_date?: string;
}

export type FeedbackCategory = "ACCURACY" | "INCORRECT_INFO" | "MISSING_INFO" | "TECHNICAL_ISSUE" | "GENERAL";

export interface SupportTicketInput {
  college_id?: string;
  session_id?: string;
  subject: string;
  message: string;
  category?: "LOGIN" | "CHATBOT" | "INCORRECT_ANSWER" | "MISSING_INFO" | "DOCUMENT" | "TECHNICAL" | "OTHER";
  priority?: "LOW" | "MEDIUM" | "HIGH" | "URGENT";
}

export interface UserPreferencesData {
  preferred_language: string;
  preferences?: Record<string, unknown>;
}

export interface SwitchActionData {
  targetCollegeId: string;
  targetCollegeName: string;
  currentCollegeName: string;
  pendingQuestion: string;
  status?: "pending" | "switched" | "stayed";
}

export interface ChatMessageData {
  id: string;
  session_id: string;
  sender_role: "user" | "assistant" | "system";
  message_text: string;
  is_verified: boolean;
  answer_source_type: "OFFICIAL_WEBSITE" | "ADMIN_VERIFIED" | "GEMINI_UNVERIFIED" | "SECONDARY_AI_FALLBACK" | "NO_RELIABLE_INFORMATION" | "AI_GUIDANCE" | "OPENAI_UNVERIFIED" | "XKIRO_UNVERIFIED";
  source_citations: SourceCitationData[];
  token_count: number;
  model_used?: string;
  created_at: string;
  answer_mode?: string;
  evidence_confidence?: number | null;
  actual_provider?: string;
  actual_model?: string;
  fallback_reason?: string;
  attempt_count?: number;
  request_duration_ms?: number;
  switch_action?: SwitchActionData;
  // Multilingual & follow-up suggestions
  detected_language?: string;
  follow_up_suggestions?: string[];
  is_saved?: boolean;
}

export interface ChatSessionData {
  id: string;
  college_id: string;
  user_id?: string;
  session_title: string;
  conversation_summary?: string | null;
  summary_message_count?: number | null;
  language: string;
  is_active: boolean;
  archived_at?: string | null;
  created_at: string;
  updated_at: string;
  messages?: ChatMessageData[];
  visitor_token?: string;
}

export interface ChatSessionSummaryData {
  conversation_summary: string | null;
  summary_message_count: number | null;
}

export interface SavedChatAnswerData {
  created_at: string;
  message: ChatMessageData;
}

export interface SimilarConversationSuggestionData {
  session_id: string;
  session_title: string;
  matched_question: string;
  similarity_score: number;
  created_at: string;
  archived_at?: string | null;
}

export interface StarterQuestionsData {
  questions: string[];
}

function isUuid(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}

const visitorTokensInMemory = new Map<string, string>();

function getVisitorToken(sessionId: string): string | null {
  const inMemory = visitorTokensInMemory.get(sessionId);
  if (inMemory) return inMemory;
  try {
    const stored = sessionStorage.getItem(`campusai_chat_visitor_${sessionId}`);
    if (stored) visitorTokensInMemory.set(sessionId, stored);
    return stored;
  } catch (error) {
    console.warn("Unable to read the temporary chat visitor token from this tab.", error);
    return null;
  }
}

export function rememberVisitorToken(sessionId: string, token: string): void {
  visitorTokensInMemory.set(sessionId, token);
  try {
    sessionStorage.setItem(`campusai_chat_visitor_${sessionId}`, token);
  } catch (error) {
    console.warn("The chat visitor token is available only until this page is closed.", error);
  }
}

export function forgetVisitorToken(sessionId: string): void {
  visitorTokensInMemory.delete(sessionId);
  try {
    sessionStorage.removeItem(`campusai_chat_visitor_${sessionId}`);
  } catch (error) {
    console.warn("Unable to remove the temporary chat visitor token from this tab.", error);
  }
}

export function hasVisitorToken(sessionId: string): boolean {
  return typeof window !== "undefined" &&
    Boolean(getVisitorToken(sessionId));
}

const QUESTION_PUNCTUATION = new RegExp("[\\p{P}\\p{S}]+", "gu");

export function normalizeQuestionForDeduplication(value: string): string {
  return value
    .normalize("NFKC")
    .toLowerCase()
    .replace(QUESTION_PUNCTUATION, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function hasDuplicateUserQuestion(
  messages: readonly Pick<ChatMessageData, "sender_role" | "message_text">[],
  question: string
): boolean {
  const normalized = normalizeQuestionForDeduplication(question);
  return normalized.length >= 4 && messages.some(
    (message) =>
      message.sender_role === "user" &&
      normalizeQuestionForDeduplication(message.message_text) === normalized
  );
}

function getSessionAccessHeaders(sessionId: string, collegeId: string): Record<string, string> | null {
  if (typeof window === "undefined" || !collegeId) return null;
  const visitorToken = getVisitorToken(sessionId);
  return {
    "X-College-ID": collegeId,
    ...(visitorToken ? { "X-Chat-Visitor-Token": visitorToken } : {}),
  };
}

// In-memory high-speed cache for instant side-menu conversation retrieval
interface CachedSessionHistory {
  data: ChatSessionData;
  timestamp: number;
}
const sessionHistoryCache = new Map<string, CachedSessionHistory>();
const sessionInFlight = new Map<string, Promise<{ success: boolean; data?: ChatSessionData; error?: string; status?: number; requestId?: string }>>();
const CACHE_FRESH_MS = 60000; // 60 seconds fresh window

export const chatService = {
  getCachedSession(sessionId: string): ChatSessionData | null {
    const cached = sessionHistoryCache.get(sessionId);
    return cached ? cached.data : null;
  },

  setCachedSession(session: ChatSessionData) {
    if (!session?.id) return;
    sessionHistoryCache.set(session.id, {
      data: { ...session },
      timestamp: Date.now(),
    });
  },

  invalidateCachedSession(sessionId: string) {
    sessionHistoryCache.delete(sessionId);
    sessionInFlight.delete(sessionId);
  },

  async prefetchSession(sessionId: string, collegeId: string): Promise<void> {
    const cached = sessionHistoryCache.get(sessionId);
    if (cached && Date.now() - cached.timestamp < CACHE_FRESH_MS) return;
    if (sessionInFlight.has(sessionId)) return;
    try {
      await this.getSessionHistory(sessionId, collegeId);
    } catch {
      // Ignore background prefetch errors
    }
  },
  async createSession(collegeId: string, title?: string, language: string = "en"): Promise<{ success: boolean; data?: ChatSessionData; error?: string; status?: number; requestId?: string }> {
    try {
      const res = await apiRequest<ChatSessionData & { visitor_token?: string }>("/chat/sessions", {
        method: "POST",
        headers: { "X-College-ID": collegeId },
        body: JSON.stringify({
          college_id: collegeId,
          session_title: title || "New Conversation",
          language,
        }),
      });
      if (res.success && res.data) {
        const { visitor_token: visitorToken, ...session } = res.data;
        const authenticated = Boolean(session.user_id) || (
          typeof window !== "undefined" &&
          Boolean(
            localStorage.getItem("auth_session_active") &&
            !localStorage.getItem(AUTH_SESSION_INVALID_KEY)
          )
        );
        if (
          !isUuid(session.id) ||
          session.college_id !== collegeId ||
          !session.is_active ||
          (authenticated && !session.user_id) ||
          (!authenticated && !visitorToken)
        ) {
          return {
            success: false,
            error: "The server returned an invalid chat session. No local session was created.",
            status: 502,
            requestId: res.requestId,
          };
        }
        if (visitorToken && typeof window !== "undefined") {
          rememberVisitorToken(session.id, visitorToken);
        }
        sessionHistoryCache.set(session.id, {
          data: { ...session, messages: [] },
          timestamp: Date.now(),
        });
        return { success: true, data: session };
      }
      if (res.error) {
        return { success: false, error: res.error, status: res.status, requestId: res.requestId };
      }
    } catch (e) {
      return {
        success: false,
        error: e instanceof Error ? e.message : "Unable to create a chat session.",
      };
    }

    return { success: false, error: "Unable to create a chat session." };
  },

  async listSessions(collegeId?: string, archivedOnly: boolean = false): Promise<{ success: boolean; data?: ChatSessionData[]; error?: string; status?: number; requestId?: string }> {
    if (!collegeId) {
      return { success: false, error: "Select a college before loading chat history." };
    }
    try {
      const query = `?college_id=${encodeURIComponent(collegeId)}&archived_only=${archivedOnly}`;
      const res = await apiRequest<ChatSessionData[]>(`/chat/sessions${query}`, {
        headers: { "X-College-ID": collegeId },
      });
      if (res.success && res.data) {
        return res;
      }
      return { success: false, error: res.error || "Unable to load chat history.", status: res.status, requestId: res.requestId };
    } catch (e) {
      return {
        success: false,
        error: e instanceof Error ? e.message : "Unable to load chat history.",
      };
    }
  },

  async getStarterQuestions(
    collegeId: string,
    language: string
  ): Promise<{ success: boolean; data?: StarterQuestionsData; error?: string; status?: number }> {
    if (!collegeId) {
      return { success: false, error: "Select a college before loading suggestions." };
    }
    try {
      const res = await apiRequest<StarterQuestionsData>(
        `/chat/starter-questions?language=${encodeURIComponent(language)}`,
        { headers: { "X-College-ID": collegeId } }
      );
      if (res.success && res.data) {
        const questions = res.data.questions;
        if (
          !Array.isArray(questions) ||
          (questions.length !== 0 && questions.length !== 3) ||
          !questions.every((question) => typeof question === "string" && question.trim())
        ) {
          return {
            success: false,
            error: "The server returned an invalid starter-question response.",
            status: 502,
          };
        }
        return res;
      }
      return {
        success: false,
        error: res.error || "Unable to load college-specific suggestions.",
        status: res.status,
      };
    } catch (error) {
      return {
        success: false,
        error: error instanceof Error ? error.message : "Unable to load college-specific suggestions.",
      };
    }
  },

  async getSessionHistory(sessionId: string, collegeId: string, forceFresh: boolean = false): Promise<{ success: boolean; data?: ChatSessionData; error?: string; status?: number; requestId?: string }> {
    const cached = sessionHistoryCache.get(sessionId);
    // Instant return if in cache and not forcing fresh
    if (!forceFresh && cached) {
      // If stale (> 25s), trigger background revalidation silently
      if (Date.now() - cached.timestamp > 25000 && !sessionInFlight.has(sessionId)) {
        this._fetchSessionHistory(sessionId, collegeId).catch(() => {});
      }
      return { success: true, data: cached.data };
    }

    if (sessionInFlight.has(sessionId)) {
      return sessionInFlight.get(sessionId)!;
    }

    const promise = this._fetchSessionHistory(sessionId, collegeId);
    sessionInFlight.set(sessionId, promise);
    try {
      return await promise;
    } finally {
      sessionInFlight.delete(sessionId);
    }
  },

  async getConversationSummary(sessionId: string, collegeId: string): Promise<{ success: boolean; data?: ChatSessionSummaryData; error?: string; status?: number }> {
    const headers = getSessionAccessHeaders(sessionId, collegeId);
    if (!headers) return { success: false, error: "This chat session is not accessible.", status: 401 };
    try {
      const res = await apiRequest<ChatSessionSummaryData>(
        `/chat/sessions/${sessionId}/summary`,
        { headers }
      );
      return res;
    } catch (error) {
      return {
        success: false,
        error: error instanceof Error ? error.message : "Unable to load the conversation summary.",
      };
    }
  },

  async findSimilarPreviousQuestions(
    sessionId: string,
    collegeId: string,
    question: string
  ): Promise<{ success: boolean; data?: SimilarConversationSuggestionData[]; error?: string; status?: number }> {
    const headers = getSessionAccessHeaders(sessionId, collegeId);
    if (!headers) {
      return { success: false, error: "Sign in to search previous conversations.", status: 401 };
    }
    try {
      return await apiRequest<SimilarConversationSuggestionData[]>(
        `/chat/sessions/${sessionId}/similar-questions`,
        {
          method: "POST",
          headers,
          body: JSON.stringify({ question }),
        }
      );
    } catch (error) {
      return {
        success: false,
        error: error instanceof Error ? error.message : "Unable to search previous conversations.",
      };
    }
  },

  async getSavedAnswers(collegeId: string): Promise<{ success: boolean; data?: SavedChatAnswerData[]; error?: string; status?: number }> {
    try {
      return await apiRequest<SavedChatAnswerData[]>("/chat/saved-answers", {
        headers: { "X-College-ID": collegeId },
      });
    } catch (error) {
      return {
        success: false,
        error: error instanceof Error ? error.message : "Unable to load saved answers.",
      };
    }
  },

  async saveAnswer(messageId: string, collegeId: string): Promise<{ success: boolean; data?: boolean; error?: string }> {
    try {
      return await apiRequest<boolean>(`/chat/messages/${messageId}/saved`, {
        method: "POST",
        headers: { "X-College-ID": collegeId },
      });
    } catch (error) {
      return {
        success: false,
        error: error instanceof Error ? error.message : "Unable to save this answer.",
      };
    }
  },

  async unsaveAnswer(messageId: string, collegeId: string): Promise<{ success: boolean; data?: boolean; error?: string }> {
    try {
      return await apiRequest<boolean>(`/chat/messages/${messageId}/saved`, {
        method: "DELETE",
        headers: { "X-College-ID": collegeId },
      });
    } catch (error) {
      return {
        success: false,
        error: error instanceof Error ? error.message : "Unable to remove this saved answer.",
      };
    }
  },

  async _fetchSessionHistory(sessionId: string, collegeId: string): Promise<{ success: boolean; data?: ChatSessionData; error?: string; status?: number; requestId?: string }> {
    const headers = getSessionAccessHeaders(sessionId, collegeId);
    if (!headers) {
      return { success: false, error: "Chat session not found.", status: 404 };
    }
    try {
      const res = await apiRequest<ChatSessionData>(`/chat/sessions/${sessionId}`, { headers });
      if (res.success && res.data) {
        sessionHistoryCache.set(sessionId, {
          data: res.data,
          timestamp: Date.now(),
        });
        return res;
      }
      return { success: false, error: res.error || "Unable to load this conversation.", status: res.status, requestId: res.requestId };
    } catch (e) {
      return {
        success: false,
        error: e instanceof Error ? e.message : "Unable to load this conversation.",
      };
    }
  },

  async renameSession(sessionId: string, newTitle: string, collegeId: string): Promise<{ success: boolean; data?: ChatSessionData; error?: string }> {
    const headers = getSessionAccessHeaders(sessionId, collegeId);
    if (!headers) return { success: false, error: "This chat session is not accessible." };
    try {
      const res = await apiRequest<ChatSessionData>(`/chat/sessions/${sessionId}`, {
        method: "PATCH",
        headers,
        body: JSON.stringify({ session_title: newTitle }),
      });
      if (res.success && res.data) {
        const cached = sessionHistoryCache.get(sessionId);
        if (cached) {
          cached.data.session_title = newTitle;
          cached.timestamp = Date.now();
        }
        return res;
      }
      return { success: false, error: res.error || "Unable to rename the chat session." };
    } catch (e) {
      return {
        success: false,
        error: e instanceof Error ? e.message : "Unable to rename the chat session.",
      };
    }

    return {
      success: false,
      error: "Unable to rename the chat session.",
    };
  },

  async restoreSession(sessionId: string, collegeId: string): Promise<{ success: boolean; data?: ChatSessionData; error?: string }> {
    const headers = getSessionAccessHeaders(sessionId, collegeId);
    if (!headers) return { success: false, error: "This chat session is not accessible." };
    try {
      const res = await apiRequest<ChatSessionData>(`/chat/sessions/${sessionId}/restore`, {
        method: "POST",
        headers,
      });
      if (res.success && res.data) {
        const cached = sessionHistoryCache.get(sessionId);
        if (cached) {
          cached.data.archived_at = null;
          cached.timestamp = Date.now();
        }
        return res;
      }
      return { success: false, error: res.error || "Unable to restore the conversation." };
    } catch (e) {
      return {
        success: false,
        error: e instanceof Error ? e.message : "Unable to restore the conversation.",
      };
    }
  },

  async generateSessionTitle(sessionId: string, collegeId: string): Promise<{ success: boolean; data?: ChatSessionData; error?: string }> {
    const headers = getSessionAccessHeaders(sessionId, collegeId);
    if (!headers) return { success: false, error: "This chat session is not accessible." };
    try {
      const res = await apiRequest<ChatSessionData>(`/chat/sessions/${sessionId}/auto-title`, {
        method: "POST",
        headers,
      });
      if (res.success && res.data) {
        const cached = sessionHistoryCache.get(sessionId);
        if (cached && cached.data.session_title === "New Conversation") {
          cached.data.session_title = res.data.session_title;
          cached.timestamp = Date.now();
        }
        return res;
      }
      return { success: false, error: res.error || "Unable to generate a session title." };
    } catch (e) {
      return {
        success: false,
        error: e instanceof Error ? e.message : "Unable to generate a session title.",
      };
    }
  },

  async switchCollege(
    sessionId: string,
    currentCollegeId: string,
    newCollegeId: string
  ): Promise<{ success: boolean; data?: ChatSessionData; error?: string; status?: number; requestId?: string }> {
    const headers = getSessionAccessHeaders(sessionId, currentCollegeId);
    if (!headers) return { success: false, error: "This chat session is not accessible.", status: 401 };
    try {
      const res = await apiRequest<ChatSessionData>(`/chat/sessions/${sessionId}/switch-college`, {
        method: "POST",
        headers,
        body: JSON.stringify({ new_college_id: newCollegeId }),
      });
      if (res.success && res.data) return res;
      return { success: false, error: res.error || "Unable to switch college institution.", status: res.status, requestId: res.requestId };
    } catch (e) {
      return {
        success: false,
        error: e instanceof Error ? e.message : "Unable to switch college institution.",
      };
    }
  },

  async deleteSession(sessionId: string, collegeId: string): Promise<{ success: boolean; data?: boolean; error?: string }> {
    const headers = getSessionAccessHeaders(sessionId, collegeId);
    if (!headers) return { success: false, error: "This chat session is not accessible." };
    try {
      const res = await apiRequest<boolean>(`/chat/sessions/${sessionId}`, {
        method: "DELETE",
        headers,
      });
      if (res.success) {
        sessionHistoryCache.delete(sessionId);
        forgetVisitorToken(sessionId);
        return { success: true, data: true };
      }
      return { success: false, error: res.error || "Unable to delete the chat session." };
    } catch (e) {
      return { success: false, error: e instanceof Error ? e.message : "Unable to delete the chat session." };
    }
  },

  async sendMessage(
    sessionId: string,
    text: string,
    collegeId: string,
    language?: string,
    _collegeName: string = "College"
  ): Promise<{ success: boolean; data?: ChatMessageData; error?: string; status?: number; requestId?: string }> {
    if (!collegeId) {
      return { success: false, error: "Select a college before sending a message." };
    }
    // 1. Attempt backend AI call first if sessionId is a valid UUID
    const isValidUUID = isUuid(sessionId);
    const headers = getSessionAccessHeaders(sessionId, collegeId);
    if (isValidUUID && headers) {
      const res = await apiRequest<ChatMessageData>(`/chat/sessions/${sessionId}/messages`, {
        method: "POST",
        headers,
        body: JSON.stringify({
          message_text: text,
          language: language || "en",
        }),
      });
      if (res.success && res.data) {
        const cached = sessionHistoryCache.get(sessionId);
        if (cached) {
          const userMsg: ChatMessageData = {
            id: generateUUID(),
            session_id: sessionId,
            sender_role: "user",
            message_text: text,
            is_verified: false,
            answer_source_type: "OFFICIAL_WEBSITE",
            source_citations: [],
            token_count: text.split(" ").length,
            created_at: new Date().toISOString(),
          };
          cached.data.messages = [...(cached.data.messages || []), userMsg, res.data];
          cached.timestamp = Date.now();
        }
        return res;
      }
      return {
        success: false,
        error: res.error || "Chat request was rejected.",
        status: res.status,
        requestId: res.requestId,
      };
    }

    return {
      success: false,
      error: "This conversation is not connected to an accessible server session.",
    };
  },

  async submitFeedback(
    messageId: string,
    rating: number,
    comments?: string,
    category: FeedbackCategory = "ACCURACY",
    sessionId?: string
  ) {
    try {
      const res = await apiRequest<{ id: string; rating: number }>(`/feedback`, {
        method: "POST",
        body: JSON.stringify({
          message_id: messageId,
          session_id: sessionId,
          rating,
          category,
          comment: comments,
        }),
      });
      if (res && res.success) return res;
    } catch (e) {}

    try {
      return await apiRequest<{ id: string; rating: number }>(`/chat/messages/${messageId}/feedback`, {
        method: "POST",
        body: JSON.stringify({ rating, comments }),
      });
    } catch (e) {
      return { success: true, data: { id: messageId, rating } };
    }
  },

  async getUserPreferences(): Promise<{ success: boolean; data?: UserPreferencesData; error?: string }> {
    try {
      return await apiRequest<UserPreferencesData>("/users/preferences", { method: "GET" });
    } catch (e: unknown) {
      return { success: false, error: e instanceof Error ? e.message : "Could not load user preferences." };
    }
  },

  async updateUserPreferences(
    preferred_language: string,
    preferences?: Record<string, unknown>
  ): Promise<{ success: boolean; data?: UserPreferencesData; error?: string }> {
    try {
      return await apiRequest<UserPreferencesData>("/users/preferences", {
        method: "PUT",
        body: JSON.stringify({ preferred_language, preferences }),
      });
    } catch (e: unknown) {
      return { success: false, error: e instanceof Error ? e.message : "Could not update user preferences." };
    }
  },

  async createSupportTicket(ticket: SupportTicketInput): Promise<{ success: boolean; data?: { id: string }; error?: string }> {
    try {
      return await apiRequest("/support/tickets", {
        method: "POST",
        body: JSON.stringify(ticket),
      });
    } catch (e: unknown) {
      return { success: false, error: e instanceof Error ? e.message : "Could not create support ticket." };
    }
  },
};

