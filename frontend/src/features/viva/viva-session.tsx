"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/checkbox";
import { AnswerBar, BusyStatus, RecordingIndicator } from "@/components/answer-bar";
import { CodeViewer } from "@/components/code-viewer";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { CountdownRing, CountdownText, useCountdown } from "@/components/countdown";
import { LevelMeter } from "@/components/level-meter";
import { Banner, Notice } from "@/components/notice";
import { ErrorState, LoadingState, SkeletonLines } from "@/components/page-states";
import { StatRow } from "@/components/stat-row";
import { StepContent, VivaShell } from "@/components/student-shell";
import { useAwayTitle } from "@/features/viva/place-opened";
import { HEARD_MS, UNHEARD_MS, UPLOAD_TRIES, useVivaRun, type Phase, type RunTurn, type Screen } from "@/features/viva/use-viva-run";
import { VivaStepFrame } from "@/features/viva/viva-step-frame";
import type { StudentViva } from "@/lib/api/types";
import { useHighlightedCode } from "@/lib/code/use-highlighted-code";
import { formatClock, formatDateTime, formatTime } from "@/lib/time";

/*
 * ST4 · Viva session, /viva/[vivaId] (design section 13, M10 to M14, M19).
 * One screen that changes with the viva (useVivaRun follows the server):
 *
 * - Start: what to expect, then Start viva (fullscreen, and the first
 *   question read aloud). After a reload: Continue viva, with the time left.
 * - Waiting room while the concurrency cap is full (M19): the place, the
 *   estimated wait, and question 1 by itself when a place opens, with a
 *   sound and a new tab title for a student who is elsewhere.
 * - Each question: the text, Replay question (once, until speaking starts),
 *   the cited code (cannot be selected or copied), and the answer bar:
 *   reading aloud → thinking (Start answering now) → recording (Done, or
 *   Space) → saving / retrying → what we heard, 3 seconds.
 * - The microphone stopped: a message, and Carry on once it works again.
 * - Leaving fullscreen shows a banner to go back; leaving the tab or window
 *   is logged (M14). Opened in another tab: this one stops.
 * - Report a technical problem (S18), in the top bar once the viva is under way
 *   and in the microphone message: after a confirmation the viva pauses, and the
 *   frame shows that.
 * - Phones and tablets are blocked (M10).
 *
 * Not here, as they are beyond the 20 core features: Show me the line (S17)
 * and text mode (S5).
 */
export function VivaSession({ vivaId }: { vivaId: string }) {
  const t = useTranslations("vivaSession");
  return (
    <VivaStepFrame
      vivaId={vivaId}
      step="viva"
      wrap={(node) => <VivaShell status={t("statusOther")}>{node}</VivaShell>}
    >
      {(viva) => (onPhoneOrTablet() ? <PhoneBlock viva={viva} /> : <Run key={viva.id} viva={viva} />)}
    </VivaStepFrame>
  );
}

/** Phones and tablets cannot take a viva (M10): a touch screen with no mouse, or a mobile browser. */
function onPhoneOrTablet() {
  if (typeof navigator === "undefined") return false;
  const ua = navigator.userAgent;
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(ua)) return true;
  // iPadOS reports a desktop Safari; it still has a touch screen and no fine pointer.
  return typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)").matches && !window.matchMedia("(pointer: fine)").matches;
}

function PhoneBlock({ viva }: { viva: StudentViva }) {
  const t = useTranslations("vivaSession.phone");
  return (
    <VivaShell warnOnLeave={false}>
      <StepContent>
        <h1 className="type-page-title">{t("title")}</h1>
        <p className="m-0 mt-3 max-w-prose text-ink-soft">{t("body")}</p>
        <p className="m-0 mt-3 max-w-prose text-ink-soft">
          {t("closes", { date: formatDateTime(viva.closes_at) })}
        </p>
      </StepContent>
    </VivaShell>
  );
}

