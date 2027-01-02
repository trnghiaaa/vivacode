"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { RadioInline } from "@/components/ui/radio-group";
import { InlinePanel } from "@/components/inline-panel";
import { Notice } from "@/components/notice";
import { Breadcrumbs } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState, SkeletonLines } from "@/components/page-states";
import { ScoreSegments } from "@/components/score-card";
import { VivaTimeline, type TimelineSegment } from "@/components/timeline";
import { ViewToggleGroup } from "@/components/toggles";
import { AppealPanel } from "@/features/review/appeal-panel";
import { CodeColumn, FlagsColumn, isUnscored, ScoresColumn, TranscriptColumn } from "@/features/review/review-columns";
import { ResetDone, ResetVivaForm } from "@/features/review/reset-viva-form";
import { ApiError } from "@/lib/api/client";
import type { Criterion, VivaDecision, VivaReview } from "@/lib/api/types";
import {
  reviewQueryKey,
  useContinueViva,
  useMarkFlag,
  useMarkTranscript,
  useOverrideScore,
  useSaveDecision,
  useVivaReview,
} from "@/lib/api/vivas-review";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDate, formatDateTime, formatOffset } from "@/lib/time";
import { cn } from "@/lib/utils";

/*
 * L11 · Viva review, /vivas/[vivaId]/review (design section 13, M15, M16).
 * Lecturers and tutors.
 *
 * - Header: the student, the decision so far, team, date, duration and
 *   mode; the average score per criterion and the flags; Previous and Next
 *   viva in the assignment's list; a tab per attempt after a reset (M20).
 * - The timeline: a segment per question and follow-up; one question open.
 * - The desk: up to 3 columns from the shelf (Transcript, Code, AI scores,
 *   Flags), in the order chosen, kept for every viva if asked. Scores can be
 *   overridden with a note; transcripts marked not accurate, flags not useful.
 * - The decision: Accept, Needs follow-up or Concern, with a note.
 * - The student's appeal with a reply box, above the decision (S19).
 * - A paused viva can be continued or reset from here. Every technical problem
 *   the student reported (S18) stays listed, apart from the flags.
 *
 * Not here, as it is beyond the 20 core features: Show me the line (S17).
 */

type Column = "transcript" | "code" | "scores" | "flags";
const COLUMNS: readonly Column[] = ["transcript", "code", "scores", "flags"];
const DEFAULT_DESK: Column[] = ["transcript", "code", "scores"];
const DESK_MAX = 3;
const DESK_KEY = "vivacode:review-desk";

/** The desk kept for every viva, if the reviewer asked to keep it. */
function storedDesk(): Column[] | null {
  try {
    const value = JSON.parse(window.localStorage.getItem(DESK_KEY) ?? "null") as unknown;
    if (Array.isArray(value) && value.every((v) => COLUMNS.includes(v as Column)) && value.length <= DESK_MAX) {
      return value as Column[];
    }
  } catch {
    // Storage may be blocked; the default desk is used.
  }
  return null;
}

function keepDesk(desk: Column[] | null) {
  try {
    if (desk) window.localStorage.setItem(DESK_KEY, JSON.stringify(desk));
    else window.localStorage.removeItem(DESK_KEY);
  } catch {
    // Not kept; nothing else changes.
  }
}

export function VivaReviewView({ vivaId }: { vivaId: string }) {
  const t = useTranslations("vivaReview");
  const tErrors = useTranslations("apiErrors");
  const review = useVivaReview(vivaId);

  if (review.isPending || (review.isError && review.isFetching)) {
    return (
      <LoadingState label={t("loading")} className="mt-0">
        <SkeletonLines lines={10} />
      </LoadingState>
    );
  }
  if (review.isError) {
    if (review.error.code === "not_found") {
      return (
        <EmptyState
          title={t("notFoundTitle")}
          className="mt-0"
          action={
            <Button asChild>
              <Link href="/courses">{t("backToCourses")}</Link>
            </Button>
          }
        >
          {t("notFoundBody")}
        </EmptyState>
      );
    }
    return (
      <ErrorState
        title={t("loadError")}
        className="mt-0"
        onRetry={() => void review.refetch()}
        requestId={review.error.code === "internal_error" ? (review.error.requestId ?? undefined) : undefined}
      >
        {tErrors(review.error.code === "network_error" ? "network_error" : "internal_error")}
      </ErrorState>
    );
  }
  return <Review key={review.data.id} data={review.data} />;
}

