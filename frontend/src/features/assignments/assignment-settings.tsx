"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { DeleteButton } from "@/components/delete-button";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { EmptyState, LoadingState, SkeletonLines } from "@/components/page-states";
import { SectionHeading } from "@/components/section-heading";
import { AssignmentFrame } from "@/features/assignments/assignment-frame";
import { useDeleteAssignment, useTimingEstimate, useUpdateAssignment, type EstimateInput } from "@/lib/api/assignments";
import { ApiError } from "@/lib/api/client";
import { useLeaveDeleted } from "@/lib/api/deleted";
import { peopleQueryKey } from "@/lib/api/people";
import type { AssignmentDetail, QuestionMix, UpdateAssignmentRequest } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDateTime, utcToVietnamInput, vietnamInputToUtc } from "@/lib/time";

/*
 * L6 · Assignment settings, /assignments/[assignmentId]/settings (design
 * section 13). Lecturers only (M1); the route guard sends tutors to No access.
 *
 * - Basics: title, deadline and the viva window. Once a viva has started,
 *   the opening time is locked and the window can only be extended.
 * - Timing: thinking time, answer limit, follow-ups per question and per
 *   viva, and the question mix (adding up to 8). All locked, read-only,
 *   once a viva has started, so everyone keeps the same rules.
 * - Capacity: vivas at the same time (M19), with the suggested cap.
 * - Excluded paths (M3), and the standard rubric (M15) for reference.
 * - Beside the form, a live estimate from the server of what the timings
 *   lead to: standard and longest viva, slot length, grace period and
 *   suggested cap (design section 6).
 * - Under both, Delete assignment (M2). Once deleted, back to the course (L2).
 *
 * Not here, as they are beyond the 20 core features: language (S2), times
 * per question type (S16), slot booking (S13), Safe Exam Browser (S12),
 * editing the rubric (S14) and reminders (S6).
 */

const TITLE_MAX = 200;
const MIX_KEYS: readonly (keyof QuestionMix)[] = ["explain", "why", "what_if", "trace"];
const MIX_TOTAL = 8;

/** The allowed ranges (design section 11, Assignment.settings). */
const RANGES = {
  thinking: [0, 30],
  answer: [45, 120],
  perQuestion: [0, 2],
  perViva: [0, 6],
  mix: [0, 8],
  cap: [1, 20],
} as const;

/** The server's field names, as `validation_error` names them, mapped to this form's. */
const SERVER_FIELDS = {
  title: "title",
  deadline: "deadline",
  viva_opens_at: "opens",
  viva_closes_at: "closes",
  "settings.thinking_seconds": "thinking",
  "settings.answer_seconds": "answer",
  "settings.follow_ups_per_question": "perQuestion",
  "settings.follow_ups_per_viva": "perViva",
  "settings.question_mix.explain": "explain",
  "settings.question_mix.why": "why",
  "settings.question_mix.what_if": "what_if",
  "settings.question_mix.trace": "trace",
  "settings.concurrency_cap": "cap",
  "settings.exclude_patterns": "exclude",
} as const;

export function AssignmentSettingsView({ assignmentId }: { assignmentId: string }) {
  const t = useTranslations("assignmentSettings.delete");
  const { leaving, leave } = useLeaveDeleted();
  if (leaving) {
    return (
      <LoadingState label={leaving.message} className="mt-0">
        <SkeletonLines lines={8} />
      </LoadingState>
    );
  }

  const deleted = ({ title, course }: AssignmentDetail) =>
    // The people list (L3) names each student's teams.
    leave({ href: `/courses/${course.id}`, message: t("done", { title }), forget: peopleQueryKey(course.id) });

  return (
    <AssignmentFrame assignmentId={assignmentId} section="settings" skeleton={<SkeletonLines lines={8} />}>
      {(assignment) =>
        assignment.my_role === "tutor" ? (
          <TutorNotice assignment={assignment} />
        ) : (
          <>
            <SettingsForm key={assignment.id} assignment={assignment} />
            <DeleteAssignment assignment={assignment} onDeleted={() => deleted(assignment)} />
          </>
        )
      }
    </AssignmentFrame>
  );
}

