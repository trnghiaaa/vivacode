"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { CodeViewer } from "@/components/code-viewer";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Notice } from "@/components/notice";
import { EmptyState, ErrorState, LoadingState, SkeletonLines } from "@/components/page-states";
import { AssignmentFrame } from "@/features/assignments/assignment-frame";
import { AddQuestionForm } from "@/features/questions/add-question-form";
import { PoolQuestionRow } from "@/features/questions/pool-question";
import { ApiError } from "@/lib/api/client";
import {
  useApproveShorterViva,
  useChangeQuestion,
  useQuestionPool,
  useRegeneratePool,
  useRegenerateQuestion,
  useSelection,
  type QuestionChange,
} from "@/lib/api/questions";
import type { AssignmentDetail, AssignmentStudent, PoolQuestion, QuestionType } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { useHighlightedCode } from "@/lib/code/use-highlighted-code";
import { formatDateTime } from "@/lib/time";
import { cn } from "@/lib/utils";

/*
 * L9 · Question review, /assignments/[assignmentId]/questions (design
 * section 13, M6 to M8, M5). Lecturers and tutors.
 *
 * - One student at a time (?student= in the address): Previous, a list of
 *   every student with their status, and Next to approve.
 * - The mix counter: selected per type against the mix (2 explain, 3 why,
 *   2 what if, 1 trace), and Approve 8 questions once it fits.
 * - The pool of about 12, grouped by type: select, open (expected points,
 *   validator result), edit (validated again), regenerate, drop. Beside it,
 *   the open question's code with the cited lines highlighted.
 * - Auto-select 8 and Regenerate pool for the student. After a reset (M20) only
 *   unseen questions can be selected, the pool can't be regenerated, and a
 *   notice says which types are short; when too little of
 *   their own code could be asked about (low contribution, M5), approve a
 *   shorter viva of the selected questions.
 * - Add question (S8): a form in place of the pool, for a question written by
 *   hand. The same validator checks it, and it joins the pool unselected.
 *
 * Not here: show-me-the-line badges (S17), beyond the 20 core features.
 */

const TYPES: readonly QuestionType[] = ["explain", "why", "what_if", "trace"];

export function QuestionReview({ assignmentId }: { assignmentId: string }) {
  return (
    <AssignmentFrame assignmentId={assignmentId} section="questions" skeleton={<SkeletonLines lines={8} />}>
      {(assignment) => <Review assignment={assignment} />}
    </AssignmentFrame>
  );
}

/** The student the address names, or the first who needs approval, or the first. */
function pickStudent(students: AssignmentStudent[], requested: string | null) {
  return (
    students.find((s) => s.id === requested) ??
    students.find((s) => s.question_status === "needs_approval") ??
    students[0]
  );
}

