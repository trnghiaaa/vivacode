"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useAudioLevel } from "@/lib/audio/level-meter";
import { useClipRecorder, useMicrophone } from "@/lib/audio/microphone";
import { SpeechTiming } from "@/lib/audio/speech-timing";
import { ApiError, apiRequest } from "@/lib/api/client";
import type { StudentViva, VivaEvent, VivaQueue, VivaTurn } from "@/lib/api/types";
import { vivaSession, type AnswerMeta } from "@/lib/api/viva-session";
import { myVivasQueryKey, vivaQueryKey } from "@/lib/api/vivas";
import { signInPathFor } from "@/lib/auth/routes";
import { forgetAnswer, keepAnswer, savedAnswer } from "@/lib/viva/saved-answer";
import { speak, stopSpeaking, unlockSpeech } from "@/lib/viva/speech";
import { stepFor } from "@/lib/viva/paths";

/*
 * Runs one viva in this tab (ST4; design section 10). The server decides
 * every step and every deadline; this follows it:
 *
 *   attach (this tab is the one) → Start or Continue (a click: fullscreen
 *   and speech need one) → waiting room if the cap is full → for each turn:
 *   read aloud → thinking (if set) → recording → saving (kept in the
 *   browser, retried) → what we heard, 3 s → the next turn → finish.
 *
 * After a reload a turn comes back `resumed`: no reading aloud, only the
 * time left. A `conflict` from the server means the viva moved on without
 * this tab: paused or finished (the page then shows that), or opened in
 * another tab ("open elsewhere").
 */

export type Phase =
  | { kind: "reading" }
  | { kind: "thinking"; startedAt: number; endsAt: number }
  | { kind: "recording"; startedAt: number; endsAt: number }
  | { kind: "saving"; attempt: number; durationMs: number }
  | { kind: "unsaved"; durationMs: number }
  | { kind: "heard"; transcript: string; until: number };

export type Screen =
  | { kind: "attaching" }
  | { kind: "ready"; resume: boolean }
  | { kind: "busy"; savingLast?: boolean }
  | { kind: "waiting"; queue: VivaQueue | null; checkedAt: number | null }
  | { kind: "turn"; turn: VivaTurn; phase: Phase; replaysLeft: number }
  | { kind: "elsewhere"; at: number }
  | {
      kind: "failed";
      message: string | null;
      requestId: string | null;
      retry: "attach" | "next";
      /** The microphone stopped (unplugged, or the permission was taken back). */
      microphone?: boolean;
    };

/** Upload tries before the student is asked to try again; 10 seconds apart. */
export const UPLOAD_TRIES = 3;
const RETRY_MS = 10_000;
/** How long the transcript shows before the next question. */
export const HEARD_MS = 3_000;
const QUEUE_POLL_MS = 5_000;
const EVENTS_FLUSH_MS = 5_000;
/** A recorder safety net beyond the longest answer; the page stops it on time. */
const RECORDER_MAX_MS = 150_000;