/* When the student reported a technical problem, the time that was left, and how long the
   pause lasted: what staff need to choose Continue or Reset. Not a flag, so it is never counted. */
function TechnicalProblems({ problems }: { problems: VivaReview["technical_problems"] }) {
  const t = useTranslations("vivaReview.problems");
  const tVivas = useTranslations("vivas");
  return (
    <section aria-labelledby="technical-problems" className="mt-4 bg-sunken px-3.5 py-3 text-ink-soft">
      <h2 id="technical-problems" className="m-0 font-semibold text-ink">
        {t("title")}
      </h2>
      <ul className="m-0 mt-1 list-none p-0">
        {problems.map((problem) => (
          <li key={problem.at_seconds}>
            {[
              t("at", { question: problem.question, at: formatOffset(problem.at_seconds) }),
              problem.seconds_left !== null ? t("left", { seconds: problem.seconds_left }) : t("between"),
              problem.paused_seconds !== null
                ? t("paused", {
                    duration: tVivas("duration", {
                      minutes: Math.floor(problem.paused_seconds / 60),
                      seconds: problem.paused_seconds % 60,
                    }),
                  })
                : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </li>
        ))}
      </ul>
      <p className="m-0 mt-1 text-13">{t("note")}</p>
    </section>
  );
}

type Outcome = {
  tone: "info" | "error";
  message: React.ReactNode;
  requestId?: string | null;
  /** The button that was pressed may be gone: move the focus to the message. */
  focus?: boolean;
};

function Review({ data }: { data: VivaReview }) {
  const t = useTranslations("vivaReview");
  const tVivas = useTranslations("vivas");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const queryClient = useQueryClient();
  const assignmentId = data.assignment.id;
  const override = useOverrideScore(data.id, assignmentId);
  const mark = useMarkTranscript(data.id, assignmentId);
  const markFlag = useMarkFlag(data.id, assignmentId);
  const continueViva = useContinueViva(assignmentId);

  const firstQuestion = data.questions[0]?.index ?? 1;
  const [current, setCurrent] = useState(firstQuestion);
  const [opened, setOpened] = useState<Set<number>>(() => new Set([firstQuestion]));
  const [desk, setDesk] = useState<Column[]>(() => storedDesk() ?? DEFAULT_DESK);
  const [keep, setKeep] = useState(() => storedDesk() !== null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [resetting, setResetting] = useState(false);
  // Marking a flag "not useful" can move this viva down the flagged-first list. Previous
  // and Next stay as they were when it was opened, so that Next doesn't skip any.
  const [position] = useState(data.position);
  const resetButton = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const returnFocus = useRef(false);
  const outcomeNotice = useRef<HTMLParagraphElement>(null);

  // After Cancel, focus goes back to Reset, or to the student's name when it is gone (a colleague reset the viva first).
  useEffect(() => {
    if (!resetting && returnFocus.current) {
      (resetButton.current ?? heading.current)?.focus();
      returnFocus.current = false;
    }
  }, [resetting]);

  useEffect(() => {
    if (outcome?.focus) outcomeNotice.current?.focus();
  }, [outcome]);

  function failed(error: unknown, focus = false) {
    if (error instanceof ApiError && error.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname));
      return;
    }
    const apiError = error instanceof ApiError ? error : null;
    setOutcome({
      tone: "error",
      message:
        apiError?.code === "network_error"
          ? tErrors("network_error")
          : apiError?.hasServerMessage
            ? apiError.message
            : tErrors("internal_error"),
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
      focus,
    });
  }

  function go(question: number) {
    setCurrent(question);
    setOpened((set) => new Set(set).add(question));
  }

  function changeDesk(next: Column[]) {
    setDesk(next);
    if (keep) keepDesk(next);
  }

  const question = data.questions.find((q) => q.index === current) ?? data.questions[0];
  // Flags marked "not useful" stay in the Flags column but stop counting, here as on L10,
  // and are no longer pointed out on the timeline or above the transcript.
  const counted = data.flags.filter((f) => f.not_useful !== true);
  const unscored = data.questions.filter((q) => q.scores.some(isUnscored)).length;
  const segments: TimelineSegment[] = data.questions.flatMap((q) => {
    const flagged = counted.filter((f) => f.question === q.index);
    const flag = flagged.some((f) => f.kind === "review") ? "review" : flagged.length > 0 ? "info" : undefined;
    const turns = q.turns.length > 0 ? q.turns : [{ kind: "answer" as const, audio_seconds: 1 }];
    return turns.map((turn, i) => ({
      question: q.index,
      followUp: turn.kind === "follow_up",
      seconds: turn.audio_seconds,
      flag: i === 0 ? flag : undefined,
    }));
  });
  const flagged = [...new Set(counted.map((f) => f.question).filter((q): q is number => q !== null))].sort((a, b) => a - b);
  const review = counted.filter((f) => f.kind === "review").length;
  const info = counted.length - review;
  const list = new Intl.ListFormat("en", { type: "conjunction" });

  // A score can change once the viva is submitted, as a decision can.
  const decidable = data.status === "submitted" || data.status === "reviewed";
  // A reset attempt stays read-only (design section 10).
  const attempt = data.attempts.find((a) => a.id === data.id);
  const wasReset = attempt?.reset != null;
  const decided = data.decision
    ? t("decided", { decision: tVivas(`decision.${data.decision.value}`), date: formatDate(data.decision.at) })
    : null;
  // The list shows only the newest attempt, so an older one has no place in it (0).
  const listed = data.position.index > 0;

  const base = { label: t("crumbs.vivas"), href: `/assignments/${assignmentId}/vivas` };

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <Breadcrumbs
          items={[
            { label: t("crumbs.courses"), href: "/courses" },
            { label: data.course.code, href: `/courses/${data.course.id}` },
            { label: data.assignment.title, href: `/assignments/${assignmentId}` },
            base,
            { label: data.student.name },
          ]}
        />
        {listed || position.previous_id || position.next_id ? (
          <nav aria-label={t("otherVivas")} className="ml-auto flex items-center gap-3 text-13">
            {position.previous_id ? <Link href={`/vivas/${position.previous_id}/review`}>{t("previousViva")}</Link> : null}
            {listed ? (
              <span className="text-ink-muted">{t("position", { index: position.index, total: position.total })}</span>
            ) : null}
            {position.next_id ? <Link href={`/vivas/${position.next_id}/review`}>{t("nextViva")}</Link> : null}
          </nav>
        ) : null}
      </div>

      <div className="mt-5 flex flex-wrap items-baseline gap-x-5 gap-y-1.5">
        <h1 ref={heading} tabIndex={-1} className="type-page-title">
          {data.student.name}
        </h1>
        <span className={cn(data.decision ? "font-semibold" : "text-ink-muted")}>
          {wasReset
            ? [t("statusLine.reset"), decided].filter(Boolean).join(" · ")
            : (decided ??
              (data.paused
                ? tVivas(`paused.${data.paused.reason}`, { question: data.paused.question })
                : t(`statusLine.${data.status === "submitted" || data.status === "reviewed" ? "notDecided" : "other"}`, {
                    status: tVivas(`status.${data.status}`),
                  })))}
        </span>
        {data.appeal ? (
          <a href="#appeal" className="underline">
            {t(`appeal.link.${data.appeal.reply ? "answered" : wasReset ? "unanswered" : "waiting"}`)}
          </a>
        ) : null}
        {data.can_continue || data.can_reset ? (
          <span className="ml-auto flex gap-2.5">
            {data.can_continue ? (
              <Button
                variant="secondary"
                size="sm"
                disabled={continueViva.isPending}
                onClick={() => {
                  setOutcome(null);
                  continueViva.mutate(data.id, {
                    onSuccess: () => {
                      void queryClient.invalidateQueries({ queryKey: reviewQueryKey(data.id) });
                      setOutcome({ tone: "info", message: tVivas("done.continued", { name: data.student.name }), focus: true });
                    },
                    onError: (error) => failed(error, true),
                  });
                }}
              >
                {tVivas("continue")}
              </Button>
            ) : null}
            {data.can_reset && !resetting ? (
              <Button
                ref={resetButton}
                variant="secondary"
                size="sm"
                onClick={() => {
                  setOutcome(null);
                  setResetting(true);
                }}
              >
                {tVivas("resetButton")}
              </Button>
            ) : null}
          </span>
        ) : null}
      </div>
      <span className="mt-1.5 block text-ink-muted">
        {[
          data.team,
          data.started_at ? t("when", { date: formatDateTime(data.started_at, { withYear: true }) }) : null,
          data.duration_seconds !== null
            ? tVivas("duration", { minutes: Math.floor(data.duration_seconds / 60), seconds: data.duration_seconds % 60 })
            : null,
          t(`mode.${data.mode}`),
        ]
          .filter(Boolean)
          .join(" · ")}
      </span>

      {data.technical_problems.length > 0 ? <TechnicalProblems problems={data.technical_problems} /> : null}

      {resetting ? (
        <InlinePanel
          title={tVivas("reset.title", { name: data.student.name })}
          onCancel={() => {
            returnFocus.current = true;
            setResetting(false);
          }}
          className="mt-4"
        >
          <ResetVivaForm
            assignmentId={assignmentId}
            row={{ id: data.id, student: data.student, paused: data.paused, attempt: attempt?.number ?? 1 }}
            onDone={(result) => {
              setResetting(false);
              setOutcome({
                tone: "info",
                message: <ResetDone assignmentId={assignmentId} student={data.student} result={result} />,
                focus: true,
              });
            }}
          />
        </InlinePanel>
      ) : null}

      <dl
        aria-label={t("summary")}
        className="m-0 mt-5 grid grid-cols-2 border-t border-b border-t-ink border-b-line md:grid-cols-4"
      >
        {(["understanding", "reasoning", "ownership"] as Criterion[]).map((criterion) => {
          const value = data.averages?.[criterion];
          return (
            <div key={criterion} className="flex flex-col gap-1.5 border-line py-3 pr-4.5 md:border-r md:pl-4.5 md:first:pl-0">
              <dt className="text-ink-muted">{t(`criteria.${criterion}`)}</dt>
              <dd className="m-0 flex flex-col gap-1.5">
                <span className="flex items-baseline gap-1.5">
                  <span className="type-stat">{value !== undefined ? value.toFixed(1) : "–"}</span>
                  <span className="text-ink-muted">{t("outOf")}</span>
                </span>
                {value !== undefined ? <ScoreSegments value={value} /> : null}
              </dd>
            </div>
          );
        })}
        <div className="flex flex-col gap-1.5 py-3 md:pl-4.5">
          <dt className="text-ink-muted">{t("flagsTitle")}</dt>
          <dd className="m-0 flex flex-wrap items-baseline gap-1.5">
            <span className="type-stat">{counted.length}</span>
            {counted.length > 0 ? (
              <span className="text-ink-muted">
                <strong className="font-semibold text-ink">{t("reviewCount", { count: review })}</strong> ·{" "}
                {t("infoCount", { count: info })}
              </span>
            ) : null}
          </dd>
          {flagged.length > 0 ? (
            <dd className="m-0 text-13 text-ink-muted">{t("onQuestions", { count: flagged.length, list: list.format(flagged.map(String)) })}</dd>
          ) : null}
        </div>
      </dl>
      <span className="mt-2 block type-meta">
        {[
          // An attempt reset before it was submitted has answers but was never scored.
          t("summaryNote", { count: data.averages ? data.questions.length - unscored : 0 }),
          unscored > 0 ? t("summaryUnscored", { count: unscored }) : null,
          t("summaryFlags"),
        ]
          .filter(Boolean)
          .join(" ")}
      </span>

      {data.attempts.length > 1 ? (
        <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-line">
          <nav aria-label={t("attempts")} className="flex flex-wrap gap-x-5 gap-y-2">
            {data.attempts.map((a) => {
              const here = a.id === data.id;
              const label = [
                t("attempt", { number: a.number }),
                a.started_at ? formatDate(a.started_at) : null,
                a.reset ? t("resetType", { type: t(`resetTypes.${a.reset.type}`) }) : null,
              ]
                .filter(Boolean)
                .join(" · ");
              return (
                <Link
                  key={a.id}
                  href={`/vivas/${a.id}/review`}
                  aria-current={here ? "page" : undefined}
                  className={cn(
                    "-mb-px border-b-2 pb-2 no-underline",
                    here ? "border-ink font-semibold" : "border-transparent text-ink-soft",
                  )}
                >
                  {label}
                </Link>
              );
            })}
          </nav>
          {attempt?.reset ? (
            <span className="pb-2 text-13 text-ink-muted">
              {t("resetBy", { by: attempt.reset.by, note: attempt.reset.note })}
            </span>
          ) : null}
        </div>
      ) : null}

      {outcome ? (
        <Notice ref={outcomeNotice} tone={outcome.tone} status={outcome.tone === "info"} className="mt-4">
          {outcome.message}
          {outcome.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span> : null}
        </Notice>
      ) : null}

      {question ? (
        <>
          <VivaTimeline segments={segments} current={question.index} reviewed={opened} onSelect={go} />

          <div className="mt-5">
            <span className="text-ink-muted">
              {t("questionHeading", { index: question.index, type: t(`types.${question.type}`) })}
            </span>
            <p className="m-0 mt-1 type-question-review">{question.text}</p>
          </div>

          <ViewToggleGroup
            label={t("shelf")}
            options={COLUMNS.map((id) => ({ id, label: t(`columns.${id}`) }))}
            selected={desk}
            max={DESK_MAX}
            onToggle={(id) =>
              changeDesk(desk.includes(id as Column) ? desk.filter((c) => c !== id) : [...desk, id as Column])
            }
            aside={
              <CheckboxField
                label={t("keepDesk")}
                checked={keep}
                onChange={(event) => {
                  setKeep(event.target.checked);
                  keepDesk(event.target.checked ? desk : null);
                }}
              />
            }
          />

          {desk.length === 0 ? (
            <p className="m-0 mt-6 text-ink-muted">{t("emptyDesk")}</p>
          ) : (
            <div
              // Side by side on wide screens, in the desk's order; the code gets a little more room.
              style={{ "--desk": desk.map((c) => `minmax(0,${c === "code" ? 1.35 : 1}fr)`).join(" ") } as React.CSSProperties}
              className="mt-5 grid grid-cols-1 gap-7 lg:grid-cols-[var(--desk)]"
            >
              {desk.map((column, i) => (
                <section key={column} aria-label={t(`columns.${column}`)} className="flex min-w-0 flex-col gap-3">
                  <div className="flex items-baseline gap-2 border-b border-line pb-1.5">
                    <h2 className="m-0 text-14 font-semibold">{t(`columns.${column}`)}</h2>
                    <span className="ml-auto flex gap-3 text-13">
                      {i > 0 ? (
                        <Button
                          variant="link"
                          aria-label={t("moveLeft", { column: t(`columns.${column}`) })}
                          onClick={() => changeDesk(swap(desk, i, i - 1))}
                        >
                          {t("left")}
                        </Button>
                      ) : null}
                      {i < desk.length - 1 ? (
                        <Button
                          variant="link"
                          aria-label={t("moveRight", { column: t(`columns.${column}`) })}
                          onClick={() => changeDesk(swap(desk, i, i + 1))}
                        >
                          {t("right")}
                        </Button>
                      ) : null}
                      <Button
                        variant="link"
                        aria-label={t("remove", { column: t(`columns.${column}`) })}
                        onClick={() => changeDesk(desk.filter((c) => c !== column))}
                      >
                        {t("removeShort")}
                      </Button>
                    </span>
                  </div>
                  {column === "transcript" ? (
                    <TranscriptColumn
                      question={question}
                      flags={counted}
                      showEvidence={desk.includes("scores")}
                      readOnly={wasReset}
                      onNotAccurate={(turnId, value) => {
                        setOutcome(null);
                        mark.mutate({ turnId, notAccurate: value }, { onError: (error) => failed(error) });
                      }}
                    />
                  ) : column === "code" ? (
                    <CodeColumn question={question} />
                  ) : column === "scores" ? (
                    <ScoresColumn
                      // A form left open must not save its note to the next question.
                      key={question.index}
                      question={question}
                      saving={override.isPending}
                      readOnly={!decidable}
                      onOverride={async (criterion, score, note, basedOnId) => {
                        setOutcome(null);
                        try {
                          await override.mutateAsync({
                            question: question.index,
                            criterion,
                            score,
                            note,
                            based_on_id: basedOnId,
                          });
                          const aiScored = question.scores.some((s) => s.criterion === criterion && s.confidence !== null);
                          setOutcome({
                            tone: "info",
                            message: t(aiScored ? "overrideSaved" : "scoreSaved", { criterion: t(`criteria.${criterion}`) }),
                          });
                        } catch (error) {
                          failed(error);
                          throw error;
                        }
                      }}
                    />
                  ) : (
                    <FlagsColumn
                      flags={data.flags}
                      current={question.index}
                      readOnly={wasReset}
                      onGo={go}
                      onNotUseful={(flagId, value) => {
                        setOutcome(null);
                        markFlag.mutate({ flagId, notUseful: value }, { onError: (error) => failed(error) });
                      }}
                    />
                  )}
                </section>
              ))}
            </div>
          )}
        </>
      ) : (
        <p className="m-0 mt-6 text-ink-muted">{t("noQuestions")}</p>
      )}

      {data.appeal ? <AppealPanel data={data} appeal={data.appeal} readOnly={wasReset} /> : null}
      {decidable ? <DecisionBar data={data} /> : null}
    </>
  );
}

