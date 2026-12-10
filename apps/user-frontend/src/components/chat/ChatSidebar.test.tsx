import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { ChatSidebar } from "./ChatSidebar";
import { ChatSessionData } from "@/services/chat-service";

vi.mock("@/hooks/use-auth", () => ({
  useAuth: () => ({
    user: { id: "u1", full_name: "Student User", email: "student@example.com", role: "USER" },
    isAuthenticated: true,
    logout: vi.fn(),
  }),
}));

vi.mock("@/context/ThemeContext", () => ({
  useTheme: () => ({ theme: "dark", toggleTheme: vi.fn(), setTheme: vi.fn() }),
}));

vi.mock("@/components/chat/UserProfileModal", () => ({
  UserProfileModal: () => null,
}));

describe("ChatSidebar", () => {
  const now = new Date();
  const yesterday = new Date(now.getTime() - 86_400_000);
  const fourDaysAgo = new Date(now.getTime() - 4 * 86_400_000);

  const sessions: ChatSessionData[] = [
    {
      id: "s1",
      college_id: "c1",
      session_title: "Today Hostel Query",
      language: "en",
      is_active: true,
      created_at: now.toISOString(),
      updated_at: now.toISOString(),
    },
    {
      id: "s2",
      college_id: "c1",
      session_title: "Yesterday Fees Query",
      language: "en",
      is_active: true,
      created_at: yesterday.toISOString(),
      updated_at: yesterday.toISOString(),
    },
    {
      id: "s3",
      college_id: "c1",
      session_title: "Last Week Admission",
      language: "en",
      is_active: true,
      created_at: fourDaysAgo.toISOString(),
      updated_at: fourDaysAgo.toISOString(),
    },
  ];

  it("groups conversations into Today, Yesterday, and Previous 7 Days and filters by search", () => {
    render(
      <ChatSidebar
        sessions={sessions}
        collegeNames={{ c1: "AIT" }}
        activeSessionId="s1"
        onSelectSession={vi.fn()}
        onNewSession={vi.fn()}
        showingArchivedSessions={false}
        onToggleArchivedSessions={vi.fn()}
        onRenameSession={vi.fn()}
        onDeleteSession={vi.fn()}
        onRestoreSession={vi.fn()}
        onToggleDesktopCollapse={vi.fn()}
      />
    );

    expect(screen.getByText("Today")).toBeTruthy();
    expect(screen.getByText("Yesterday")).toBeTruthy();
    expect(screen.getByText("Previous 7 Days")).toBeTruthy();

    const searchInput = screen.getByLabelText("Search chats or colleges");
    fireEvent.change(searchInput, { target: { value: "Hostel" } });
    expect(screen.getByText("Today Hostel Query")).toBeTruthy();
    expect(screen.queryByText("Yesterday Fees Query")).toBeNull();
  });

  it("renders a ChatGPT-style mini rail with New Chat, Search, and Profile when collapsed on desktop", () => {
    const onNewSession = vi.fn();
    const onToggleDesktopCollapse = vi.fn();

    render(
      <ChatSidebar
        sessions={sessions}
        collegeNames={{ c1: "AIT" }}
        activeSessionId="s1"
        onSelectSession={vi.fn()}
        onNewSession={onNewSession}
        showingArchivedSessions={false}
        onToggleArchivedSessions={vi.fn()}
        onRenameSession={vi.fn()}
        onDeleteSession={vi.fn()}
        onRestoreSession={vi.fn()}
        desktopCollapsed={true}
        onToggleDesktopCollapse={onToggleDesktopCollapse}
      />
    );

    const newChatBtn = screen.getByRole("button", { name: "New Chat" });
    fireEvent.click(newChatBtn);
    expect(onNewSession).toHaveBeenCalledTimes(1);

    const profileBtn = screen.getByRole("button", { name: "Open profile menu" });
    fireEvent.click(profileBtn);
    expect(screen.getByText("Settings & Profile")).toBeTruthy();
    expect(screen.getByText("Log out")).toBeTruthy();

    const searchBtn = screen.getByRole("button", { name: "Search chats" });
    fireEvent.click(searchBtn);
    expect(onToggleDesktopCollapse).toHaveBeenCalledTimes(1);
  });
});
