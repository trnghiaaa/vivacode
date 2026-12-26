"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/*
 * The microphone for the mic check (ST3) and the viva (ST4): permission, the
 * list of microphones, and a short recording. Nothing here uploads; the
 * pages send what is recorded.
 */

/**
 * - asking: the browser's permission prompt is open;
 * - ready: allowed, with a live stream;
 * - blocked: the student or the browser refused;
 * - missing: no microphone is connected;
 * - unsupported: this browser cannot record (no getUserMedia or MediaRecorder).
 */
export type MicStatus = "asking" | "ready" | "blocked" | "missing" | "unsupported";

export type MicDevice = { id: string; label: string };

const supported = () =>
  typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined";

/**
 * Asks for the microphone as soon as it is used, then keeps one stream open
 * until the page closes. `choose(id)` switches to another microphone;
 * `retry()` asks again after a refusal.
 */
export function useMicrophone() {
  // Drawn only in the browser (after the viva loads), so this reads the browser directly.
  const [status, setStatus] = useState<MicStatus>(() => (supported() ? "asking" : "unsupported"));
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [devices, setDevices] = useState<MicDevice[]>([]);
  // The microphone the student picked; until then, the browser's default.
  const [chosen, setChosen] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const current = useRef<MediaStream | null>(null);

  useEffect(() => {
    let cancelled = false;
    if (!supported()) return;
    const constraints: MediaStreamConstraints = {
      audio: chosen ? { deviceId: { exact: chosen } } : true,
    };
    navigator.mediaDevices
      .getUserMedia(constraints)
      .then(async (next) => {
        if (cancelled) {
          next.getTracks().forEach((track) => track.stop());
          return;
        }
        current.current?.getTracks().forEach((track) => track.stop());
        current.current = next;
        setStream(next);
        setStatus("ready");
        // Unplugged, or the permission taken back: the track ends.
        next.getAudioTracks()[0]?.addEventListener("ended", () => {
          if (current.current === next) setStatus("missing");
        });
        // Labels are only given once the microphone is allowed.
        const all = await navigator.mediaDevices.enumerateDevices();
        if (cancelled) return;
        setDevices(
          all
            .filter((d) => d.kind === "audioinput" && d.deviceId !== "default" && d.deviceId !== "communications")
            .map((d, i) => ({ id: d.deviceId, label: d.label || `Microphone ${i + 1}` })),
        );
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        const name = error instanceof DOMException ? error.name : "";
        setStatus(name === "NotFoundError" || name === "OverconstrainedError" ? "missing" : "blocked");
      });
    return () => {
      cancelled = true;
    };
  }, [chosen, attempt]);

  // Release the microphone when the page closes.
  useEffect(() => () => current.current?.getTracks().forEach((track) => track.stop()), []);

  const choose = useCallback((id: string) => setChosen(id), []);
  const retry = useCallback(() => {
    setStatus("asking");
    setAttempt((n) => n + 1);
  }, []);

  /** Lets go of the microphone while the page stays open. */
  const release = useCallback(() => current.current?.getTracks().forEach((track) => track.stop()), []);

  // The microphone in use, as the stream reports it.
  const deviceId = chosen ?? stream?.getAudioTracks()[0]?.getSettings().deviceId ?? null;

  return { status, stream, devices, deviceId, choose, retry, release };
}

/** The recording format: WebM with Opus, or MP4 (AAC) on Safari. */
function recordingType(): string | undefined {
  const types = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"];
  return types.find((type) => MediaRecorder.isTypeSupported?.(type));
}

/**
 * A short recording from a live stream: `start()` begins it, `stop()` ends
 * it, and it also ends by itself after `maxMs`. `onDone` gets the clip.
 */
export function useClipRecorder(stream: MediaStream | null, maxMs: number, onDone: (clip: Blob) => void) {
  const [recording, setRecording] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const done = useRef(onDone);
  useEffect(() => {
    done.current = onDone;
  }, [onDone]);

  const stop = useCallback(() => {
    window.clearTimeout(timer.current);
    if (recorder.current?.state === "recording") recorder.current.stop();
  }, []);

  const start = useCallback(() => {
    if (!stream || recorder.current?.state === "recording") return;
    const type = recordingType();
    const next = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
    const chunks: Blob[] = [];
    next.ondataavailable = (event) => {
      if (event.data.size > 0) chunks.push(event.data);
    };
    next.onstop = () => {
      setRecording(false);
      done.current(new Blob(chunks, { type: next.mimeType || type || "audio/webm" }));
    };
    recorder.current = next;
    next.start();
    setRecording(true);
    timer.current = window.setTimeout(stop, maxMs);
  }, [stream, maxMs, stop]);

  // A recording in progress stops if the page closes.
  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
      if (recorder.current?.state === "recording") {
        recorder.current.onstop = null;
        recorder.current.stop();
      }
    },
    [],
  );

  return { recording, start, stop };
}