function Run({ viva }: { viva: StudentViva }) {
  const t = useTranslations("vivaSession.waiting");
  const run = useVivaRun(viva);
  useAwayTitle(run.placeOpened, `${t("openedTitle")} · VivaCode`);
  const [reporting, setReporting] = useState(false);
  return (
    <>
      <WaitingAnnouncer run={run} />
      <RunScreen viva={viva} run={run} onReport={run.canReport ? () => setReporting(true) : undefined} />
      {/* Outside the screens, so it stays open when the one behind it changes. */}
      <ReportProblem run={run} open={reporting && run.canReport} onOpenChange={setReporting} />
    </>
  );
}

/* Asks before pausing the viva. The question behind it goes on until the student confirms. */
function ReportProblem({ run, open, onOpenChange }: { run: RunState; open: boolean; onOpenChange: (open: boolean) => void }) {
  const t = useTranslations("vivaSession.report");
  const [unsent, setUnsent] = useState(false);
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={(next) => {
        setUnsent(false);
        onOpenChange(next);
      }}
      title={t("title")}
      description={t("body")}
      confirmLabel={t("confirm")}
      cancelLabel={t("cancel")}
      busyLabel={t("sending")}
      error={unsent ? t("unsent") : undefined}
      onConfirm={async () => {
        setUnsent(false);
        const sent = await run.reportProblem();
        if (!sent) setUnsent(true);
        return sent;
      }}
    />
  );
}

function ReportButton({ onReport }: { onReport: () => void }) {
  const t = useTranslations("vivaSession.report");
  return (
    <Button variant="secondary" size="sm" onClick={onReport}>
      {t("button")}
    </Button>
  );
}

/** Whole minutes, rounded up so the wait is never said to be shorter than the server thinks. */
const waitMinutes = (seconds: number) => Math.max(1, Math.ceil(seconds / 60));

/*
 * For screen readers: the place in the queue when it changes, a lost
 * connection, and that the viva has started by itself. Always on the page, so
 * a change is read out while the screens around it come and go.
 */
function WaitingAnnouncer({ run }: { run: RunState }) {
  const t = useTranslations("vivaSession");
  const { screen } = run;
  let message = "";
  if (screen.kind === "waiting") {
    if (screen.unreachable) message = t("waiting.unreachable");
    else if (screen.queue) {
      const { position, estimated_wait_seconds: wait } = screen.queue;
      message = t("waiting.announce", { position, minutes: waitMinutes(wait) });
    }
  } else if (run.waited && screen.kind === "turn" && screen.turn.index === 1 && screen.turn.kind === "question") {
    message = t("waiting.started", { total: screen.turn.total });
  }
  return (
    <p role="status" className="sr-only">
      {message}
    </p>
  );
}

function RunScreen({ viva, run, onReport }: { viva: StudentViva; run: RunState; onReport?: () => void }) {
  const t = useTranslations("vivaSession");
  const { screen } = run;
  const actions = onReport ? <ReportButton onReport={onReport} /> : null;

  if (screen.kind === "turn") {
    const { turn } = screen;
    const status =
      turn.kind === "follow_up"
        ? t("statusFollowUp", { index: turn.index, total: turn.total })
        : t("status", { index: turn.index, total: turn.total });
    return (
      <VivaShell
        fill
        status={status}
        progress={{ current: turn.index, total: turn.total, label: status }}
        actions={actions}
        banner={
          run.leftFullscreen ? (
            <Banner
              title={t("fullscreen.title")}
              action={
                <Button size="sm" onClick={run.enterFullscreen}>
                  {t("fullscreen.back")}
                </Button>
              }
            >
              {t("fullscreen.body")}
            </Banner>
          ) : null
        }
      >
        <TurnScreen screen={screen} run={run} />
      </VivaShell>
    );
  }

  if (screen.kind === "elsewhere") {
    return (
      <VivaShell status={t("elsewhere.status")} warnOnLeave={false}>
        <StepContent>
          <h1 className="type-page-title">{t("elsewhere.title")}</h1>
          <p className="m-0 mt-3 max-w-prose text-ink-soft">
            {t("elsewhere.body", { time: formatTime(new Date(screen.at)) })}
          </p>
          <p className="m-0 mt-3 text-ink-soft">{t("elsewhere.close")}</p>
        </StepContent>
      </VivaShell>
    );
  }

  // Question 1 is still to come: at the first start, or waiting for a place. After that these screens
  // can show at any question.
  const first =
    screen.kind === "waiting" ||
    (screen.kind === "ready" && (!screen.resume || viva.state === "waiting")) ||
    (screen.kind === "attaching" && (viva.state === "mic_check" || viva.state === "waiting"));
  const before = (
    <VivaShell
      status={first ? t("statusBefore") : t("statusOther")}
      progress={first ? { current: 0, total: viva.timings.questions } : undefined}
      // The microphone message has the button itself.
      actions={screen.kind === "failed" && screen.microphone ? null : actions}
      // Before Start viva nothing is under way; leaving is fine.
      warnOnLeave={screen.kind !== "ready" && screen.kind !== "attaching"}
    >
      <StepContent>
        <BeforeScreen screen={screen} viva={viva} run={run} onReport={onReport} />
      </StepContent>
    </VivaShell>
  );
  return before;
}

