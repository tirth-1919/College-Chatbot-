import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { MarkdownRenderer } from "./MarkdownRenderer";

describe("MarkdownRenderer", () => {
  it("renders headings, lists, bold text, tables, and code blocks with copy button", () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });

    const markdown = [
      "# Fee Structure",
      "",
      "**Tuition** is *annual*.",
      "",
      "- Hostel available",
      "- Library access",
      "",
      "| Program | Fee |",
      "| --- | --- |",
      "| B.Tech | 90000 |",
      "",
      "```json",
      '{"status": "approved"}',
      "```",
    ].join("\n");

    render(<MarkdownRenderer content={markdown} />);

    expect(screen.getByText("Fee Structure")).toBeTruthy();
    expect(screen.getByText("Tuition")).toBeTruthy();
    expect(screen.getByText("Hostel available")).toBeTruthy();
    expect(screen.getByRole("table")).toBeTruthy();
    expect(screen.getByText("B.Tech")).toBeTruthy();
    expect(screen.getByText('{"status": "approved"}')).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Copy code" }));
    expect(writeText).toHaveBeenCalledWith('{"status": "approved"}');
  });

  it("strips unsafe javascript: links", () => {
    render(<MarkdownRenderer content="[Click](javascript:alert(1))" />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("Click")).toBeTruthy();
  });
});
