"use client";

import React, { useEffect, useState } from "react";
import { collegeAdminService } from "@/services/college-admin-service";
import { CollegeAnalytics, CollegeIntentAnalytics } from "@/types/college-admin";
import { DashboardCard } from "@/components/DashboardCard";
import {
  BarChart3,
  MessageSquare,
  Star,
  RefreshCw,
  HelpCircle,
  TrendingUp,
  FileText,
  ShieldCheck,
  AlertCircle,
} from "lucide-react";

export default function CollegeAnalyticsPage() {
  const [analytics, setAnalytics] = useState<CollegeAnalytics | null>(null);
  const [intentAnalytics, setIntentAnalytics] = useState<CollegeIntentAnalytics | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [timeRange, setTimeRange] = useState("30D");
  const [loadError, setLoadError] = useState<string | null>(null);

  const fetchAnalytics = async () => {
    setIsLoading(true);
    setAnalytics(null);
    setIntentAnalytics(null);
    setLoadError(null);
    try {
      const [res, intentRes] = await Promise.all([
        collegeAdminService.getAnalytics(timeRange),
        collegeAdminService.getIntentAnalytics(timeRange).catch((error) => {
          console.warn("Failed to load college intent analytics:", error);
          return null;
        }),
      ]);
      if (res.success && res.data) {
        setAnalytics(res.data);
      } else {
        setLoadError(res.message || "Analytics could not be loaded.");
      }

      if (intentRes?.success && intentRes.data) {
        setIntentAnalytics(intentRes.data);
      } else if (intentRes && !intentRes.success) {
        console.warn(
          "College intent analytics could not be loaded:",
          intentRes.message
        );
      }
    } catch (err) {
      console.error("Failed to load college analytics:", err);
      setLoadError("Analytics could not be loaded. Please refresh and try again.");
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    fetchAnalytics();
  }, [timeRange]);

  const data = analytics || {
    total_queries: 0,
    popular_questions: [],
    frequent_questions: [],
    unanswered_questions: [],
    source_usage: {},
    source_distribution: {},
    badge_distribution: {},
    satisfaction_score: 0,
    positive_feedback_count: 0,
    negative_feedback_count: 0,
  };
  const popularQuestions = data.popular_questions || data.frequent_questions || [];
  const unansweredQuestions = data.unanswered_questions || [];
  const hasFeedback = (data.positive_feedback_count || 0) + (data.negative_feedback_count || 0) > 0;
  const answerDistribution = data.badge_distribution || data.source_distribution || {};
  const intentCategories = [...(intentAnalytics?.categories ?? [])].sort(
    (left, right) => right.question_count - left.question_count
  );
  const maxIntentCount = Math.max(
    1,
    ...intentCategories.map((item) => item.question_count)
  );
  const heatmap = data.peak_usage_heatmap || [];
  const heatmapMax = Math.max(1, ...heatmap.map((cell) => cell.question_count));
  const weekdayNames = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const heatmapByCell = new Map(
    heatmap.map((cell) => [`${cell.weekday}:${cell.hour}`, cell.question_count])
  );

  return (
    <div className="max-w-7xl mx-auto space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-[#F5F5F5] tracking-tight flex items-center gap-2">
            <BarChart3 className="h-5 w-5 text-[#10B981]" />
            Institutional Telemetry & Student Analytics
          </h1>
          <p className="text-xs text-[#A1A1AA] mt-1">
            Analyze chatbot question frequency, trending student topics, satisfaction scores, and unaddressed inquiry topics.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <div className="flex items-center rounded-lg border border-[#2A2A30] bg-[#111114] p-1 text-xs">
            {["TODAY", "7D", "30D", "90D"].map((range) => (
              <button
                key={range}
                onClick={() => setTimeRange(range)}
                className={`px-3 py-1 rounded-md font-medium transition ${
                  timeRange === range
                    ? "bg-[#10B981] text-white"
                    : "text-[#A1A1AA] hover:text-[#F5F5F5]"
                }`}
              >
                {range}
              </button>
            ))}
          </div>

          <button
            onClick={fetchAnalytics}
            className="p-2 rounded-lg border border-[#2A2A30] bg-[#111114] text-[#A1A1AA] hover:text-[#F5F5F5] transition"
            title="Refresh analytics"
          >
            <RefreshCw className="h-4 w-4" />
          </button>
        </div>
      </div>

      {isLoading && <div className="text-xs text-[#A1A1AA]" role="status">Loading analytics for {timeRange}…</div>}
      {loadError && <div className="p-3 rounded-lg border border-[#EF4444]/30 bg-[#EF4444]/10 text-xs text-[#FCA5A5]" role="alert">{loadError}</div>}

      {/* Metric Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <DashboardCard
          title="Total Student Inquiries"
          value={data.total_queries}
          subtitle={`Scoped to selected ${timeRange} range`}
          icon={<MessageSquare className="h-5 w-5" />}
          iconColor="text-[#10B981] bg-[#10B981]/10"
        />

        <DashboardCard
          title="Satisfaction Rating"
          value={hasFeedback ? `${data.satisfaction_score ?? data.satisfaction_rate ?? 0} / 5.0` : "No ratings"}
          subtitle="Ratings in selected date range"
          trend={hasFeedback ? "Based on student feedback" : "No feedback in range"}
          trendUp={hasFeedback}
          icon={<Star className="h-5 w-5" />}
          iconColor="text-[#F59E0B] bg-[#F59E0B]/10"
        />

        <DashboardCard
          title="Identified Knowledge Gaps"
          value={unansweredQuestions.length}
          subtitle="Questions requiring new circulars"
          trend={unansweredQuestions.length > 0 ? "Review Needed" : "None in range"}
          trendUp={unansweredQuestions.length === 0}
          icon={<AlertCircle className="h-5 w-5" />}
          iconColor="text-[#EF4444] bg-[#EF4444]/10"
        />
      </div>

      <section className="grid grid-cols-1 lg:grid-cols-2 gap-6" aria-label="Usage and answer health">
        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-[#F5F5F5]">Peak Usage Heatmap</h2>
            <p className="mt-1 text-xs text-[#A1A1AA]">Student questions by local weekday and hour, trailing 7 days.</p>
          </div>
          <div className="space-y-2" role="img" aria-label="Question volume heatmap by weekday and hour">
            {weekdayNames.map((day, weekday) => (
              <div key={day} className="flex items-center gap-2">
                <span className="w-7 text-[10px] text-[#A1A1AA]">{day}</span>
                <div className="grid flex-1 gap-1" style={{ gridTemplateColumns: "repeat(24, minmax(0, 1fr))" }}>
                  {Array.from({ length: 24 }, (_, hour) => {
                    const count = heatmapByCell.get(`${weekday}:${hour}`) || 0;
                    const intensity = count ? Math.max(0.18, count / heatmapMax) : 0;
                    return (
                      <span
                        key={hour}
                        title={`${day} ${hour}:00 - ${count} questions`}
                        className="h-3 rounded-sm bg-[#10B981]"
                        style={{ opacity: intensity }}
                      />
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
          <div className="flex justify-between pl-9 text-[9px] text-[#71717A]">
            <span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>23:00</span>
          </div>
        </div>

        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-[#F5F5F5]">Engagement & RAG Health</h2>
            <p className="mt-1 text-xs text-[#A1A1AA]">Aggregate activity and evidence-grounding metrics for this college.</p>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="rounded-xl bg-[#0B0B0D] border border-[#2A2A30] p-3">
              <span className="text-[10px] text-[#A1A1AA] block">Engagement activity index</span>
              <strong className="text-lg text-[#F5F5F5]">{data.engagement_score == null ? "No data" : `${data.engagement_score}/100`}</strong>
              <span className="block text-[9px] text-[#71717A]">45% returning + 35% multi-turn + 20% feedback participation; {data.engagement_active_students || 0} students</span>
            </div>
            <div className="rounded-xl bg-[#0B0B0D] border border-[#2A2A30] p-3">
              <span className="text-[10px] text-[#A1A1AA] block">Evidence-grounded answer rate</span>
              <strong className="text-lg text-[#F5F5F5]">{data.rag_grounded_answer_rate == null ? "No data" : `${data.rag_grounded_answer_rate}%`}</strong>
              <span className="block text-[9px] text-[#71717A]">{data.rag_grounded_answers || 0} / {data.rag_assistant_answers || 0} assistant answers</span>
            </div>
          </div>
          {data.knowledge_suggestions?.length ? (
            <div className="space-y-2" aria-label="Actionable knowledge suggestions">
              {data.knowledge_suggestions.map((suggestion) => (
                <p key={suggestion} className="rounded-lg border border-[#F59E0B]/20 bg-[#F59E0B]/5 p-2 text-xs text-[#FCD34D]">{suggestion}</p>
              ))}
            </div>
          ) : (
            <p className="text-xs text-[#A1A1AA]">Knowledge coverage suggestions will appear when the data indicates a review opportunity.</p>
          )}
        </div>
      </section>

      <section
        className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4"
        aria-labelledby="intent-analytics-title"
      >
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 id="intent-analytics-title" className="text-sm font-semibold text-[#F5F5F5]">
              Student Question Intents
            </h2>
            <p className="mt-1 text-xs text-[#A1A1AA]">
              College-scoped aggregate only; individual questions are not shown.
            </p>
          </div>
          <span className="text-xs text-[#A1A1AA]">
            {intentAnalytics?.total_questions ?? 0} classified
          </span>
        </div>

        {intentCategories.length > 0 ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-3">
            {intentCategories.map((item) => (
              <div key={item.intent} className="space-y-1">
                <div className="flex justify-between gap-3 text-xs">
                  <span className="text-[#D4D4D8]">{item.intent.replaceAll("_", " ")}</span>
                  <span className="font-mono text-[#A1A1AA]">
                    {item.question_count} · {item.percentage}%
                  </span>
                </div>
                <div className="h-1.5 rounded-full bg-[#1F1F23] overflow-hidden">
                  <div
                    className="h-full rounded-full bg-[#10B981]"
                    style={{ width: `${(item.question_count / maxIntentCount) * 100}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs text-[#71717A]">
            Intent data is unavailable for this period. Refresh to try again.
          </p>
        )}
      </section>

      {/* Two Column Grid: Popular Inquiries & Unanswered Inquiries */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Popular Questions */}
        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
              <TrendingUp className="h-4 w-4 text-[#10B981]" />
              Most Frequently Asked Questions
            </h3>
            <span className="text-[10px] text-[#71717A] uppercase font-mono">Volume</span>
          </div>

          <div className="divide-y divide-[#1F1F23]">
            {popularQuestions.length > 0 ? popularQuestions.map((q, idx) => {
              const queryText = (q as any).query || (q as any).question || "";
              return (
                <div key={idx} className="py-3 flex items-center justify-between text-xs gap-3">
                  <span className="text-[#D4D4D8] font-medium leading-relaxed">
                    {idx + 1}. {queryText}
                  </span>
                  <span className="font-mono text-[11px] px-2 py-0.5 rounded bg-[#1F1F23] text-[#10B981] font-semibold shrink-0">
                    {q.count} asks
                  </span>
                </div>
              );
            }) : <p className="py-6 text-xs text-[#71717A]">No student questions in this date range.</p>}
          </div>
        </div>

        {/* Unanswered Questions (Knowledge Gaps) */}
        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
              <HelpCircle className="h-4 w-4 text-[#F59E0B]" />
              Questions Requiring College Knowledge
            </h3>
            <span className="text-[10px] text-[#F59E0B] font-mono">Tier 5 Escalations</span>
          </div>
          <p className="text-xs text-[#A1A1AA]">
            Topics students inquired about where verified documents or crawled pages were missing:
          </p>

          <div className="space-y-3">
            {unansweredQuestions.length > 0 ? unansweredQuestions.map((uq, idx) => {
              const questionText = typeof uq === "string" ? uq : (uq as any).query || (uq as any).question || "";
              const occurrenceCount = typeof uq === "object" ? (uq as any).count || (uq as any).occurrence_count : 0;
              const count = occurrenceCount ? `(${occurrenceCount} asks)` : "";
              return (
                <div
                  key={idx}
                  className="p-3.5 rounded-xl bg-[#0B0B0D] border border-[#1F1F23] flex items-start justify-between gap-2.5 text-xs"
                >
                  <div className="flex items-start gap-2.5">
                    <div className="w-1.5 h-1.5 rounded-full bg-[#F59E0B] mt-1.5 shrink-0" />
                    <span className="text-[#D4D4D8] italic">&ldquo;{questionText}&rdquo;</span>
                  </div>
                  {count && (
                    <span className="text-[10px] font-mono text-[#F59E0B] bg-[#F59E0B]/10 px-2 py-0.5 rounded shrink-0">
                      {count}
                    </span>
                  )}
                </div>
              );
            }) : <p className="py-4 text-xs text-[#71717A]">No unanswered questions in this date range.</p>}
          </div>
        </div>
      </div>

      {/* Trust & Grounding Distribution */}
      {Object.keys(answerDistribution).length > 0 && (
        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-[#6366F1]" />
              Answer Grounding & Verification Distribution
            </h3>
            <span className="text-[10px] text-[#A1A1AA]">Based on verified queries</span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 pt-2">
            {Object.entries(answerDistribution).map(([label, count]) => (
              <div key={label} className="p-3 rounded-xl bg-[#0B0B0D] border border-[#2A2A30]">
                <span className="text-[10px] text-[#A1A1AA] font-semibold block uppercase">{label.replaceAll("_", " ")}</span>
                <span className="text-lg font-bold text-[#F5F5F5]">{count}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