export function useVivaRun(viva: StudentViva) {
  const queryClient = useQueryClient();
  const vivaId = viva.id;
  const [screen, setScreen] = useState<Screen>({ kind: "attaching" });
  const token = useRef<string | null>(null);
  // Every turn (and stop) bumps this, so a late timer or answer from an old one is ignored.
  const generation = useRef(0);
  const timing = useRef<SpeechTiming | null>(null);
  const events = useRef<VivaEvent[]>([]);
  const currentTurn = useRef<VivaTurn | null>(null);

  const mic = useMicrophone();
  const level = useAudioLevel(mic.stream);
  const [speaking, setSpeaking] = useState(false);
  // Whether this answer has speech yet: the replay closes then.
  const [speechHeard, setSpeechHeard] = useState(false);

  const stopClipRef = useRef<() => void>(() => {});
  // Carries the viva on with a turn the server gave (set once beginTurn and finish exist).
  const carryOnRef = useRef<(next: Awaited<ReturnType<typeof vivaSession.next>>) => Promise<void>>(async () => {});

  const setPhase = useCallback((gen: number, turn: VivaTurn, phase: Phase) => {
    if (gen !== generation.current) return;
    setScreen((s) => ({ kind: "turn", turn, phase, replaysLeft: s.kind === "turn" ? s.replaysLeft : turn.replays_left }));
  }, []);

  /** What a failed call means for the viva: sign in again, moved on elsewhere, or a problem to show. */
  const failed = useCallback(
    async (error: unknown, retry: "attach" | "next") => {
      generation.current += 1;
      stopSpeaking();
      stopClipRef.current();
      if (error instanceof ApiError && error.code === "unauthenticated") {
        window.location.assign(signInPathFor(window.location.pathname));
        return;
      }
      if (error instanceof ApiError && (error.code === "conflict" || error.code === "viva_window_closed")) {
        try {
          const fresh = await apiRequest<StudentViva>(`/vivas/${encodeURIComponent(vivaId)}`);
          if (stepFor(fresh) !== "viva") {
            // Paused, finished or closed: the page's frame shows that.
            queryClient.setQueryData(vivaQueryKey(vivaId), fresh);
            void queryClient.invalidateQueries({ queryKey: myVivasQueryKey });
            return;
          }
          // Still running. If this tab can still ask for the next turn, the refused
          // call was only late (an answer after its turn closed): drop it and go on.
          // If that is refused too, another tab has taken the viva over.
          try {
            const next = await vivaSession.next(vivaId, token.current ?? "");
            await forgetAnswer(vivaId);
            await carryOnRef.current(next);
            return;
          } catch (probe) {
            if (probe instanceof ApiError && probe.code === "conflict") {
              setScreen({ kind: "elsewhere", at: Date.now() });
              return;
            }
          }
        } catch {
          // Fall through to the problem.
        }
      }
      const apiError = error instanceof ApiError ? error : null;
      setScreen({
        kind: "failed",
        message: apiError?.code === "network_error" ? null : apiError?.hasServerMessage ? apiError.message : null,
        requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
        retry,
      });
    },
    [queryClient, vivaId],
  );

  // ---- Attach: this tab becomes the one running the viva.
  const attach = useCallback(async () => {
    setScreen({ kind: "attaching" });
    try {
      const { tab_token } = await vivaSession.attach(vivaId);
      token.current = tab_token;
      const saved = await savedAnswer(vivaId);
      setScreen({ kind: "ready", resume: viva.state !== "mic_check" || saved !== null });
    } catch (error) {
      void failed(error, "attach");
    }
  }, [failed, viva.state, vivaId]);

  useEffect(() => {
    // Attach once, as the page opens.
    const id = window.setTimeout(() => void attach(), 0);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---- Finishing: submit, then the frame takes the student to Submitted (ST5).
  const finish = useCallback(async () => {
    try {
      await vivaSession.finish(vivaId, token.current!);
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: vivaQueryKey(vivaId) }),
        queryClient.invalidateQueries({ queryKey: myVivasQueryKey }),
      ]);
    } catch (error) {
      void failed(error, "next");
    }
  }, [failed, queryClient, vivaId]);

  // ---- Recording.
  const pendingMeta = useRef<{ turn: VivaTurn; gen: number } | null>(null);
  // The next try calls upload again, through this ref.
  const uploadRef = useRef<(gen: number, turn: VivaTurn, audio: Blob, meta: AnswerMeta, attempt: number) => void>(() => {});

  const upload = useCallback(
    async (gen: number, turn: VivaTurn, audio: Blob, meta: AnswerMeta, attempt: number) => {
      setPhase(gen, turn, { kind: "saving", attempt, durationMs: meta.duration_ms });
      try {
        const result = await vivaSession.answer(vivaId, token.current!, audio, meta);
        await forgetAnswer(vivaId);
        setPhase(gen, turn, { kind: "heard", transcript: result.transcript, until: Date.now() + HEARD_MS });
      } catch (error) {
        if (gen !== generation.current) return;
        if (error instanceof ApiError && error.code === "network_error") {
          if (attempt < UPLOAD_TRIES) {
            window.setTimeout(() => {
              if (gen === generation.current) uploadRef.current(gen, turn, audio, meta, attempt + 1);
            }, RETRY_MS);
            setPhase(gen, turn, { kind: "saving", attempt: attempt + 1, durationMs: meta.duration_ms });
          } else {
            setPhase(gen, turn, { kind: "unsaved", durationMs: meta.duration_ms });
          }
          return;
        }
        void failed(error, "next");
      }
    },
    [failed, setPhase, vivaId],
  );

  useEffect(() => {
    uploadRef.current = (...args) => void upload(...args);
  }, [upload]);

  const lastAudio = useRef<{ audio: Blob; meta: AnswerMeta } | null>(null);

  const { start: startClip, stop: stopClip } = useClipRecorder(mic.stream, RECORDER_MAX_MS, (audio) => {
    const pending = pendingMeta.current;
    if (!pending || pending.gen !== generation.current) return;
    const meta: AnswerMeta = { turn_id: pending.turn.id, ...timing.current!.result(Date.now()) };
    lastAudio.current = { audio, meta };
    void keepAnswer(vivaId, { audio, meta });
    void upload(pending.gen, pending.turn, audio, meta, 1);
  });
  useEffect(() => {
    stopClipRef.current = stopClip;
  }, [stopClip]);

  const loadNextRef = useRef<() => Promise<void>>(async () => {});

  const startRecording = useCallback(
    (gen: number, turn: VivaTurn) => {
      if (gen !== generation.current) return;
      const now = Date.now();
      const endsAt = Math.min(Date.parse(turn.answer_deadline), now + turn.answer_seconds * 1000);
      if (endsAt - now < 1000) {
        // The time ran out while away: the server closes the turn as no answer.
        void loadNextRef.current();
        return;
      }
      if (!mic.stream || mic.status !== "ready") {
        generation.current += 1;
        setScreen({ kind: "failed", message: null, requestId: null, retry: "next", microphone: true });
        return;
      }
      timing.current = new SpeechTiming(now);
      setSpeechHeard(false);
      pendingMeta.current = { turn, gen };
      startClip();
      setPhase(gen, turn, { kind: "recording", startedAt: now, endsAt });
    },
    [mic.status, mic.stream, setPhase, startClip],
  );

  const beginTurn = useCallback(
    async (turn: VivaTurn) => {
      generation.current += 1;
      const gen = generation.current;
      currentTurn.current = turn;
      setScreen({ kind: "turn", turn, phase: { kind: "reading" }, replaysLeft: turn.replays_left });
      const deadline = Date.parse(turn.answer_deadline);
      const answerMs = turn.answer_seconds * 1000;

      if (!turn.resumed) {
        setSpeaking(true);
        await speak(turn.text);
        setSpeaking(false);
        if (gen !== generation.current) return;
      }
      const now = Date.now();
      // Thinking time, never past the point where the full answer time would no longer fit.
      const thinkingEnd = Math.min(now + turn.thinking_seconds * 1000, deadline - answerMs);
      if (turn.thinking_seconds > 0 && thinkingEnd - now >= 1000) {
        setPhase(gen, turn, { kind: "thinking", startedAt: now, endsAt: thinkingEnd });
      } else {
        startRecording(gen, turn);
      }
    },
    [setPhase, startRecording],
  );

  const carryOn = useCallback(
    async (next: Awaited<ReturnType<typeof vivaSession.next>>) => {
      if (next.done) {
        generation.current += 1;
        setScreen({ kind: "busy" });
        await finish();
        return;
      }
      await beginTurn(next.turn);
    },
    [beginTurn, finish],
  );
  useEffect(() => {
    carryOnRef.current = carryOn;
  }, [carryOn]);

  const loadNext = useCallback(async () => {
    try {
      await carryOn(await vivaSession.next(vivaId, token.current!));
    } catch (error) {
      void failed(error, "next");
    }
  }, [carryOn, failed, vivaId]);

  /** Sends an answer kept in the browser (from before a reload or a failure), then the next turn. */
  const sendSavedThenNext = useCallback(async () => {
    try {
      const saved = await savedAnswer(vivaId);
      if (saved) {
        setScreen({ kind: "busy", savingLast: true });
        await vivaSession.answer(vivaId, token.current!, saved.audio, saved.meta);
        await forgetAnswer(vivaId);
      }
    } catch (error) {
      void failed(error, "next");
      return;
    }
    await loadNext();
  }, [failed, loadNext, vivaId]);

  useEffect(() => {
    loadNextRef.current = loadNext;
  }, [loadNext]);

  // ---- Waiting room (M19): checked every 5 seconds until a place opens.
  const waitForPlace = useCallback(() => {
    setScreen({ kind: "waiting", queue: null, checkedAt: null });
  }, []);

  useEffect(() => {
    if (screen.kind !== "waiting") return;
    const controller = new AbortController();
    let timer: number | undefined;
    const check = async () => {
      try {
        const queue = await vivaSession.queue(vivaId, token.current!, controller.signal);
        if (queue.started) {
          void loadNext();
          return;
        }
        setScreen({ kind: "waiting", queue, checkedAt: Date.now() });
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") return;
        if (error instanceof ApiError && error.code === "network_error") {
          timer = window.setTimeout(() => void check(), QUEUE_POLL_MS);
          return;
        }
        void failed(error, "next");
      }
    };
    timer = window.setTimeout(() => void check(), screen.checkedAt === null ? 0 : QUEUE_POLL_MS);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [failed, loadNext, screen, vivaId]);

  // ---- Start (first time) or Continue (after a reload): the click that allows fullscreen and speech.
  const begin = useCallback(async () => {
    if (screen.kind !== "ready") return;
    unlockSpeech();
    void document.documentElement.requestFullscreen?.().catch(() => {});
    const resume = screen.resume;
    setScreen({ kind: "busy" });
    try {
      if (!resume) {
        const started = await vivaSession.start(vivaId, token.current!);
        if (started.state === "waiting") return waitForPlace();
      } else if (viva.state === "waiting") {
        return waitForPlace();
      }
    } catch (error) {
      void failed(error, "next");
      return;
    }
    // A recording kept from before a reload uploads first.
    await sendSavedThenNext();
  }, [failed, screen, sendSavedThenNext, viva.state, vivaId, waitForPlace]);

  // ---- Timers inside a turn: thinking ends, recording ends, the transcript moves on.
  useEffect(() => {
    if (screen.kind !== "turn") return;
    const { phase, turn } = screen;
    const gen = generation.current;
    let at: number | null = null;
    let act = () => {};
    if (phase.kind === "thinking") {
      at = phase.endsAt;
      act = () => startRecording(gen, turn);
    } else if (phase.kind === "recording") {
      at = phase.endsAt;
      act = stopClip;
    } else if (phase.kind === "heard") {
      at = phase.until;
      act = () => {
        if (gen === generation.current) void loadNext();
      };
    }
    if (at === null) return;
    const id = window.setTimeout(act, Math.max(0, at - Date.now()));
    return () => window.clearTimeout(id);
  }, [loadNext, screen, startRecording, stopClip]);

  // ---- Speech start and pauses, from the level while recording.
  const recording = screen.kind === "turn" && screen.phase.kind === "recording";
  useEffect(() => {
    if (!recording || !timing.current) return;
    timing.current.hear(level, Date.now());
    if (timing.current.speaking) setSpeechHeard(true);
  }, [level, recording]);

  const answerNow = useCallback(() => {
    if (screen.kind === "turn" && screen.phase.kind === "thinking") startRecording(generation.current, screen.turn);
  }, [screen, startRecording]);

  const done = useCallback(() => {
    if (recording) stopClip();
  }, [recording, stopClip]);

  const retryUpload = useCallback(() => {
    if (screen.kind !== "turn" || screen.phase.kind !== "unsaved" || !lastAudio.current) return;
    void upload(generation.current, screen.turn, lastAudio.current.audio, lastAudio.current.meta, 1);
  }, [screen, upload]);

  // Replay: once per question, until the student starts speaking.
  const canReplay =
    screen.kind === "turn" &&
    screen.replaysLeft > 0 &&
    !speaking &&
    (screen.phase.kind === "thinking" || (screen.phase.kind === "recording" && !speechHeard));
  const replay = useCallback(async () => {
    if (screen.kind !== "turn" || !canReplay) return;
    const { turn } = screen;
    setScreen({ ...screen, replaysLeft: screen.replaysLeft - 1 });
    events.current.push({ type: "question_replayed", at: new Date().toISOString(), turn_id: turn.id });
    setSpeaking(true);
    await speak(turn.text);
    setSpeaking(false);
  }, [canReplay, screen]);

  // Space ends the answer, as Done does.
  useEffect(() => {
    if (!recording) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.code !== "Space" || event.repeat) return;
      event.preventDefault();
      stopClip();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [recording, stopClip]);

  // ---- Integrity events (M14): leaving the tab, the window or fullscreen; sent every few seconds.
  // Fullscreen: whether the student has left it since entering (the banner asks them back).
  const [leftFullscreen, setLeftFullscreen] = useState(false);
  useEffect(() => {
    const onChange = () => setLeftFullscreen(document.fullscreenElement === null);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  const running = screen.kind === "turn" || screen.kind === "waiting";
  useEffect(() => {
    if (!running) return;
    const log = (type: VivaEvent["type"]) =>
      events.current.push({ type, at: new Date().toISOString(), turn_id: currentTurn.current?.id });
    const flush = () => {
      if (events.current.length === 0 || !token.current) return;
      const batch = events.current.splice(0);
      vivaSession.events(vivaId, token.current, batch).catch(() => {
        events.current.unshift(...batch);
      });
    };
    const onVisibility = () => {
      log(document.hidden ? "tab_hidden" : "tab_shown");
      if (document.hidden) flush();
    };
    const onBlur = () => log("window_blur");
    const onFocus = () => log("window_focus");
    const onFullscreen = () => log(document.fullscreenElement !== null ? "fullscreen_enter" : "fullscreen_exit");
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("blur", onBlur);
    window.addEventListener("focus", onFocus);
    document.addEventListener("fullscreenchange", onFullscreen);
    const id = window.setInterval(flush, EVENTS_FLUSH_MS);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("fullscreenchange", onFullscreen);
      window.clearInterval(id);
      flush();
    };
  }, [running, vivaId]);

  // Stop everything in this tab once the viva runs elsewhere.
  useEffect(() => {
    if (screen.kind !== "elsewhere") return;
    stopSpeaking();
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
  }, [screen.kind]);

  const retry = useCallback(() => {
    if (screen.kind !== "failed") return;
    if (screen.retry === "attach") void attach();
    else {
      setScreen({ kind: "busy" });
      void sendSavedThenNext();
    }
  }, [attach, screen, sendSavedThenNext]);

  return {
    screen,
    mic,
    level,
    speaking,
    leftFullscreen,
    canReplay,
    begin,
    answerNow,
    done,
    replay,
    retry,
    retryUpload,
    enterFullscreen: () => void document.documentElement.requestFullscreen?.().catch(() => {}),
  };
}
