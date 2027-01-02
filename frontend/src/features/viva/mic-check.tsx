"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Field } from "@/components/form-field";
import { LevelMeter } from "@/components/level-meter";
import { Notice } from "@/components/notice";
import { StatusLabel, type MarkerState } from "@/components/status-marker";
import { StepContent, VivaShell } from "@/components/student-shell";
import { VivaStepFrame } from "@/features/viva/viva-step-frame";
import { useAudioLevel } from "@/lib/audio/level-meter";
import { useClipRecorder, useMicrophone } from "@/lib/audio/microphone";
import { ApiError } from "@/lib/api/client";
import type { StudentViva } from "@/lib/api/types";
import { useConfirmMicCheck, useMicCheck } from "@/lib/api/vivas";
import { signInPathFor } from "@/lib/auth/routes";
import { cn } from "@/lib/utils";

/*
 * ST3 · Mic check, /viva/[vivaId]/mic-check (design section 13, M9).
 *
 * 1 · Allow the microphone: the browser asks; if it is blocked, how to allow
 *     it in Chrome, Edge and Firefox. A microphone list when there are
 *     several, and Test speakers, which reads the sentence aloud.
 * 2 · Read the sentence aloud: Start recording, the live level, Stop (or it
 *     stops by itself after 10 seconds); the clip is sent to be transcribed.
 * 3 · Check what we heard: the transcript, then Looks right or Try again
 *     (3 tries). After the last try, the page suggests another microphone or
 *     browser; the last transcript can still be confirmed.
 * Continue to the viva confirms the latest transcript (the server keeps only
 * that, never the clip); the viva page (ST4) then waits for Start viva.
 * A try that fails (the AI service is busy, the clip is unreadable) is not
 * counted and leaves the latest transcript as it was, so the page shows it
 * again. Nothing has started, so leaving does not ask first.
 *
 * Not here: Report a technical problem (S18). Nothing has started, so there is
 * nothing to pause (docs/fix-later.md).
 */

/** The longest test clip. */
const CLIP_MS = 10_000;

export function MicCheck({ vivaId }: { vivaId: string }) {
  const t = useTranslations("micCheck");
  return (
    <VivaShell status={t("status")} warnOnLeave={false}>
      <VivaStepFrame vivaId={vivaId} step="mic-check">
        {(viva) => <Check key={viva.id} viva={viva} />}
      </VivaStepFrame>
    </VivaShell>
  );
}

type Heard = { transcript: string };
type Problem = { message: string; requestId?: string | null };

function Check({ viva }: { viva: StudentViva }) {
  const t = useTranslations("micCheck");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const mic = useMicrophone();
  const level = useAudioLevel(mic.stream);
  const upload = useMicCheck(viva.id);
  const confirm = useConfirmMicCheck(viva.id);

  const last = viva.mic_check.last_transcript;
  const [heard, setHeard] = useState<Heard | null>(last !== null ? { transcript: last } : null);
  // The transcript before this try: a failed try is not counted, so it is still the latest.
  const before = useRef<Heard | null>(heard);
  const [tries, setTries] = useState(viva.mic_check.tries_left);
  // The reloaded viva wins when it knows of fewer (a try from another tab, a refusal).
  const triesLeft = Math.min(tries, viva.mic_check.tries_left);
  const [looksRight, setLooksRight] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);

  function message(apiError: ApiError | null): string {
    switch (apiError?.code) {
      case "network_error":
      case "rate_limited":
        return tErrors(apiError.code);
      case "ai_unavailable":
        return t("errors.aiUnavailable");
      case "file_too_large":
        return t("errors.tooLarge");
      case "validation_error":
        return t("errors.unreadable");
      default:
        // conflict, viva_window_closed, not_found: the server says why; the viva reloads.
        return apiError?.hasServerMessage ? apiError.message : tErrors("internal_error");
    }
  }

  function failed(caught: unknown) {
    if (caught instanceof ApiError && caught.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname));
      return;
    }
    const apiError = caught instanceof ApiError ? caught : null;
    setProblem({
      message: message(apiError),
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
    });
  }

  const recorder = useClipRecorder(mic.stream, CLIP_MS, (clip) => {
    upload.mutate(clip, {
      onSuccess: (result) => {
        setHeard({ transcript: result.transcript });
        setTries(result.tries_left);
      },
      onError: (caught) => {
        setHeard(before.current);
        failed(caught);
      },
    });
  });

  function record() {
    setProblem(null);
    before.current = heard;
    setHeard(null);
    setLooksRight(false);
    recorder.start();
  }

  const micReady = mic.status === "ready";
  // Whisper can turn silence or a hum into punctuation (" ."); only words count as speech.
  const heardSpeech = heard !== null && /[\p{L}\p{N}]/u.test(heard.transcript);
  const outOfTries = triesLeft <= 0;

  const step1: MarkerState = micReady ? "done" : mic.status === "asking" ? "partial" : "failed";
  const step2: MarkerState = !micReady ? "todo" : heard ? "done" : "partial";
  const step3: MarkerState = !heard ? "todo" : looksRight ? "done" : "partial";

  return (
    <StepContent>
      <span className="text-ink-muted">{t("eyebrow", { title: viva.assignment.title })}</span>
      <h1 className="mt-1.5 type-page-title">{t("title")}</h1>

      {problem ? (
        <Notice tone="error" className="mt-5">
          {problem.message}
          {problem.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: problem.requestId })}</span> : null}
        </Notice>
      ) : null}

      <div className="mt-6 border-t border-ink">
        <Step number={1} title={t("allow.title")} state={step1}>
          <Permission mic={mic} sentence={viva.mic_check_sentence} />
        </Step>

        <Step number={2} title={t("read.title")} state={step2}>
          <p className="m-0 text-22 leading-[1.35]">“{viva.mic_check_sentence}”</p>
          {micReady ? (
            <>
              <LevelMeter level={level} variant="large" />
              {/* Once something is heard, Try again (step 3) records the next take. */}
              {heard ? null : (
                <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
                  {recorder.recording ? (
                    <Button onClick={recorder.stop}>{t("read.stop")}</Button>
                  ) : (
                    <Button disabled={outOfTries || upload.isPending} onClick={record}>
                      {t("read.start")}
                    </Button>
                  )}
                  <span role="status" className="text-ink-muted">
                    {recorder.recording
                      ? t("read.recording", { seconds: CLIP_MS / 1000 })
                      : upload.isPending
                        ? t("read.checking")
                        : t("read.hint")}
                  </span>
                </div>
              )}
            </>
          ) : null}
        </Step>

        <Step number={3} title={t("heard.title")} state={step3}>
          {heard ? (
            <>
              {heardSpeech ? (
                <p className="m-0 border border-line bg-surface px-3.5 py-3 text-18">{heard.transcript}</p>
              ) : (
                <p className="m-0 text-ink-soft">{t("heard.nothing")}</p>
              )}
              <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
                {heardSpeech ? (
                  <Button size="md" aria-pressed={looksRight} onClick={() => setLooksRight((on) => !on)}>
                    {looksRight ? t("heard.confirmed") : t("heard.looksRight")}
                  </Button>
                ) : null}
                {/* Not before the microphone is ready: the try would clear the transcript and record nothing. */}
                <Button variant="secondary" disabled={!micReady || outOfTries || upload.isPending} onClick={record}>
                  {t("heard.tryAgain")}
                </Button>
                <span className="text-ink-muted">{t("heard.triesLeft", { count: triesLeft })}</span>
              </div>
              {outOfTries && !looksRight ? <Notice className="mt-1">{t("heard.outOfTries")}</Notice> : null}
            </>
          ) : (
            <p className="m-0 text-ink-muted">{t("heard.waiting")}</p>
          )}
        </Step>
      </div>

      <div className="mt-7 flex flex-wrap items-center gap-x-6 gap-y-3">
        <Button
          disabled={!looksRight || !heardSpeech || confirm.isPending}
          onClick={() => {
            setProblem(null);
            // Once saved, the viva can start, and the frame takes the student to it.
            confirm.mutate(undefined, { onError: failed });
          }}
        >
          {confirm.isPending ? t("saving") : t("continue")}
        </Button>
        <span className="text-ink-soft">{t("runsToEnd")}</span>
      </div>
    </StepContent>
  );
}

