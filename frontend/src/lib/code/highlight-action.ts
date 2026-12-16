"use server";

import { cookies } from "next/headers";

import type { CodeLine } from "@/components/code-viewer";
import { readSessionRole, SESSION_COOKIE } from "@/lib/auth/session-cookie";
import { highlightLines } from "@/lib/code/highlight";

/*
 * Highlights a question's code on the server (Shiki runs there; engineering
 * guide 4.3), for pages that get their questions in the browser: the viva
 * (ST4), question review (L9) and viva review (L11).
 *
 * A server action is a public endpoint, so it only works for a signed-in
 * visitor, and the snippet is capped; otherwise it answers nothing and the
 * page keeps the plain text.
 */
const MAX_CHARS = 20_000;

export async function highlightCode(code: string, filePath: string, firstLine: number): Promise<CodeLine[]> {
  const role = readSessionRole((await cookies()).get(SESSION_COOKIE)?.value);
  if (!role || typeof code !== "string" || typeof filePath !== "string") return [];
  return highlightLines(code.slice(0, MAX_CHARS), filePath, Math.max(1, Math.floor(Number(firstLine) || 1)));
}
