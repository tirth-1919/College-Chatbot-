import React from "react";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("next/link", async () => {
  const { createElement } = await import("react");
  return {
    default: ({ children, ...props }: React.AnchorHTMLAttributes<HTMLAnchorElement>) =>
      createElement("a", props, children),
  };
});

vi.mock("@/components/ThemeToggle", () => ({
  ThemeToggle: () => null,
}));

vi.stubGlobal("React", React);
vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);

import RegistrationStatusPage from "./page";
import { CANONICAL_COLLEGE_REGISTRATION_URL } from "@/lib/registration-links";

describe("Admin registration status navigation", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    if (root) act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  it("links Apply for New College to the canonical User registration form", async () => {
    await act(async () => {
      root.render(<RegistrationStatusPage />);
    });

    const registrationLink = Array.from(container.querySelectorAll("a")).find((link) =>
      link.textContent?.includes("Apply for New College")
    );
    expect(registrationLink?.getAttribute("href")).toBe(
      CANONICAL_COLLEGE_REGISTRATION_URL
    );
  });
});
