"use client";

import { useEffect } from "react";

/*
 * Calls a student back when a place opens in the waiting room (ST4, M19):
 * question 1 starts by itself, also while they are in another tab or window.
 */

/** Two rising notes: frequency in Hz, and when each starts, in seconds. */
const NOTES = [
  [660, 0],
  [880, 0.22],
] as const;
const NOTE_S = 0.35;
/** Never hold the viva up for the sound: a blocked or missing audio output may not say it ended. */
const LONGEST_MS = 1_000;

/** Plays the sound; settles once it is over, and never fails. */
export async function playPlaceOpened(): Promise<void> {
  if (typeof AudioContext === "undefined") return;
  let context: AudioContext | undefined;
  try {
    const audio = (context = new AudioContext());
    const over = new Promise<void>((resolve) => {
      for (const [frequency, at] of NOTES) {
        const start = audio.currentTime + at;
        const tone = audio.createOscillator();
        const volume = audio.createGain();
        tone.frequency.value = frequency;
        // Fades in and out, so it doesn't click.
        volume.gain.setValueAtTime(0, start);
        volume.gain.linearRampToValueAtTime(0.25, start + 0.02);
        volume.gain.linearRampToValueAtTime(0, start + NOTE_S);
        tone.connect(volume).connect(audio.destination);
        tone.start(start);
        tone.stop(start + NOTE_S);
        // The last note's end is the one that counts.
        tone.onended = at === NOTES[NOTES.length - 1]![1] ? () => resolve() : null;
      }
    });
    await Promise.race([over, new Promise((resolve) => window.setTimeout(resolve, LONGEST_MS))]);
  } catch {
    // No sound: the tab's title still says it.
  } finally {
    void context?.close().catch(() => {});
  }
}

const away = () => document.hidden || !document.hasFocus();

/** Once `opened`, the tab's title is `title` until the student is back on the page; no change if they never left. */
export function useAwayTitle(opened: boolean, title: string) {
  useEffect(() => {
    if (!opened || !away()) return;
    const before = document.title;
    document.title = title;
    const restore = () => {
      // Another page may have set its own title by now.
      if (document.title === title) document.title = before;
    };
    const onReturn = () => {
      if (!away()) restore();
    };
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("focus", onReturn);
    return () => {
      document.removeEventListener("visibilitychange", onReturn);
      window.removeEventListener("focus", onReturn);
      restore();
    };
  }, [opened, title]);
}
