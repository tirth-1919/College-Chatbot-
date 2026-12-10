"use client";

import {
  Globe,
  Trash2,
  ArrowLeftRight,
  LifeBuoy,
  Menu,
  PanelLeftOpen,
} from "lucide-react";
import { SupportedLanguage } from "@/hooks/use-translation";
import { ThemeToggle } from "@/components/ThemeToggle";

interface ChatHeaderProps {
  collegeName: string;
  currentLang: SupportedLanguage;
  onLanguageChange: (lang: SupportedLanguage) => void;
  onClearSession: () => void;
  onOpenSupport?: () => void;
  onOpenSwitchCollege?: () => void;
  onOpenMenu?: () => void;
  desktopCollapsed?: boolean;
  onToggleDesktopSidebar?: () => void;
}

export function ChatHeader({
  collegeName,
  currentLang,
  onLanguageChange,
  onClearSession,
  onOpenSupport,
  onOpenSwitchCollege,
  onOpenMenu,
  desktopCollapsed = false,
  onToggleDesktopSidebar,
}: ChatHeaderProps) {
  if (!collegeName && !onOpenMenu && !(desktopCollapsed && onToggleDesktopSidebar)) {
    return null;
  }

  return (
    <header className="px-3 sm:px-5 py-2.5 border-b border-[var(--border-color)] bg-[var(--bg-main)] flex flex-wrap items-center justify-between gap-2 sm:gap-3 shrink-0">
      {/* Left: Sidebar Toggle + Connected College + Switch College */}
      <div className="flex items-center gap-2 sm:gap-3 min-w-0">
        {onOpenMenu && (
          <button
            type="button"
            onClick={onOpenMenu}
            className="lg:hidden h-11 w-11 shrink-0 flex items-center justify-center rounded-xl border border-[var(--border-color)] bg-[var(--bg-panel)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)] transition"
            aria-label="Open conversation menu"
          >
            <Menu className="h-5 w-5" />
          </button>
        )}

        {desktopCollapsed && onToggleDesktopSidebar && (
          <button
            type="button"
            onClick={onToggleDesktopSidebar}
            className="hidden lg:flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-panel)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)] transition"
            aria-label="Expand sidebar"
            title="Expand sidebar"
          >
            <PanelLeftOpen className="h-4 w-4" />
          </button>
        )}

        {collegeName && (
          <span className="text-sm font-semibold text-[var(--text-primary)] tracking-tight truncate max-w-[160px] sm:max-w-xs">
            {collegeName}
          </span>
        )}

        {onOpenSwitchCollege && collegeName && (
          <button
            type="button"
            onClick={onOpenSwitchCollege}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--hover-subtle)] border border-[var(--border-color)] bg-[var(--bg-panel)] transition shrink-0"
            title="Switch College"
          >
            <ArrowLeftRight className="h-3.5 w-3.5 text-indigo-500" />
            <span className="hidden sm:inline">Switch College</span>
          </button>
        )}
      </div>

      {/* Right: Language Selector & Utility Controls */}
      <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
        <ThemeToggle />

        <div className="flex items-center gap-1.5 px-2 sm:px-2.5 py-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--bg-panel)]">
          <Globe className="h-3.5 w-3.5 text-indigo-500 shrink-0" />
          <select
            value={currentLang}
            onChange={(e) => onLanguageChange(e.target.value as SupportedLanguage)}
            aria-label="Response language"
            className="bg-transparent text-xs text-[var(--text-primary)] focus:outline-none cursor-pointer max-w-[90px] sm:max-w-none"
          >
            <option value="en">English</option>
            <option value="hi">हिन्दी (Hindi)</option>
            <option value="gu">ગુજરાતી (Gujarati)</option>
            <option value="hinglish">Hinglish</option>
          </select>
        </div>

        {onOpenSupport && (
          <button
            type="button"
            onClick={onOpenSupport}
            className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--bg-panel)] text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-indigo-500/40 transition"
            title="Contact college helpdesk"
            aria-label="Contact college helpdesk"
          >
            <LifeBuoy className="h-3.5 w-3.5 text-indigo-500" />
            <span className="hidden sm:inline">Helpdesk</span>
          </button>
        )}

        {collegeName && (
          <button
            type="button"
            onClick={onClearSession}
            className="p-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-panel)] text-[var(--text-secondary)] hover:text-red-500 hover:bg-red-500/10 transition"
            title="Clear current messages"
            aria-label="Clear current messages"
          >
            <Trash2 className="h-4 w-4" />
          </button>
        )}
      </div>
    </header>
  );
}