function TutorNotice({ assignment }: { assignment: AssignmentDetail }) {
  const t = useTranslations("assignmentSettings");
  return (
    <EmptyState
      title={t("tutorTitle")}
      action={
        <Button asChild>
          <Link href={`/assignments/${assignment.id}`}>{t("backToAssignment")}</Link>
        </Button>
      }
    >
      {t("tutorBody")}
    </EmptyState>
  );
}

type FormError = { message: string; requestId?: string | null };

function SettingsForm({ assignment }: { assignment: AssignmentDetail }) {
  const t = useTranslations("assignmentSettings");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const update = useUpdateAssignment(assignment.id);
  const locked = assignment.settings_locked_at !== null;
  const [formError, setFormError] = useState<FormError | null>(null);
  const [saved, setSaved] = useState(false);
  const [mixError, setMixError] = useState<string | null>(null);

  const schema = useMemo(() => {
    const whole = ([min, max]: readonly [number, number]) => {
      const message = t("errors.range", { min, max });
      return z.number({ error: message }).int(message).min(min, message).max(max, message);
    };
    const dateTime = z.string().refine((value) => vietnamInputToUtc(value) !== null, t("errors.dateTime"));
    return z
      .object({
        title: z
          .string()
          .trim()
          .min(1, t("errors.titleRequired"))
          .max(TITLE_MAX, t("errors.tooLong", { max: TITLE_MAX })),
        deadline: dateTime,
        opens: dateTime,
        closes: dateTime,
        thinking: whole(RANGES.thinking),
        answer: whole(RANGES.answer),
        perQuestion: whole(RANGES.perQuestion),
        perViva: whole(RANGES.perViva),
        explain: whole(RANGES.mix),
        why: whole(RANGES.mix),
        what_if: whole(RANGES.mix),
        trace: whole(RANGES.mix),
        cap: whole(RANGES.cap),
        exclude: z.string(),
      })
      // The window checks read only the two date fields (plain strings), so
      // they run even when another field is invalid: every problem shows at once.
      .refine(
        (values) => {
          const opens = vietnamInputToUtc(values.opens);
          const closes = vietnamInputToUtc(values.closes);
          return !opens || !closes || Date.parse(closes) > Date.parse(opens);
        },
        { path: ["closes"], message: t("errors.closesAfterOpens"), when: () => true },
      )
      .refine(
        // Once a viva has started, the window can be extended but not shortened.
        (values) => {
          const closes = vietnamInputToUtc(values.closes);
          return !locked || !closes || Date.parse(closes) >= Date.parse(assignment.viva_closes_at);
        },
        {
          path: ["closes"],
          message: t("errors.extendOnly", { current: formatDateTime(assignment.viva_closes_at) }),
          when: () => true,
        },
      );
  }, [t, locked, assignment.viva_closes_at]);
  type Values = z.infer<typeof schema>;

  const toValues = (a: AssignmentDetail): Values => ({
    title: a.title,
    deadline: utcToVietnamInput(a.deadline),
    opens: utcToVietnamInput(a.viva_opens_at),
    closes: utcToVietnamInput(a.viva_closes_at),
    thinking: a.settings.thinking_seconds,
    answer: a.settings.answer_seconds,
    perQuestion: a.settings.follow_ups_per_question,
    perViva: a.settings.follow_ups_per_viva,
    ...a.settings.question_mix,
    cap: a.settings.concurrency_cap,
    exclude: a.settings.exclude_patterns.join("\n"),
  });

  const {
    register,
    handleSubmit,
    reset,
    setError,
    setFocus,
    control,
    formState: { errors },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: toValues(assignment) });

  // The live estimate follows the timings, once they have stopped changing for a moment.
  const [thinking, answer, perQuestion, perViva] = useWatch({
    control,
    name: ["thinking", "answer", "perQuestion", "perViva"],
  });
  const [estimateInput, setEstimateInput] = useState<EstimateInput | null>({
    thinking_seconds: assignment.settings.thinking_seconds,
    answer_seconds: assignment.settings.answer_seconds,
    follow_ups_per_question: assignment.settings.follow_ups_per_question,
    follow_ups_per_viva: assignment.settings.follow_ups_per_viva,
  });
  useEffect(() => {
    const inRange = (value: number, [min, max]: readonly [number, number]) =>
      Number.isInteger(value) && value >= min && value <= max;
    const timer = setTimeout(() => {
      setEstimateInput(
        inRange(thinking, RANGES.thinking) &&
          inRange(answer, RANGES.answer) &&
          inRange(perQuestion, RANGES.perQuestion) &&
          inRange(perViva, RANGES.perViva)
          ? {
              thinking_seconds: thinking,
              answer_seconds: answer,
              follow_ups_per_question: perQuestion,
              follow_ups_per_viva: perViva,
            }
          : null,
      );
    }, 400);
    return () => clearTimeout(timer);
  }, [thinking, answer, perQuestion, perViva]);
  const estimate = useTimingEstimate(assignment.id, estimateInput);

  const mix = useWatch({ control, name: ["explain", "why", "what_if", "trace"] });
  const mixTotal = mix.reduce((sum, n) => sum + (Number.isFinite(n) ? n : 0), 0);

  const busy = update.isPending;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    setSaved(false);
    if (!locked && mixTotal !== MIX_TOTAL) {
      setMixError(t("timing.mixTotal", { total: mixTotal }));
      setFocus("explain");
      return;
    }
    setMixError(null);

    const excludePatterns = [...new Set(values.exclude.split("\n").map((line) => line.trim()).filter(Boolean))];
    const body: UpdateAssignmentRequest = {
      title: values.title,
      deadline: vietnamInputToUtc(values.deadline)!,
      // A started viva fixes the opening time.
      viva_opens_at: locked ? assignment.viva_opens_at : vietnamInputToUtc(values.opens)!,
      viva_closes_at: vietnamInputToUtc(values.closes)!,
      settings: locked
        ? { concurrency_cap: values.cap, exclude_patterns: excludePatterns }
        : {
            thinking_seconds: values.thinking,
            answer_seconds: values.answer,
            follow_ups_per_question: values.perQuestion,
            follow_ups_per_viva: values.perViva,
            question_mix: { explain: values.explain, why: values.why, what_if: values.what_if, trace: values.trace },
            concurrency_cap: values.cap,
            exclude_patterns: excludePatterns,
          },
    };

    update.mutate(body, {
      onSuccess: (updated) => {
        reset(toValues(updated));
        setSaved(true);
      },
      onError: (error) => {
        if (!(error instanceof ApiError)) {
          setFormError({ message: tErrors("internal_error") });
          return;
        }
        switch (error.code) {
          case "validation_error": {
            const named = (Object.keys(SERVER_FIELDS) as (keyof typeof SERVER_FIELDS)[]).filter((key) => error.fields[key]);
            for (const key of named) setError(SERVER_FIELDS[key], { message: error.fields[key] });
            // The mix total belongs to the whole mix, not one count.
            const mixTotalError = error.fields["settings.question_mix"];
            if (mixTotalError) setMixError(mixTotalError);
            if (named.length > 0) {
              setFocus(SERVER_FIELDS[named[0]!]);
            } else if (mixTotalError) {
              setFocus("explain");
            } else {
              // A field this form does not show (for example the slot length, while
              // slot booking is on): its own message says what to change.
              const other = Object.values(error.fields)[0];
              setFormError({ message: other ?? (error.hasServerMessage ? error.message : tErrors("internal_error")) });
            }
            break;
          }
          case "unauthenticated":
            window.location.assign(signInPathFor(window.location.pathname));
            break;
          case "network_error":
            setFormError({ message: tErrors("network_error") });
            break;
          default:
            // For example a conflict: a viva started since this page opened, so timing is now locked.
            setFormError({
              message: error.hasServerMessage ? error.message : tErrors("internal_error"),
              requestId: error.code === "internal_error" ? error.requestId : null,
            });
        }
      },
    });
  }, () => setFormError(null));

  const number = (name: "thinking" | "answer" | "perQuestion" | "perViva" | "cap" | keyof QuestionMix) =>
    register(name, { valueAsNumber: true });

  return (
    <div className="flex flex-col gap-x-10 lg:flex-row lg:items-start">
      <form noValidate onSubmit={onSubmit} aria-busy={busy} className="min-w-0 flex-1">
        <SectionHeading>{t("basics.title")}</SectionHeading>
        {formError ? (
          <Notice tone="error" className="mt-4">
            {formError.message}
            {formError.requestId ? (
              <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
            ) : null}
          </Notice>
        ) : null}
        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
          <Field id="settings-title" label={t("basics.name")} error={errors.title?.message}>
            <Input autoComplete="off" {...register("title")} />
          </Field>
          <Field id="settings-deadline" label={t("basics.deadline")} error={errors.deadline?.message}>
            <Input type="datetime-local" {...register("deadline")} />
          </Field>
          <Field
            id="settings-opens"
            label={t("basics.opens")}
            help={locked ? t("basics.opensLocked") : undefined}
            error={errors.opens?.message}
          >
            <Input type="datetime-local" readOnly={locked} {...register("opens")} />
          </Field>
          <Field
            id="settings-closes"
            label={t("basics.closes")}
            help={locked ? t("basics.closesHelp") : t("basics.closesShortenBefore")}
            error={errors.closes?.message}
          >
            <Input type="datetime-local" {...register("closes")} />
          </Field>
        </div>

        <SectionHeading>{t("timing.title")}</SectionHeading>
        {locked ? (
          <Notice lead={t("timing.lockedLead")} className="mt-4">
            {t("timing.locked", { count: assignment.vivas_started })}
          </Notice>
        ) : null}
        <div className="mt-4 grid grid-cols-2 gap-4 md:grid-cols-4">
          <Field
            id="settings-thinking"
            label={t("timing.thinking")}
            help={t("timing.thinkingHelp")}
            error={errors.thinking?.message}
          >
            <Input type="number" inputMode="numeric" min={0} max={30} readOnly={locked} {...number("thinking")} />
          </Field>
          <Field id="settings-answer" label={t("timing.answer")} help={t("timing.answerHelp")} error={errors.answer?.message}>
            <Input type="number" inputMode="numeric" min={45} max={120} readOnly={locked} {...number("answer")} />
          </Field>
          <Field
            id="settings-per-question"
            label={t("timing.perQuestion")}
            help={t("timing.perQuestionHelp")}
            error={errors.perQuestion?.message}
          >
            <Input type="number" inputMode="numeric" min={0} max={2} readOnly={locked} {...number("perQuestion")} />
          </Field>
          <Field
            id="settings-per-viva"
            label={t("timing.perViva")}
            help={t("timing.perVivaHelp")}
            error={errors.perViva?.message}
          >
            <Input type="number" inputMode="numeric" min={0} max={6} readOnly={locked} {...number("perViva")} />
          </Field>
        </div>

        <fieldset className="m-0 mt-4 border-0 p-0" aria-describedby="settings-mix-help">
          <legend className="mb-1.5 font-semibold">{t("timing.mix")}</legend>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
            {MIX_KEYS.map((key) => (
              <Field key={key} id={`settings-mix-${key}`} label={t(`timing.types.${key}`)} error={errors[key]?.message}>
                <Input type="number" inputMode="numeric" min={0} max={8} readOnly={locked} {...number(key)} />
              </Field>
            ))}
          </div>
          {mixError ? (
            <span role="alert" className="mt-1.5 block text-13 text-danger">
              {mixError}
            </span>
          ) : null}
          <span id="settings-mix-help" className="mt-1.5 block type-meta">
            {t("timing.mixHelp")}
          </span>
        </fieldset>

        <SectionHeading>{t("capacity.title")}</SectionHeading>
        <Field
          id="settings-cap"
          label={t("capacity.cap")}
          help={estimate.data ? t("capacity.capHelp", { cap: estimate.data.suggested_cap }) : t("capacity.capHelpNoEstimate")}
          error={errors.cap?.message}
          className="mt-4 w-[240px]"
        >
          <Input type="number" inputMode="numeric" min={1} max={20} {...number("cap")} />
        </Field>

        <SectionHeading>{t("exclude.title")}</SectionHeading>
        <Field
          id="settings-exclude"
          label={t("exclude.label")}
          help={t("exclude.help")}
          error={errors.exclude?.message}
          className="mt-4"
        >
          <Textarea mono rows={6} spellCheck={false} {...register("exclude")} />
        </Field>

        <SectionHeading>{t("rubric.title")}</SectionHeading>
        <p className="m-0 mt-3.5">{t("rubric.standard")}</p>

        <div className="mt-7 flex flex-wrap items-center gap-4">
          <Button type="submit" disabled={busy}>
            {busy ? t("saving") : t("save")}
          </Button>
          {saved ? (
            <span role="status" className="text-ink-soft">
              {t("saved")}
            </span>
          ) : null}
        </div>
      </form>

      <LiveEstimate estimate={estimate} waiting={estimateInput === null} />
    </div>
  );
}

