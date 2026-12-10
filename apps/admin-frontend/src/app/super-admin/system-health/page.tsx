"use client";

import React, { useEffect, useState } from "react";
import { superAdminService } from "@/services/super-admin-service";
import { PlatformHealth } from "@/types/admin";
import { StatusBadge } from "@/components/StatusBadge";
import {
  HeartPulse,
  Database,
  Layers,
  HardDrive,
  Cpu,
  RefreshCw,
  CheckCircle,
  AlertTriangle,
  Zap,
} from "lucide-react";

export default function SystemHealthPage() {
  const [health, setHealth] = useState<PlatformHealth | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isProbing, setIsProbing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const fetchHealth = async () => {
    setIsProbing(true);
    setLoadError(null);
    try {
      const res = await superAdminService.getHealthMetrics();
      if (res.success && res.data) {
        setHealth(res.data);
      } else {
        setLoadError(res.error || res.message || "Health metrics could not be loaded.");
      }
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Health metrics could not be loaded.");
    } finally {
      setIsLoading(false);
      setIsProbing(false);
    }
  };

  useEffect(() => {
    fetchHealth();
    const refreshTimer = window.setInterval(() => {
      void fetchHealth();
    }, 30_000);
    return () => window.clearInterval(refreshTimer);
  }, []);

  const header = (
    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div>
        <h1 className="text-xl font-bold text-[#F5F5F5] tracking-tight flex items-center gap-2">
          <HeartPulse className="h-5 w-5 text-[#10B981]" />
          Infrastructure Telemetry & Health Probe
        </h1>
        <p className="text-xs text-[#A1A1AA] mt-1">
          Read-only checks for PostgreSQL, Storage, Redis, workers, Beat, SMTP, OCR, and observed Gemini health.
        </p>
      </div>

      <div className="flex items-center gap-3">
        <button
          onClick={fetchHealth}
          disabled={isProbing}
          className="flex items-center gap-2 px-3.5 py-2 rounded-lg border border-[#2A2A30] bg-[#111114] hover:bg-[#1F1F23] text-xs font-medium text-[#F5F5F5] transition"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${isProbing ? "animate-spin text-[#6366F1]" : ""}`} />
          <span>
            {isProbing ? "Probing Services..." : loadError && !health ? "Retry health check" : "Probe Infrastructure"}
          </span>
        </button>
      </div>
    </div>
  );

  if (!health) {
    return (
      <div className="max-w-7xl mx-auto space-y-6">
        {header}
        {isLoading || isProbing ? (
          <div
            role="status"
            className="flex items-center gap-3 rounded-xl border border-[#2A2A30] bg-[#111114] p-5 text-sm text-[#D4D4D8]"
          >
            <RefreshCw className="h-4 w-4 animate-spin text-[#6366F1]" />
            Loading infrastructure health metrics…
          </div>
        ) : (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-xl border border-amber-800/50 bg-amber-950/20 p-5 text-sm text-amber-200"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <p>{loadError || "Health metrics could not be loaded."}</p>
              <p className="mt-1 text-xs text-amber-100/70">
                No backend health status is available yet. Retry the health check.
              </p>
            </div>
          </div>
        )}
      </div>
    );
  }

  const data = health;

  return (
    <div className="max-w-7xl mx-auto space-y-6">
      {header}

      {loadError && (
        <div
          role="alert"
          className="flex items-start justify-between gap-3 rounded-xl border border-amber-800/50 bg-amber-950/20 p-4 text-sm text-amber-200"
        >
          <span>Health refresh failed: {loadError}. Showing the most recent successful results.</span>
          <button
            onClick={fetchHealth}
            disabled={isProbing}
            className="shrink-0 rounded-lg border border-amber-700/60 px-3 py-1 text-xs font-medium hover:bg-amber-900/30 disabled:opacity-50"
          >
            Retry
          </button>
        </div>
      )}

      {/* Main Status Banner */}
      <div className="p-4 sm:p-6 rounded-2xl border border-[var(--border-color)] bg-[var(--bg-panel)] flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="flex items-center gap-4">
          <div className="h-12 w-12 rounded-xl bg-[#10B981]/10 text-[#10B981] border border-[#10B981]/20 flex items-center justify-center">
            <CheckCircle className="h-6 w-6" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-lg font-bold text-[#F5F5F5]">
                {data.status === "HEALTHY" ? "Platform checks are healthy" : "Platform has degraded or unverified checks"}
              </span>
              <StatusBadge status={data.status} />
            </div>
            <span className="text-xs text-[#A1A1AA]">
              Last verified telemetry heartbeat: {new Date(data.timestamp).toLocaleString()}
            </span>
          </div>
        </div>
      </div>

      {/* Subsystems 2x2 Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        {/* PostgreSQL & pgvector */}
        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="p-2.5 rounded-xl bg-[#3B82F6]/10 text-[#3B82F6]">
                <Database className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-sm font-semibold text-[#F5F5F5]">
                  Supabase PostgreSQL & pgvector
                </h3>
                <span className="text-[11px] text-[#71717A]">
                  Primary relational & 768-dim vector store
                </span>
              </div>
            </div>
            <StatusBadge status={data.database.status} />
          </div>

          <div className="divide-y divide-[#1F1F23] text-xs">
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Database Engine:</span>
              <span className="font-mono text-[#F5F5F5]">{data.database.engine}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">pgvector Extension:</span>
              <span className="font-mono text-[#10B981] font-semibold">{data.database.pgvector}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">pgvector Version:</span>
              <span className="font-mono text-[#F5F5F5]">{data.database.pgvector_version ?? "Unavailable"}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Stored Vectors:</span>
              <span className="font-mono text-[#F5F5F5]">{data.database.vector_count?.toLocaleString() ?? "Unavailable"}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Vector Data / Index:</span>
              <span className="font-mono text-[#F5F5F5]">
                {data.database.vector_storage_mb == null ? "Unavailable" : `${data.database.vector_storage_mb} MB`}
                {data.database.vector_index_storage_mb == null ? " / —" : ` / ${data.database.vector_index_storage_mb} MB`}
              </span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Row Level Security (RLS):</span>
              <span className="font-mono text-[#F5F5F5]">{data.database.rls_enabled_tables == null ? "NOT VERIFIED" : `${data.database.rls_enabled_tables}/${data.database.public_table_count} enabled; ${data.database.rls_forced_tables} forced`}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Query Latency (SELECT 1):</span>
              <span className="font-mono text-[#F5F5F5]">{data.database.latency_ms == null ? "Unavailable" : `${data.database.latency_ms} ms`}</span>
            </div>
          </div>
        </div>

        {/* Redis Message Broker */}
        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="p-2.5 rounded-xl bg-[#EF4444]/10 text-[#EF4444]">
                <Layers className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-sm font-semibold text-[#F5F5F5]">
                  Redis Task Broker & Cache
                </h3>
                <span className="text-[11px] text-[#71717A]">
                  Asynchronous task queue & rate limiter
                </span>
              </div>
            </div>
            <StatusBadge status={data.redis_broker.status} />
          </div>

          <div className="divide-y divide-[#1F1F23] text-xs">
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Broker Port:</span>
              <span className="font-mono text-[#F5F5F5]">Redis PING</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Pending Queue Depth:</span>
              <span className="font-mono text-[#F5F5F5]">{data.redis_broker.status}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Memory Allocation:</span>
              <span className="font-mono text-[#F5F5F5]">Not measured</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Eviction Policy:</span>
              <span className="font-mono text-[#F5F5F5]">Queue health only</span>
            </div>
          </div>
        </div>

        {/* Supabase Storage */}
        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="p-2.5 rounded-xl bg-[#8B5CF6]/10 text-[#8B5CF6]">
                <HardDrive className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-sm font-semibold text-[#F5F5F5]">
                  Supabase Private Document Storage
                </h3>
                <span className="text-[11px] text-[#71717A]">
                  Encrypted PDF circulars & institutional syllabi
                </span>
              </div>
            </div>
            <StatusBadge status={data.supabase_storage.status} />
          </div>

          <div className="divide-y divide-[#1F1F23] text-xs">
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Active Private Bucket:</span>
              <span className="font-mono text-[#F5F5F5]">{data.supabase_storage.bucket}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Stored Objects:</span>
              <span className="font-mono text-[#F5F5F5]">{data.supabase_storage.object_count?.toLocaleString() ?? "Unavailable"}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Bucket Usage:</span>
              <span className="font-mono text-[#F5F5F5]">
                {data.supabase_storage.storage_used_mb == null ? "Unavailable" : `${data.supabase_storage.storage_used_mb} MB`}
              </span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Public URL Exposure:</span>
              <span className="font-mono text-[#F5F5F5]">Private bucket; API-mediated assets</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">File Size Cap:</span>
              <span className="font-mono text-[#F5F5F5]">50 MB per Document</span>
            </div>
          </div>
        </div>

        {/* Celery Background Workers */}
        <div className="p-6 rounded-2xl border border-[#2A2A30] bg-[#111114] space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="p-2.5 rounded-xl bg-[#F59E0B]/10 text-[#F59E0B]">
                <Cpu className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-sm font-semibold text-[#F5F5F5]">
                  Celery Worker Nodes
                </h3>
                <span className="text-[11px] text-[#71717A]">
                  Crawler engines & PyMuPDF chunk extraction workers
                </span>
              </div>
            </div>
            <StatusBadge status={data.celery_workers.status} />
          </div>

          <div className="divide-y divide-[#1F1F23] text-xs">
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Workers Online:</span>
              <span className="font-mono text-[#10B981] font-semibold">
                {data.celery_workers.workers_online} nodes
              </span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Active Tasks:</span>
              <span className="font-mono text-[#F5F5F5]">{data.celery_workers.active_tasks ?? 0}</span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Thread Concurrency:</span>
              <span className="font-mono text-[#F5F5F5]">
                Not reported
              </span>
            </div>
            <div className="py-2.5 flex justify-between">
              <span className="text-[#A1A1AA]">Celery Beat Scheduler:</span>
              <span className="font-mono text-[#F5F5F5]">{data.celery_workers.beat_status || "NOT VERIFIED"}</span>
            </div>
          </div>
        </div>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
        <div className="p-5 rounded-2xl border border-[#2A2A30] bg-[#111114]">
          <h3 className="text-sm font-semibold text-[#F5F5F5]">SMTP</h3>
          <p className="mt-2 text-xs text-[#A1A1AA]">Email configuration</p>
          <div className="mt-3"><StatusBadge status={data.smtp.status} /></div>
        </div>
        <div className="p-5 rounded-2xl border border-[#2A2A30] bg-[#111114]">
          <h3 className="text-sm font-semibold text-[#F5F5F5]">OCR</h3>
          <p className="mt-2 text-xs text-[#A1A1AA]">Executable found: {data.ocr.executable_found ? "Yes" : "No"}; OCR run not probed</p>
          <div className="mt-3"><StatusBadge status={data.ocr.status} /></div>
        </div>
        <div className="p-5 rounded-2xl border border-[#2A2A30] bg-[#111114]">
          <h3 className="text-sm font-semibold text-[#F5F5F5]">Gemini</h3>
          <p className="mt-2 text-xs text-[#A1A1AA]">Observed provider history: {data.gemini.observed_status || "NOT VERIFIED"}; no paid probe sent</p>
          <div className="mt-3"><StatusBadge status={data.gemini.status} /></div>
        </div>
      </div>
    </div>
  );
}