type RunState = ReturnType<typeof useVivaRun>;

type FailedScreen = Extract<Screen, { kind: "failed" }>;

/*
 * The viva could not go on: a short pause while the AI is down, the end of the
 * grace period, or another problem. The screen before it is gone, so the
 * keyboard focus moves to Try again.
 */
function Problem({ screen, onRetry }: { screen: FailedScreen; onRetry: () => void }) {
  const t = useTranslations("vivaSession");
  const tErrors = useTranslations("apiErrors");
  const tryAgain = useRef<HTMLButtonElement>(null);
  useEffect(() => tryAgain.current?.focus(), []);
  const { reason } = screen;
  return (
    <ErrorState
      title={reason === "ai" ? t("aiPause.title") : reason === "windowOver" ? t("windowOver.title") : t("failedTitle")}
      hint={reason === "ai" ? t("aiPause.hint") : undefined}
      className="mt-0"
      onRetry={onRetry}
      retryRef={tryAgain}
      requestId={screen.requestId ?? undefined}
    >
      {reason === "windowOver"
        ? t("windowOver.body")
        : (screen.message ?? tErrors(reason === "server" ? "internal_error" : "network_error"))}
    </ErrorState>
  );
}

/*
 * The microphone stopped mid-viva: get it back, then carry on with the time
 * left. Each check says what it found, and the keyboard focus is on the next step.
 */
function MicrophoneLost({
  when,
  mic,
  onContinue,
  onReport,
}: {
  when: "question" | "between";
  mic: RunState["mic"];
  onContinue: () => void;
  onReport?: () => void;
}) {
  const t = useTranslations("vivaSession.micLost");
  const tMic = useTranslations("micCheck.allow");
  const [checked, setChecked] = useState(false);
  const check = useRef<HTMLButtonElement>(null);
  const carryOn = useRef<HTMLButtonElement>(null);
  const ready = mic.status === "ready";
  useEffect(() => (ready ? carryOn : check).current?.focus(), [ready]);

  let found = "";
  if (ready) found = t("back");
  else if (checked && mic.status === "asking") found = t("checking");
  else if (checked && mic.status === "missing") found = t("missing");
  else if (checked) found = `${t("blocked")} ${tMic("chrome")} ${tMic("firefox")}`;

  return (
    <>
      <h1 className="type-state-title">{t("title")}</h1>
      <p role="alert" className="m-0 mt-3 max-w-prose text-ink-soft">
        {t(when)}
      </p>
      {/* Always on the page, so a change is read out. */}
      <p role="status" className="m-0 mt-3 max-w-prose font-medium empty:hidden">
        {found}
      </p>
      <div className="mt-6 flex flex-wrap items-center gap-4">
        <Button ref={carryOn} disabled={!ready} onClick={onContinue}>
          {t("continue")}
        </Button>
        {ready ? null : (
          <Button
            ref={check}
            variant="secondary"
            onClick={() => {
              setChecked(true);
              mic.retry();
            }}
          >
            {t("check")}
          </Button>
        )}
      </div>
      {onReport ? (
        <div className="mt-8 flex flex-col items-start gap-3">
          <p className="m-0 max-w-prose text-ink-soft">{t("stillBroken")}</p>
          <ReportButton onReport={onReport} />
        </div>
      ) : null}
    </>
  );
}