function DeleteAssignment({ assignment, onDeleted }: { assignment: AssignmentDetail; onDeleted: () => void }) {
  const t = useTranslations("assignmentSettings.delete");
  const deleteAssignment = useDeleteAssignment({ id: assignment.id, courseId: assignment.course.id });
  return (
    <section aria-labelledby="delete-assignment-title">
      <SectionHeading>
        <span id="delete-assignment-title">{t("title")}</span>
      </SectionHeading>
      <p className="m-0 mt-4 mb-3 text-ink-soft">{t("body")}</p>
      <DeleteButton
        label={t("submit")}
        title={t("confirmTitle", { title: assignment.title })}
        description={t("confirmBody")}
        onDelete={async () => {
          await deleteAssignment.mutateAsync();
          onDeleted();
        }}
      />
    </section>
  );
}

function LiveEstimate({ estimate, waiting }: { estimate: ReturnType<typeof useTimingEstimate>; waiting: boolean }) {
  const t = useTranslations("assignmentSettings.estimate");
  const data = estimate.data;
  const rows = data
    ? [
        { label: t("standard"), value: data.standard_minutes, unit: t("minutes") },
        { label: t("longest"), value: data.longest_minutes, unit: t("minutes") },
        { label: t("slot"), value: data.slot_minutes, unit: t("minutes") },
        { label: t("grace"), value: data.grace_minutes, unit: t("minutes") },
        { label: t("cap"), value: data.suggested_cap, unit: t("vivas") },
      ]
    : [];

  return (
    <aside aria-label={t("label")} className="mt-9 flex-none lg:sticky lg:top-6 lg:w-[280px]">
      <div className="border-b border-ink pb-2 font-semibold">{t("title")}</div>
      {waiting ? (
        <p className="m-0 mt-3 text-13 text-ink-muted">{t("waiting")}</p>
      ) : estimate.isError && !data ? (
        <p className="m-0 mt-3 text-13 text-ink-muted">{t("error")}</p>
      ) : (
        <>
          <dl className="m-0" aria-busy={estimate.isFetching}>
            {rows.map((row) => (
              <div key={row.label} className="flex items-baseline gap-2.5 border-b border-line py-3">
                <dt className="flex-1 text-ink-muted">{row.label}</dt>
                <dd className="m-0 flex items-baseline gap-1.5">
                  <span className="text-26 tabular-nums">{row.value}</span>
                  <span className="text-ink-muted">{row.unit}</span>
                </dd>
              </div>
            ))}
          </dl>
          {data ? (
            <p className="m-0 mt-3 text-13 text-ink-muted">
              {t("note", { followUps: data.follow_ups, seconds: data.turn_seconds })}
            </p>
          ) : null}
        </>
      )}
    </aside>
  );
}