function swap<T>(items: T[], a: number, b: number): T[] {
  const next = [...items];
  [next[a], next[b]] = [next[b]!, next[a]!];
  return next;
}

/* The decision at the bottom of the page: Accept, Needs follow-up or Concern, with an optional note. */
function DecisionBar({ data }: { data: VivaReview }) {
  const t = useTranslations("vivaReview.decision");
  const tErrors = useTranslations("apiErrors");
  const save = useSaveDecision(data.id, data.assignment.id);
  const [value, setValue] = useState<VivaDecision | null>(data.decision?.value ?? null);
  const [note, setNote] = useState(data.decision?.note ?? "");
  const [error, setError] = useState<string | null>(null);
  // The decision this form started from. Other actions on the page refresh the
  // review, and a colleague's newer decision must not replace the version sent
  // with a choice made before it: that save has to get conflict.
  const [base, setBase] = useState({ decision: data.decision, version: data.version });
  const differs = (from: VivaReview["decision"]) => value !== (from?.value ?? null) || note.trim() !== (from?.note ?? "");
  const changed = differs(base.decision);
  if (data.version !== base.version && (!changed || !differs(data.decision))) {
    // Nothing typed here, or this form's own save came back: follow the server.
    setBase({ decision: data.decision, version: data.version });
    setValue(data.decision?.value ?? null);
    setNote(data.decision?.note ?? "");
  }

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!value) return;
    setError(null);
    save.mutate(
      { decision: value, note: note.trim(), version: base.version },
      {
        onError: (caught) => {
          if (caught instanceof ApiError && caught.code === "unauthenticated") {
            window.location.assign(signInPathFor(window.location.pathname));
            return;
          }
          const apiError = caught instanceof ApiError ? caught : null;
          setError(
            apiError?.code === "conflict"
              ? t("conflict")
              : apiError?.code === "network_error"
                ? tErrors("network_error")
                : apiError?.hasServerMessage
                  ? apiError.message
                  : tErrors("internal_error"),
          );
        },
      },
    );
  }

  return (
    <form
      noValidate
      onSubmit={submit}
      aria-busy={save.isPending}
      aria-label={t("label")}
      className="sticky bottom-0 mt-8 flex flex-wrap items-center gap-x-5 gap-y-3 border-t border-ink bg-paper py-3.5"
    >
      <span className="font-semibold">{t("title")}</span>
      <div role="radiogroup" aria-label={t("title")} className="flex flex-wrap gap-x-4 gap-y-2">
        {(["accept", "needs_follow_up", "concern"] as VivaDecision[]).map((d) => (
          <RadioInline key={d} name="decision" label={t(`options.${d}`)} checked={value === d} onChange={() => setValue(d)} />
        ))}
      </div>
      <Input
        aria-label={t("note")}
        placeholder={t("notePlaceholder")}
        value={note}
        maxLength={1000}
        onChange={(event) => setNote(event.target.value)}
        className="min-w-[220px] flex-1"
      />
      <span role="status" className={cn("text-13", error ? "text-danger" : "text-ink-muted")}>
        {error ??
          (save.isPending
            ? t("saving")
            : changed
              ? t("notSaved")
              : base.decision
                ? t("saved", { by: base.decision.by, date: formatDateTime(base.decision.at) })
                : t("none"))}
      </span>
      <Button type="submit" disabled={!value || !changed || save.isPending}>
        {t("save")}
      </Button>
    </form>
  );
}
