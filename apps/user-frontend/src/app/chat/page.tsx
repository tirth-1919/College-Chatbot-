"use client";

import { useEffect, useState, useCallback, useRef } from "react";
import { useRouter } from "next/navigation";
import {
  chatService,
  ChatSessionData,
  ChatMessageData,
  SimilarConversationSuggestionData,
  generateUUID,
  forgetVisitorToken,
  hasVisitorToken,
  rememberVisitorToken,
} from "@/services/chat-service";
import { collegeService } from "@/services/college-service";
import { College } from "@/types/college";
import { AUTH_SESSION_INVALID_KEY } from "@/lib/auth-session";
import { getUnmatchedCollegeReply } from "@/lib/college-chat-guidance";
import { useAuth } from "@/hooks/use-auth";
import { ChatSidebar } from "@/components/chat/ChatSidebar";
import { ChatWindow } from "@/components/chat/ChatWindow";
import { SupportModal } from "@/components/chat/SupportModal";
import { SwitchCollegeModal } from "@/components/chat/SwitchCollegeModal";
import { SavedAnswersPanel } from "@/components/chat/SavedAnswersPanel";
import { useTranslation, SupportedLanguage } from "@/hooks/use-translation";

const STORAGE_PREFIX = "campusai_chat_sessions_";
const ACTIVE_SESSION_PREFIX = "campusai_chat_active_session_";
const sessionIdsInMemory = new Map<string, string[]>();
const activeSessionIdsInMemory = new Map<string, string>();

function readRememberedSessionIds(collegeId: string): string[] {
  const key = `${STORAGE_PREFIX}${collegeId}`;
  const inMemory = sessionIdsInMemory.get(collegeId);
  if (inMemory) return [...inMemory];

  let storedIds: string | null = null;
  try {
    storedIds = sessionStorage.getItem(key);
  } catch (error) {
    console.warn("Unable to read the temporary chat session index for this tab.", error);
  }
  if (storedIds !== null) {
    try {
      localStorage.removeItem(key);
    } catch (error) {
      console.warn("Unable to remove the legacy chat history cache.", error);
    }
    try {
      const parsed: unknown = JSON.parse(storedIds);
      const ids = Array.isArray(parsed)
        ? Array.from(new Set(parsed.filter((id): id is string => typeof id === "string")))
        : [];
      sessionIdsInMemory.set(collegeId, ids);
      return [...ids];
    } catch (error) {
      console.warn("Unable to parse the temporary chat session index for this tab.", error);
      return [...(sessionIdsInMemory.get(collegeId) || [])];
    }
  }

  let legacy: string | null = null;
  try {
    legacy = localStorage.getItem(key);
  } catch (error) {
    console.warn("Unable to read the legacy chat history cache.", error);
    return [...(sessionIdsInMemory.get(collegeId) || [])];
  }
  if (!legacy) return [];

  let ids: string[] = [];
  try {
    const parsed: unknown = JSON.parse(legacy);
    ids = Array.isArray(parsed)
      ? Array.from(new Set(parsed.flatMap((session) =>
          session && typeof session.id === "string" ? [session.id] : []
        )))
      : [];
  } catch (error) {
    console.warn("Unable to migrate the legacy chat history cache.", error);
  }
  try {
    sessionStorage.setItem(key, JSON.stringify(ids));
  } catch (error) {
    console.warn("Unable to remember chat session IDs for this tab.", error);
  }
  try {
    localStorage.removeItem(key);
  } catch (error) {
    console.warn("Unable to remove the legacy chat history cache.", error);
  }
  sessionIdsInMemory.set(collegeId, ids);
  return [...ids];
}

function rememberSessionIds(collegeId: string, sessionIds: string[]): void {
  const ids = Array.from(new Set(sessionIds));
  sessionIdsInMemory.set(collegeId, ids);
  try {
    sessionStorage.setItem(
      `${STORAGE_PREFIX}${collegeId}`,
      JSON.stringify(ids)
    );
  } catch (error) {
    console.warn("Unable to remember chat session IDs for this tab.", error);
  }
}

function forgetSessionId(collegeId: string, sessionId: string): void {
  rememberSessionIds(
    collegeId,
    readRememberedSessionIds(collegeId).filter((rememberedId) => rememberedId !== sessionId)
  );
}

function readActiveSessionId(collegeId: string): string | null {
  const key = `${ACTIVE_SESSION_PREFIX}${collegeId}`;
  const inMemory = activeSessionIdsInMemory.get(collegeId);
  if (inMemory) return inMemory;

  let current: string | null = null;
  try {
    current = sessionStorage.getItem(key);
  } catch (error) {
    console.warn("Unable to read the temporary active chat selection for this tab.", error);
  }
  if (current !== null) {
    try {
      localStorage.removeItem(key);
    } catch (error) {
      console.warn("Unable to remove the legacy active chat selection.", error);
    }
    if (current) activeSessionIdsInMemory.set(collegeId, current);
    return current || null;
  }

  let legacy: string | null = null;
  try {
    legacy = localStorage.getItem(key);
  } catch (error) {
    console.warn("Unable to read the legacy active chat selection.", error);
    return activeSessionIdsInMemory.get(collegeId) || null;
  }
  if (!legacy) return null;

  try {
    sessionStorage.setItem(key, legacy);
  } catch (error) {
    console.warn("Unable to remember the active chat session for this tab.", error);
  }
  try {
    localStorage.removeItem(key);
  } catch (error) {
    console.warn("Unable to remove the legacy active chat selection.", error);
  }
  activeSessionIdsInMemory.set(collegeId, legacy);
  return legacy;
}