/* Attaching, Start or Continue, busy, the waiting room, or a problem. */
function BeforeScreen({
  screen,
  viva,
  run,
  onReport,
}: {
  screen: Exclude<Screen, { kind: "turn" | "elsewhere" }>;
  viva: StudentViva;
  run: RunState;
  onReport?: () => void;
}) {
  const t = useTranslations("vivaSession");
  const tMic = useTranslations("micCheck.allow");

  if (screen.kind === "attaching" || screen.kind === "busy") {
    return (
      <LoadingState label={screen.kind === "busy" && screen.savingLast ? t("savingLast") : t("loading")} className="mt-0">
        <SkeletonLines lines={4} />
      </LoadingState>
    );
  }

  if (screen.kind === "failed") {
    return screen.microphone ? (
      <MicrophoneLost when={screen.microphone} mic={run.mic} onContinue={run.retry} onReport={onReport} />
    ) : (
      <Problem screen={screen} onRetry={run.retry} />
    );
  }

  const micProblem = run.mic.status !== "ready" && run.mic.status !== "asking";
  const micNotice = micProblem ? (
    <Notice tone="error" className="mt-6">
      {run.mic.status === "missing" ? tMic("missing") : run.mic.status === "unsupported" ? tMic("unsupported") : tMic("blocked")}
    </Notice>
  ) : null;
  const micRetry = micProblem ? (
    <Button variant="secondary" onClick={run.mic.retry}>
      {tMic("retry")}
    </Button>
  ) : null;

  if (screen.kind === "waiting") {
    const { queue, checkedAt, unreachable } = screen;
    const minutes = waitMinutes(queue?.estimated_wait_seconds ?? 0);
    return (
      <>
        <span className="text-ink-muted">{t("eyebrow", { title: viva.assignment.title })}</span>
        <h1 className="mt-1.5 type-state-title">{t("waiting.title")}</h1>
        {queue ? (
          <>
            <StatRow
              className="mt-6"
              stats={[
                { label: t("waiting.place"), value: queue.position, unit: t("waiting.inQueue") },
                {
                  label: t("waiting.wait"),
                  value: minutes > 1 ? minutes : t("waiting.short"),
                  unit: t("waiting.minutes", { minutes }),
                },
              ]}
            />
            <p className="m-0 mt-4.5 max-w-prose text-ink-soft">{t("waiting.body")}</p>
          </>
        ) : null}
        {/* Question 1's clock starts by itself, so the microphone has to work before that. */}
        {micNotice}
        {micRetry ? <div className="mt-4">{micRetry}</div> : null}
        <p className="m-0 mt-6 text-ink-muted">
          {unreachable
            ? t("waiting.unreachable")
            : checkedAt
              ? t("waiting.checked", { time: formatTime(new Date(checkedAt)) })
              : t("waiting.checking")}
        </p>
      </>
    );
  }

  // Start (first time) or Continue (after a reload).
  const { timings } = viva;
  const waiting = screen.resume && viva.state === "waiting";
  return (
    <>
      <span className="text-ink-muted">{t("eyebrow", { title: viva.assignment.title })}</span>
      <h1 className="mt-1.5 type-state-title">
        {waiting ? t("start.waitingTitle") : screen.resume ? t("start.resumeTitle") : t("start.title")}
      </h1>
      {screen.resume ? (
        <p className="m-0 mt-4 max-w-prose text-ink-soft">{waiting ? t("start.waitingBody") : t("start.resumeBody")}</p>
      ) : (
        <>
          <StatRow
            className="mt-6"
            stats={[
              {
                label: t("start.questions"),
                value: timings.questions,
                unit: t("start.followUps", { count: timings.follow_ups_per_viva }),
              },
              { label: t("start.perAnswer"), value: timings.answer_seconds, unit: t("start.seconds") },
              {
                label: t("start.about"),
                value: timings.standard_minutes,
                unit: t("start.minutesUpTo", { longest: timings.longest_minutes }),
              },
            ]}
          />
          <ul className="m-0 mt-5 flex list-disc flex-col gap-2 pl-4.5 text-ink-soft">
            <li>{t("start.points.fullscreen")}</li>
            <li>
              {timings.thinking_seconds > 0
                ? t("start.points.thinking", { seconds: timings.thinking_seconds })
                : t("start.points.noThinking")}
            </li>
            <li>{t("start.points.done")}</li>
            <li>{t("start.points.stay")}</li>
          </ul>
        </>
      )}
      {micNotice}
      <div className="mt-7 flex flex-wrap items-center gap-4">
        <Button size="lg" disabled={run.mic.status !== "ready"} onClick={() => void run.begin()}>
          {waiting ? t("start.backToWaiting") : screen.resume ? t("start.resume") : t("start.start")}
        </Button>
        {micRetry}
      </div>
    </>
  );
}

