import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RegisterPage from "./page";
import { authService } from "@/services/auth-service";
import type { PropsWithChildren } from "react";

const { push } = vi.hoisted(() => ({ push: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
}));

vi.mock("next/link", () => ({
  default: ({ children, href, ...props }: PropsWithChildren<{ href: string }>) => (
    <a href={href} {...props}>{children}</a>
  ),
}));

vi.mock("@/services/auth-service", () => ({
  authService: {
    register: vi.fn(),
    login: vi.fn(),
  },
}));

async function fillRegistration(password: string, confirmation: string) {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email Address *"), "student@example.test");
  await user.type(screen.getByLabelText("Password *"), password);
  if (confirmation) {
    await user.type(screen.getByLabelText("Confirm Password *"), confirmation);
  }
  return user;
}

describe("student registration password confirmation", () => {
  beforeEach(() => {
    render(<RegisterPage />);
    vi.mocked(authService.register).mockResolvedValue({
      success: true,
      data: { user_id: "student-id", email: "student@example.test" },
    });
    vi.mocked(authService.login).mockResolvedValue({ success: false });
  });

  it("submits when both password fields match", async () => {
    const user = await fillRegistration("Matching-Pass-42", "Matching-Pass-42");
    await user.click(screen.getByRole("button", { name: /Create Account/ }));

    await waitFor(() => {
      expect(authService.register).toHaveBeenCalledWith({
        email: "student@example.test",
        password: "Matching-Pass-42",
        full_name: "student",
        role: "STUDENT",
      });
    });
    expect(screen.queryByText("Passwords do not match.")).toBeNull();
  });

  it("rejects genuinely different passwords", async () => {
    const user = await fillRegistration("Matching-Pass-42", "Different-Pass-42");
    await user.click(screen.getByRole("button", { name: /Create Account/ }));

    expect(await screen.findByText("Passwords do not match.")).toBeTruthy();
    expect(authService.register).not.toHaveBeenCalled();
  });

  it("requires a password confirmation", async () => {
    await fillRegistration("Matching-Pass-42", "");
    fireEvent.submit(screen.getByRole("button", { name: /Create Account/ }).closest("form")!);

    expect(await screen.findByText("Please confirm your password.")).toBeTruthy();
    expect(authService.register).not.toHaveBeenCalled();
  });

  it("keeps an optional full name empty until entered and restores its placeholder when cleared", async () => {
    const user = userEvent.setup();
    const fullName = screen.getByLabelText("Full Name (Optional)") as HTMLInputElement;

    expect(fullName.value).toBe("");
    expect(fullName.getAttribute("placeholder")).toBe("Enter your full name");

    await user.type(fullName, "Dharmik Vataliya");
    expect(fullName.value).toBe("Dharmik Vataliya");

    await user.clear(fullName);
    expect(fullName.value).toBe("");
    expect(fullName.getAttribute("placeholder")).toBe("Enter your full name");
  });

  it("starts email and password fields empty with their expected placeholders", () => {
    const email = screen.getByLabelText("Email Address *") as HTMLInputElement;
    const password = screen.getByLabelText("Password *") as HTMLInputElement;
    const confirmation = screen.getByLabelText("Confirm Password *") as HTMLInputElement;

    expect(email.value).toBe("");
    expect(email.getAttribute("placeholder")).toBe("student@example.com");
    expect(password.value).toBe("");
    expect(confirmation.value).toBe("");
  });

  it("submits the complete entered full name without truncating spaces", async () => {
    const user = await fillRegistration("Matching-Pass-42", "Matching-Pass-42");
    await user.type(screen.getByLabelText("Full Name (Optional)"), "Dharmik Vataliya");
    await user.click(screen.getByRole("button", { name: /Create Account/ }));

    await waitFor(() => {
      expect(authService.register).toHaveBeenCalledWith({
        email: "student@example.test",
        password: "Matching-Pass-42",
        full_name: "Dharmik Vataliya",
        role: "STUDENT",
      });
    });
  });
});
