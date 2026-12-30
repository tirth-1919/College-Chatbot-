import React from "react";
import { act } from "react-dom/test-utils";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockGetHealthMetrics } = vi.hoisted(() => ({
  mockGetHealthMetrics: vi.fn(),
}));

vi.mock("@/services/super-admin-service", () => ({
  superAdminService: {
    getHealthMetrics: mockGetHealthMetrics,
  },
}));

import SystemHealthPage from "./page";

const healthResponse = {
  success: true,
  data: {
    status: "DEGRADED",
    database: {
      status: "CONNECTED",
      engine: "PostgreSQL 16",
      pgvector: "INSTALLED",
      pgvector_version: "0.7.4",
      vector_count: 12,
      vector_storage_mb: 1.5,
      vector_index_storage_mb: 0.5,
      rls_enabled_tables: 8,
      public_table_count: 10,
      rls_forced_tables: 2,
      latency_ms: 8,
    },
    redis_broker: { status: "CONNECTED" },
    supabase_storage: {
      status: "CONNECTED",
      bucket: "college-documents",
      object_count: 1,
      storage_used_mb: 2,
    },
    celery_workers: { status: "DISABLED", workers_online: 0, beat_status: "NOT VERIFIED" },
    smtp: { status: "CONFIGURED" },
    ocr: { status: "AVAILABLE", executable_found: true },
    gemini: { status: "CONFIGURED", observed_status: "NOT VERIFIED" },
    timestamp: "2025-01-01T00:00:00.000Z",
  },
};

async function flushMicrotasks(ticks = 20): Promise<void> {
  for (let index = 0; index < ticks; index++) {
    await Promise.resolve();
  }
}

describe("Super Admin System Health page", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(window, "setInterval").mockReturnValue(
      1 as unknown as ReturnType<typeof window.setInterval>,
    );
    vi.spyOn(window, "clearInterval").mockImplementation(() => undefined);
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it("shows a real loading state while the health request is pending", async () => {
    let resolveRequest!: (response: typeof healthResponse) => void;
    mockGetHealthMetrics.mockReturnValue(
      new Promise((resolve) => {
        resolveRequest = resolve;
      }),
    );

    await act(async () => {
      root.render(<SystemHealthPage />);
    });

    expect(container.querySelector('[role="status"]')?.textContent).toContain(
      "Loading infrastructure health metrics",
    );
    expect(container.textContent).not.toContain("UNAVAILABLE");

    await act(async () => {
      resolveRequest(healthResponse);
      await flushMicrotasks();
    });
    expect(container.textContent).toContain("PostgreSQL 16");
  });

  it("shows an API error and retries successfully", async () => {
    mockGetHealthMetrics
      .mockResolvedValueOnce({ success: false, error: "Health endpoint unavailable" })
      .mockResolvedValueOnce(healthResponse);

    await act(async () => {
      root.render(<SystemHealthPage />);
      await flushMicrotasks();
    });

    expect(container.querySelector('[role="alert"]')?.textContent).toContain(
      "Health endpoint unavailable",
    );
    expect(container.querySelector('[role="alert"]')?.textContent).toContain(
      "No backend health status is available yet",
    );

    const retryButton = Array.from(container.querySelectorAll("button")).find((button) =>
      button.textContent?.includes("Retry health check"),
    );
    expect(retryButton).toBeDefined();

    await act(async () => {
      retryButton?.click();
      await flushMicrotasks();
    });

    expect(mockGetHealthMetrics).toHaveBeenCalledTimes(2);
    expect(container.textContent).toContain("PostgreSQL 16");
    expect(container.querySelector('[role="alert"]')).toBeNull();
  });

  it("shows a clear error when the health request rejects", async () => {
    mockGetHealthMetrics.mockRejectedValueOnce(new Error("Network request failed"));

    await act(async () => {
      root.render(<SystemHealthPage />);
      await flushMicrotasks();
    });

    expect(container.querySelector('[role="alert"]')?.textContent).toContain(
      "Network request failed",
    );
    expect(container.textContent).not.toContain("UNAVAILABLE");
  });

  it("renders backend health values after a successful response", async () => {
    mockGetHealthMetrics.mockResolvedValueOnce(healthResponse);

    await act(async () => {
      root.render(<SystemHealthPage />);
      await flushMicrotasks();
    });

    expect(container.textContent).toContain("Platform has degraded or unverified checks");
    expect(container.textContent).toContain("PostgreSQL 16");
    expect(container.textContent).toContain("CONNECTED");
    expect(container.textContent).toContain("2025");
    expect(container.querySelector('[role="alert"]')).toBeNull();
  });
});
