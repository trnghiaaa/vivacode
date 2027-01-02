"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { playPlaceOpened } from "@/features/viva/place-opened";
import { useAudioLevel } from "@/lib/audio/level-meter";
import { useClipRecorder, useMicrophone } from "@/lib/audio/microphone";
import { SpeechTiming } from "@/lib/audio/speech-timing";
import { ApiError, apiRequest } from "@/lib/api/client";
import type { StudentViva, VivaEvent, VivaNext, VivaQueueOut, VivaTurn, VivaTurnTiming } from "@/lib/api/types";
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
 *   browser, retried until the server has it) → what we heard, 3 s → the
 *   next turn → finish.
 *
 * After a reload GET /next gives the same turn with less time left: it is
 * `resumed`, so no reading aloud, only the time left. A `conflict` from the
 * server means the viva moved on without this tab: paused or finished (the
 * page then shows that), or opened in another tab ("open elsewhere"). A tab
 * of the same browser is told at once (BroadcastChannel); another device's is
 * noticed at this page's next call.
 *
 * Report a technical problem (S18) pauses the viva on the server. Until it
 * answers, the question and its recording go on; then this tab stops, drops the
 * answer being recorded, and the page's frame shows the paused screen.
 */

/**
 * A turn as this page runs it: the server's turn and timing (GET /next), and
 * what the page works out from them once, when the turn arrives.
 */
export type RunTurn = VivaTurn & {
  timing: VivaTurnTiming;
  replays_left: number;
  /**
   * The server deadline on this computer's clock: when the turn arrived plus
   * `seconds_left`, so a browser clock that is off does not move it.
   */
  deadlineAt: number;
  /** Add to a time on this computer's clock to get the server's, in ms. */
  clockOffset: number;
  /** Served before (a reload, or this page asking again): no reading aloud, only the time left. */
  resumed: boolean;
};

/** The server's states of a viva under way: a technical problem can be reported. */
const RUNNING_STATES: readonly string[] = ["question_shown", "thinking", "recording", "transcribing", "deciding", "interrupted"];

/** A turn whose clock has run longer than this was shown before: it is not read aloud again. */
const RESUMED_AFTER_S = 5;

/** Recording this long without any speech: the page says it can't hear the student. */
export const UNHEARD_MS = 10_000;

export type Phase =
  | { kind: "reading" }
  | { kind: "thinking"; startedAt: number; endsAt: number }
  | { kind: "recording"; startedAt: number; endsAt: number }
  | { kind: "saving"; attempt: number; durationMs: number }
  /** Every early try failed; it still tries every 10 seconds. `sending`: a try is under way. */
  | { kind: "unsaved"; durationMs: number; sending: boolean }
  /** `spoke`: the browser heard speech, so an empty transcript means it could not be turned into text. */
  | { kind: "heard"; transcript: string; spoke: boolean; until: number };

/** What Try again does after a problem: the call that failed, once more. */
type Retry = "attach" | "start" | "next";

export type Screen =
  | { kind: "attaching" }
  | { kind: "ready"; resume: boolean }
  | { kind: "busy"; savingLast?: boolean }
  /** `unreachable`: the last check got no answer; it keeps checking. */
  | { kind: "waiting"; queue: VivaQueueOut | null; checkedAt: number | null; unreachable?: boolean }
  | { kind: "turn"; turn: RunTurn; phase: Phase; replaysLeft: number }
  | { kind: "elsewhere"; at: number }
  | {
      kind: "failed";
      /**
       * `ai`: a short pause while the AI is down, with no clock running. `windowOver`: the
       * grace period ended during the viva. `server`: an answer came, but only a bare 5xx
       * (the /api forward gave up waiting), so the student's connection is not the problem.
       */
      reason?: "ai" | "windowOver" | "server";
      message: string | null;
      requestId: string | null;
      retry: Retry;
      /**
       * The microphone stopped (unplugged, or the permission was taken back):
       * during a question, whose clock keeps running, or between questions.
       */
      microphone?: "question" | "between";
    };

