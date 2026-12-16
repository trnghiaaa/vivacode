/*
 * Server-side syntax highlighting with Shiki (design section 13: CodeViewer).
 * Call it from server components only; it turns a snippet into the token
 * lines CodeViewer renders. Token colours are CSS variables from
 * globals.css, so the palette lives in one place.
 */
import { createHighlighter, type BundledLanguage, type Highlighter, type ThemeRegistrationRaw } from "shiki";

import type { CodeLine } from "@/components/code-viewer";

const v = (name: string) => `var(--color-${name})`;

const theme: ThemeRegistrationRaw = {
  name: "vivacode",
  type: "light",
  colors: { "editor.foreground": v("code"), "editor.background": v("surface") },
  settings: [
    { settings: { foreground: v("code"), background: v("surface") } },
    {
      scope: ["keyword", "storage.modifier", "storage.type.primitive", "keyword.control", "keyword.operator.new", "keyword.other"],
      settings: { foreground: v("syntax-keyword") },
    },
    {
      scope: [
        "storage.type",
        "entity.name.type",
        "entity.name.class",
        "entity.other.inherited-class",
        "support.class",
        "support.type",
      ],
      settings: { foreground: v("syntax-type") },
    },
    {
      scope: ["entity.name.function", "support.function", "meta.function-call entity.name.function"],
      settings: { foreground: v("syntax-function") },
    },
    {
      scope: ["constant.language", "constant.numeric", "constant.character", "variable.language"],
      settings: { foreground: v("syntax-constant") },
    },
    { scope: ["string", "string.quoted"], settings: { foreground: v("syntax-string") } },
    { scope: ["comment", "punctuation.definition.comment"], settings: { foreground: v("syntax-comment") } },
  ],
};

let highlighter: Promise<Highlighter> | undefined;

function getHighlighter() {
  highlighter ??= createHighlighter({ themes: [theme], langs: [] });
  return highlighter;
}

/** Guess the Shiki language from a file path; unknown files render as plain text. */
export function languageFor(filePath: string): BundledLanguage | "text" {
  const ext = filePath.split(".").pop()?.toLowerCase() ?? "";
  const map: Record<string, BundledLanguage> = {
    java: "java",
    js: "javascript",
    jsx: "jsx",
    mjs: "javascript",
    ts: "typescript",
    tsx: "tsx",
    py: "python",
    html: "html",
    css: "css",
    scss: "scss",
    json: "json",
    c: "c",
    h: "c",
    cpp: "cpp",
    cs: "csharp",
    go: "go",
    kt: "kotlin",
    rb: "ruby",
    php: "php",
    rs: "rust",
    sql: "sql",
    swift: "swift",
    sh: "bash",
    md: "markdown",
    ipynb: "python",
  };
  return map[ext] ?? "text";
}

/**
 * Highlight `code` and number its lines from `startLine`.
 * Authors and highlighting are added by the caller (CodeViewer props).
 */
export async function highlightLines(code: string, filePath: string, startLine = 1): Promise<CodeLine[]> {
  const lang = languageFor(filePath);
  const hl = await getHighlighter();
  if (lang !== "text" && !hl.getLoadedLanguages().includes(lang)) {
    await hl.loadLanguage(lang);
  }
  const { tokens } = hl.codeToTokens(code.replace(/\n$/, ""), { lang, theme: "vivacode" });
  return tokens.map((line, i) => ({
    number: startLine + i,
    tokens: line.map((t) => ({ content: t.content, color: t.color })),
  }));
}
