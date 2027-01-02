import { describe, expect, it } from "vitest";

import { evidenceRanges } from "@/lib/evidence";

/** The marked parts of each answer. */
const markedIn = (answers: string[], ...quotes: string[]) =>
  evidenceRanges(answers, quotes).map((ranges, i) => ranges.map(([start, end]) => answers[i]!.slice(start, end)));
const marked = (text: string, ...quotes: string[]) => markedIn([text], ...quotes)[0];

describe("evidenceRanges", () => {
  it("finds an exact quote wherever it is said", () => {
    expect(marked("It is zero. I said it is zero.", "is zero")).toEqual(["is zero", "is zero"]);
    expect(marked("It is zero.", "It is one.", "")).toEqual([]);
  });

  it("finds a quote whose spacing differs from the transcript", () => {
    expect(marked("So it can't be  bigger than the\nsubtotal.", "can't be bigger than the subtotal.")).toEqual([
      "can't be  bigger than the\nsubtotal.",
    ]);
  });

  it("finds a quote in which a name was replaced before the AI read it", () => {
    expect(marked("I asked Binh Tran to check the rounding.", "I asked the author to check the rounding")).toEqual([
      "I asked Binh Tran to check the rounding",
    ]);
    expect(marked("Look at Binh's cart, it rounds up.", "the author's cart, it rounds up")).toEqual(["'s cart, it rounds up"]);
    expect(marked("We put sk-abc123 in the config file.", "We put [REDACTED_API_KEY] in the config")).toEqual([
      "We put sk-abc123 in the config",
    ]);
  });

  it("prefers the words as said, and skips a quote that is mostly placeholder", () => {
    expect(marked("I read what the author wrote.", "what the author wrote")).toEqual(["what the author wrote"]);
    expect(marked("Binh is here. This is it.", "the author is")).toEqual([]);
  });

  it("joins quotes that overlap", () => {
    expect(marked("because then the total would be wrong", "then the total", "the total would be")).toEqual(["then the total would be"]);
  });

  it("marks both parts of a quote that runs from an answer into the follow-up's", () => {
    const answers = ["I cap it at the subtotal", "because the total would be negative. We had that bug."];
    expect(markedIn(answers, "at the subtotal because the total would be negative.")).toEqual([
      ["at the subtotal"],
      ["because the total would be negative."],
    ]);
    // Over three answers, the last with nothing said after it.
    expect(markedIn(["One two", "three", "four five", ""], "two three four")).toEqual([["two"], ["three"], ["four"], []]);
  });

  it("keeps each quote in the answer it was said in", () => {
    expect(markedIn(["It is zero.", "", "I said it is zero."], "is zero", "I said")).toEqual([["is zero"], [], ["I said", "is zero"]]);
    expect(markedIn([], "is zero")).toEqual([]);
  });

  it("finds a redacted name in a quote that runs into the follow-up's answer", () => {
    expect(markedIn(["I asked Binh Tran", "to check the rounding."], "I asked the author to check the rounding")).toEqual([
      ["I asked Binh Tran"],
      ["to check the rounding"],
    ]);
  });

  it("treats punctuation in a quote as text", () => {
    expect(marked("Is it (a+b)? Yes.", "(a+b)?")).toEqual(["(a+b)?"]);
  });
});
