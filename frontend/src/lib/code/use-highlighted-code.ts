"use client";

import { useEffect, useMemo, useState } from "react";

import type { CodeLine } from "@/components/code-viewer";
import { highlightCode } from "@/lib/code/highlight-action";

/** A code snippet from the API: its path, its first line number and its text. */
export type CodeSnippet = { path: string; first_line: number; text: string };

/**
 * A snippet's lines, highlighted on the server (lib/code/highlight-action.ts);
 * plain text until the colours arrive, or if they never do. The server colours
 * only the start of a very long file, so the rest of its lines stay plain.
 */
export function useHighlightedCode(code: CodeSnippet): CodeLine[] {
  const key = `${code.path}:${code.first_line}:${code.text}`;
  const [highlighted, setHighlighted] = useState<{ key: string; lines: CodeLine[] } | null>(null);
  useEffect(() => {
    let cancelled = false;
    highlightCode(code.text, code.path, code.first_line)
      .then((lines) => {
        // No lines back (signed out, or nothing to colour): the plain text stays.
        if (!cancelled && lines.length > 0) setHighlighted({ key: `${code.path}:${code.first_line}:${code.text}`, lines });
      })
      .catch(() => {
        // Plain text stays.
      });
    return () => {
      cancelled = true;
    };
  }, [code.first_line, code.path, code.text]);
  return useMemo(() => {
    const plain = code.text
      .replace(/\n$/, "")
      .split("\n")
      .map((content, i) => ({ number: code.first_line + i, tokens: content ? [{ content }] : [] }));
    if (highlighted?.key !== key) return plain;
    const { lines } = highlighted;
    // Where the colours stop, the last coloured line may be cut short too.
    return lines.length < plain.length ? [...lines.slice(0, -1), ...plain.slice(lines.length - 1)] : lines;
  }, [code.first_line, code.text, highlighted, key]);
}
