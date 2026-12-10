import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { DataTable, Column } from "./DataTable";

interface Row {
  id: string;
  name: string;
  status: string;
}

describe("DataTable", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
  });

  const rows: Row[] = [
    { id: "1", name: "AIT College", status: "APPROVED" },
    { id: "2", name: "RCTI College", status: "PENDING" },
  ];

  const columns: Column<Row>[] = [
    { header: "Name", accessorKey: "name" },
    { header: "Status", accessorKey: "status" },
  ];

  it("renders rows, filters by search, and clears search", () => {
    act(() => {
      root.render(
        <DataTable data={rows} columns={columns} searchPlaceholder="Search colleges..." />
      );
    });

    expect(container.textContent).toContain("AIT College");
    expect(container.textContent).toContain("RCTI College");

    const input = container.querySelector(
      'input[placeholder="Search colleges..."]'
    ) as HTMLInputElement;
    expect(input).toBeTruthy();

    act(() => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value"
      )?.set;
      setter?.call(input, "RCTI");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });

    expect(container.textContent).not.toContain("AIT College");
    expect(container.textContent).toContain("RCTI College");

    const clearBtn = container.querySelector(
      'button[aria-label="Clear search"]'
    ) as HTMLButtonElement;
    expect(clearBtn).toBeTruthy();

    act(() => {
      clearBtn.click();
    });

    expect(container.textContent).toContain("AIT College");
  });
});