/** Upload tries, 10 seconds apart, before the page says the answer is not saved yet (it keeps trying). */
export const UPLOAD_TRIES = 3;
const RETRY_MS = 10_000;
/** How long the transcript shows before the next question. */
export const HEARD_MS = 3_000;
const QUEUE_POLL_MS = 5_000;
const EVENTS_FLUSH_MS = 5_000;
/** How often to ask for the next turn while the server closes one whose time is up. */
const CLOSING_POLL_MS = 1_000;
/** A recorder safety net beyond the longest answer; the page stops it on time. */
const RECORDER_MAX_MS = 150_000;

export function useVivaRun(viva: StudentViva) {
  const queryClient = useQueryClient();
  const vivaId = viva.id;
  const [screen, setScreen] = useState<Screen>({ kind: "attaching" });
  // The viva is under way: it was when this page opened, or a question has been shown since.
  const [underWay, setUnderWay] = useState(RUNNING_STATES.includes(viva.state));
  // This tab's token; empty until attach answers.
  const token = useRef("");
  // Every turn (and stop) bumps this, so a late timer or answer from an old one is ignored.
  const generation = useRef(0);
  const timing = useRef<SpeechTiming | null>(null);
  const events = useRef<VivaEvent[]>([]);
  const currentTurn = useRef<RunTurn | null>(null);
  // Turns this page has already been given, so one asked for again is not read aloud twice.
  const seenTurns = useRef(new Set<string>());
  // A turn is on screen: only then does a refused event batch mean the viva moved on.
  const turnOnScreen = useRef(false);
  const tabs = useRef<BroadcastChannel | null>(null);

  const mic = useMicrophone();
  const level = useAudioLevel(mic.stream);
  const [speaking, setSpeaking] = useState(false);
  // Whether this answer has speech yet: the replay closes then.
  const [speechHeard, setSpeechHeard] = useState(false);

  const stopClipRef = useRef<() => void>(() => {});
  // Carries the viva on with a turn the server gave (set once beginTurn and finish exist).
  const carryOnRef = useRef<(next: VivaNext) => Promise<void>>(async () => {});

  const setPhase = useCallback((gen: number, turn: RunTurn, phase: Phase) => {
    if (gen !== generation.current) return;
    setScreen((s) => ({ kind: "turn", turn, phase, replaysLeft: s.kind === "turn" ? s.replaysLeft : turn.replays_left }));
  }, []);

  /**
   * Reloads the viva; when it is no longer at the viva step (paused, finished
   * or closed), the page's frame shows that and this returns true. A viva still
   * waiting for a place when its grace period ends expires (design section 10);
   * `windowClosed` shows that now, as the scheduled task that saves it may not have run yet.
   */
  const showWhereItStands = useCallback(async (windowClosed = false) => {
    let fresh = await apiRequest<StudentViva>(`/vivas/${encodeURIComponent(vivaId)}`);
    if (windowClosed && fresh.state === "waiting") fresh = { ...fresh, state: "expired" };
    if (stepFor(fresh) === "viva") return false;
    queryClient.setQueryData(vivaQueryKey(vivaId), fresh);
    void queryClient.invalidateQueries({ queryKey: myVivasQueryKey });
    return true;
  }, [queryClient, vivaId]);

  /**
   * The viva is gone: the lecturer deleted its data (L4). The page's frame
   * reloads it and says it was removed, and drops the answer kept here.
   */
  const showItIsGone = useCallback(async () => {
    // Leaving fullscreen logs an event; that it is refused too is not news.
    turnOnScreen.current = false;
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
    void queryClient.invalidateQueries({ queryKey: myVivasQueryKey });
    await queryClient.invalidateQueries({ queryKey: vivaQueryKey(vivaId) });
  }, [queryClient, vivaId]);

  /**
   * What a failed call means for the viva: sign in again, gone, moved on elsewhere,
   * or a problem to show. `answerRefused`: the call was an answer, so a
   * conflict in a tab that still runs the viva means it will never be taken.
   */
  const failed = useCallback(
    async (error: unknown, retry: Retry, answerRefused = false) => {
      generation.current += 1;
      stopSpeaking();
      stopClipRef.current();
      if (error instanceof ApiError && error.code === "unauthenticated") {
        window.location.assign(signInPathFor(window.location.pathname));
        return;
      }
      if (error instanceof ApiError && error.code === "not_found") {
        await showItIsGone();
        // Seen only if that reload failed too; Try again then asks the server once more.
      }
      if (error instanceof ApiError && (error.code === "conflict" || error.code === "viva_window_closed")) {
        try {
          // Paused, finished or closed: the page's frame shows that.
          if (await showWhereItStands(error.code === "viva_window_closed")) return;
          // Not attached yet: there is no other tab to blame, so show the server's reason.
          if (!token.current) throw error;
          // Still running. If this tab can still ask for the next turn, the refused
          // call was only late (an answer after its turn closed): drop it and go on.
          // If that is refused too, another tab has taken the viva over.
          try {
            const next = await vivaSession.next(vivaId, token.current);
            if (answerRefused) await forgetAnswer(vivaId);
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
      const reason =
        apiError?.code === "ai_unavailable" && apiError.hasServerMessage
          ? "ai"
          : apiError?.code === "viva_window_closed" && retry === "next"
            ? "windowOver"
            : apiError && apiError.status >= 500 && !apiError.hasServerMessage
              ? "server"
              : undefined;
      setScreen({
        kind: "failed",
        reason,
        message: apiError?.code === "network_error" ? null : apiError?.hasServerMessage ? apiError.message : null,
        requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
        retry,
      });
    },
    [showItIsGone, showWhereItStands, vivaId],
  );

  // ---- Attach: this tab becomes the one running the viva.
  const attach = useCallback(async () => {
    setScreen({ kind: "attaching" });
    try {
      token.current = (await vivaSession.attach(vivaId)).tab_token;
      tabs.current?.postMessage("attached");
      const saved = await savedAnswer(vivaId);
      setScreen({ kind: "ready", resume: viva.state !== "mic_check" || saved !== null });
    } catch (error) {
      void failed(error, "attach");
    }
  }, [failed, viva.state, vivaId]);

  // Another tab of this browser attached: check with the server, which logs the
  // second tab (M14) and refuses this one, so it stops without waiting for its next call.
  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") return;
    const channel = new BroadcastChannel(`vivacode:viva:${vivaId}`);
    channel.onmessage = () => {
      if (token.current) void failed(new ApiError({ code: "conflict", status: 409 }), "next");
    };
    tabs.current = channel;
    return () => {
      channel.close();
      tabs.current = null;
    };
  }, [failed, vivaId]);

  useEffect(() => {
    // Attach once, as the page opens.
    const id = window.setTimeout(() => void attach(), 0);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---- Finishing: submit, then the frame takes the student to Submitted (ST5).
  const finish = useCallback(async () => {
    try {
      await vivaSession.finish(vivaId, token.current);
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
  const pendingMeta = useRef<{ turn: RunTurn; gen: number } | null>(null);
  // The next try calls upload again, through this ref.
  const uploadRef = useRef<(gen: number, turn: RunTurn, audio: Blob, meta: AnswerMeta, attempt: number) => void>(() => {});
  const retryTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(retryTimer.current), []);

  const upload = useCallback(
    async (gen: number, turn: RunTurn, audio: Blob, meta: AnswerMeta, attempt: number) => {
      window.clearTimeout(retryTimer.current);
      const durationMs = meta.duration_ms;
      const trying = (n: number, sending: boolean): Phase =>
        n > UPLOAD_TRIES ? { kind: "unsaved", durationMs, sending } : { kind: "saving", attempt: n, durationMs };
      setPhase(gen, turn, trying(attempt, true));
      // A later try sends the audio kept in the browser: the server then takes it
      // after the deadline too, as long as it was recorded before (guide 6.3).
      const send = (again: boolean) => vivaSession.answer(vivaId, token.current, audio, meta, again);
      try {
        const result = await send(attempt > 1).catch((error: unknown) => {
          // A slow first upload can arrive after the deadline; say it was recorded before.
          if (attempt === 1 && error instanceof ApiError && error.code === "conflict") return send(true);
          throw error;
        });
        await forgetAnswer(vivaId);
        setPhase(gen, turn, {
          kind: "heard",
          transcript: result.transcript,
          spoke: meta.speech_start_ms !== null,
          until: Date.now() + HEARD_MS,
        });
      } catch (error) {
        if (gen !== generation.current) return;
        if (error instanceof ApiError && error.code === "network_error") {
          // Three tries, then every 10 seconds for as long as the page is open (design section 10).
          retryTimer.current = window.setTimeout(() => {
            if (gen === generation.current) uploadRef.current(gen, turn, audio, meta, attempt + 1);
          }, RETRY_MS);
          setPhase(gen, turn, trying(attempt + 1, false));
          return;
        }
        void failed(error, "next", true);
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
    const figures = timing.current!.result(Date.now());
    const { clockOffset, timing: turnTiming } = pending.turn;
    // In the server's time, which decides whether a late upload was recorded before the deadline.
    const recordedAt = Math.max(Date.parse(figures.recorded_at) + clockOffset, Date.parse(turnTiming.shown_at));
    const meta: AnswerMeta = { turn_id: pending.turn.id, ...figures, recorded_at: new Date(recordedAt).toISOString() };
    lastAudio.current = { audio, meta };
    void keepAnswer(vivaId, { audio, meta });
    void upload(pending.gen, pending.turn, audio, meta, 1);
  });
  useEffect(() => {
    stopClipRef.current = stopClip;
  }, [stopClip]);

  const loadNextRef = useRef<() => Promise<void>>(async () => {});

  const microphoneLost = useCallback((when: "question" | "between") => {
    generation.current += 1;
    stopSpeaking();
    setScreen({ kind: "failed", message: null, requestId: null, retry: "next", microphone: when });
  }, []);

  const startRecording = useCallback(
    (gen: number, turn: RunTurn) => {
      if (gen !== generation.current) return;
      const now = Date.now();
      const endsAt = Math.min(turn.deadlineAt, now + turn.timing.answer_seconds * 1000);
      if (endsAt - now < 1000) {
        // The time ran out while away: the server closes the turn as no answer, a few
        // seconds after the deadline. Until then it gives the same turn, so ask again slowly.
        generation.current += 1;
        const closing = generation.current;
        setScreen({ kind: "busy" });
        window.setTimeout(() => {
          if (closing === generation.current) void loadNextRef.current();
        }, CLOSING_POLL_MS);
        return;
      }
      if (!mic.stream || mic.status !== "ready") {
        microphoneLost("question");
        return;
      }
      timing.current = new SpeechTiming(now);
      setSpeechHeard(false);
      pendingMeta.current = { turn, gen };
      startClip();
      setPhase(gen, turn, { kind: "recording", startedAt: now, endsAt });
    },
    [mic.status, mic.stream, microphoneLost, setPhase, startClip],
  );

  const beginTurn = useCallback(
    async (turn: RunTurn) => {
      generation.current += 1;
      const gen = generation.current;
      currentTurn.current = turn;
      setUnderWay(true);
      setScreen({ kind: "turn", turn, phase: { kind: "reading" }, replaysLeft: turn.replays_left });
      const deadline = turn.deadlineAt;
      const answerMs = turn.timing.answer_seconds * 1000;
      const thinkingMs = turn.timing.thinking_seconds * 1000;

      if (!turn.resumed) {
        setSpeaking(true);
        await speak(turn.text);
        setSpeaking(false);
        if (gen !== generation.current) return;
      }
      const now = Date.now();
      // Thinking time, never past the point where the full answer time would no longer fit.
      const thinkingEnd = Math.min(now + thinkingMs, deadline - answerMs);
      if (thinkingMs > 0 && thinkingEnd - now >= 1000) {
        setPhase(gen, turn, { kind: "thinking", startedAt: now, endsAt: thinkingEnd });
      } else {
        startRecording(gen, turn);
      }
    },
    [setPhase, startRecording],
  );

  /** The server's turn as this page runs it (see RunTurn). */
  const toRunTurn = useCallback((turn: VivaTurn, timing: VivaTurnTiming, replaysLeft: number): RunTurn => {
    const full = timing.read_aloud_seconds + timing.thinking_seconds + timing.answer_seconds;
    const resumed = seenTurns.current.has(turn.id) || full - timing.seconds_left > RESUMED_AFTER_S;
    seenTurns.current.add(turn.id);
    const deadlineAt = Date.now() + timing.seconds_left * 1000;
    const clockOffset = Date.parse(timing.answer_deadline) - deadlineAt;
    return { ...turn, timing, replays_left: replaysLeft, deadlineAt, clockOffset, resumed };
  }, []);

  // Whether the student has been in the waiting room, so the start of the viva is announced.
  const [waited, setWaited] = useState(false);
  // A place has opened in the waiting room; the ref stops a repeated check from playing the sound again.
  const [placeOpened, setPlaceOpened] = useState(false);
  const calledBack = useRef(false);
  const waitForPlace = useCallback(() => {
    setWaited(true);
    setScreen({ kind: "waiting", queue: null, checkedAt: null });
  }, []);

  /*
   * What GET /next said: a turn to answer, or no turn, and `state` says why:
   * `deciding` once every question is answered (finish), `waiting` for a
   * place (M19), or paused or already submitted (the frame shows that).
   */
  const carryOn = useCallback(
    async (next: VivaNext) => {
      if (next.turn && next.timing) {
        await beginTurn(toRunTurn(next.turn, next.timing, next.replays_left));
        return;
      }
      generation.current += 1;
      if (next.state === "deciding") {
        setScreen({ kind: "busy" });
        await finish();
        return;
      }
      if (next.state === "waiting") return waitForPlace();
      if (!(await showWhereItStands())) {
        setScreen({ kind: "failed", message: null, requestId: null, retry: "next" });
      }
    },
    [beginTurn, finish, showWhereItStands, toRunTurn, waitForPlace],
  );
  useEffect(() => {
    carryOnRef.current = carryOn;
  }, [carryOn]);

  const loadNext = useCallback(async () => {
    try {
      await carryOn(await vivaSession.next(vivaId, token.current));
    } catch (error) {
      void failed(error, "next");
    }
  }, [carryOn, failed, vivaId]);

  const flushEvents = useCallback(async () => {
    if (events.current.length === 0) return;
    const batch = events.current.splice(0);
    try {
      await vivaSession.events(vivaId, token.current, batch);
    } catch (error) {
      if (!(error instanceof ApiError)) return;
      // Kept for the next send only when the connection dropped; a refused batch would be refused again.
      if (error.code === "network_error") events.current.unshift(...batch);
      // Refused during a question: another tab has taken the viva over, or it was closed or deleted.
      else if ((error.code === "conflict" || error.code === "not_found") && turnOnScreen.current) void failed(error, "next");
    }
  }, [failed, vivaId]);

  /** Sends any events still queued and the saved answer before asking for the next turn. */
  const sendSavedThenNext = useCallback(async () => {
    await flushEvents();
    try {
      const saved = await savedAnswer(vivaId);
      if (saved) {
        setScreen({ kind: "busy", savingLast: true });
        await vivaSession.answer(vivaId, token.current, saved.audio, saved.meta, true);
        await forgetAnswer(vivaId);
      }
    } catch (error) {
      void failed(error, "next", true);
      return;
    }
    await loadNext();
  }, [failed, flushEvents, loadNext, vivaId]);

  useEffect(() => {
    loadNextRef.current = loadNext;
  }, [loadNext]);

  // ---- Waiting room (M19): checked every 5 seconds until a place opens. The server keeps the
  // place, so a lost connection or a server error changes nothing: keep checking.
  useEffect(() => {
    if (screen.kind !== "waiting") return;
    const controller = new AbortController();
    const check = async () => {
      try {
        const queue = await vivaSession.queue(vivaId, token.current, controller.signal);
        if (queue.position > 0) {
          setScreen({ kind: "waiting", queue, checkedAt: Date.now() });
          return;
        }
        if (!calledBack.current) {
          calledBack.current = true;
          setPlaceOpened(true);
          // Before asking for question 1, as its clock starts then; the place is held for 2 minutes.
          await playPlaceOpened();
          if (controller.signal.aborted) return;
        }
        const next = await vivaSession.next(vivaId, token.current);
        if (!controller.signal.aborted) await carryOn(next);
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && (error.code === "network_error" || error.status >= 500)) {
          setScreen({ ...screen, unreachable: true });
          return;
        }
        void failed(error, "next");
      }
    };
    const first = screen.checkedAt === null && !screen.unreachable;
    const timer = window.setTimeout(() => void check(), first ? 0 : QUEUE_POLL_MS);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [carryOn, failed, screen, vivaId]);

  // ---- Start (first time) or Continue (after a reload): the click that allows fullscreen and speech.
  // Safe to repeat when the connection dropped: a viva that did start goes on, or keeps its place.
  const startViva = useCallback(async () => {
    setScreen({ kind: "busy" });
    try {
      const started = await vivaSession.start(vivaId, token.current);
      if (started.state === "waiting") return waitForPlace();
    } catch (error) {
      void failed(error, "start");
      return;
    }
    await sendSavedThenNext();
  }, [failed, sendSavedThenNext, vivaId, waitForPlace]);

  const begin = useCallback(async () => {
    if (screen.kind !== "ready") return;
    unlockSpeech();
    void document.documentElement.requestFullscreen?.().catch(() => {});
    if (!screen.resume) return startViva();
    if (viva.state === "waiting") return waitForPlace();
    setScreen({ kind: "busy" });
    // A recording kept from before a reload uploads first.
    await sendSavedThenNext();
  }, [screen, sendSavedThenNext, startViva, viva.state, waitForPlace]);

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
        if (gen !== generation.current) return;
        // Without a microphone the next question's clock would run for nothing: wait for it.
        // After the last question there may be nothing left to answer, so go on.
        if (mic.status !== "ready" && turn.index < turn.total) microphoneLost("between");
        else void loadNext();
      };
    }
    if (at === null) return;
    const id = window.setTimeout(act, Math.max(0, at - Date.now()));
    return () => window.clearTimeout(id);
  }, [loadNext, mic.status, microphoneLost, screen, startRecording, stopClip]);

  // ---- The microphone stopped during a question: say so at once. While recording, the
  // answer ends with what was recorded, and the message follows once it is saved.
  const phaseKind = screen.kind === "turn" ? screen.phase.kind : null;
  useEffect(() => {
    if (mic.status === "ready") return;
    if (phaseKind === "recording") stopClip();
    if (phaseKind !== "reading" && phaseKind !== "thinking") return;
    const id = window.setTimeout(() => microphoneLost("question"), 0);
    return () => window.clearTimeout(id);
  }, [mic.status, microphoneLost, phaseKind, stopClip]);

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
    if (screen.kind !== "turn" || screen.phase.kind !== "unsaved" || screen.phase.sending || !lastAudio.current) return;
    // Never as a first try: the deadline may have passed since it was recorded.
    void upload(generation.current, screen.turn, lastAudio.current.audio, lastAudio.current.meta, UPLOAD_TRIES + 1);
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
    // Replays are counted only in this page: there is no event type or route for them (docs/fix-later.md).
    setScreen({ ...screen, replaysLeft: screen.replaysLeft - 1 });
    setSpeaking(true);
    await speak(turn.text);
    setSpeaking(false);
  }, [canReplay, screen]);

  // Space ends the answer, as Done does, except on another control, which it presses as usual.
  useEffect(() => {
    if (!recording) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.code !== "Space" || event.repeat) return;
      if (event.target instanceof Element && event.target.closest("button:not(:disabled), a[href], input, [role='alertdialog']")) return;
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

  const onTurn = screen.kind === "turn";
  useEffect(() => {
    turnOnScreen.current = onTurn;
  }, [onTurn]);

  const running = onTurn || screen.kind === "waiting";
  useEffect(() => {
    if (!running) return;
    const log = (type: VivaEvent["type"]) =>
      events.current.push({ type, at: new Date().toISOString(), turn_id: currentTurn.current?.id ?? null });
    const flush = () => {
      void flushEvents();
    };
    const onVisibility = () => {
      log(document.hidden ? "tab_hidden" : "tab_visible");
      flush();
    };
    const onBlur = () => log("blur");
    const onFocus = () => log("focus");
    // Only leaving fullscreen is an event (guide 6.3); going back is not.
    const onFullscreen = () => {
      if (document.fullscreenElement === null) log("fullscreen_exit");
    };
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
  }, [flushEvents, running]);

  // ---- Report a technical problem (S18).
  const canReport =
    underWay &&
    screen.kind !== "attaching" &&
    screen.kind !== "waiting" &&
    screen.kind !== "elsewhere" &&
    !(screen.kind === "failed" && (screen.retry === "attach" || screen.reason === "windowOver"));

  /** Answers false when the report did not get through: the viva is still running. */
  const reportProblem = useCallback(async () => {
    // Before the pause, which ends this tab's token.
    await flushEvents();
    try {
      await vivaSession.reportProblem(vivaId, token.current);
    } catch (error) {
      if (!(error instanceof ApiError) || error.code === "network_error" || error.status >= 500) return false;
      void failed(error, "next");
      return true;
    }
    generation.current += 1;
    events.current = [];
    stopSpeaking();
    // The recorder's clip comes after the line above, so it is dropped, not sent.
    stopClipRef.current();
    // Nothing is logged on this screen, so leaving fullscreen below is not held against the student.
    setScreen({ kind: "busy" });
    try {
      // False when staff continued the viva already.
      if (!(await showWhereItStands())) await attach();
    } catch (error) {
      void failed(error, "next");
    }
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
    return true;
  }, [attach, failed, flushEvents, showWhereItStands, vivaId]);

  // Stop everything in this tab once the viva runs elsewhere.
  const { release } = mic;
  useEffect(() => {
    if (screen.kind !== "elsewhere") return;
    stopSpeaking();
    release();
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
  }, [release, screen.kind]);

  const retry = useCallback(() => {
    if (screen.kind !== "failed") return;
    const turn = currentTurn.current;
    if (screen.retry === "attach") void attach();
    else if (screen.retry === "start") void startViva();
    // The microphone stopped during an AI outage: as between two questions, the next one waits for it.
    else if (screen.reason === "ai" && mic.status !== "ready" && turn && turn.index < turn.total) microphoneLost("between");
    else {
      setScreen({ kind: "busy" });
      void sendSavedThenNext();
    }
  }, [attach, mic.status, microphoneLost, screen, sendSavedThenNext, startViva]);

  return {
    screen,
    mic,
    level,
    speaking,
    waited,
    placeOpened,
    leftFullscreen,
    canReplay,
    speechHeard,
    begin,
    answerNow,
    done,
    replay,
    retry,
    retryUpload,
    canReport,
    reportProblem,
    enterFullscreen: () => void document.documentElement.requestFullscreen?.().catch(() => {}),
  };
}