function Step({
  number,
  title,
  state,
  children,
}: {
  number: number;
  title: string;
  state: MarkerState;
  children: React.ReactNode;
}) {
  const t = useTranslations("micCheck");
  return (
    <section
      aria-label={t("stepLabel", { number, title })}
      className="grid grid-cols-[40px_minmax(0,1fr)] gap-4 border-b border-line py-4.5 sm:grid-cols-[40px_minmax(0,1fr)_90px]"
    >
      <span aria-hidden="true" className="text-28 leading-none font-light tabular-nums">
        {number}
      </span>
      <div className={cn("flex min-w-0 flex-col gap-2.5", state === "todo" && "text-ink-muted")}>
        <h2 className="m-0 text-18 font-semibold">{title}</h2>
        {children}
      </div>
      <span className="col-start-2 sm:col-start-auto sm:justify-self-end">
        <StatusLabel state={state}>{t(`stepState.${state}`)}</StatusLabel>
      </span>
    </section>
  );
}

/* Step 1: the permission, what to do when it is blocked, the microphone list and Test speakers. */
function Permission({ mic, sentence }: { mic: ReturnType<typeof useMicrophone>; sentence: string }) {
  const t = useTranslations("micCheck.allow");
  const [speaking, setSpeaking] = useState(false);
  const canSpeak = typeof window !== "undefined" && "speechSynthesis" in window;

  function testSpeakers() {
    const utterance = new SpeechSynthesisUtterance(sentence);
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    window.speechSynthesis.cancel();
    setSpeaking(true);
    window.speechSynthesis.speak(utterance);
  }

  if (mic.status === "asking") return <span className="text-ink-soft">{t("asking")}</span>;
  if (mic.status === "unsupported") return <span className="text-ink-soft">{t("unsupported")}</span>;
  if (mic.status === "missing" || mic.status === "blocked") {
    return (
      <>
        <span className="text-ink-soft">{mic.status === "missing" ? t("missing") : t("blocked")}</span>
        {mic.status === "blocked" ? (
          <ul className="m-0 flex list-disc flex-col gap-1.5 pl-4.5 text-ink-soft">
            <li>{t("chrome")}</li>
            <li>{t("firefox")}</li>
          </ul>
        ) : null}
        <div>
          <Button variant="secondary" onClick={mic.retry}>
            {t("retry")}
          </Button>
        </div>
      </>
    );
  }

  return (
    <>
      <span className="text-ink-soft">{t("allowed")}</span>
      <div className="flex flex-wrap items-end gap-4">
        {mic.devices.length > 1 ? (
          <Field id="mic-device" label={t("device")} className="w-[320px] max-w-full">
            <NativeSelect value={mic.deviceId ?? ""} onChange={(event) => mic.choose(event.target.value)}>
              {mic.devices.map((device) => (
                <NativeSelectOption key={device.id} value={device.id}>
                  {device.label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
        ) : null}
        {canSpeak ? (
          <Button variant="secondary" disabled={speaking} onClick={testSpeakers}>
            {speaking ? t("speaking") : t("speakers")}
          </Button>
        ) : null}
      </div>
    </>
  );
}
