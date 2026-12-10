"use client";

import React, { ReactNode } from "react";
import { AlertCircle, CheckCircle2, Inbox, RefreshCw } from "lucide-react";

export function LoadingState({
  message = "Loading data...",
  accent = "indigo",
}: {
  message?: string;
  accent?: "indigo" | "emerald";
}) {
  return (
    <div className="flex items-center justify-center py-16 px-4 text-xs sm:text-sm text-[var(--text-secondary)]">
      <div className="flex flex-col items-center gap-3 text-center">
        <div
          className={`w-6 h-6 border-2 border-t-transparent rounded-full animate-spin ${
            accent === "emerald" ? "border-emerald-500" : "border-indigo-500"
          }`}
        />
        <span>{message}</span>
      </div>
    </div>
  );
}

export function EmptyState({
  title = "No records found",
  description,
  icon,
  action,
}: {
  title?: string;
  description?: string;
  icon?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="rounded-xl border border-dashed border-[var(--border-color)] bg-[var(--bg-panel)] py-12 px-4 text-center flex flex-col items-center justify-center gap-2">
      <div className="h-10 w-10 rounded-full bg-[var(--bg-input)] border border-[var(--border-color)] flex items-center justify-center text-[var(--text-muted)] mb-1">
        {icon || <Inbox className="h-5 w-5" />}
      </div>
      <p className="text-sm font-medium text-[var(--text-primary)]">{title}</p>
      {description && (
        <p className="text-xs text-[var(--text-secondary)] max-w-md">{description}</p>
      )}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

export function ErrorState({
  message = "Unable to load data.",
  onRetry,
}: {
  message?: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs sm:text-sm text-red-600 dark:text-red-300"
    >
      <div className="flex items-start gap-2.5 min-w-0">
        <AlertCircle className="h-4 w-4 shrink-0 mt-0.5 text-red-500" />
        <span className="break-words">{message}</span>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg border border-red-500/30 bg-red-500/10 hover:bg-red-500/20 text-xs font-medium transition shrink-0 min-h-[36px]"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          <span>Retry</span>
        </button>
      )}
    </div>
  );
}

export function SuccessBanner({ message }: { message: string }) {
  return (
    <div
      role="status"
      className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3.5 flex items-center gap-2.5 text-xs sm:text-sm text-emerald-700 dark:text-emerald-300"
    >
      <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
      <span>{message}</span>
    </div>
  );
}
