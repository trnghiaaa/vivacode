import { describe, expect, it } from "vitest";

import { evidenceRanges } from "@/lib/evidence";

const marked = (text: string, ...quotes: string[]) => evidenceRanges(text, quotes).map(([start, end]) => text.slice(start, end));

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

  it("treats punctuation in a quote as text", () => {
    expect(marked("Is it (a+b)? Yes.", "(a+b)?")).toEqual(["(a+b)?"]);
  });
});
