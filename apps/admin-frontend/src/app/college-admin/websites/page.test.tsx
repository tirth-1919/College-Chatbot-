import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/services/college-admin-service", () => ({
  collegeAdminService: {
    getWebsites: vi.fn(),
    createWebsite: vi.fn(),
    getCrawlJobs: vi.fn(),
    getCrawledPages: vi.fn(),
    getCrawlEvents: vi.fn(),
    startCrawl: vi.fn(),
    controlCrawl: vi.fn(),
  },
}));

import WebsiteSourcesPage from "./page";
import CrawlerManagementPage from "../crawler/page";
import { collegeAdminService } from "@/services/college-admin-service";

describe("website and crawler input defaults", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(collegeAdminService.getWebsites).mockResolvedValue({
      success: true,
      data: [],
    });
    vi.mocked(collegeAdminService.createWebsite).mockResolvedValue({
      success: true,
    });
    vi.mocked(collegeAdminService.getCrawlJobs).mockResolvedValue({
      success: true,
      data: [],
    });
    vi.mocked(collegeAdminService.getCrawledPages).mockResolvedValue({
      success: true,
      data: [],
    });
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    if (root) act(() => root.unmount());
    container.remove();
  });

  it("keeps a new website URL and subdomain field empty and submits typed values", async () => {
    await act(async () => root.render(<WebsiteSourcesPage />));

    const addButton = Array.from(container.querySelectorAll("button")).find((button) =>
      button.textContent?.includes("Add Website Target")
    );
    expect(addButton).toBeTruthy();
    await act(async () => addButton?.click());

    const url = container.querySelector<HTMLInputElement>('input[placeholder="https://www.example.edu"]');
    const subdomains = container.querySelector<HTMLInputElement>(
      'input[placeholder="admissions.example.edu, courses.example.edu"]'
    );
    expect(url?.value).toBe("");
    expect(subdomains?.value).toBe("");

    const setInputValue = (input: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };

    await act(async () => {
      setInputValue(url!, "https://college.example.edu");
      setInputValue(subdomains!, "admissions.college.example.edu");
    });

    const form = url?.closest("form");
    expect(form).toBeTruthy();
    await act(async () => {
      form?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });

    expect(collegeAdminService.createWebsite).toHaveBeenCalledWith(
      expect.objectContaining({
        base_url: "https://college.example.edu",
        allowed_subdomains: "admissions.college.example.edu",
      })
    );
  });

  it("shows a clear empty selection when there are no registered crawler targets", async () => {
    await act(async () => root.render(<CrawlerManagementPage />));

    const target = container.querySelector<HTMLSelectElement>("select");
    expect(target?.value).toBe("");
    expect(target?.querySelector('option[value=""]')?.textContent?.trim()).toBe(
      "Select a website source"
    );
  });
});
