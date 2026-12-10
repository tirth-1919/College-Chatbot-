"use client";

import React, { ReactNode } from "react";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";

interface DashboardCardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  icon: ReactNode;
  iconColor?: string;
  trend?: string;
  trendUp?: boolean;
  href?: string;
}

export function DashboardCard({
  title,
  value,
  subtitle,
  icon,
  iconColor = "text-indigo-500 bg-indigo-500/10",
  trend,
  trendUp,
  href,
}: DashboardCardProps) {
  const CardContent = (
    <div className="p-4 sm:p-5 rounded-xl border border-[var(--border-color)] bg-[var(--bg-panel)] hover:border-indigo-500/40 transition-all relative group flex flex-col justify-between h-full">
      <div className="flex items-start justify-between mb-3">
        <div className={`p-2.5 rounded-lg ${iconColor}`}>
          {icon}
        </div>
        {href && (
          <div className="text-[var(--text-muted)] group-hover:text-[var(--text-primary)] group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-transform">
            <ArrowUpRight className="h-4 w-4" />
          </div>
        )}
      </div>

      <div className="min-w-0">
        <span className="text-xl sm:text-2xl font-bold text-[var(--text-primary)] tracking-tight block truncate">
          {value}
        </span>
        <span className="text-xs font-medium text-[var(--text-secondary)] block mt-0.5">
          {title}
        </span>
      </div>

      {(subtitle || trend) && (
        <div className="mt-3 pt-3 border-t border-[var(--border-color)] flex items-center justify-between gap-2 text-[11px]">
          {subtitle && <span className="text-[var(--text-muted)] truncate">{subtitle}</span>}
          {trend && (
            <span
              className={`font-medium shrink-0 ${
                trendUp === true
                  ? "text-emerald-500"
                  : trendUp === false
                  ? "text-red-500"
                  : "text-[var(--text-secondary)]"
              }`}
            >
              {trend}
            </span>
          )}
        </div>
      )}
    </div>
  );

  if (href) {
    return (
      <Link href={href} className="block h-full">
        {CardContent}
      </Link>
    );
  }

  return CardContent;
}
