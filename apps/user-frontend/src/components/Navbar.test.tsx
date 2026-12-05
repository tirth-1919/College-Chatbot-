import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Navbar } from "./Navbar";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
}));

vi.mock("@/hooks/use-auth", () => ({
  useAuth: () => ({
    user: null,
    isAuthenticated: false,
    logout: vi.fn(),
  }),
}));

vi.mock("@/components/ThemeToggle", () => ({
  ThemeToggle: () => null,
}));

describe("User registration navigation", () => {
  it("links Register Institution to the canonical User form route", () => {
    render(<Navbar />);

    expect(screen.getByRole("link", { name: /Register Institution/ }).getAttribute("href")).toBe(
      "/register-college"
    );
  });
});
