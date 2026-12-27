import { describe, expect, it } from "vitest";

import { audioUnit, formatAudio, formatCount, formatTokens } from "@/features/usage/amounts";
import { scaleTop } from "@/features/usage/requests-chart";

describe("amounts on AI usage", () => {
  it.each([
    [0, "0"],
    [950, "950"],
    [1000, "1k"],
    [6200, "6.2k"],
    [186_000, "186k"],
    [199_999, "199k"],
    [999_999, "999k"],
    [1_250_000, "1.2M"],
  ])("shortens %i tokens to %s, cut and never rounded up", (value, text) => {
    expect(formatTokens(value)).toBe(text);
  });

  it("groups thousands", () => {
    expect(formatCount(14_400)).toBe("14,400");
  });

  it.each([
    [0, "minutes", "0"],
    [45.6, "seconds", "45"],
    [90, "minutes", "1.5"],
    [22_320, "hours", "6.2"],
    [28_799, "hours", "7.9"],
  ] as const)("shows %d seconds of audio in %s", (seconds, unit, text) => {
    expect(audioUnit(seconds)).toBe(unit);
    expect(formatAudio(seconds, unit)).toBe(text);
  });

  it.each([
    [0, 2],
    [1, 2],
    [3, 4],
    [10, 10],
    [11, 20],
    [860, 1000],
    [1001, 2000],
    [2500, 4000],
  ])("puts a highest day of %i under a scale of %i", (max, top) => {
    expect(scaleTop(max)).toBe(top);
  });
});
