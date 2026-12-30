import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "@/lib/api-client";
import { chatService, hasDuplicateUserQuestion, normalizeQuestionForDeduplication, rememberVisitorToken } from "@/services/chat-service";

vi.mock("@/lib/api-client", () => ({ apiRequest: vi.fn() }));

const sessionId = "f172e30a-f661-4a85-a72c-08dad2f50db3";
const collegeId = "e4fbb888-72fc-4db0-ac4f-6f8f9f751e63";
const session = {
  id: sessionId,
  college_id: collegeId,
  session_title: "New Conversation",
  language: "en",
  is_active: true,
  created_at: new Date(0).toISOString(),
  updated_at: new Date(0).toISOString(),
};

describe("chatService", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    chatService.invalidateCachedSession(sessionId);
    vi.mocked(apiRequest).mockReset();
  });

  it("normalizes punctuation and Unicode-compatible question text", () => {
    expect(normalizeQuestionForDeduplication("  WHAT’s—The Fee? ")).toBe("what s the fee");
    expect(hasDuplicateUserQuestion([
      { sender_role: "assistant", message_text: "What is the fee?" },
      { sender_role: "user", message_text: "What is the fee?" },
    ], "what is the fee!" )).toBe(true);
  });

  it("allows the server to validate authenticated-cookie history access", async () => {
    vi.mocked(apiRequest).mockResolvedValueOnce({ success: true, data: session });

    await expect(chatService.getSessionHistory(sessionId, collegeId)).resolves.toMatchObject({
      success: true,
      data: session,
    });
    expect(apiRequest).toHaveBeenCalledWith(`/chat/sessions/${sessionId}`, {
      headers: { "X-College-ID": collegeId },
    });
  });

  it("loads history with the stored visitor capability and caches the response", async () => {
    rememberVisitorToken(sessionId, "visitor-capability");
    vi.mocked(apiRequest).mockResolvedValueOnce({ success: true, data: session });

    const response = await chatService.getSessionHistory(sessionId, collegeId, true);

    expect(response).toMatchObject({ success: true, data: session });
    expect(apiRequest).toHaveBeenCalledWith(`/chat/sessions/${sessionId}`, {
      headers: { "X-College-ID": collegeId, "X-Chat-Visitor-Token": "visitor-capability" },
    });
    expect(chatService.getCachedSession(sessionId)).toEqual(session);
  });

  it("rejects malformed server sessions instead of caching them", async () => {
    vi.mocked(apiRequest).mockResolvedValueOnce({ success: true, data: { ...session, id: "not-a-uuid" }, requestId: "req-1" });

    const response = await chatService.createSession(collegeId);

    expect(response).toMatchObject({ success: false, status: 502, requestId: "req-1" });
    expect(response.error).toMatch(/invalid chat session/i);
  });

  it("accepts a server-authenticated session when localStorage auth state is absent", async () => {
    vi.mocked(apiRequest).mockResolvedValueOnce({
      success: true,
      data: {
        ...session,
        user_id: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        visitor_token: null,
      },
    });

    const response = await chatService.createSession(collegeId);

    expect(response).toMatchObject({
      success: true,
      data: {
        id: sessionId,
        college_id: collegeId,
        user_id: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
      },
    });
    expect(localStorage.getItem("auth_session_active")).toBeNull();
  });
});
