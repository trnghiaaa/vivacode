import { describe, expect, it } from "vitest";

import { findViolations } from "./check-design-tokens.mjs";

const rules = (source) => findViolations(source).map((v) => v.rule);

describe("findViolations", () => {
  it("accepts token classes and data-driven styles", () => {
    expect(rules('<div className="bg-paper text-ink-muted border-line-strong" />')).toEqual([]);
    expect(rules("style={{ width: `${share}%` }}")).toEqual([]);
    expect(rules('<a href="#main">Skip</a>')).toEqual([]);
    expect(rules("bg-transparent text-current")).toEqual([]);
  });

  it("flags hex colours, including arbitrary Tailwind values", () => {
    expect(rules('style={{ color: "#fbfaf7" }}')).toEqual(["hex colour"]);
    expect(rules('className="bg-[#fff]"')).toEqual(["hex colour"]);
    expect(rules("fill: #1f1d1a80;")).toEqual(["hex colour"]);
  });

  it("flags colour functions", () => {
    expect(rules("color: rgb(0 0 0);")).toEqual(["colour function"]);
    expect(rules('className="text-[oklch(0.5_0.1_200)]"')).toEqual(["colour function"]);
  });

  it("flags Tailwind default palette classes, which render nothing here", () => {
    expect(rules('className="bg-white"')).toEqual(["Tailwind default palette class"]);
    expect(rules('className="hover:text-gray-500 border-t-red-600/50"')).toEqual([
      "Tailwind default palette class",
      "Tailwind default palette class",
    ]);
  });

  it("skips a line marked design-tokens-ignore", () => {
    expect(rules('const brand = "#2a78d6"; // design-tokens-ignore: GitHub logo colour')).toEqual(
      [],
    );
  });

  it("reports the line and column", () => {
    expect(findViolations('ok\nconst c = "#abc";')).toEqual([
      { line: 2, column: 12, rule: "hex colour", match: "#abc" },
    ]);
  });
});
