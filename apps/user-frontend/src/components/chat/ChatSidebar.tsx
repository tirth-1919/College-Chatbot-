"use client";

import { useState, useRef, useEffect, useMemo } from "react";
import Link from "next/link";
import { ChatSessionData } from "@/services/chat-service";
import { useAuth } from "@/hooks/use-auth";
import { useTheme } from "@/context/ThemeContext";
import { UserProfileModal } from "@/components/chat/UserProfileModal";
import {
  MessageSquare,
  Plus,
  Search,
  Trash2,
  Edit2,
  Check,
  X,
  MoreHorizontal,
  User as UserIcon,
  Settings,
  Sun,
  Moon,
  Building2,
  Clock,
  Archive,
  RotateCcw,
  ShieldCheck,
  LogOut,
  BookmarkCheck,
  PanelLeftClose,
  PanelLeftOpen,
} from "lucide-react";

interface ChatSidebarProps {
  sessions: ChatSessionData[];
  collegeNames: Record<string, string>;
  activeSessionId: string | null;
  onSelectSession: (id: string) => void;
  onNewSession: () => void;
  isCreatingSession?: boolean;
  showingArchivedSessions: boolean;
  onToggleArchivedSessions: () => void;
  onRenameSession: (id: string, newTitle: string) => void;
  onDeleteSession: (id: string) => void;
  onRestoreSession: (id: string) => void;
  onPrefetchSession?: (id: string, collegeId: string) => void;
  onOpenSavedAnswers?: () => void;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
  desktopCollapsed?: boolean;
  onToggleDesktopCollapse?: () => void;
}

type DateGroupLabel = "Today" | "Yesterday" | "Previous 7 Days" | "Older";

function groupSessionsByDate(
  sessions: ChatSessionData[]
): { label: DateGroupLabel; items: ChatSessionData[] }[] {
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startOfYesterday = startOfToday - 86_400_000;
  const startOfLast7Days = startOfToday - 7 * 86_400_000;

  const buckets: Record<DateGroupLabel, ChatSessionData[]> = {
    Today: [],
    Yesterday: [],
    "Previous 7 Days": [],
    Older: [],
  };

  for (const session of sessions) {
    const rawDate = session.updated_at || session.created_at;
    const ts = rawDate ? new Date(rawDate).getTime() : 0;
    if (!Number.isFinite(ts) || ts <= 0) {
      buckets.Older.push(session);
    } else if (ts >= startOfToday) {
      buckets.Today.push(session);
    } else if (ts >= startOfYesterday) {
      buckets.Yesterday.push(session);
    } else if (ts >= startOfLast7Days) {
      buckets["Previous 7 Days"].push(session);
    } else {
      buckets.Older.push(session);
    }
  }

  const order: DateGroupLabel[] = ["Today", "Yesterday", "Previous 7 Days", "Older"];
  return order
    .filter((label) => buckets[label].length > 0)
    .map((label) => ({ label, items: buckets[label] }));
}

