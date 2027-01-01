import { renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { useHighlightedCode } from "@/lib/code/use-highlighted-code";

const { highlightCode } = vi.hoisted(() => ({ highlightCode: vi.fn() }));
vi.mock("@/lib/code/highlight-action", () => ({ highlightCode }));

const textOf = (lines: ReturnType<typeof useHighlightedCode>) =>
  lines.map((line) => `${line.number} ${line.tokens.map((token) => token.content).join("")}`);

it("keeps every line of a file too long to colour whole", async () => {
  // The server stopped in the middle of the second line.
  highlightCode.mockResolvedValue([
    { number: 1, tokens: [{ content: "first", color: "red" }] },
    { number: 2, tokens: [{ content: "sec", color: "red" }] },
  ]);
  const code = { path: "src/Long.java", first_line: 1, text: "first\nsecond\n\nfourth\n" };
  const { result } = renderHook(() => useHighlightedCode(code));

  expect(textOf(result.current)).toEqual(["1 first", "2 second", "3 ", "4 fourth"]);
  await waitFor(() => expect(result.current[0]!.tokens[0]!.color).toBe("red"));
  expect(textOf(result.current)).toEqual(["1 first", "2 second", "3 ", "4 fourth"]);
});