function Review({ assignment }: { assignment: AssignmentDetail }) {
  const t = useTranslations("questions");
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  // `students` lists the whole course; only those in a team of this assignment (or who already have questions) get a pool.
  const students = assignment.students.filter((s) => s.team || s.question_status !== "waiting");
  const student = pickStudent(students, search.get("student"));

  if (!student) {
    return <EmptyState title={t("noStudentsTitle")}>{t("noStudentsBody")}</EmptyState>;
  }

  const index = students.indexOf(student);
  const go = (id: string) => router.replace(`${pathname}?student=${encodeURIComponent(id)}`, { scroll: false });
  // The next student after this one (going round) whose questions need approving.
  const nextToApprove = [...students.slice(index + 1), ...students.slice(0, index)].find(
    (s) => s.question_status === "needs_approval",
  );

  return (
    <>
      <div className="mt-6 flex flex-wrap items-end gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 className="m-0 text-22 font-semibold">{student.name}</h2>
          <span className="text-ink-muted">
            {[
              student.team,
              t(`status.${student.question_status}`),
              t("selectedOf", { count: student.questions_selected }),
            ]
              .filter(Boolean)
              .join(" · ")}
          </span>
        </div>
        <nav aria-label={t("nav.label")} className="ml-auto flex flex-wrap items-center gap-2.5">
          <Button
            variant="secondary"
            size="md"
            aria-label={t("nav.previousLabel")}
            disabled={index === 0}
            onClick={() => go(students[index - 1]!.id)}
          >
            {t("nav.previous")}
          </Button>
          <NativeSelect
            aria-label={t("nav.goTo")}
            className="w-[260px]"
            value={student.id}
            onChange={(event) => go(event.target.value)}
          >
            {students.map((s) => (
              <NativeSelectOption key={s.id} value={s.id}>
                {t("nav.option", { name: s.name, status: t(`status.${s.question_status}`) })}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          <Button
            variant="secondary"
            size="md"
            aria-label={t("nav.nextLabel")}
            disabled={!nextToApprove}
            onClick={() => nextToApprove && go(nextToApprove.id)}
          >
            {t("nav.next")}
          </Button>
        </nav>
      </div>
      <Pool
        key={student.id}
        assignmentId={assignment.id}
        student={student}
        canGenerate={missedByGeneration(assignment, student.id)}
        codeTeamId={analysedTeam(assignment, student.id)}
      />
    </>
  );
}

/**
 * The assignment's generation job has finished and left this student's team
 * with a member who has no questions (the same rule as "needs pools" on L5), or
 * it failed with no retries left, and L5 sends staff here. Their pool is then
 * built here, one student at a time.
 */
const missedByGeneration = (assignment: AssignmentDetail, studentId: string) =>
  (assignment.generate_job?.status !== "failed" || assignment.generate_job.retries_left === 0) &&
  assignment.teams.some(
    (team) => team.steps.questions_generated === "failed" && team.members.some((m) => m.id === studentId),
  );

/** The student's team, once its code is analysed: a question written by hand needs code to be about. */
const analysedTeam = (assignment: AssignmentDetail, studentId: string) =>
  assignment.teams.find((team) => team.steps.analysed === "done" && team.members.some((m) => m.id === studentId))?.id;

type Outcome = { tone: "info" | "error"; message: string; requestId?: string | null };

function Pool({
  assignmentId,
  student,
  canGenerate,
  codeTeamId,
}: {
  assignmentId: string;
  student: AssignmentStudent;
  canGenerate: boolean;
  /** Undefined while there is no analysed code to write a question about. */
  codeTeamId: string | undefined;
}) {
  const t = useTranslations("questions");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const pool = useQuestionPool(assignmentId, student.id);
  const change = useChangeQuestion(assignmentId);
  const regenerate = useRegenerateQuestion(assignmentId);
  const selection = useSelection(assignmentId, student.id);
  const shorter = useApproveShorterViva(assignmentId, student.id);
  const regeneratePool = useRegeneratePool(assignmentId, student.id);
  const [openId, setOpenId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [confirm, setConfirm] = useState<{ kind: "drop"; question: PoolQuestion } | { kind: "pool" } | null>(null);
  // The team whose code the new question is about, kept while the form is open.
  const [addingFor, setAddingFor] = useState<string | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const wasAdding = useRef(false);

  // The form took the place of the button that opened it: give the focus back when it closes.
  useEffect(() => {
    if (wasAdding.current && addingFor === null) addButton.current?.focus();
    wasAdding.current = addingFor !== null;
  }, [addingFor]);

  function failed(error: unknown) {
    if (error instanceof ApiError && error.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname + window.location.search));
      return;
    }
    const apiError = error instanceof ApiError ? error : null;
    setOutcome({
      tone: "error",
      message:
        apiError?.code === "network_error"
          ? tErrors("network_error")
          : apiError?.code === "ai_unavailable"
            ? tErrors("ai_unavailable")
            : apiError?.hasServerMessage
              ? apiError.message
              : tErrors("internal_error"),
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
    });
  }

  /** Runs one question's change, showing it as busy; rethrows so an editor can stay open. */
  async function onQuestion(id: string, run: () => Promise<unknown>, done?: string) {
    setOutcome(null);
    setBusyId(id);
    try {
      await run();
      if (done) setOutcome({ tone: "info", message: done });
    } catch (error) {
      failed(error);
      throw error;
    } finally {
      setBusyId(null);
    }
  }
  const quietly = (promise: Promise<unknown>) => void promise.catch(() => {});
  const save = (id: string, body: QuestionChange) => change.mutateAsync({ id, change: body });

  // Before every state of the pool, so a refresh in the background never takes away what is typed.
  if (addingFor !== null) {
    return (
      <AddQuestionForm
        assignmentId={assignmentId}
        teamId={addingFor}
        student={student}
        onCancel={() => setAddingFor(null)}
        onAdded={(question) => {
          setOpenId(question.id);
          setOutcome({ tone: "info", message: t("done.added") });
          setAddingFor(null);
        }}
      />
    );
  }
  const addQuestion = codeTeamId ? (
    <Button
      ref={addButton}
      variant="secondary"
      size="md"
      disabled={student.viva_open}
      onClick={() => {
        setOutcome(null);
        setAddingFor(codeTeamId);
      }}
    >
      {t("addQuestion")}
    </Button>
  ) : undefined;

  if (pool.isPending || (pool.isError && pool.isFetching)) {
    return (
      <LoadingState label={t("loading")} className="mt-6">
        <SkeletonLines lines={8} />
      </LoadingState>
    );
  }
  if (pool.isError) {
    return (
      <ErrorState
        title={t("loadError")}
        onRetry={() => void pool.refetch()}
        requestId={pool.error.code === "internal_error" ? (pool.error.requestId ?? undefined) : undefined}
      >
        {tErrors(pool.error.code === "network_error" ? "network_error" : "internal_error")}
      </ErrorState>
    );
  }

  const data = pool.data;
  if (data.status === "waiting") {
    if (!canGenerate) {
      return (
        <EmptyState title={t("waitingTitle")} action={addQuestion}>
          {t("waitingBody", { name: student.name })}
        </EmptyState>
      );
    }
    return (
      <>
        <EmptyState
          title={t("waitingTitle")}
          action={
            <span className="flex flex-wrap gap-2.5">
              <Button
                size="md"
                disabled={regeneratePool.isPending}
                onClick={() => {
                  setOutcome(null);
                  regeneratePool.mutate(undefined, { onError: failed });
                }}
              >
                {t("generatePool")}
              </Button>
              {addQuestion}
            </span>
          }
        >
          {t("waitingAfterJob", { name: student.name })}
        </EmptyState>
        {data.regenerate_job?.status === "failed" ? (
          <Notice tone="error" className="mt-4">
            {t("generatePoolFailed", { message: data.regenerate_job.error ?? "" })}
          </Notice>
        ) : null}
        {outcome ? (
          <Notice tone={outcome.tone} status={outcome.tone === "info"} className="mt-4">
            {outcome.message}
            {outcome.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span> : null}
          </Notice>
        ) : null}
      </>
    );
  }
  if (data.status === "generating") {
    return (
      <LoadingState label={t("generating", { name: student.name })} className="mt-6">
        <SkeletonLines lines={6} />
      </LoadingState>
    );
  }

  const questions = data.questions;
  const open = questions.find((q) => q.id === openId) ?? questions.find((q) => q.selected) ?? questions[0];
  const count = (type: QuestionType) => questions.filter((q) => q.type === type && q.selected).length;
  const selected = questions.filter((q) => q.selected);
  const fits = TYPES.every((type) => count(type) === data.mix[type]);
  const anyLocked = questions.some((q) => q.locked);
  // The student's viva is open: their selection is fixed (M8), so only rewording is left.
  const frozen = student.viva_open;
  // After a reset only unseen questions can be asked (M20): the types that no longer have enough.
  const missing =
    anyLocked && !frozen && !data.approved_at
      ? TYPES.map((type) => ({
          type,
          count: data.mix[type] - questions.filter((q) => q.type === type && !q.locked && q.validator.passed).length,
        })).filter((m) => m.count > 0)
      : [];
  const selectionBusy = selection.isPending || shorter.isPending;
  const shortCount = selected.filter((q) => q.validator.passed).length;
  const canApproveShorter = data.low_contribution.flagged && shortCount >= 3 && shortCount <= 7;

  return (
    <>
      <div
        role="status"
        aria-label={t("mix.label")}
        className="mt-5 grid grid-cols-2 border-t border-b border-t-ink border-b-line md:grid-cols-[repeat(4,minmax(0,1fr))_minmax(0,1.6fr)]"
      >
        {TYPES.map((type) => {
          const have = count(type);
          const need = data.mix[type];
          return (
            <div key={type} className="flex flex-col gap-1 border-line py-3 pr-4 md:border-r md:pl-4 md:first:pl-0">
              <span className="text-ink-muted">{t(`types.${type}`)}</span>
              <span className="flex items-baseline gap-1.5">
                <span className="type-stat">{have}</span>
                <span className="text-ink-muted">{t("mix.of", { count: need })}</span>
              </span>
              <span className={cn("text-13", have === need ? "text-ink-soft" : "font-semibold text-ink")}>
                {have === need
                  ? t("mix.fits")
                  : have < need
                    ? t("mix.more", { count: need - have })
                    : t("mix.tooMany", { count: have - need })}
              </span>
            </div>
          );
        })}
        <div className="col-span-2 flex flex-col justify-center gap-1.5 py-3 md:col-span-1 md:pl-4">
          {data.approved_at ? (
            <span className="font-semibold">
              {data.short_viva_questions
                ? t("approve.shorterDone", { count: data.short_viva_questions, date: formatDateTime(data.approved_at) })
                : t("approve.done", { date: formatDateTime(data.approved_at) })}
            </span>
          ) : (
            <Button
              size="md"
              className="self-start"
              disabled={!fits || selectionBusy || frozen}
              onClick={() => {
                setOutcome(null);
                selection.mutate("approve", {
                  onSuccess: () => setOutcome({ tone: "info", message: t("done.approved", { name: student.name }) }),
                  onError: failed,
                });
              }}
            >
              {selection.isPending && selection.variables === "approve" ? t("approve.saving") : t("approve.button")}
            </Button>
          )}
          {data.short_viva_questions ? null : (
            <span className="text-13 text-ink-muted">
              {fits ? t("approve.fits", { count: selected.length }) : t("approve.notYet", { count: selected.length })}
            </span>
          )}
        </div>
      </div>

      {data.low_contribution.flagged && !data.short_viva_questions ? (
        <Notice lead={t("low.lead")} className="mt-4">
          {data.low_contribution.detail ? `${data.low_contribution.detail} ` : null}
          {t("low.body")}{" "}
          <Button
            variant="link"
            disabled={!canApproveShorter || selectionBusy || frozen}
            onClick={() => {
              setOutcome(null);
              shorter.mutate(shortCount, {
                onSuccess: () => setOutcome({ tone: "info", message: t("done.shorter", { count: shortCount, name: student.name }) }),
                onError: failed,
              });
            }}
          >
            {canApproveShorter ? t("low.approve", { count: shortCount }) : t("low.selectFirst")}
          </Button>
        </Notice>
      ) : null}

      {frozen ? (
        <Notice className="mt-4">{t("frozen", { name: student.name })}</Notice>
      ) : null}

      {missing.length > 0 ? (
        <Notice lead={t("short.lead")} className="mt-4">
          {t("short.missing", { list: missing.map(({ type, count }) => t(`short.${type}`, { count })).join(", ") })}
        </Notice>
      ) : null}

      {data.regenerate_job?.status === "failed" ? (
        <Notice tone="error" className="mt-4">
          {t("poolFailed", { message: data.regenerate_job.error ?? "" })}
        </Notice>
      ) : null}

      {outcome ? (
        <Notice tone={outcome.tone} status={outcome.tone === "info"} className="mt-4">
          {outcome.message}
          {outcome.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span> : null}
        </Notice>
      ) : null}

      <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2.5">
        <span className="text-ink-muted">{t("poolIntro", { count: questions.length, name: student.name })}</span>
        <span className="ml-auto flex flex-wrap gap-2.5">
          {addQuestion}
          <Button
            variant="secondary"
            size="md"
            disabled={selectionBusy || frozen}
            onClick={() => {
              setOutcome(null);
              selection.mutate("auto", {
                onSuccess: (result) => {
                  const chosen = result.questions.filter((q) => q.selected);
                  const full = TYPES.every((type) => chosen.filter((q) => q.type === type).length === result.mix[type]);
                  setOutcome({
                    tone: "info",
                    message: full ? t("done.autoSelected") : t("done.autoSelectedSome", { count: chosen.length }),
                  });
                },
                onError: failed,
              });
            }}
          >
            {selection.isPending && selection.variables === "auto" ? t("autoSelecting") : t("autoSelect")}
          </Button>
          <Button
            variant="secondary"
            size="md"
            disabled={regeneratePool.isPending || anyLocked || frozen}
            onClick={() => setConfirm({ kind: "pool" })}
          >
            {t("regeneratePool")}
          </Button>
        </span>
      </div>

      <div className="mt-3 grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,0.9fr)]">
        <section aria-label={t("poolLabel")} className="border-t border-ink">
          {TYPES.map((type) => {
            const ofType = questions.filter((q) => q.type === type);
            if (ofType.length === 0) return null;
            return (
              <div key={type}>
                <div className="flex items-baseline gap-3 border-b border-line px-3 pt-4 pb-1.5">
                  <h3 id={`pool-type-${type}`} className="m-0 text-16 font-semibold">{t(`types.${type}`)}</h3>
                  <span className="text-13 text-ink-muted">
                    {t("groupCount", { count: count(type), of: data.mix[type] })}
                  </span>
                </div>
                {/* One list per type, named by its heading, so a list holds only its questions. */}
                <div role="list" aria-labelledby={`pool-type-${type}`}>
                  {ofType.map((question) => (
                    <PoolQuestionRow
                      key={question.id}
                      question={question}
                      open={open?.id === question.id}
                      busy={busyId === question.id}
                      frozen={frozen}
                      studentName={student.name}
                      onOpen={() => setOpenId(open?.id === question.id ? null : question.id)}
                      onSelect={(on) => quietly(onQuestion(question.id, () => save(question.id, { selected: on })))}
                      // An edited or replaced question stays open, so its validator result shows.
                      onSave={(text) => {
                        setOpenId(question.id);
                        return onQuestion(question.id, () => save(question.id, { text }), t("done.edited"));
                      }}
                      onRegenerate={() => {
                        setOpenId(question.id);
                        quietly(
                          onQuestion(
                            question.id,
                            async () => setOpenId((await regenerate.mutateAsync(question.id)).id),
                            t("done.regenerated"),
                          ),
                        );
                      }}
                      onDrop={() => setConfirm({ kind: "drop", question })}
                    />
                  ))}
                </div>
              </div>
            );
          })}
        </section>
        <div className="lg:sticky lg:top-4 lg:self-start">{open ? <QuestionCode question={open} /> : null}</div>
      </div>

      <ConfirmDialog
        open={confirm !== null}
        onOpenChange={(isOpen) => {
          if (!isOpen) setConfirm(null);
        }}
        title={confirm?.kind === "pool" ? t("confirmPool.title", { name: student.name }) : t("confirmDrop.title")}
        description={
          confirm?.kind === "pool"
            ? t("confirmPool.body")
            : confirm?.kind === "drop"
              ? t(anyLocked ? "confirmDrop.bodySeen" : "confirmDrop.body", { text: confirm.question.text, name: student.name })
              : ""
        }
        confirmLabel={confirm?.kind === "pool" ? t("confirmPool.confirm") : t("confirmDrop.confirm")}
        onConfirm={() => {
          if (confirm?.kind === "pool") {
            setOutcome(null);
            regeneratePool.mutate(undefined, { onError: failed });
          } else if (confirm?.kind === "drop") {
            const { question } = confirm;
            quietly(onQuestion(question.id, () => save(question.id, { dropped: true }), t("done.dropped")));
          }
        }}
      />
    </>
  );
}

/* The open question's code, highlighted on the server, with the cited lines marked. */
function QuestionCode({ question }: { question: PoolQuestion }) {
  const t = useTranslations("questions");
  const lines = useHighlightedCode(question.code);
  const slash = question.file_path.lastIndexOf("/");
  return (
    <CodeViewer
      fileName={question.file_path.slice(slash + 1)}
      directory={slash > 0 ? question.file_path.slice(0, slash) : undefined}
      lines={lines}
      highlight={[{ start: question.start_line, end: question.end_line }]}
      label={
        question.start_line === question.end_line
          ? t("citedOne", { line: question.start_line })
          : t("cited", { start: question.start_line, end: question.end_line })
      }
      ariaLabel={t("codeLabel")}
      className="max-h-[640px]"
    />
  );
}
