"use client";

import React, { useEffect, useState } from "react";
import { superAdminService } from "@/services/super-admin-service";
import { AnswerQualityAnalytics, UsageAnalytics } from "@/types/admin";
import { DashboardCard } from "@/components/DashboardCard";
import {
  BarChart3,
  Coins,
  Cpu,
  Clock,
  Zap,
  TrendingUp,
  RefreshCw,
  Building2,
  ShieldCheck,
} from "lucide-react";

export default function AnalyticsPage() {
  const initialData = typeof window !== "undefined" ? superAdminService.getCachedUsageAnalytics?.("30D") : null;
  const [analytics, setAnalytics] = useState<UsageAnalytics | null>(initialData || null);
  const [qualityAnalytics, setQualityAnalytics] = useState<AnswerQualityAnalytics | null>(null);
  const [isQualityLoading, setIsQualityLoading] = useState(true);
  const [qualityLoadError, setQualityLoadError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(!initialData);
  const [timeRange, setTimeRange] = useState("30D");
  const [loadError, setLoadError] = useState<string | null>(null);

  const fetchAnalytics = async () => {
    const cached = typeof window !== "undefined" ? superAdminService.getCachedUsageAnalytics?.(timeRange) : null;
    if (cached) {
      setAnalytics(cached);
      setIsLoading(false);
    } else if (!analytics) {
      setIsLoading(true);
    }
    setLoadError(null);
    setQualityLoadError(null);
    setIsQualityLoading(true);
    try {
      const [res, qualityRes] = await Promise.all([
        superAdminService.getUsageAnalytics(timeRange),
        superAdminService.getAnswerQualityAnalytics(timeRange).catch((error) => {
          console.warn("Failed to load answer-quality analytics:", error);
          setQualityLoadError("Answer-quality analytics are unavailable.");
          return null;
        }),
      ]);
      if (res.success && res.data) {
        setAnalytics(res.data);
      } else {
        setLoadError(res.message || "Analytics could not be loaded.");
      }
      if (qualityRes?.success && qualityRes.data) {
        setQualityAnalytics(qualityRes.data);
      } else if (qualityRes && !qualityRes.success) {
        console.warn(
          "Answer-quality analytics could not be loaded:",
          qualityRes.message
        );
        setQualityAnalytics(null);
        setQualityLoadError(
          qualityRes.message || "Answer-quality analytics are unavailable."
        );
      }
    } catch (err) {
      console.error("Failed to load analytics:", err);
      setLoadError("Analytics could not be loaded. Please refresh and try again.");
    } finally {
      setIsLoading(false);
      setIsQualityLoading(false);
    }
  };

  useEffect(() => {
    fetchAnalytics();
  }, [timeRange]);

  const data = analytics || {
    total_queries: 0,
    total_tokens: 0,
    prompt_tokens: 0,
    completion_tokens: 0,
    average_latency_ms: 0,
    fallback_rate_percent: 0,
    estimated_cost_usd: 0,
    top_colleges: [],
    source_distribution: {},
  };
  const sourceDistribution = data.source_distribution || {};

  return (
    <div className="max-w-7xl mx-auto space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-[#F5F5F5] tracking-tight flex items-center gap-2">
            <BarChart3 className="h-5 w-5 text-[#6366F1]" />
            AI Telemetry & Token Analytics
          </h1>
          <p className="text-xs text-[#A1A1AA] mt-1">
            Platform-wide resource consumption, LLM invocation volume, latency profiles, and institutional costs.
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
                    ? "bg-[#6366F1] text-white"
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

      {isLoading ? (
        <div className="flex items-center justify-center py-24 text-xs text-[#A1A1AA]">
          <div className="flex flex-col items-center gap-3">
            <div className="w-6 h-6 border-2 border-[#6366F1] border-t-transparent rounded-full animate-spin" />
            <span>Aggregating platform AI telemetry and token consumption...</span>
          </div>
        </div>
      ) : (
        <>
          {loadError && <div className="mb-4 p-3 rounded-lg border border-[#EF4444]/30 bg-[#EF4444]/10 text-xs text-[#FCA5A5]" role="alert">{loadError}</div>}
          {/* Metric Cards Grid */}
          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-4">
            <DashboardCard
              title="Total Queries"
              value={data.total_queries ?? 0}
              subtitle="Chatbot questions"
              icon={<Cpu className="h-5 w-5" />}
              iconColor="text-[#6366F1] bg-[#6366F1]/10"
            />

            <DashboardCard
              title="Total Tokens"
              value={(data.total_tokens ?? 0).toLocaleString()}
              subtitle="Processed volume"
              icon={<Coins className="h-5 w-5" />}
              iconColor="text-[#10B981] bg-[#10B981]/10"
            />

            <DashboardCard
              title="Avg Latency"
              value={`${data.average_latency_ms ?? 0} ms`}
              subtitle="Response latency"
              trend="Target: <300ms"
              trendUp={true}
              icon={<Clock className="h-5 w-5" />}
              iconColor="text-[#F59E0B] bg-[#F59E0B]/10"
            />

            <DashboardCard
              title="Offline Grounded Fallback"
              value={`${data.fallback_rate_percent ?? 0}%`}
              subtitle="Requests grounded locally after provider failure"
              trend="Observed provider-unavailable fallback"
              trendUp={true}
              icon={<Zap className="h-5 w-5" />}
              iconColor="text-[#EC4899] bg-[#EC4899]/10"
            />

            <DashboardCard
              title="Estimated Cost"
              value={data.estimated_cost_usd == null ? "Unavailable" : `$${data.estimated_cost_usd.toFixed(4)}`}
              subtitle="Provider attribution is not recorded"
              icon={<TrendingUp className="h-5 w-5" />}
              iconColor="text-[#06B6D4] bg-[#06B6D4]/10"
            />
          </div>

          <section
            className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4"
            aria-labelledby="answer-quality-title"
          >
            <div>
              <h2 id="answer-quality-title" className="text-sm font-semibold text-[#F5F5F5]">
                Sampled Answer Quality
              </h2>
              <p className="mt-1 text-xs text-[#A1A1AA]">
                Async AI rubric scores for a stable 5% sample. Scores are subjective indicators, not correctness probabilities.
              </p>
            </div>
            {isQualityLoading ? (
              <p className="text-xs text-[#A1A1AA]">Loading quality aggregates...</p>
            ) : qualityLoadError ? (
              <p className="text-xs text-[#FCA5A5]" role="alert">{qualityLoadError}</p>
            ) : qualityAnalytics && qualityAnalytics.evaluated_answers > 0 ? (
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                {[
                  ["Relevance", qualityAnalytics.average_relevance_score],
                  ["Completeness", qualityAnalytics.average_completeness_score],
                  ["Evidence support", qualityAnalytics.average_evidence_support_score],
                ].map(([label, score]) => (
                  <div key={String(label)} className="rounded-lg border border-[#2A2A30] bg-[#0B0B0D] p-4">
                    <p className="text-xs text-[#A1A1AA]">{label}</p>
                    <p className="mt-1 text-lg font-semibold text-[#F5F5F5]">
                      {typeof score === "number" ? `${score.toFixed(1)} / 100` : "Not available"}
                    </p>
                  </div>
                ))}
                <p className="sm:col-span-3 text-xs text-[#71717A]">
                  {qualityAnalytics.evaluated_answers} answers evaluated ·{" "}
                  {qualityAnalytics.evidence_supported_answers} verified answers included evidence scoring ·{" "}
                  {qualityAnalytics.evaluator_version}
                </p>
              </div>
            ) : (
              <p className="text-xs text-[#71717A]">
                No sampled evaluations are available for this period yet.
              </p>
            )}
          </section>

          {/* Breakdown Grids */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Top College Consumers */}
            <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114]">
              <h3 className="text-sm font-semibold text-[#F5F5F5] mb-1 flex items-center gap-2">
                <Building2 className="h-4 w-4 text-[#6366F1]" />
                Tenant Consumption Breakdown
              </h3>
              <p className="text-xs text-[#A1A1AA] mb-4">
                Colleges with the highest student query volume
              </p>

              <div className="space-y-4">
                {(data.top_colleges || []).map((c, idx) => (
                  <div key={idx} className="space-y-1.5">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium text-[#F5F5F5]">{c.name}</span>
                      <span className="font-mono text-[#A1A1AA]">
                        {(c.queries ?? 0).toLocaleString()} queries{typeof c.tokens === "number" ? ` (${c.tokens.toLocaleString()} tokens)` : ""}
                      </span>
                    </div>
                    <div className="w-full h-2 rounded-full bg-[#1F1F23] overflow-hidden">
                      <div
                        className="h-full bg-[#6366F1] rounded-full transition-all duration-500"
                        style={{ width: `${c.percent ?? 0}%` }}
                      />
                    </div>
                    <span className="text-[10px] text-[#71717A] text-right block">
                      {c.percent ?? 0}% of total platform queries
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {/* Observed answer source distribution */}
            <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114]">
              <h3 className="text-sm font-semibold text-[#F5F5F5] mb-1 flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-[#10B981]" />
                Answer Source Distribution
              </h3>
              <p className="text-xs text-[#A1A1AA] mb-4">
                Stored assistant messages grouped by their recorded evidence label for {timeRange}.
              </p>
              <div className="space-y-3 text-xs">
                {Object.entries(sourceDistribution).length ? Object.entries(sourceDistribution).map(([source, count]) => (
                  <div key={source} className="flex items-center justify-between rounded-lg border border-[#2A2A30] bg-[#0B0B0D] p-3">
                    <span className="font-medium text-[#D4D4D8]">{source.replaceAll("_", " ")}</span>
                    <span className="font-mono text-[#F5F5F5]">{count.toLocaleString()}</span>
                  </div>
                )) : <p className="rounded-lg border border-[#2A2A30] p-3 text-[#A1A1AA]">No assistant answer records are available in this range.</p>}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