/* A question or follow-up: the text, the code and the answer bar. */
function TurnScreen({ screen, run }: { screen: Extract<Screen, { kind: "turn" }>; run: RunState }) {
  const t = useTranslations("vivaSession");
  const { turn, phase } = screen;
  const [around, setAround] = useState(true);
  const { file_path: path, start_line: start, end_line: end, snippet } = turn.code;
  const lines = useHighlightedCode({ path, first_line: start, text: snippet });
  const asked = { start, end };
  // GET /next sends the cited lines only (guide 6.3), so there is nothing around them to hide yet.
  const hasAround = lines.some((line) => line.number < start || line.number > end);
  const shown = around ? lines : lines.filter((line) => line.number >= start && line.number <= end);
  const slash = path.lastIndexOf("/");
  const showReplay = phase.kind === "reading" || phase.kind === "thinking" || phase.kind === "recording";

  return (
    <>
      <main className="mx-auto flex min-h-0 w-full max-w-page flex-1 flex-col gap-3.5 px-10 pt-7 pb-6">
        {turn.kind === "follow_up" ? (
          <span className="text-ink-muted">{t("followUpTo", { index: turn.index })}</span>
        ) : null}
        <h1 className="type-question">{turn.text}</h1>
        {showReplay ? (
          <div className="flex flex-wrap items-baseline gap-x-3.5 gap-y-1.5">
            <Button variant="link" className="font-medium" disabled={!run.canReplay} onClick={() => void run.replay()}>
              {run.speaking ? t("replay.reading") : t("replay.button")}
            </Button>
            <span className="text-14 text-ink-muted">
              {screen.replaysLeft > 0 ? t("replay.left", { count: screen.replaysLeft }) : t("replay.none")}
            </span>
          </div>
        ) : null}
        <div className="mt-1.5 flex items-baseline gap-3.5">
          <span className="font-semibold">{t("code")}</span>
          {hasAround ? (
            <CheckboxField
              label={t("around")}
              labelClassName="ml-auto"
              checked={around}
              onChange={(event) => setAround(event.target.checked)}
            />
          ) : null}
        </div>
        <CodeViewer
          size="lg"
          protect
          fileName={path.slice(slash + 1)}
          directory={slash > 0 ? path.slice(0, slash) : undefined}
          lines={shown}
          highlight={[asked]}
          className="flex-1"
        />
      </main>
      <AnswerPanel phase={phase} turn={turn} run={run} />
    </>
  );
}

