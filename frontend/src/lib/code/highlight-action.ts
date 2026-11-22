"use server";

import type { CodeLine } from "@/components/code-viewer";
import { highlightLines } from "@/lib/code/highlight";

/*
 * Highlights a question's code on the server (Shiki runs there; engineering
 * guide 4.3), for pages that get their questions in the browser: the viva
 * (ST4) and question review (L9).
 * The snippet is capped so the action cannot be used for large files.
 */
const MAX_CHARS = 20_000;

export async function highlightCode(code: string, filePath: string, firstLine: number): Promise<CodeLine[]> {
  return highlightLines(code.slice(0, MAX_CHARS), filePath, Math.max(1, Math.floor(firstLine)));
}