export function ChatSidebar({
  sessions,
  collegeNames,
  activeSessionId,
  onSelectSession,
  onNewSession,
  isCreatingSession = false,
  showingArchivedSessions,
  onToggleArchivedSessions,
  onRenameSession,
  onDeleteSession,
  onRestoreSession,
  onPrefetchSession,
  onOpenSavedAnswers,
  mobileOpen = false,
  onCloseMobile,
  desktopCollapsed = false,
  onToggleDesktopCollapse,
}: ChatSidebarProps) {
  const { user, isAuthenticated, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();

  const [searchTerm, setSearchTerm] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [isProfileMenuOpen, setIsProfileMenuOpen] = useState(false);
  const [isSettingsModalOpen, setIsSettingsModalOpen] = useState(false);

  const menuRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const [pendingSearchFocus, setPendingSearchFocus] = useState(false);

  useEffect(() => {
    if (!desktopCollapsed && pendingSearchFocus) {
      setPendingSearchFocus(false);
      searchInputRef.current?.focus();
    }
  }, [desktopCollapsed, pendingSearchFocus]);

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setIsProfileMenuOpen(false);
      }
    }
    if (isProfileMenuOpen) {
      document.addEventListener("mousedown", handleClickOutside);
      return () => document.removeEventListener("mousedown", handleClickOutside);
    }
  }, [isProfileMenuOpen]);

  const filteredSessions = useMemo(
    () =>
      sessions.filter((s) =>
        `${s.session_title} ${collegeNames[s.college_id] || ""}`
          .toLowerCase()
          .includes(searchTerm.toLowerCase())
      ),
    [sessions, collegeNames, searchTerm]
  );

  const groupedSessions = useMemo(
    () => groupSessionsByDate(filteredSessions),
    [filteredSessions]
  );

  const startEditing = (s: ChatSessionData) => {
    setEditingId(s.id);
    setEditTitle(s.session_title);
  };

  const handleSaveRename = (id: string) => {
    if (editTitle.trim()) {
      onRenameSession(id, editTitle.trim());
    }
    setEditingId(null);
  };

  return (
    <>
      {mobileOpen && (
        <button
          type="button"
          aria-label="Close conversation menu"
          onClick={onCloseMobile}
          className="fixed inset-0 z-[69] bg-black/60 backdrop-blur-[1px] lg:hidden"
        />
      )}
      <aside
        className={`chat-sidebar border-r border-[var(--border-color)] bg-[var(--bg-sidebar)] flex-col h-full shrink-0 relative transition-all duration-200 ${
          mobileOpen
            ? "flex fixed inset-y-0 left-0 z-[70] w-[min(19rem,calc(100vw-2.5rem))] shadow-2xl lg:relative lg:shadow-none"
            : desktopCollapsed
              ? "hidden lg:flex lg:w-16"
              : "hidden lg:flex lg:w-72"
        }`}
        role={mobileOpen ? "dialog" : undefined}
        aria-modal={mobileOpen ? "true" : undefined}
        aria-label="Chat history sidebar"
      >
        {desktopCollapsed && !mobileOpen ? (
          <div className="flex flex-col items-center justify-between h-full py-3 px-2 w-full">
            <div className="flex flex-col items-center gap-2 w-full">
              {onToggleDesktopCollapse && (
                <button
                  type="button"
                  onClick={onToggleDesktopCollapse}
                  className="h-10 w-10 flex items-center justify-center rounded-xl bg-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)] transition cursor-pointer"
                  aria-label="Expand sidebar"
                  title="Expand sidebar"
                >
                  <PanelLeftOpen className="h-4 w-4" />
                </button>
              )}

              <Link
                href="/"
                className="h-10 w-10 flex items-center justify-center rounded-xl hover:bg-[var(--hover-subtle)] transition"
                title="AI FAQ Chat Bot Home"
                aria-label="AI FAQ Chat Bot Home"
              >
                <img
                  src="/logo-icon.png"
                  alt="AI FAQ Chat Bot Logo"
                  className="h-7 w-7 object-contain"
                />
              </Link>

              <div className="w-8 h-px bg-[var(--border-color)] my-1" />

              <button
                type="button"
                onClick={onNewSession}
                disabled={isCreatingSession}
                className="h-10 w-10 flex items-center justify-center rounded-xl bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white transition cursor-pointer shadow-sm"
                aria-label="New Chat"
                title="New Chat"
              >
                <Plus className="h-4 w-4" />
              </button>

              <button
                type="button"
                onClick={() => {
                  setPendingSearchFocus(true);
                  onToggleDesktopCollapse?.();
                }}
                className="h-10 w-10 flex items-center justify-center rounded-xl bg-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)] transition cursor-pointer"
                aria-label="Search chats"
                title="Search chats"
              >
                <Search className="h-4 w-4" />
              </button>

              {isAuthenticated && (
                <>
                  <button
                    type="button"
                    onClick={onToggleArchivedSessions}
                    aria-pressed={showingArchivedSessions}
                    className={`h-10 w-10 flex items-center justify-center rounded-xl transition cursor-pointer ${
                      showingArchivedSessions
                        ? "bg-indigo-500/15 text-indigo-400 border border-indigo-500/30"
                        : "bg-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)]"
                    }`}
                    aria-label={showingArchivedSessions ? "Show active chats" : "Show archived chats"}
                    title={showingArchivedSessions ? "Show active chats" : "Archived chats"}
                  >
                    <Archive className="h-4 w-4" />
                  </button>

                  {onOpenSavedAnswers && (
                    <button
                      type="button"
                      onClick={onOpenSavedAnswers}
                      className="h-10 w-10 flex items-center justify-center rounded-xl bg-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)] transition cursor-pointer"
                      aria-label="Saved answers"
                      title="Saved answers"
                    >
                      <BookmarkCheck className="h-4 w-4" />
                    </button>
                  )}
                </>
              )}
            </div>

            <div className="flex flex-col items-center gap-2 w-full" ref={menuRef}>
              <button
                type="button"
                onClick={toggleTheme}
                className="h-10 w-10 flex items-center justify-center rounded-xl bg-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)] transition cursor-pointer"
                aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
                title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
              >
                {theme === "dark" ? (
                  <Sun className="h-4 w-4 text-amber-500" />
                ) : (
                  <Moon className="h-4 w-4 text-indigo-500" />
                )}
              </button>

              {isProfileMenuOpen && (
                <div className="absolute bottom-3 left-[4.25rem] w-64 rounded-2xl border border-[var(--border-color)] bg-[var(--bg-elevated)] p-2 shadow-2xl z-50">
                  {isAuthenticated && user ? (
                    <div className="p-2.5 mb-1.5 rounded-xl bg-[var(--bg-panel)] border border-[var(--border-color)]">
                      <div className="flex items-center gap-2.5">
                        <div className="h-9 w-9 rounded-full bg-indigo-600 flex items-center justify-center text-white font-bold text-sm shadow-sm shrink-0">
                          {user.full_name ? user.full_name.charAt(0).toUpperCase() : "U"}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="text-xs font-semibold text-[var(--text-primary)] truncate">
                            {user.full_name}
                          </div>
                          <div className="text-[11px] text-[var(--text-secondary)] truncate">{user.email}</div>
                        </div>
                      </div>
                    </div>
                  ) : null}

                  <div className="space-y-0.5 text-xs text-[var(--text-primary)]">
                    {isAuthenticated && (
                      <button
                        type="button"
                        onClick={() => {
                          setIsProfileMenuOpen(false);
                          setIsSettingsModalOpen(true);
                        }}
                        className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg bg-transparent hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                      >
                        <Settings className="h-4 w-4 text-[var(--text-secondary)]" />
                        <span>Settings & Profile</span>
                      </button>
                    )}
                    <Link
                      href="/colleges"
                      className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                      onClick={() => setIsProfileMenuOpen(false)}
                    >
                      <Building2 className="h-4 w-4 text-[var(--text-secondary)]" />
                      <span>Browse Colleges</span>
                    </Link>
                    <Link
                      href="/registration-status"
                      className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                      onClick={() => setIsProfileMenuOpen(false)}
                    >
                      <Clock className="h-4 w-4 text-[var(--text-secondary)]" />
                      <span>Track Status</span>
                    </Link>
                    <Link
                      href="/register-college/"
                      className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                      onClick={() => setIsProfileMenuOpen(false)}
                    >
                      <ShieldCheck className="h-4 w-4 text-[var(--text-secondary)]" />
                      <span>Register College</span>
                    </Link>
                    <div className="h-px bg-[var(--border-color)] my-1" />
                    {isAuthenticated ? (
                      <button
                        type="button"
                        onClick={() => {
                          setIsProfileMenuOpen(false);
                          logout();
                        }}
                        className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg bg-transparent hover:bg-red-500/10 text-red-500 transition text-left cursor-pointer"
                      >
                        <LogOut className="h-4 w-4" />
                        <span>Log out</span>
                      </button>
                    ) : (
                      <Link
                        href="/login"
                        className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] text-indigo-500 font-medium transition text-left cursor-pointer"
                        onClick={() => setIsProfileMenuOpen(false)}
                      >
                        <UserIcon className="h-4 w-4" />
                        <span>Sign In / Create Account</span>
                      </Link>
                    )}
                  </div>
                </div>
              )}

              <button
                type="button"
                onClick={() => setIsProfileMenuOpen(!isProfileMenuOpen)}
                className={`h-10 w-10 flex items-center justify-center rounded-xl transition cursor-pointer ${
                  isProfileMenuOpen
                    ? "bg-[var(--bg-panel)] border border-[var(--border-color)]"
                    : "bg-transparent hover:bg-[var(--hover-subtle)]"
                }`}
                aria-label="Open profile menu"
                title={isAuthenticated && user ? user.full_name : "Profile & Settings"}
              >
                {isAuthenticated && user ? (
                  <div className="h-8 w-8 rounded-full bg-indigo-600 flex items-center justify-center text-white font-semibold text-xs shrink-0 shadow-sm">
                    {user.full_name ? user.full_name.charAt(0).toUpperCase() : "U"}
                  </div>
                ) : (
                  <div className="h-8 w-8 rounded-full bg-[var(--bg-panel)] border border-[var(--border-color)] flex items-center justify-center text-[var(--text-secondary)] shrink-0">
                    <UserIcon className="h-4 w-4" />
                  </div>
                )}
              </button>
            </div>
          </div>
        ) : (
          <>
        {/* Top Header: Product wordmark + Collapse / Close */}
        <div className="px-3.5 py-3 border-b border-[var(--border-color)] flex items-center justify-between gap-2 shrink-0">
          <Link href="/" className="flex items-center gap-2.5 hover:opacity-90 transition min-w-0">
            <img
              src="/logo-icon.png"
              alt="AI FAQ Chat Bot Logo"
              className="h-8 w-8 object-contain shrink-0"
            />
            <span className="font-semibold text-sm text-[var(--text-primary)] tracking-tight truncate">
              AI FAQ Chat Bot
            </span>
          </Link>

          <div className="flex items-center gap-1 shrink-0">
            {onToggleDesktopCollapse && (
              <button
                type="button"
                onClick={onToggleDesktopCollapse}
                className="hidden lg:flex h-9 w-9 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)] transition"
                aria-label="Collapse sidebar"
                title="Collapse sidebar"
              >
                <PanelLeftClose className="h-4 w-4" />
              </button>
            )}
            {onCloseMobile && (
              <button
                type="button"
                onClick={onCloseMobile}
                className="lg:hidden h-11 w-11 flex items-center justify-center rounded-lg text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)]"
                aria-label="Close conversation menu"
              >
                <X className="h-5 w-5" />
              </button>
            )}
          </div>
        </div>

        {/* New Chat & Quick Filters */}
        <div className="p-3 pb-2 space-y-2 shrink-0">
          <button
            type="button"
            onClick={onNewSession}
            disabled={isCreatingSession}
            className="w-full py-2.5 px-3 rounded-xl bg-indigo-600 hover:bg-indigo-700 active:scale-[0.99] disabled:opacity-60 disabled:cursor-not-allowed text-white text-xs font-medium flex items-center justify-center gap-2 transition cursor-pointer shadow-sm select-none min-h-[40px]"
          >
            <Plus className="h-4 w-4" />
            <span>{isCreatingSession ? "Creating chat..." : "New Chat"}</span>
          </button>

          {isAuthenticated && (
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                onClick={onToggleArchivedSessions}
                aria-pressed={showingArchivedSessions}
                className={`py-2 px-2.5 rounded-xl border text-[11px] font-medium flex items-center justify-center gap-1.5 transition cursor-pointer ${
                  showingArchivedSessions
                    ? "border-indigo-500/40 bg-indigo-500/10 text-indigo-500 dark:text-indigo-400"
                    : "border-[var(--border-color)] bg-[var(--bg-panel)] hover:bg-[var(--hover-subtle)] text-[var(--text-secondary)]"
                }`}
              >
                <Archive className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{showingArchivedSessions ? "Active" : "Archived"}</span>
              </button>
              <button
                type="button"
                onClick={onOpenSavedAnswers}
                className="py-2 px-2.5 rounded-xl border border-[var(--border-color)] bg-[var(--bg-panel)] hover:bg-[var(--hover-subtle)] text-[var(--text-secondary)] text-[11px] font-medium flex items-center justify-center gap-1.5 transition cursor-pointer"
              >
                <BookmarkCheck className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">Saved</span>
              </button>
            </div>
          )}
        </div>

        {/* Search Input */}
        <div className="px-3 pb-2.5 border-b border-[var(--border-color)] shrink-0">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)] pointer-events-none" />
            <input
              ref={searchInputRef}
              type="text"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              placeholder="Search chats or colleges..."
              aria-label="Search chats or colleges"
              className="w-full pl-8 pr-8 py-2 rounded-lg bg-[var(--bg-input)] border border-[var(--border-color)] text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none focus:border-indigo-500 transition"
            />
            {searchTerm && (
              <button
                type="button"
                onClick={() => setSearchTerm("")}
                aria-label="Clear search"
                className="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        {/* Grouped Session Threads List */}
        <div className="flex-1 overflow-y-auto p-2 space-y-4 min-h-0">
          {filteredSessions.length === 0 ? (
            <div className="py-12 px-3 text-center text-xs text-[var(--text-muted)]">
              {searchTerm
                ? "No matching conversations."
                : showingArchivedSessions
                  ? "No archived conversations."
                  : "No previous chats yet. Start a new chat above."}
            </div>
          ) : (
            groupedSessions.map((group) => (
              <div key={group.label} className="space-y-1">
                <div className="px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  {group.label}
                </div>
                {group.items.map((s) => {
                  const isActive = s.id === activeSessionId;
                  const isEditing = editingId === s.id;
                  const isConfirming = confirmDeleteId === s.id;

                  return (
                    <div
                      key={s.id}
                      className={`group relative rounded-xl px-2.5 py-2 text-xs transition flex items-center justify-between gap-1.5 ${
                        isActive
                          ? "bg-[var(--bg-panel)] text-[var(--text-primary)] font-medium border border-[var(--border-color)] shadow-xs"
                          : "bg-transparent text-[var(--text-secondary)] hover:bg-[var(--hover-subtle)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      {isEditing ? (
                        <div className="flex items-center gap-1 w-full">
                          <input
                            type="text"
                            value={editTitle}
                            onChange={(e) => setEditTitle(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") handleSaveRename(s.id);
                              if (e.key === "Escape") setEditingId(null);
                            }}
                            className="flex-1 min-w-0 bg-[var(--bg-input)] px-2 py-1 rounded border border-indigo-500 text-xs text-[var(--text-primary)] focus:outline-none"
                            autoFocus
                          />
                          <button
                            type="button"
                            onClick={() => handleSaveRename(s.id)}
                            aria-label="Save title"
                            className="p-1.5 text-emerald-500 hover:bg-emerald-500/10 rounded cursor-pointer"
                          >
                            <Check className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingId(null)}
                            aria-label="Cancel rename"
                            className="p-1.5 text-red-500 hover:bg-red-500/10 rounded cursor-pointer"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ) : isConfirming ? (
                        <div className="flex items-center justify-between w-full py-0.5 gap-2">
                          <span className="text-[11px] text-red-500 font-medium truncate">
                            Archive/delete chat?
                          </span>
                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              type="button"
                              onClick={() => {
                                onDeleteSession(s.id);
                                setConfirmDeleteId(null);
                              }}
                              className="px-2 py-1 rounded bg-red-600 text-white text-[10px] font-medium cursor-pointer"
                            >
                              Yes
                            </button>
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteId(null)}
                              className="px-2 py-1 rounded bg-[var(--bg-input)] border border-[var(--border-color)] text-[var(--text-secondary)] text-[10px] cursor-pointer"
                            >
                              No
                            </button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <button
                            type="button"
                            onClick={() => onSelectSession(s.id)}
                            onMouseEnter={() => onPrefetchSession?.(s.id, s.college_id)}
                            onFocus={() => onPrefetchSession?.(s.id, s.college_id)}
                            className="flex items-center gap-2.5 min-w-0 flex-1 text-left cursor-pointer bg-transparent"
                          >
                            <MessageSquare className="h-3.5 w-3.5 shrink-0 text-indigo-500" />
                            <span className="min-w-0 flex-1">
                              <span className="block truncate">{s.session_title}</span>
                              {collegeNames[s.college_id] && (
                                <span className="block truncate text-[10px] font-normal text-[var(--text-muted)]">
                                  {collegeNames[s.college_id]}
                                </span>
                              )}
                            </span>
                          </button>

                          <div
                            className={`flex items-center gap-0.5 shrink-0 transition ${
                              isActive
                                ? "opacity-100"
                                : "opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
                            }`}
                          >
                            {showingArchivedSessions && (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onRestoreSession(s.id);
                                }}
                                className="p-1.5 rounded text-[var(--text-muted)] hover:text-emerald-500 cursor-pointer"
                                title="Restore conversation"
                                aria-label="Restore conversation"
                              >
                                <RotateCcw className="h-3.5 w-3.5" />
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                startEditing(s);
                              }}
                              className="p-1.5 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                              title="Rename conversation"
                              aria-label="Rename conversation"
                            >
                              <Edit2 className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setConfirmDeleteId(s.id);
                              }}
                              className="p-1.5 rounded text-[var(--text-muted)] hover:text-red-500 cursor-pointer"
                              title={showingArchivedSessions ? "Delete conversation" : "Archive or delete conversation"}
                              aria-label="Delete conversation"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </>
                      )}
                    </div>
                  );
                })}
              </div>
            ))
          )}
        </div>

        {/* ChatGPT-style User Profile Row at Bottom */}
        <div className="p-3 border-t border-[var(--border-color)] relative shrink-0" ref={menuRef}>
          {isProfileMenuOpen && (
            <div className="absolute bottom-full left-3 right-3 mb-2 rounded-2xl border border-[var(--border-color)] bg-[var(--bg-elevated)] p-2 shadow-2xl z-50 animate-in fade-in slide-in-from-bottom-2 duration-150">
              {isAuthenticated && user ? (
                <div className="p-2.5 mb-1.5 rounded-xl bg-[var(--bg-panel)] border border-[var(--border-color)]">
                  <div className="flex items-center gap-2.5">
                    <div className="h-9 w-9 rounded-full bg-indigo-600 flex items-center justify-center text-white font-bold text-sm shadow-sm shrink-0">
                      {user.full_name ? user.full_name.charAt(0).toUpperCase() : "U"}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="text-xs font-semibold text-[var(--text-primary)] truncate flex items-center gap-1.5">
                        <span className="truncate">{user.full_name}</span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-500 dark:text-indigo-400 font-medium border border-indigo-500/25 shrink-0">
                          {user.role}
                        </span>
                      </div>
                      <div className="text-[11px] text-[var(--text-secondary)] truncate">{user.email}</div>
                    </div>
                  </div>
                </div>
              ) : null}

              <div className="space-y-0.5 text-xs text-[var(--text-primary)]">
                {isAuthenticated && (
                  <button
                    type="button"
                    onClick={() => {
                      setIsProfileMenuOpen(false);
                      setIsSettingsModalOpen(true);
                    }}
                    className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                  >
                    <Settings className="h-4 w-4 text-[var(--text-secondary)]" />
                    <span>Settings & Profile</span>
                  </button>
                )}

                <button
                  type="button"
                  onClick={toggleTheme}
                  className="w-full flex items-center justify-between px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                >
                  <div className="flex items-center gap-2.5">
                    {theme === "dark" ? (
                      <Sun className="h-4 w-4 text-amber-500" />
                    ) : (
                      <Moon className="h-4 w-4 text-indigo-500" />
                    )}
                    <span>Appearance</span>
                  </div>
                  <span className="text-[11px] text-[var(--text-secondary)] capitalize">{theme} mode</span>
                </button>

                <div className="h-px bg-[var(--border-color)] my-1" />

                <Link
                  href="/colleges"
                  className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                  onClick={() => {
                    setIsProfileMenuOpen(false);
                    onCloseMobile?.();
                  }}
                >
                  <Building2 className="h-4 w-4 text-[var(--text-secondary)]" />
                  <span>Browse Colleges</span>
                </Link>

                <Link
                  href="/registration-status"
                  className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                  onClick={() => {
                    setIsProfileMenuOpen(false);
                    onCloseMobile?.();
                  }}
                >
                  <Clock className="h-4 w-4 text-[var(--text-secondary)]" />
                  <span>Track Status</span>
                </Link>

                <Link
                  href="/register-college/"
                  className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] transition text-left cursor-pointer"
                  onClick={() => {
                    setIsProfileMenuOpen(false);
                    onCloseMobile?.();
                  }}
                >
                  <ShieldCheck className="h-4 w-4 text-[var(--text-secondary)]" />
                  <span>Register College</span>
                </Link>

                <div className="h-px bg-[var(--border-color)] my-1" />

                {isAuthenticated ? (
                  <button
                    type="button"
                    onClick={() => {
                      setIsProfileMenuOpen(false);
                      logout();
                    }}
                    className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-red-500/10 text-red-500 transition text-left cursor-pointer"
                  >
                    <LogOut className="h-4 w-4" />
                    <span>Log out</span>
                  </button>
                ) : (
                  <Link
                    href="/login"
                    className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg hover:bg-[var(--hover-subtle)] text-indigo-500 font-medium transition text-left cursor-pointer"
                    onClick={() => {
                      setIsProfileMenuOpen(false);
                      onCloseMobile?.();
                    }}
                  >
                    <UserIcon className="h-4 w-4" />
                    <span>Sign In / Create Account</span>
                  </Link>
                )}
              </div>
            </div>
          )}

          <button
            type="button"
            onClick={() => setIsProfileMenuOpen(!isProfileMenuOpen)}
            className={`w-full flex items-center justify-between p-2 rounded-xl transition cursor-pointer select-none ${
              isProfileMenuOpen
                ? "bg-[var(--bg-panel)] border border-[var(--border-color)]"
                : "bg-transparent hover:bg-[var(--hover-subtle)]"
            }`}
          >
            <div className="flex items-center gap-2.5 min-w-0">
              {isAuthenticated && user ? (
                <div className="h-8 w-8 rounded-full bg-indigo-600 flex items-center justify-center text-white font-semibold text-xs shrink-0 shadow-sm">
                  {user.full_name ? user.full_name.charAt(0).toUpperCase() : "U"}
                </div>
              ) : (
                <div className="h-8 w-8 rounded-full bg-[var(--bg-panel)] border border-[var(--border-color)] flex items-center justify-center text-[var(--text-secondary)] shrink-0">
                  <UserIcon className="h-4 w-4" />
                </div>
              )}
              <div className="text-left min-w-0 flex-1">
                <div className="text-xs font-medium text-[var(--text-primary)] truncate">
                  {isAuthenticated && user ? user.full_name : "Guest User"}
                </div>
                <div className="text-[10px] text-[var(--text-secondary)] truncate">
                  {isAuthenticated && user ? (user.email || user.role) : "Click for options"}
                </div>
              </div>
            </div>
            <MoreHorizontal className="h-4 w-4 text-[var(--text-secondary)] shrink-0 ml-1" />
          </button>
        </div>
          </>
        )}
      </aside>

      <UserProfileModal
        isOpen={isSettingsModalOpen}
        onClose={() => setIsSettingsModalOpen(false)}
        user={user}
        onLogout={logout}
      />
    </>
  );
}