function AnswerPanel({ phase, turn, run }: { phase: Phase; turn: RunTurn; run: RunState }) {
  const t = useTranslations("vivaSession.answer");
  const { thinking_seconds, answer_seconds } = turn.timing;
  const deadline = phase.kind === "thinking" || phase.kind === "recording" ? new Date(phase.endsAt).toISOString() : null;
  const heardUntil = phase.kind === "heard" ? new Date(phase.until).toISOString() : null;
  // The countdown clock can lag one tick behind a new deadline; never show more than the full time.
  const counted = useCountdown(deadline ?? heardUntil);
  // The next question is usually there at once; past a second more, say it is on its way.
  const overdue = useCountdown(phase.kind === "heard" ? new Date(phase.until + 1000).toISOString() : null) === 0;
  // No speech so far in this answer: a muted microphone, most likely. Only a warning; the answer goes on.
  const unheardAt = phase.kind === "recording" ? new Date(phase.startedAt + UNHEARD_MS).toISOString() : null;
  const unheard = useCountdown(unheardAt) === 0 && !run.speechHeard;
  const full = phase.kind === "thinking" ? thinking_seconds : phase.kind === "recording" ? answer_seconds : HEARD_MS / 1000;
  // Before the first tick: the time this phase had when it began.
  const initial = phase.kind === "thinking" || phase.kind === "recording" ? (phase.endsAt - phase.startedAt) / 1000 : full;
  const left = Math.min(counted ?? initial, full);

  switch (phase.kind) {
    case "reading":
      return (
        <AnswerBar>
          <span className="font-semibold">{t("listen")}</span>
          <span />
          <span className="text-ink-soft">
            {thinking_seconds > 0 ? t("readingThinking", { seconds: thinking_seconds }) : t("readingNoThinking")}
          </span>
          <span />
        </AnswerBar>
      );
    case "thinking":
      return (
        <AnswerBar>
          <span className="font-semibold">{t("thinking")}</span>
          <CountdownRing secondsLeft={left} totalSeconds={thinking_seconds} />
          <span className="text-ink-soft">{t("thinkingNote", { seconds: answer_seconds })}</span>
          <Button size="xl" onClick={run.answerNow}>
            {t("answerNow")}
          </Button>
        </AnswerBar>
      );
    case "recording": {
      const secondsLeft = left;
      const fraction = Math.max(0, Math.min(1, secondsLeft / answer_seconds));
      return (
        <AnswerBar>
          <RecordingIndicator />
          <CountdownText secondsLeft={secondsLeft} totalSeconds={answer_seconds} />
          <div className="flex flex-col gap-2">
            <div aria-hidden="true" className="h-1 bg-line">
              <div className="h-1 bg-ink" style={{ width: `${fraction * 100}%` }} />
            </div>
            <LevelMeter level={run.level} />
            <span role="status" className={unheard ? "font-semibold" : "sr-only"}>
              {unheard ? t("unheard") : null}
            </span>
          </div>
          <Button size="xl" onClick={run.done} aria-keyshortcuts="Space">
            {t("done")}
          </Button>
        </AnswerBar>
      );
    }
    case "saving":
      return (
        <AnswerBar>
          <BusyStatus>{phase.attempt > 1 ? t("retrying") : t("saving")}</BusyStatus>
          <span className="text-ink-muted">
            {phase.attempt > 1
              ? t("tryOf", { attempt: phase.attempt, total: UPLOAD_TRIES })
              : t("length", { time: formatClock(phase.durationMs / 1000) })}
          </span>
          <span className="text-ink-soft">{phase.attempt > 1 ? t("retryingNote") : t("savingNote")}</span>
          <span />
        </AnswerBar>
      );
    case "unsaved":
      return (
        <AnswerBar>
          <span role="alert" className="font-semibold text-danger">
            {t("unsaved")}
          </span>
          <span />
          <span className="text-ink-soft">{t("unsavedNote", { total: UPLOAD_TRIES })}</span>
          <Button size="xl" onClick={run.retryUpload}>
            {phase.sending ? t("tryingAgain") : t("tryAgain")}
          </Button>
        </AnswerBar>
      );
    case "heard": {
      const fraction = Math.max(0, Math.min(1, left / (HEARD_MS / 1000)));
      return (
        <AnswerBar>
          <span className="font-semibold">{t("heard")}</span>
          <span />
          <p className="m-0 border border-line bg-surface px-3.5 py-2.5 text-17">
            {phase.transcript.trim() ? (
              phase.transcript
            ) : (
              <span className="text-ink-muted">{phase.spoke ? t("noTranscript") : t("heardNothing")}</span>
            )}
          </p>
          {overdue ? (
            <BusyStatus>{t("gettingNext")}</BusyStatus>
          ) : (
            <div className="flex flex-col gap-1.5">
              <span className="text-ink-muted">{t("next", { seconds: Math.max(1, Math.ceil(left)) })}</span>
              <div aria-hidden="true" className="h-1 bg-line">
                <div className="h-1 bg-ink" style={{ width: `${(1 - fraction) * 100}%` }} />
              </div>
            </div>
          )}
        </AnswerBar>
      );
    }
  }
}
