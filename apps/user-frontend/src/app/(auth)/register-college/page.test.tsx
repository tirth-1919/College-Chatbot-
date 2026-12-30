import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { PropsWithChildren } from "react";
import UserRegisterCollegePage from "./page";
import { registrationService } from "@/services/registration-service";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("next/link", () => ({
  default: ({ children, href, ...props }: PropsWithChildren<{ href: string }>) => (
    <a href={href} {...props}>{children}</a>
  ),
}));

vi.mock("@/services/registration-service", () => ({
  registrationService: {
    submitRegistration: vi.fn(),
  },
}));

describe("college registration contact names", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(registrationService.submitRegistration).mockResolvedValue({
      success: true,
      data: {
        id: "registration-test-id",
        tracking_code: "APP-TEST-1234",
        college_name: "Test College",
        slug: "test-college",
        official_domain: "test.example.edu",
        contact_email: "contact@test.example.edu",
        contact_person_name: "College Contact Person",
        contact_person_email: "contact@test.example.edu",
        status: "PENDING",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    });
  });

  it("submits the entered contact name as the initial admin name when no separate name was entered", async () => {
    const user = userEvent.setup();
    render(<UserRegisterCollegePage />);

    fireEvent.change(screen.getByPlaceholderText("e.g., Ahmedabad Institute of Technology"), { target: { value: "Test College" } });
    fireEvent.change(screen.getByPlaceholderText("e.g., aitindia.in or univ.edu.in"), { target: { value: "test.example.edu" } });
    fireEvent.change(screen.getByPlaceholderText("e.g., info@aitindia.in"), { target: { value: "contact@test.example.edu" } });
    await user.click(screen.getByRole("button", { name: /Next Step/ }));
    await user.click(screen.getByRole("button", { name: /Next Step/ }));
    await user.click(screen.getByRole("button", { name: /Next Step/ }));

    const contactName = screen.getByPlaceholderText("Enter contact person's full name") as HTMLInputElement;
    expect(contactName.value).toBe("");
    fireEvent.change(contactName, { target: { value: "College Contact Person" } });
    fireEvent.change(screen.getByPlaceholderText("admin@aitindia.in"), { target: { value: "contact@test.example.edu" } });
    fireEvent.change(screen.getByPlaceholderText("Min 8 characters"), { target: { value: "Password123" } });
    fireEvent.change(screen.getByPlaceholderText("Confirm password"), { target: { value: "Password123" } });
    await user.click(screen.getByRole("button", { name: /Submit Registration/ }));

    await waitFor(() => {
      expect(registrationService.submitRegistration).toHaveBeenCalledWith(
        expect.objectContaining({
          contact_person_name: "College Contact Person",
          initial_admin_name: "College Contact Person",
          contact_person_email: "contact@test.example.edu",
          initial_admin_email: "contact@test.example.edu",
        })
      );
    });
  });
});
