// @vitest-environment node
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

import { compile } from "tailwindcss";
import { describe, expect, it } from "vitest";

import { highlightLines } from "@/lib/code/highlight";

/** Has every kind of token the theme colours. */
const JAVA = `// Late fee
public class Fees {
  static double fee(int days) {
    if (days < 0) throw new IllegalArgumentException("negative");
    return Math.min(days * 0.5, 20);
  }
}`;

/**
 * The colours of globals.css that are in the app's CSS whatever the classes on the
 * pages are. Tailwind gets no files to look through here, so a name written in one
 * of them (a test report, say) can't make a missing colour look present.
 */
async function colorsAlwaysInCss(): Promise<Set<string>> {
  const css = await readFile(new URL("../../styles/globals.css", import.meta.url), "utf8");
  const { build } = await compile(css, {
    loadStylesheet: async (id, base) => {
      const path = createRequire(import.meta.url).resolve(`${id}/index.css`);
      return { path, base, content: await readFile(path, "utf8") };
    },
  });
  return new Set([...build([]).matchAll(/(--color-[\w-]+):/g)].map((match) => match[1]!));
}

describe("highlightLines", () => {
  it("numbers the lines from the first one given", async () => {
    const lines = await highlightLines("int a;\nint b;\n", "src/A.java", 40);
    expect(lines.map((line) => line.number)).toEqual([40, 41]);
  });

  it("only uses colours that reach the browser", async () => {
    const lines = await highlightLines(JAVA, "src/Fees.java");
    const used = new Set(lines.flatMap((line) => line.tokens.map((token) => token.color?.match(/^var\((.+)\)$/)?.[1])));
    expect(used.size, "plain code, keyword, type, function, constant, string and comment").toBe(7);

    const inCss = await colorsAlwaysInCss();
    expect([...used].filter((name) => !name || !inCss.has(name)), "left out of the CSS").toEqual([]);
  });
});
