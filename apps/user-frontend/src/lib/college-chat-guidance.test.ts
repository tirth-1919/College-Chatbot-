import { describe, expect, it } from "vitest";
import { getUnmatchedCollegeReply } from "./college-chat-guidance";

describe("getUnmatchedCollegeReply", () => {
  it("explains that an unsupported college has no verified information", () => {
    const reply = getUnmatchedCollegeReply("Silverock");

    expect(reply).toContain("isn't available yet");
    expect(reply).toContain("directory");
  });

  it("asks greetings which college they mean without claiming it is unsupported", () => {
    const reply = getUnmatchedCollegeReply("Hello!");

    expect(reply).toContain("Which college");
    expect(reply).not.toContain("isn't available yet");
  });
});
