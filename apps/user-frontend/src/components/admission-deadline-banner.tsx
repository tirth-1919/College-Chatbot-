"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { CalendarDays, X } from "lucide-react";
import {
  AdmissionDeadline,
  collegeService,
} from "@/services/college-service";

const DISMISSAL_DURATION_MS = 7 * 24 * 60 * 60 * 1000;

type Props = {
  collegeId: string | null;
};

export default function AdmissionDeadlineBanner({ collegeId }: Props) {
  const [deadlines, setDeadlines] = useState<AdmissionDeadline[]>([]);
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(new Set());
  const [now, setNow] = useState(Date.now());
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!collegeId) {
      setDeadlines([]);
      setDismissedIds(new Set());
      setError(null);
      return;
    }

    let cancelled = false;
    const storagePrefix = `admission-deadline-dismissed:${collegeId}:`;
    setError(null);
    collegeService
      .getAdmissionDeadlines(collegeId)
      .then((response) => {
        if (cancelled) return;
        if (!response.success || !response.data) {
          setDeadlines([]);
          setError(response.error || "Could not load admission deadlines.");
          return;
        }

        const currentTime = Date.now();
        const dismissed = new Set<string>();
        for (const deadline of response.data) {
          const key = `${storagePrefix}${deadline.id}`;
          const storedExpiry = localStorage.getItem(key);
          const expiresAt = Number(storedExpiry);
          if (expiresAt > currentTime) dismissed.add(deadline.id);
          else if (storedExpiry !== null) localStorage.removeItem(key);
        }
        setDeadlines(response.data);
        setDismissedIds(dismissed);
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        setDeadlines([]);
        setError(
          cause instanceof Error
            ? cause.message
            : "Could not load admission deadlines."
        );
      });

    return () => {
      cancelled = true;
    };
  }, [collegeId]);

  useEffect(() => {
    const interval = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(interval);
  }, []);

  const deadline = useMemo(
    () => deadlines.find((item) => !dismissedIds.has(item.id)),
    [deadlines, dismissedIds]
  );

  if (!collegeId) return null;
  if (error) {
    return (
      <p role="alert" className="mb-6 text-xs text-[#FCA5A5]">
        Admission deadline alerts are temporarily unavailable: {error}
      </p>
    );
  }
  if (!deadline) return null;

  const daysRemaining = Math.max(
    0,
    Math.ceil(
      (Date.parse(`${deadline.deadline_date}T00:00:00Z`) - now) /
        (24 * 60 * 60 * 1000)
    )
  );
  const deadlineLabel = new Date(
    `${deadline.deadline_date}T00:00:00`
  ).toLocaleDateString();

  const dismiss = () => {
    const key = `admission-deadline-dismissed:${collegeId}:${deadline.id}`;
    localStorage.setItem(key, String(Date.now() + DISMISSAL_DURATION_MS));
    setDismissedIds((previous) => new Set(previous).add(deadline.id));
  };

  return (
    <aside
      role="status"
      className="mb-8 flex flex-col gap-4 rounded-2xl border border-[#F59E0B]/30 bg-[#F59E0B]/10 p-5 text-[#F5F5F5] sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="flex items-start gap-3">
        <CalendarDays className="mt-0.5 h-5 w-5 shrink-0 text-[#F59E0B]" />
        <div>
          <p className="text-sm font-semibold">
            Upcoming admission deadline: {deadline.name}
          </p>
          <p className="mt-1 text-xs text-[#D4D4D8]">
            {deadline.course_name} · {deadlineLabel} ·{" "}
            {daysRemaining === 0
              ? "Due today"
              : `${daysRemaining} day${daysRemaining === 1 ? "" : "s"} left`}
          </p>
          <Link
            href="/chat"
            className="mt-2 inline-block text-xs font-medium text-[#FBBF24] hover:underline"
          >
            Ask about admissions
          </Link>
        </div>
      </div>
      <button
        type="button"
        onClick={dismiss}
        aria-label="Dismiss this admission deadline for 7 days"
        className="inline-flex items-center gap-1 self-end text-xs text-[#D4D4D8] hover:text-white sm:self-auto"
      >
        <X className="h-4 w-4" />
        Dismiss for 7 days
      </button>
    </aside>
  );
}