function cleanToken(str: string): string {
  return str.toLowerCase().replace(/['".,\/#!$%\^&\*;:{}=\-_`~()]/g, " ").replace(/\s+/g, " ").trim();
}

function detectCollegeInText(prompt: string, colleges: College[]): College | null {
  const norm = cleanToken(prompt);
  const words = norm.split(" ").filter(Boolean);

  for (const college of colleges) {
    const colNorm = cleanToken(college.name);
    // 1. Direct substring match of full college name
    if (norm.includes(colNorm)) {
      return college;
    }

    // 2. Acronym matching: initials of college name (e.g. "ait", "rcti")
    const initials = colNorm.split(" ").map((w) => w[0]).join("");
    if (words.includes(initials)) {
      return college;
    }

    // 3. Slug matching (e.g. "ait", "rcti")
    if (college.slug && words.includes(college.slug.toLowerCase())) {
      return college;
    }

    // 4. Common known aliases
    if (colNorm.includes("ahmedabad institute") && (words.includes("ait") || norm.includes("ahmedabad institute"))) {
      return college;
    }
    if (
      (colNorm.includes("rc technical") || colNorm.includes("r c technical")) &&
      (words.includes("rcti") || norm.includes("rc technical") || norm.includes("r c technical"))
    ) {
      return college;
    }
  }
  return null;
}

function isPureCollegeSelection(prompt: string, college: College): boolean {
  const norm = cleanToken(prompt);
  const colNorm = cleanToken(college.name);
  const initials = colNorm.split(" ").map((w) => w[0]).join("");
  const ignoredTokens = new Set([
    "hi", "hello", "hey", "connect", "select", "switch", "to", "info", "information",
    "about", "please", "college", "institute", "campus", "start", "with"
  ]);

  const tokens = norm.split(" ").filter((w) => {
    if (colNorm.includes(w)) return false;
    if (w === initials) return false;
    if (college.slug && w === college.slug.toLowerCase()) return false;
    if (ignoredTokens.has(w)) return false;
    return true;
  });

  return tokens.length === 0;
}

function hasAuthenticatedUser(): boolean {
  return typeof window !== "undefined" && Boolean(
    localStorage.getItem("auth_session_active") && !localStorage.getItem(AUTH_SESSION_INVALID_KEY)
  );
}

export default function ChatPage() {
  const router = useRouter();
  const { user } = useAuth();
  const { lang, changeLanguage } = useTranslation();

  const [colleges, setColleges] = useState<College[]>([]);
  const [collegeId, setCollegeId] = useState<string>("");
  const [collegeName, setCollegeName] = useState<string>("");
  const [collegeContextReady, setCollegeContextReady] = useState(false);
  const [sessions, setSessions] = useState<ChatSessionData[]>([]);
  const [historySessions, setHistorySessions] = useState<ChatSessionData[]>([]);
  const [archivedSessions, setArchivedSessions] = useState<ChatSessionData[]>([]);
  const [showingArchivedSessions, setShowingArchivedSessions] = useState(false);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessageData[]>([]);
  const [conversationSummary, setConversationSummary] = useState<string | null>(null);
  const [summaryMessageCount, setSummaryMessageCount] = useState(0);
  const [isLoading, setIsLoading] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [isSupportOpen, setIsSupportOpen] = useState(false);
  const [isSwitchCollegeOpen, setIsSwitchCollegeOpen] = useState(false);
  const [isSavedAnswersOpen, setIsSavedAnswersOpen] = useState(false);
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const [isDesktopSidebarCollapsed, setIsDesktopSidebarCollapsed] = useState(false);
  const [isCreatingSession, setIsCreatingSession] = useState(false);
  const [lastFailedQuestion, setLastFailedQuestion] = useState<string | null>(null);
  const isCreatingSessionRef = useRef(false);
  const [similarTopicLookup, setSimilarTopicLookup] = useState<{
    sessionId: string;
    userId: string;
    loading: boolean;
    error: boolean;
    suggestions: SimilarConversationSuggestionData[];
  } | null>(null);

  const activeSessionRef = useRef<string | null>(null);
  activeSessionRef.current = activeSessionId;
  const similarTopicRequestRef = useRef(0);

  const messagesRef = useRef<ChatMessageData[]>([]);
  messagesRef.current = messages;

  useEffect(() => {
    document.body.style.overflow = isMobileMenuOpen ? "hidden" : "";
    return () => {
      document.body.style.overflow = "";
    };
  }, [isMobileMenuOpen]);

  useEffect(() => {
    setConversationSummary(null);
    setSummaryMessageCount(0);
  }, [activeSessionId]);

  const collegeIdRef = useRef("");
  collegeIdRef.current = collegeId;

  const collegesRef = useRef<College[]>([]);
  collegesRef.current = colleges;

  const authenticatedUserIdRef = useRef<string | null>(null);
  authenticatedUserIdRef.current = user?.id || null;
  const visibleHistorySessions = showingArchivedSessions && user
    ? archivedSessions
    : historySessions;
  const historyLoadSessionRef = useRef<string | null>(null);
  const loadingCollegeIdsRef = useRef(new Set<string>());
  const initialLoadedRef = useRef(false);

  useEffect(() => {
    try {
      for (const key of Object.keys(localStorage)) {
        if (key.startsWith(STORAGE_PREFIX)) {
          readRememberedSessionIds(key.slice(STORAGE_PREFIX.length));
        } else if (key.startsWith(ACTIVE_SESSION_PREFIX)) {
          readActiveSessionId(key.slice(ACTIVE_SESSION_PREFIX.length));
        }
      }
    } catch (error) {
      console.warn("Unable to migrate legacy chat history indexes from browser storage.", error);
    }
  }, []);

  useEffect(() => {
    setArchivedSessions([]);
    setShowingArchivedSessions(false);
  }, [user?.id]);

  const mergeHistorySessions = useCallback((incoming: ChatSessionData[]) => {
    if (!incoming.length) return;
    setHistorySessions((previous) => {
      const merged = new Map(previous.map((session) => [session.id, session]));
      incoming.forEach((session) => merged.set(session.id, { ...merged.get(session.id), ...session }));
      return Array.from(merged.values()).sort((a, b) =>
        (b.updated_at || b.created_at || "").localeCompare(a.updated_at || a.created_at || "")
      );
    });
  }, []);

  const findSimilarPreviousQuestions = useCallback((
    sessionId: string,
    requestedCollegeId: string,
    question: string
  ) => {
    const requestId = ++similarTopicRequestRef.current;
    if (!user || user.role !== "STUDENT") {
      setSimilarTopicLookup(null);
      return;
    }

    const requestedUserId = user.id;
    setSimilarTopicLookup({
      sessionId,
      userId: requestedUserId,
      loading: true,
      error: false,
      suggestions: [],
    });
    void chatService
      .findSimilarPreviousQuestions(sessionId, requestedCollegeId, question)
      .then((result) => {
        if (
          requestId !== similarTopicRequestRef.current ||
          authenticatedUserIdRef.current !== requestedUserId
        ) return;
        setSimilarTopicLookup({
          sessionId,
          userId: requestedUserId,
          loading: false,
          error: !result.success || !Array.isArray(result.data),
          suggestions: result.data || [],
        });
      });
  }, [user]);

  // Fetch registered colleges directory on mount
  useEffect(() => {
    let cancelled = false;
    collegeService.getColleges().then((res) => {
      if (cancelled) return;
      if (res.success && res.data) {
        setColleges(res.data);
      } else {
        setChatError(withRequestId(
          res.error || "Unable to load the approved college directory.",
          res.requestId
        ));
      }
    }).catch((error) => {
      if (!cancelled) {
        setChatError(error instanceof Error ? error.message : "Unable to load the approved college directory.");
      }
    });
    return () => { cancelled = true; };
  }, []);

  // Chat content is always fetched from the server. Anonymous session IDs are
  // only a tab-scoped index; the backend validates each visitor capability.
  useEffect(() => {
    let cancelled = false;
    const loadAllHistories = async () => {
      if (!colleges.length) {
        setHistorySessions([]);
        return;
      }

      if (hasAuthenticatedUser()) {
        try {
          const results = await Promise.all(colleges.map((college) => chatService.listSessions(college.id)));
          if (!cancelled) {
            const failed = results.find((result) => !result.success);
            if (failed) {
              setChatError(withRequestId(
                failed.error || "Unable to load chat history from the server.",
                failed.requestId
              ));
            }
            const all = results.flatMap((result) => result.success ? (result.data || []) : []);
            const unique = new Map(all.map((session) => [session.id, session]));
            setHistorySessions(Array.from(unique.values()).sort((a, b) =>
              (b.updated_at || b.created_at || "").localeCompare(a.updated_at || a.created_at || "")
            ));
          }
        } catch (error) {
          if (!cancelled) {
            setChatError(error instanceof Error ? error.message : "Unable to load chat history from the server.");
          }
        }
        return;
      }

      const sessionRequests = colleges.flatMap((college) =>
        readRememberedSessionIds(college.id)
          .filter(hasVisitorToken)
          .map((sessionId) => ({
            collegeId: college.id,
            request: chatService.getSessionHistory(sessionId, college.id, true),
          }))
      );
      const results = await Promise.all(sessionRequests.map(async ({ collegeId, request }) => ({
        collegeId,
        result: await request,
      })));
      if (!cancelled) {
        const validSessions = results.flatMap(({ collegeId, result }) =>
          result.success && result.data?.college_id === collegeId
            ? [result.data]
            : []
        );
        const unique = new Map(validSessions.map((session) => [session.id, session]));
        setHistorySessions(Array.from(unique.values()).sort((a, b) =>
          (b.updated_at || b.created_at || "").localeCompare(a.updated_at || a.created_at || "")
        ));
        const failed = results.find(({ result }) =>
          !result.success && result.status !== 404
        );
        if (failed) {
          setChatError(withRequestId(
            failed.result.error || "Unable to load anonymous chat history from the server.",
            failed.result.requestId
          ));
        }
      }
    };
    void loadAllHistories();
    return () => { cancelled = true; };
  }, [colleges, user?.id]);

  // Redirect expired sessions
  useEffect(() => {
    const redirectToLogin = () => {
      const destination = `${window.location.pathname}${window.location.search}`;
      router.replace(`/login?session_expired=1&redirect=${encodeURIComponent(destination)}`);
    };

    window.addEventListener("auth-session-invalid", redirectToLogin);
    if (localStorage.getItem(AUTH_SESSION_INVALID_KEY)) {
      redirectToLogin();
    }

    return () => window.removeEventListener("auth-session-invalid", redirectToLogin);
  }, [router]);

  // Session persistence helpers
  const persistSessions = (cId: string, updatedSessions: ChatSessionData[]) => {
    if (!cId) return;
    const visitorOwnedIds = readRememberedSessionIds(cId).filter(hasVisitorToken);
    rememberSessionIds(cId, [
      ...visitorOwnedIds,
      ...updatedSessions.map((session) => session.id),
    ]);
  };

  const requestSessionTitle = (sessionId: string, cId: string) => {
    void chatService.generateSessionTitle(sessionId, cId).then((result) => {
      if (!result.success || !result.data) return;
      const savedSession = result.data;
      const title = savedSession.session_title;
      setSessions((previous) => {
        const found = previous.some((session) => session.id === sessionId);
        const updated = found
          ? previous.map((session) =>
              session.id === sessionId && session.session_title === "New Conversation"
                ? { ...session, session_title: title }
                : session
            )
          : [{ ...savedSession, messages: savedSession.messages || [] }, ...previous];
        persistSessions(cId, updated);
        return updated;
      });
      setHistorySessions((previous) => {
        const found = previous.some((session) => session.id === sessionId);
        return found
          ? previous.map((session) =>
              session.id === sessionId && session.session_title === "New Conversation"
                ? { ...session, session_title: title }
                : session
            )
          : [savedSession, ...previous];
      });
    });
  };

  const persistActiveSession = (cId: string, sessionId: string | null) => {
    if (!cId) return;
    if (sessionId) activeSessionIdsInMemory.set(cId, sessionId);
    else activeSessionIdsInMemory.delete(cId);
    try {
      const key = `${ACTIVE_SESSION_PREFIX}${cId}`;
      if (sessionId) sessionStorage.setItem(key, sessionId);
      else sessionStorage.removeItem(key);
    } catch (error) {
      console.warn("Unable to remember the active chat session for this tab.", error);
    }
  };

  const markSessionUnavailable = (cId: string, sessionId: string) => {
    if (!cId) return;
    forgetSessionId(cId, sessionId);
    forgetVisitorToken(sessionId);
  };

  const withRequestId = (message: string, requestId?: string) =>
    requestId ? `${message} (Request ID: ${requestId})` : message;

  // Sync saved user preferences (multilingual support)
  useEffect(() => {
    chatService.getUserPreferences().then((res) => {
      if (res.success && res.data?.preferred_language) {
        const prefLang = res.data.preferred_language as SupportedLanguage;
        if (["en", "hi", "gu", "hinglish"].includes(prefLang) && prefLang !== lang) {
          changeLanguage(prefLang);
        }
      }
    });
  }, [changeLanguage, lang]);

  const handleLanguageChange = (newLang: SupportedLanguage) => {
    changeLanguage(newLang);
    chatService.updateUserPreferences(newLang);
  };

  // Check saved college on mount (without forcing default or showing warning banner)
  useEffect(() => {
    const applySelectedCollege = () => {
      const savedId = localStorage.getItem("selected_college_id") || "";
      const savedName = localStorage.getItem("selected_college_name") || "";
      if (savedId && savedName) {
        setCollegeId(savedId);
        setCollegeName(savedName);
      }
      setCollegeContextReady(true);
    };

    applySelectedCollege();
    window.addEventListener("selected-college-change", applySelectedCollege);
    window.addEventListener("storage", applySelectedCollege);
    return () => {
      window.removeEventListener("selected-college-change", applySelectedCollege);
      window.removeEventListener("storage", applySelectedCollege);
    };
  }, []);

  // Fetch Sessions for Active College
  const loadSessions = useCallback(async (cId: string) => {
    if (!cId) return;
    if (loadingCollegeIdsRef.current.has(cId)) return;
    loadingCollegeIdsRef.current.add(cId);

    try {
      const authenticated = hasAuthenticatedUser();
      const rememberedSessionIds = authenticated ? [] : readRememberedSessionIds(cId);
      if (!authenticated && rememberedSessionIds.length > 0) {
        const preferredId = readActiveSessionId(cId);
        const candidates = [...rememberedSessionIds].sort((a, b) =>
          a === preferredId ? -1 : b === preferredId ? 1 : 0
        );
        const verified: ChatSessionData[] = [];
        for (const sessionId of candidates) {
          if (!hasVisitorToken(sessionId)) {
            markSessionUnavailable(cId, sessionId);
            continue;
          }
          const history = await chatService.getSessionHistory(sessionId, cId, true);
          if (collegeIdRef.current !== cId) return;
          if (history.success && history.data?.id === sessionId && history.data.college_id === cId) {
            verified.push({ ...history.data, messages: history.data.messages || [] });
            continue;
          }
          if (history.status === 403 || history.status === 404) {
            markSessionUnavailable(cId, sessionId);
            continue;
          }
          setChatError(history.error || "Unable to load anonymous chat history from the server.");
          return;
        }
        if (verified.length > 0) {
          const active = verified.find((session) => session.id === preferredId) || verified[0];
          setSessions(verified);
          mergeHistorySessions(verified);
          historyLoadSessionRef.current = active.id;
          setActiveSessionId(active.id);
          persistActiveSession(cId, active.id);
          // Only auto-load messages into screen on initial page mount
          if (!initialLoadedRef.current) {
            initialLoadedRef.current = true;
            if (messagesRef.current.length === 0) {
              setMessages(active.messages || []);
            }
          }
          persistSessions(cId, verified);
          return;
        }
      }

      if (authenticated) {
        const res = await chatService.listSessions(cId);
        if (collegeIdRef.current !== cId) return;
        if (res.success && res.data && res.data.length > 0) {
          const preferredId = readActiveSessionId(cId);
          const active = res.data.find((session) => session.id === preferredId) || res.data[0];
          setSessions(res.data);
          mergeHistorySessions(res.data);
          setActiveSessionId(active.id);
          persistActiveSession(cId, active.id);

          // Only auto-load messages into screen on initial page mount
          if (!initialLoadedRef.current) {
            initialLoadedRef.current = true;
            if (messagesRef.current.length === 0) {
              historyLoadSessionRef.current = active.id;
              const history = await chatService.getSessionHistory(active.id, cId);
              if (collegeIdRef.current === cId && history.success && history.data?.messages) {
                setMessages(history.data.messages);
              }
            }
          }
          persistSessions(cId, res.data);
        }
      }
    } finally {
      loadingCollegeIdsRef.current.delete(cId);
    }
  }, [mergeHistorySessions]);

  // Handle active college changes — always keep chat history on screen
  const prevCollegeIdRef = useRef<string>("");

  useEffect(() => {
    if (!collegeContextReady || !collegeId) return;

    if (prevCollegeIdRef.current && prevCollegeIdRef.current !== collegeId) {
      loadingCollegeIdsRef.current.delete(collegeId);
      historyLoadSessionRef.current = null;
      // Do NOT wipe messages here — always keep visible chat history on screen
    }

    prevCollegeIdRef.current = collegeId;
    loadSessions(collegeId);
  }, [collegeContextReady, collegeId, loadSessions]);

  // Load Message History when activeSessionId changes
  useEffect(() => {
    if (!activeSessionId || !collegeId) return;

    const currentSession = sessions.find((s) => s.id === activeSessionId);
    if (currentSession && currentSession.college_id !== collegeId) {
      return;
    }

    if (historyLoadSessionRef.current === activeSessionId) return;
    historyLoadSessionRef.current = activeSessionId;
    const requestedCollegeId = collegeId;

    chatService.getSessionHistory(activeSessionId, requestedCollegeId).then((res) => {
      if (collegeIdRef.current !== requestedCollegeId || activeSessionRef.current !== activeSessionId) return;
      if (res.success && res.data?.id === activeSessionId && res.data.college_id === requestedCollegeId) {
        const sessionData = res.data;
        const msgs = sessionData.messages || [];
        setMessages(msgs);
        setConversationSummary(sessionData.conversation_summary || null);
        setSummaryMessageCount(sessionData.summary_message_count || 0);
        setHistorySessions((prev) =>
          prev.map((s) => (s.id === activeSessionId ? {
            ...s,
            messages: msgs,
            conversation_summary: sessionData.conversation_summary,
            summary_message_count: sessionData.summary_message_count || 0,
          } : s))
        );
        return;
      }
      if (res.status === 403 || res.status === 404) {
        markSessionUnavailable(requestedCollegeId, activeSessionId);
        const remaining = sessions.filter((session) => session.id !== activeSessionId);
        setSessions(remaining);
        persistSessions(requestedCollegeId, remaining);
        setActiveSessionId(null);
        persistActiveSession(requestedCollegeId, null);
        setMessages([]);
      } else {
        historyLoadSessionRef.current = null;
      }
    });
  }, [activeSessionId, sessions, collegeId]);

  useEffect(() => {
    const expectedSummaryCount =
      Math.floor(messages.filter((message) => message.sender_role === "assistant").length / 10) * 10;
    if (!activeSessionId || !collegeId || expectedSummaryCount <= summaryMessageCount) return;

    let cancelled = false;
    let attempts = 0;
    let timer: number | undefined;
    const refreshSummary = async () => {
      const result = await chatService.getConversationSummary(activeSessionId, collegeId);
      if (cancelled) return;
      if (result.success && result.data) {
        const receivedSummaryCount = result.data.summary_message_count || 0;
        setConversationSummary(result.data.conversation_summary);
        setSummaryMessageCount(receivedSummaryCount);
        setHistorySessions((previous) =>
          previous.map((item) => item.id === activeSessionId ? {
            ...item,
            conversation_summary: result.data!.conversation_summary,
            summary_message_count: receivedSummaryCount,
          } : item)
        );
        if (receivedSummaryCount >= expectedSummaryCount) return;
      }
      attempts += 1;
      if (attempts < 12 && !cancelled) {
        timer = window.setTimeout(refreshSummary, 5_000);
      }
    };

    timer = window.setTimeout(refreshSummary, 5_000);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [activeSessionId, collegeId, messages, summaryMessageCount]);

  // Pre-warm top recent sessions in background so side menu clicks render instantly
  useEffect(() => {
    if (!historySessions.length) return;
    const recent = historySessions.slice(0, 4);
    const timer = setTimeout(() => {
      recent.forEach((s) => {
        if (s.college_id && s.id !== activeSessionId) {
          void chatService.prefetchSession(s.id, s.college_id);
        }
      });
    }, 400);
    return () => clearTimeout(timer);
  }, [historySessions, activeSessionId]);

  // Connect current conversation to a target college
  const connectToCollege = async (targetCollege: College) => {
    setChatError(null);
    setCollegeId(targetCollege.id);
    setCollegeName(targetCollege.name);
    localStorage.setItem("selected_college_id", targetCollege.id);
    localStorage.setItem("selected_college_name", targetCollege.name);
    window.dispatchEvent(new Event("selected-college-change"));

    const created = await chatService.createSession(targetCollege.id, "New Conversation", lang);
    if (!created.success || !created.data) {
      setChatError(withRequestId(created.error || "Unable to start conversation session.", created.requestId));
      return null;
    }

    const newSession: ChatSessionData = { ...created.data, messages: [] };
    const cachedTargetSessions = historySessions.filter(
      (session) => session.college_id === targetCollege.id
    );
    const updatedSessions = [newSession, ...cachedTargetSessions.filter((s) => s.id !== newSession.id)];
    setSessions(updatedSessions);
    mergeHistorySessions(updatedSessions);
    setActiveSessionId(newSession.id);
    persistActiveSession(targetCollege.id, newSession.id);
    persistSessions(targetCollege.id, updatedSessions);

    return newSession.id;
  };

  // Main Send Message Handler with Automatic College Detection and Switching
  const handleSendMessage = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    setChatError(null);

    // Case 1: No college is currently connected
    if (!collegeId) {
      const detectedCollege = detectCollegeInText(trimmed, colleges);

      // Append user's question first
      const userMsgId = generateUUID();
      const userMsg: ChatMessageData = {
        id: userMsgId,
        session_id: activeSessionRef.current || "pending",
        sender_role: "user",
        message_text: trimmed,
        is_verified: false,
        answer_source_type: "OFFICIAL_WEBSITE",
        source_citations: [],
        token_count: trimmed.split(" ").length,
        created_at: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, userMsg]);

      // If college name was detected in user's query:
      if (detectedCollege) {
        setIsLoading(true);
        const newSessionId = await connectToCollege(detectedCollege);
        if (!newSessionId) {
          setIsLoading(false);
          return;
        }

        userMsg.session_id = newSessionId;

        // If user typed only the college name / greeting:
        if (isPureCollegeSelection(trimmed, detectedCollege)) {
          setIsLoading(false);
          const welcomeMsg: ChatMessageData = {
            id: generateUUID(),
            session_id: newSessionId,
            sender_role: "assistant",
            message_text: `Connected to **${detectedCollege.name}**. Ask anything about your college, like fees, admission, facilities and more.`,
            is_verified: true,
            answer_source_type: "ADMIN_VERIFIED",
            source_citations: [],
            token_count: 24,
            created_at: new Date().toISOString(),
          };
          const allMsgs = [userMsg, welcomeMsg];
          setMessages(allMsgs);
          const refreshed = sessions.map((s) =>
            s.id === newSessionId ? { ...s, messages: allMsgs } : s
          );
          setSessions(refreshed);
          mergeHistorySessions(refreshed);
          persistSessions(detectedCollege.id, refreshed);
          requestSessionTitle(newSessionId, detectedCollege.id);
          return;
        }

        // User asked a specific question containing the college name
        try {
          findSimilarPreviousQuestions(newSessionId, detectedCollege.id, trimmed);
          const res = await chatService.sendMessage(newSessionId, trimmed, detectedCollege.id, lang, detectedCollege.name);
          setIsLoading(false);
          if (res.success && res.data) {
            const assistantMsg = res.data;
            const allMsgs = [userMsg, assistantMsg];
            setMessages(allMsgs);
            const refreshed = sessions.map((s) =>
              s.id === newSessionId ? { ...s, messages: allMsgs } : s
            );
            setSessions(refreshed);
            mergeHistorySessions(refreshed);
            persistSessions(detectedCollege.id, refreshed);
            requestSessionTitle(newSessionId, detectedCollege.id);
          } else {
            setChatError(withRequestId(res.error || "Unable to get an answer.", res.requestId));
          }
        } catch (err: unknown) {
          setIsLoading(false);
          setChatError(err instanceof Error ? err.message : "Failed to communicate with college knowledge base.");
        }
        return;
      }

      // No college detected and no college connected -> Ask user to clarify
      const promptClarifyMsg: ChatMessageData = {
        id: generateUUID(),
        session_id: "pending",
        sender_role: "assistant",
        message_text: getUnmatchedCollegeReply(trimmed, lang),
        is_verified: false,
        answer_source_type: "AI_GUIDANCE",
        source_citations: [],
        token_count: 30,
        created_at: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, promptClarifyMsg]);
      return;
    }

    // Case 2: A college IS already connected
    const currentCollegeId = collegeId;
    const currentCollegeName = collegeName;
    const detectedDifferentCollege = detectCollegeInText(trimmed, colleges);

    // If query is about a DIFFERENT registered college:
    if (detectedDifferentCollege && detectedDifferentCollege.id !== currentCollegeId) {
      const userMsg: ChatMessageData = {
        id: generateUUID(),
        session_id: activeSessionRef.current || "session",
        sender_role: "user",
        message_text: trimmed,
        is_verified: false,
        answer_source_type: "OFFICIAL_WEBSITE",
        source_citations: [],
        token_count: trimmed.split(" ").length,
        created_at: new Date().toISOString(),
      };

      const switchConfirmMsg: ChatMessageData = {
        id: generateUUID(),
        session_id: activeSessionRef.current || "session",
        sender_role: "assistant",
        message_text: `You are currently connected to ${currentCollegeName}. This question is about ${detectedDifferentCollege.name}. Would you like to switch?`,
        is_verified: true,
        answer_source_type: "ADMIN_VERIFIED",
        source_citations: [],
        token_count: 24,
        created_at: new Date().toISOString(),
        switch_action: {
          targetCollegeId: detectedDifferentCollege.id,
          targetCollegeName: detectedDifferentCollege.name,
          currentCollegeName: currentCollegeName,
          pendingQuestion: trimmed,
          status: "pending",
        },
      };

      setMessages((prev) => [...prev, userMsg, switchConfirmMsg]);
      return;
    }

    // Normal message flow with active college
    let currentSessions = sessions.filter((session) =>
      session.college_id === currentCollegeId
    );
    let currentSessionId = currentSessions.some((session) => session.id === activeSessionRef.current)
      ? activeSessionRef.current
      : null;

    const activeSessionHasAccess = currentSessionId &&
      (hasAuthenticatedUser() || hasVisitorToken(currentSessionId));

    if (!currentSessionId || currentSessions.length === 0 || !activeSessionHasAccess) {
      const created = await chatService.createSession(currentCollegeId, "New Conversation", lang);
      if (collegeIdRef.current !== currentCollegeId) return;
      if (!created.success || !created.data) {
        setChatError(withRequestId(created.error || "Unable to create a chat session.", created.requestId));
        return;
      }
      const newSession: ChatSessionData = { ...created.data, messages: [] };
      currentSessionId = newSession.id;
      currentSessions = [newSession, ...currentSessions];
      persistActiveSession(currentCollegeId, newSession.id);
      setActiveSessionId(currentSessionId);
      setMessages([]);
      persistSessions(currentCollegeId, currentSessions);
    }
    if (!currentSessionId) return;

    const userMsg: ChatMessageData = {
      id: generateUUID(),
      session_id: currentSessionId,
      sender_role: "user",
      message_text: trimmed,
      is_verified: false,
      answer_source_type: "OFFICIAL_WEBSITE",
      source_citations: [],
      token_count: trimmed.split(" ").length,
      created_at: new Date().toISOString(),
    };

    const currentMsgs = messagesRef.current;
    const updatedWithUser = [...currentMsgs, userMsg];
    setMessages(updatedWithUser);
    setIsLoading(true);
    findSimilarPreviousQuestions(currentSessionId, currentCollegeId, trimmed);

    try {
      const res = await chatService.sendMessage(currentSessionId, trimmed, currentCollegeId, lang, currentCollegeName);
      setIsLoading(false);
      if (collegeIdRef.current !== currentCollegeId) return;

      if (res.success && res.data && res.data.message_text?.trim()) {
        setLastFailedQuestion(null);
        const assistantMsg = res.data;
        const allMessages = [...updatedWithUser, assistantMsg];
        setMessages(allMessages);

        const refreshed = currentSessions.map((s) => {
          if (s.id === currentSessionId) {
            return {
              ...s,
              archived_at: null,
              messages: allMessages.filter(
                (m) =>
                  m.session_id === currentSessionId ||
                  !m.session_id ||
                  m.session_id === "session" ||
                  m.session_id === "pending"
              ),
              updated_at: new Date().toISOString(),
            };
          }
          return s;
        });

        setSessions(refreshed);
        mergeHistorySessions(refreshed);
        persistSessions(currentCollegeId, refreshed);
        setArchivedSessions((previous) =>
          previous.filter((session) => session.id !== currentSessionId)
        );
        if (currentSessions.some((session) => session.id === currentSessionId && session.session_title === "New Conversation")) {
          requestSessionTitle(currentSessionId, currentCollegeId);
        }
      } else {
        setMessages(currentMsgs);
        if (res.status === 403 || res.status === 404) {
          markSessionUnavailable(currentCollegeId, currentSessionId);
          const remaining = currentSessions.filter((session) => session.id !== currentSessionId);
          setSessions(remaining);
          persistSessions(currentCollegeId, remaining);
          setActiveSessionId(null);
          persistActiveSession(currentCollegeId, null);
          setChatError("This conversation is no longer available. Start a new chat to continue.");
        } else {
          setLastFailedQuestion(trimmed);
          setChatError(
            withRequestId(
              res.error || "The assistant returned an empty or unavailable response. Please retry.",
              res.requestId
            )
          );
        }
      }
    } catch (err) {
      setIsLoading(false);
      setMessages(currentMsgs);
      setLastFailedQuestion(trimmed);
      setChatError(err instanceof Error ? err.message : "Unable to send the message.");
    }
  };

  // User confirmed switching to target college from in-chat card
  const handleConfirmSwitch = async (
    targetCollegeId: string,
    pendingQuestion: string,
    messageId: string
  ) => {
    const targetCollege = colleges.find((c) => c.id === targetCollegeId);
    if (!targetCollege) return;

    // 1. Mark switch action status as switched in the confirmation card
    setMessages((prev) =>
      prev.map((msg) =>
        msg.id === messageId && msg.switch_action
          ? { ...msg, switch_action: { ...msg.switch_action, status: "switched" } }
          : msg
      )
    );

    const prevCollegeId = collegeId;

    // 2. Transition session on backend if active session exists
    let activeId = activeSessionRef.current;
    if (activeId && prevCollegeId) {
      const switchRes = await chatService.switchCollege(activeId, prevCollegeId, targetCollege.id);
      if (switchRes.success && switchRes.data) {
        activeId = switchRes.data.id;
        setActiveSessionId(activeId);
        persistActiveSession(targetCollege.id, activeId);
        if (switchRes.data.visitor_token) {
          rememberVisitorToken(activeId, switchRes.data.visitor_token);
        }
      } else {
        // If switching fails, start a new session for the target college
        activeId = null;
      }
    }

    // 3. Update active college state & storage — do NOT wipe messages so history stays visible
    loadingCollegeIdsRef.current.delete(targetCollege.id);
    setCollegeId(targetCollege.id);
    setCollegeName(targetCollege.name);
    localStorage.setItem("selected_college_id", targetCollege.id);
    localStorage.setItem("selected_college_name", targetCollege.name);
    window.dispatchEvent(new Event("selected-college-change"));

    if (!activeId) {
      const newSession = await chatService.createSession(targetCollege.id, "New Conversation", lang);
      if (newSession.success && newSession.data) {
        activeId = newSession.data.id;
        setActiveSessionId(activeId);
        persistActiveSession(targetCollege.id, activeId);
      }
    }

    if (!activeId) return;

    // 4. Process pending question using new college's approved knowledge
    findSimilarPreviousQuestions(activeId, targetCollege.id, pendingQuestion);
    setIsLoading(true);
    try {
      const res = await chatService.sendMessage(activeId, pendingQuestion, targetCollege.id, lang, targetCollege.name);
      setIsLoading(false);
      if (res.success && res.data) {
        const assistantMsg = res.data;
        setMessages((prev) => [...prev, assistantMsg]);
        requestSessionTitle(activeId, targetCollege.id);
      } else {
        setChatError(withRequestId(res.error || "Unable to answer question for the new college.", res.requestId));
      }
    } catch (err: unknown) {
      setIsLoading(false);
      setChatError(err instanceof Error ? err.message : "Failed to retrieve information from the new college.");
    }
  };

  // User chose to stay with current college from in-chat card
  const handleStayWithCollege = (messageId: string, currentName: string) => {
    setMessages((prev) =>
      prev.map((msg) =>
        msg.id === messageId && msg.switch_action
          ? { ...msg, switch_action: { ...msg.switch_action, status: "stayed" } }
          : msg
      )
    );
    const stayNotice: ChatMessageData = {
      id: generateUUID(),
      session_id: activeSessionRef.current || "session",
      sender_role: "assistant",
      message_text: `Staying with **${currentName}**. How else can I help you today?`,
      is_verified: true,
      answer_source_type: "ADMIN_VERIFIED",
      source_citations: [],
      token_count: 14,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, stayNotice]);
  };

  // Switch college from header modal
  const handleModalSwitchCollege = async (targetCollege: College) => {
    const prevCollegeId = collegeId;
    const activeId = activeSessionRef.current;
    let newSessionId: string | null = null;

    // Transition session on backend if active session exists
    if (activeId && prevCollegeId) {
      const res = await chatService.switchCollege(activeId, prevCollegeId, targetCollege.id);
      if (res.success && res.data) {
        newSessionId = res.data.id;
        if (res.data.visitor_token && typeof window !== "undefined") {
          rememberVisitorToken(newSessionId, res.data.visitor_token);
        }
      }
    }

    if (!newSessionId) {
      const created = await chatService.createSession(targetCollege.id, "New Conversation", lang);
      if (created.success && created.data) {
        newSessionId = created.data.id;
      }
    }

    if (newSessionId) {
      setActiveSessionId(newSessionId);
      persistActiveSession(targetCollege.id, newSessionId);
    }

    // Clear the deduplication guard so loadSessions fires for the new college
    loadingCollegeIdsRef.current.delete(targetCollege.id);

    // Update active college in state and localStorage
    setCollegeId(targetCollege.id);
    setCollegeName(targetCollege.name);
    localStorage.setItem("selected_college_id", targetCollege.id);
    localStorage.setItem("selected_college_name", targetCollege.name);
    window.dispatchEvent(new Event("selected-college-change"));

    // Append switch message while preserving all previous messages ("always show chat history")
    const switchMsg: ChatMessageData = {
      id: generateUUID(),
      session_id: newSessionId || "session",
      sender_role: "assistant",
      message_text: `Conversation switched to **${targetCollege.name}**. Ask anything about your college, like fees, admission, facilities and more.`,
      is_verified: true,
      answer_source_type: "ADMIN_VERIFIED",
      source_citations: [],
      token_count: 24,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, switchMsg]);
  };

  // Session Actions (New, Rename, Delete, Clear)
  const handleNewSession = async () => {
    if (isCreatingSessionRef.current) return;
    setChatError(null);
    setShowingArchivedSessions(false);

    // If no college is connected, new conversation goes to welcome screen
    if (!collegeId) {
      setActiveSessionId(null);
      setMessages([]);
      return;
    }

    isCreatingSessionRef.current = true;
    setIsCreatingSession(true);
    const currentCollegeId = collegeId;
    try {
      const res = await chatService.createSession(currentCollegeId, "New Conversation", lang);
      if (collegeIdRef.current !== currentCollegeId) return;
      if (!res.success || !res.data) {
        setChatError(withRequestId(res.error || "Unable to create a chat session.", res.requestId));
        return;
      }
      const newSession: ChatSessionData = { ...res.data, messages: [] };
      const updated = [newSession, ...sessions.filter((session) => session.id !== newSession.id && session.college_id === currentCollegeId)];
      setSessions(updated);
      mergeHistorySessions(updated);
      historyLoadSessionRef.current = newSession.id;
      setActiveSessionId(newSession.id);
      setMessages([]);
      persistActiveSession(currentCollegeId, newSession.id);
      persistSessions(currentCollegeId, updated);
    } catch (err: unknown) {
      setChatError(err instanceof Error ? err.message : "Failed to create new conversation.");
    } finally {
      isCreatingSessionRef.current = false;
      setIsCreatingSession(false);
    }
  };

  const handleRenameSession = async (id: string, newTitle: string) => {
    const targetSession = visibleHistorySessions.find((session) => session.id === id);
    if (!targetSession?.college_id) return;
    const result = await chatService.renameSession(id, newTitle, targetSession.college_id);
    if (!result.success) {
      setChatError(result.error || "Unable to rename the chat session.");
      return;
    }
    const renamed = { ...targetSession, session_title: newTitle };
    if (showingArchivedSessions) {
      setArchivedSessions((previous) => previous.map((session) => session.id === id ? renamed : session));
    } else {
      setHistorySessions((previous) => previous.map((session) => session.id === id ? renamed : session));
    }
    if (targetSession.college_id === collegeId) {
      const updated = sessions.map((session) => session.id === id ? renamed : session);
      setSessions(updated);
      persistSessions(targetSession.college_id, updated);
    }
  };

  const handleDeleteSession = async (id: string) => {
    const targetSession = visibleHistorySessions.find((session) => session.id === id);
    if (!targetSession?.college_id) return;
    const result = await chatService.deleteSession(id, targetSession.college_id);
    if (!result.success) {
      setChatError(result.error || "Unable to delete the chat session.");
      return;
    }
    setHistorySessions((previous) => previous.filter((session) => session.id !== id));
    setArchivedSessions((previous) => previous.filter((session) => session.id !== id));
    const collegeSessions = targetSession.college_id === collegeId
      ? sessions
      : historySessions.filter((session) => session.college_id === targetSession.college_id);
    const remaining = collegeSessions.filter((session) => session.id !== id);
    if (targetSession.college_id === collegeId) setSessions(remaining);
    persistSessions(targetSession.college_id, remaining);

    if (activeSessionId === id && targetSession.college_id === collegeId) {
      if (remaining.length > 0) {
        setActiveSessionId(remaining[0].id);
        persistActiveSession(collegeId, remaining[0].id);
        setMessages([]);
      } else {
        persistActiveSession(collegeId, null);
        setActiveSessionId(null);
        setMessages([]);
      }
    }
  };

  const handleToggleArchivedSessions = async () => {
    if (showingArchivedSessions) {
      setShowingArchivedSessions(false);
      return;
    }
    const requestedUserId = user?.id;
    if (!requestedUserId) return;

    setChatError(null);
    const results = await Promise.all(
      colleges.map((college) => chatService.listSessions(college.id, true))
    );
    if (authenticatedUserIdRef.current !== requestedUserId) return;
    const failedResult = results.find((result) => !result.success);
    if (failedResult) {
      setChatError(failedResult.error || "Unable to load archived conversations.");
      return;
    }

    const allArchived = results.flatMap((result) => result.data || []);
    const unique = new Map(allArchived.map((session) => [session.id, session]));
    setArchivedSessions(Array.from(unique.values()).sort((a, b) =>
      (b.updated_at || b.created_at || "").localeCompare(a.updated_at || a.created_at || "")
    ));
    setShowingArchivedSessions(true);
  };

  const handleRestoreSession = async (id: string) => {
    const targetSession = archivedSessions.find((session) => session.id === id);
    if (!targetSession?.college_id) return;

    const result = await chatService.restoreSession(id, targetSession.college_id);
    if (!result.success || !result.data) {
      setChatError(result.error || "Unable to restore the conversation.");
      return;
    }

    const restored = {
      ...targetSession,
      ...result.data,
      archived_at: null,
      messages: result.data.messages || targetSession.messages || [],
    };
    setArchivedSessions((previous) => previous.filter((session) => session.id !== id));
    setHistorySessions((previous) =>
      [restored, ...previous.filter((session) => session.id !== id)].sort((a, b) =>
        (b.updated_at || b.created_at || "").localeCompare(a.updated_at || a.created_at || "")
      )
    );

    const collegeSessions = targetSession.college_id === collegeId
      ? sessions
      : historySessions.filter((session) => session.college_id === targetSession.college_id);
    const updated = [restored, ...collegeSessions.filter((session) => session.id !== id)];
    if (targetSession.college_id === collegeId) setSessions(updated);
    persistSessions(targetSession.college_id, updated);
  };

  const handleClearSession = () => {
    setMessages([]);
    if (activeSessionId && collegeId) {
      const updated = sessions.map((s) => (s.id === activeSessionId ? { ...s, messages: [] } : s));
      setSessions(updated);
      persistSessions(collegeId, updated);
    }
  };

  const updateSavedAnswerState = (
    messageId: string,
    isSaved: boolean,
    messageSessionId: string | null = activeSessionId
  ) => {
    const updateMessages = (items: ChatMessageData[]) =>
      items.map((item) => item.id === messageId ? { ...item, is_saved: isSaved } : item);
    setMessages((previous) => updateMessages(previous));
    setSessions((previous) => previous.map((item) =>
      item.messages?.some((message) => message.id === messageId)
        ? { ...item, messages: updateMessages(item.messages) }
        : item
    ));
    setHistorySessions((previous) => previous.map((item) =>
      item.messages?.some((message) => message.id === messageId)
        ? { ...item, messages: updateMessages(item.messages) }
        : item
    ));
    if (messageSessionId) {
      const cached = chatService.getCachedSession(messageSessionId);
      if (cached?.messages) {
        chatService.setCachedSession({ ...cached, messages: updateMessages(cached.messages) });
      }
    }
  };

  const handleToggleSavedAnswer = async (messageId: string, isCurrentlySaved: boolean) => {
    if (!user || !collegeId) return;
    const result = isCurrentlySaved
      ? await chatService.unsaveAnswer(messageId, collegeId)
      : await chatService.saveAnswer(messageId, collegeId);
    if (!result.success) {
      setChatError(result.error || "Unable to update saved answer.");
      return;
    }
    updateSavedAnswerState(messageId, !isCurrentlySaved);
  };

  const handleOpenSimilarConversation = async (
    suggestion: SimilarConversationSuggestionData
  ) => {
    if (!user || user.role !== "STUDENT" || !collegeId) return;
    const requestedUserId = user.id;
    const result = await chatService.getSessionHistory(
      suggestion.session_id,
      collegeId,
      true
    );
    if (
      authenticatedUserIdRef.current !== requestedUserId ||
      !result.success ||
      !result.data ||
      result.data.id !== suggestion.session_id ||
      result.data.college_id !== collegeId ||
      result.data.user_id !== user.id
    ) {
      setChatError(result.error || "That previous conversation is no longer available.");
      return;
    }

    const target = { ...result.data, messages: result.data.messages || [] };
    const updatedSessions = [
      target,
      ...sessions.filter((session) => session.id !== target.id),
    ];
    setSessions(updatedSessions);
    persistSessions(collegeId, updatedSessions);
    if (target.archived_at) {
      setArchivedSessions((previous) => [
        target,
        ...previous.filter((session) => session.id !== target.id),
      ]);
      setShowingArchivedSessions(true);
    } else {
      setHistorySessions((previous) => [
        target,
        ...previous.filter((session) => session.id !== target.id),
      ]);
      setShowingArchivedSessions(false);
    }
    setActiveSessionId(target.id);
    persistActiveSession(collegeId, target.id);
    setMessages(target.messages);
    setConversationSummary(target.conversation_summary || null);
    setSummaryMessageCount(target.summary_message_count || 0);
    similarTopicRequestRef.current += 1;
    setSimilarTopicLookup(null);
  };

  const handleRegenerate = () => {
    const lastUserMsg = [...messages].reverse().find((m) => m.sender_role === "user");
    if (lastUserMsg) {
      handleSendMessage(lastUserMsg.message_text);
    }
  };

  return (
    <div className="flex dvh-screen overflow-hidden bg-[var(--bg-main)]">
      {/* Conversation History Sidebar */}
      <ChatSidebar
        sessions={visibleHistorySessions}
        collegeNames={Object.fromEntries(colleges.map((college) => [college.id, college.name]))}
        activeSessionId={activeSessionId}
        mobileOpen={isMobileMenuOpen}
        onCloseMobile={() => setIsMobileMenuOpen(false)}
        desktopCollapsed={isDesktopSidebarCollapsed}
        onToggleDesktopCollapse={() => setIsDesktopSidebarCollapsed((prev) => !prev)}
        isCreatingSession={isCreatingSession}
        showingArchivedSessions={showingArchivedSessions}
        onToggleArchivedSessions={handleToggleArchivedSessions}
        onOpenSavedAnswers={() => setIsSavedAnswersOpen(true)}
        onSelectSession={(id) => {
          setIsMobileMenuOpen(false);
          const selectedSession = visibleHistorySessions.find((session) => session.id === id);
          if (!selectedSession?.college_id) return;
          if (activeSessionRef.current === id) return;
          const selectedCollege = colleges.find((college) => college.id === selectedSession.college_id);
          if (!selectedCollege) return;
          if (collegeId !== selectedCollege.id) {
            setCollegeId(selectedCollege.id);
            setCollegeName(selectedCollege.name);
            localStorage.setItem("selected_college_id", selectedCollege.id);
            localStorage.setItem("selected_college_name", selectedCollege.name);
            window.dispatchEvent(new Event("selected-college-change"));
          }
          const selectedCollegeSessions = historySessions.filter(
            (session) => session.college_id === selectedCollege.id
          );
          const sessionsForCollege = selectedSession.archived_at
            ? [selectedSession, ...selectedCollegeSessions.filter((session) => session.id !== id)]
            : selectedCollegeSessions;
          setSessions(sessionsForCollege);
          historyLoadSessionRef.current = null;
          setActiveSessionId(id);
          persistActiveSession(selectedCollege.id, id);

          // Fast instant message render from cache - 0ms delay!
          const cached = chatService.getCachedSession(id);
          const cachedMessages = cached?.messages || selectedSession.messages;
          if (cachedMessages && cachedMessages.length > 0) {
            setMessages(cachedMessages);
          } else {
            setMessages([]);
          }
        }}
        onPrefetchSession={(id, cId) => chatService.prefetchSession(id, cId)}
        onNewSession={() => {
          handleNewSession();
          setIsMobileMenuOpen(false);
        }}
        onRenameSession={handleRenameSession}
        onDeleteSession={handleDeleteSession}
        onRestoreSession={handleRestoreSession}
      />

      {/* Main Chat Interface Window */}
      <ChatWindow
        collegeId={collegeId}
        collegeName={collegeName}
        onOpenMenu={() => setIsMobileMenuOpen(true)}
        desktopCollapsed={isDesktopSidebarCollapsed}
        onToggleDesktopSidebar={() => setIsDesktopSidebarCollapsed(false)}
        messages={messages}
        conversationSummary={conversationSummary}
        canSaveAnswers={Boolean(user)}
        onToggleSavedAnswer={handleToggleSavedAnswer}
        similarConversationSuggestions={
          similarTopicLookup?.sessionId === activeSessionId &&
          similarTopicLookup.userId === user?.id
            ? similarTopicLookup.suggestions
            : []
        }
        similarConversationCheckLoading={
          similarTopicLookup?.sessionId === activeSessionId &&
          similarTopicLookup.userId === user?.id &&
          similarTopicLookup.loading
        }
        similarConversationCheckError={
          similarTopicLookup?.sessionId === activeSessionId &&
          similarTopicLookup.userId === user?.id &&
          similarTopicLookup.error
        }
        onOpenSimilarConversation={handleOpenSimilarConversation}
        isLoading={isLoading}
        onSendMessage={handleSendMessage}
        onRegenerateAnswer={handleRegenerate}
        onClearSession={handleClearSession}
        currentLang={lang}
        onLanguageChange={handleLanguageChange}
        onOpenSupport={() => setIsSupportOpen(true)}
        onOpenSwitchCollege={() => setIsSwitchCollegeOpen(true)}
        onConfirmSwitch={handleConfirmSwitch}
        onStayWithCollege={handleStayWithCollege}
      />

      {/* Global Error Banner with Retry */}
      {chatError && (
        <div
          role="alert"
          className="fixed bottom-5 right-5 z-50 max-w-md rounded-xl border border-red-500/40 bg-red-950/95 px-4 py-3 text-sm text-red-100 shadow-xl flex items-center justify-between gap-3"
        >
          <span className="min-w-0 break-words">{chatError}</span>
          <div className="flex items-center gap-2 shrink-0">
            {lastFailedQuestion && !isLoading && (
              <button
                type="button"
                onClick={() => {
                  const retryText = lastFailedQuestion;
                  setChatError(null);
                  void handleSendMessage(retryText);
                }}
                className="px-2.5 py-1 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-medium transition"
              >
                Retry
              </button>
            )}
            <button
              type="button"
              onClick={() => setChatError(null)}
              aria-label="Dismiss error"
              className="px-1.5 py-0.5 rounded hover:bg-red-900/60 text-red-200 text-xs"
            >
              ✕
            </button>
          </div>
        </div>
      )}

      {isSavedAnswersOpen && collegeId && (
        <SavedAnswersPanel
          collegeId={collegeId}
          lang={lang}
          onClose={() => setIsSavedAnswersOpen(false)}
          onUnsave={(messageId, sessionId) =>
            updateSavedAnswerState(messageId, false, sessionId)
          }
        />
      )}

      {/* Switch College Modal */}
      <SwitchCollegeModal
        isOpen={isSwitchCollegeOpen}
        onClose={() => setIsSwitchCollegeOpen(false)}
        currentCollegeId={collegeId}
        colleges={colleges}
        onSwitch={handleModalSwitchCollege}
      />

      {/* College Support & Inquiry Modal */}
      <SupportModal
        collegeId={collegeId}
        sessionId={activeSessionId}
        isOpen={isSupportOpen}
        onClose={() => setIsSupportOpen(false)}
      />
    </div>
  );
}
