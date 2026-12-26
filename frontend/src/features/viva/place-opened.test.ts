import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { playPlaceOpened } from "@/features/viva/place-opened";

/** Just enough Web Audio; `ends`: whether the notes report that they ended. */
function audio(ends: boolean) {
  const notes: number[] = [];
  const close = vi.fn(async () => {});
  class FakeContext {
    currentTime = 0;
    destination = {};
    close = close;
    createGain() {
      return { gain: { setValueAtTime: vi.fn(), linearRampToValueAtTime: vi.fn() }, connect: vi.fn() };
    }
    createOscillator() {
      const tone = {
        frequency: { value: 0 },
        onended: null as (() => void) | null,
        connect: (to: unknown) => to,
        start: () => void notes.push(tone.frequency.value),
        stop: (at: number) => void (ends && setTimeout(() => tone.onended?.(), at * 1000)),
      };
      return tone;
    }
  }
  vi.stubGlobal("AudioContext", FakeContext);
  return { notes, close };
}

/** Whether the sound is over after `ms`. */
async function overAfter(ms: number) {
  let over = false;
  void playPlaceOpened().then(() => (over = true));
  await vi.advanceTimersByTimeAsync(ms);
  return over;
}

describe("playPlaceOpened", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("plays two rising notes, waits for the last one and closes the audio", async () => {
    const { notes, close } = audio(true);
    expect(await overAfter(400)).toBe(false);
    await vi.advanceTimersByTimeAsync(200);
    expect(notes).toEqual([660, 880]);
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("never holds the viva up for more than a second when the browser plays nothing", async () => {
    const { close } = audio(false);
    expect(await overAfter(1_000)).toBe(true);
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("goes on at once without Web Audio, or when it fails", async () => {
    vi.stubGlobal("AudioContext", undefined);
    expect(await overAfter(0)).toBe(true);
    vi.stubGlobal("AudioContext", function () {
      throw new Error("too many audio contexts");
    });
    expect(await overAfter(0)).toBe(true);
  });
});
