/*
 * Design-token check (UI style guide, rule 1). Run with `npm run lint:tokens`;
 * it is also part of `npm run lint`, so CI runs it on every pull request.
 *
 * Colours come only from the tokens in src/styles/globals.css. This script
 * fails when a source file under src/ contains:
 *   1. a colour literal: #hex, rgb(), hsl(), oklch() and similar functions;
 *   2. a Tailwind arbitrary colour, such as bg-[#fff] or text-[rgb(0,0,0)];
 *   3. a Tailwind default palette class, such as bg-white or text-gray-500.
 *      Those are switched off in globals.css, so they silently render nothing.
 *
 * globals.css is the one file allowed to hold colour values. A line that
 * really needs a literal (rare: say why in a comment) can end with the
 * comment `design-tokens-ignore`.
 */
import { readdirSync, readFileSync } from "node:fs";
import { extname, join, relative, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const SOURCE_EXTENSIONS = new Set([".ts", ".tsx", ".js", ".jsx", ".mjs", ".css"]);
const ALLOWED_FILES = new Set(["src/styles/globals.css"]);
const IGNORE_MARKER = "design-tokens-ignore";

const PALETTE =
  "white|black|slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|" +
  "emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose";
const COLOUR_UTILITIES =
  "bg|text|border(?:-[xytrblse])?|ring|ring-offset|fill|stroke|outline|divide|" +
  "placeholder|decoration|accent|caret|shadow|from|via|to";

const RULES = [
  {
    name: "hex colour",
    // #abc, #abcd, #aabbcc, #aabbccdd; not part of a longer word such as #main.
    pattern: /(?<![\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])/g,
  },
  {
    name: "colour function",
    pattern: /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color-mix)\(/g,
  },
  {
    name: "Tailwind default palette class",
    pattern: new RegExp(
      `(?<![\\w-])(?:${COLOUR_UTILITIES})-(?:${PALETTE})(?:-\\d{2,3})?(?:\\/\\d{1,3})?(?![\\w-])`,
      "g",
    ),
  },
];

/** Returns one entry per violation in `source`: { line, column, rule, match }. */
export function findViolations(source) {
  const violations = [];
  source.split(/\r?\n/).forEach((text, index) => {
    if (text.includes(IGNORE_MARKER)) return;
    for (const rule of RULES) {
      for (const match of text.matchAll(rule.pattern)) {
        violations.push({
          line: index + 1,
          column: match.index + 1,
          rule: rule.name,
          match: match[0],
        });
      }
    }
  });
  return violations;
}

function* sourceFiles(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) yield* sourceFiles(path);
    else if (SOURCE_EXTENSIONS.has(extname(entry.name))) yield path;
  }
}

function main() {
  const root = fileURLToPath(new URL("..", import.meta.url));
  const problems = [];
  for (const path of sourceFiles(join(root, "src"))) {
    const rel = relative(root, path).split(sep).join("/");
    if (ALLOWED_FILES.has(rel)) continue;
    for (const v of findViolations(readFileSync(path, "utf8"))) {
      problems.push(`${rel}:${v.line}:${v.column}  ${v.rule}: ${v.match}`);
    }
  }
  if (problems.length > 0) {
    console.error(problems.join("\n"));
    console.error(
      `\n${problems.length} hard-coded colour(s). Use a token from src/styles/globals.css ` +
        "(see docs/ui-style-guide.md, rule 1).",
    );
    process.exit(1);
  }
  console.log("Design tokens: no hard-coded colours found.");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main();
}
