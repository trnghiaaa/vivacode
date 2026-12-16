"use client";

import { useEffect, useState } from "react";

/*
 * Live microphone level, 0 (silent) to 1 (loud), from a MediaStream.
 * Feeds the LevelMeter component on ST3 and ST4. Reads an AnalyserNode
 * about 15 times a second; nothing is recorded here.
 */
export function useAudioLevel(stream: MediaStream | null | undefined): number {
  const [level, setLevel] = useState(0);

  const active = !!stream && stream.getAudioTracks().length > 0;

  useEffect(() => {
    if (!stream || stream.getAudioTracks().length === 0) return;
    const context = new AudioContext();
    const source = context.createMediaStreamSource(stream);
    const analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    source.connect(analyser);
    const samples = new Float32Array(analyser.fftSize);

    let frame = 0;
    let last = 0;
    const read = (now: number) => {
      frame = requestAnimationFrame(read);
      if (now - last < 66) return;
      last = now;
      analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (const s of samples) sum += s * s;
      const rms = Math.sqrt(sum / samples.length);
      // Speech sits roughly between 0.02 and 0.25 RMS; scale that onto 0 to 1.
      setLevel(Math.min(1, rms * 4));
    };
    frame = requestAnimationFrame(read);

    return () => {
      cancelAnimationFrame(frame);
      source.disconnect();
      void context.close();
    };
  }, [stream]);

  return active ? level : 0;
}

export type LevelWord = "silent" | "low" | "medium" | "high";

/** The word read out for a level ("Microphone level: medium"). */
export function levelWord(level: number): LevelWord {
  if (level < 0.05) return "silent";
  if (level < 0.3) return "low";
  if (level < 0.7) return "medium";
  return "high";
}
