"use client";

import React, { ReactNode } from "react";

interface PageHeaderProps {
  title: string;
  description?: string;
  badge?: string;
  badgeTone?: "indigo" | "emerald" | "amber" | "neutral";
  eyebrow?: string;
  actions?: ReactNode;
}

const BADGE_STYLES: Record<NonNullable<PageHeaderProps["badgeTone"]>, string> = {
  indigo: "bg-indigo-500/10 text-indigo-500 border-indigo-500/20 dark:text-indigo-400",
  emerald: "bg-emerald-500/10 text-emerald-600 border-emerald-500/20 dark:text-emerald-400",
  amber: "bg-amber-500/10 text-amber-600 border-amber-500/20 dark:text-amber-400",
  neutral: "bg-[var(--bg-input)] text-[var(--text-secondary)] border-[var(--border-color)]",
};

export function PageHeader({
  title,
  description,
  badge,
  badgeTone = "indigo",
  eyebrow,
  actions,
}: PageHeaderProps) {
  return (
    <div className="p-4 sm:p-6 rounded-2xl border border-[var(--border-color)] bg-[var(--bg-panel)] flex flex-col lg:flex-row lg:items-center justify-between gap-4">
      <div className="min-w-0">
        {(badge || eyebrow) && (
          <div className="flex flex-wrap items-center gap-2 mb-1.5">
            {badge && (
              <span
                className={`text-[10px] font-mono uppercase tracking-wider px-2 py-0.5 rounded border ${BADGE_STYLES[badgeTone]}`}
              >
                {badge}
              </span>
            )}
            {eyebrow && (
              <span className="text-xs text-[var(--text-muted)]">{eyebrow}</span>
            )}
          </div>
        )}
        <h1 className="text-xl sm:text-2xl font-bold text-[var(--text-primary)] tracking-tight break-words">
          {title}
        </h1>
        {description && (
          <p className="text-xs sm:text-sm text-[var(--text-secondary)] mt-1 max-w-2xl">
            {description}
          </p>
        )}
      </div>

      {actions && (
        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          {actions}
        </div>
      )}
    </div>
  );
}
