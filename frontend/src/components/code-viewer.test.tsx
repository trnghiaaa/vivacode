import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CodeViewer, type CodeLine } from "@/components/code-viewer";
import { renderWithProviders } from "@/test/render";

const lines: CodeLine[] = [
  { number: 40, tokens: [{ content: "short();" }] },
  { number: 41, tokens: [{ content: `veryLongCall(${"argument, ".repeat(30)}last);` }] },
  { number: 42, tokens: [] },
];

describe("CodeViewer", () => {
  it("marks the asked-about lines and labels the range", () => {
    renderWithProviders(<CodeViewer fileName="Cart.java" lines={lines} highlight={[{ start: 41, end: 42 }]} lineIdPrefix="L" />);

    expect(screen.getByText("Asked about: lines 41 to 42")).toBeInTheDocument();
    expect(document.getElementById("L40")).not.toHaveClass("bg-highlight");
    expect(document.getElementById("L41")).toHaveClass("bg-highlight");
    expect(document.getElementById("L42")).toHaveClass("bg-highlight");
  });

  it("puts every row in one box as wide as the longest line, so the highlight follows a sideways scroll", () => {
    renderWithProviders(<CodeViewer fileName="Cart.java" lines={lines} highlight={[{ start: 41, end: 41 }]} lineIdPrefix="L" />);

    // Rows fill their box (w-full); the box grows to the longest line (w-max) and never shrinks below the panel (min-w-full).
    const row = document.getElementById("L41")!;
    expect(row).toHaveClass("w-full");
    const box = row.closest(".w-max");
    expect(box).toHaveClass("min-w-full");
    expect(box).toContainElement(document.getElementById("L40"));
    expect(box?.parentElement).toHaveClass("overflow-auto");
  });
});
