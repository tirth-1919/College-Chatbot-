import React from "react";
import { describe, expect, it } from "vitest";
import RegisterCollegeRedirect from "./page";
import { CANONICAL_COLLEGE_REGISTRATION_URL } from "@/lib/registration-links";

describe("Admin college registration compatibility route", () => {
  it("provides an automatic redirect and a fallback link to the canonical User form", () => {
    const page = RegisterCollegeRedirect();
    const [refresh, main] = React.Children.toArray(page.props.children) as React.ReactElement[];
    const [paragraph] = React.Children.toArray(main.props.children) as React.ReactElement[];
    const fallbackLink = React.Children.toArray(paragraph.props.children).find(
      (child): child is React.ReactElement =>
        React.isValidElement(child) && child.type === "a"
    );

    expect(refresh.props.httpEquiv).toBe("refresh");
    expect(refresh.props.content).toBe(`0;url=${CANONICAL_COLLEGE_REGISTRATION_URL}`);
    expect(fallbackLink?.props.href).toBe(CANONICAL_COLLEGE_REGISTRATION_URL);
  });
});
