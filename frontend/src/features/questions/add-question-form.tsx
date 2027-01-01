"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { CodeViewer } from "@/components/code-viewer";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { ErrorState, LoadingState, SkeletonLines } from "@/components/page-states";
import { initialOf } from "@/features/teams/authorship-map";
import { useAuthorship, useFileAuthorship } from "@/lib/api/authorship";
import { ApiError } from "@/lib/api/client";
import { useAddQuestion } from "@/lib/api/questions";
import { useTeam } from "@/lib/api/teams";
import type {
  AuthorshipOverview,
  FileAuthorship,
  NewQuestion,
  OwnershipPart,
  PoolQuestion,
  QuestionType,
} from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { useHighlightedCode } from "@/lib/code/use-highlighted-code";

/*
 * Add a question by hand (S8), on Question review (L9): the code it is about
 * (a file, then a function or the lines), the question, its type and
 * difficulty, and 2 to 4 expected points. The chosen file shows beside the
 * form with who wrote each line, and the chosen lines marked.
 *
 * The server checks it with the same validator as an AI question (M7) and
 * saves nothing when it fails: what failed shows on its field, and everything
 * typed stays. The code itself is never sent, only its lines.
 */

const TYPES: readonly QuestionType[] = ["explain", "why", "what_if", "trace"];
const DIFFICULTIES: readonly NewQuestion["difficulty"][] = ["easy", "medium", "hard"];
const TEXT_MIN = 10;
/** The longest a question and an expected point can be. */
const TEXT_MAX = 500;
/** A question has 2 to 4 expected points: the first 2 are required. */
const POINTS = [0, 1, 2, 3] as const;
const POINTS_REQUIRED = 2;
/** In the order they show, so the first one with an error gets the focus. */
const FIELDS = ["file_path", "start_line", "end_line", "text", "type", "difficulty"] as const;
const LINE_ID = "new-question-L";

type Student = { id: string; name: string };
type Range = { start: number; end: number };
type FormError = { message: string; requestId?: string | null };

/** The chosen lines, once both are typed and in order. */
function rangeOf(start: string, end: string): Range | null {
  const range = { start: Number(start), end: Number(end) };
  return Number.isInteger(range.start) && Number.isInteger(range.end) && range.start >= 1 && range.end >= range.start
    ? range
    : null;
}

const percentOf = (shares: OwnershipPart[], studentId: string) =>
  Math.round(shares.find((s) => s.user_id === studentId)?.percent ?? 0);

export function AddQuestionForm({
  assignmentId,
  teamId,
  student,
  onAdded,
  onCancel,
}: {
  assignmentId: string;
  teamId: string;
  student: Student;
  onAdded: (question: PoolQuestion) => void;
  onCancel: () => void;
}) {
  const t = useTranslations("questions.add");
  const tErrors = useTranslations("apiErrors");
  const team = useTeam(teamId);
  const repositoryId = team.data?.repository?.id;
  const overview = useAuthorship(teamId, repositoryId);
  const heading = useRef<HTMLHeadingElement>(null);

  // The form takes the place of the pool: start at its heading, so it is read out and Tab goes to the first field.
  useEffect(() => heading.current?.focus(), []);

  let content: React.ReactNode;
  if (overview.data && repositoryId) {
    content = (
      <Fields
        assignmentId={assignmentId}
        teamId={teamId}
        repositoryId={repositoryId}
        overview={overview.data}
        student={student}
        onAdded={onAdded}
        onCancel={onCancel}
      />
    );
  } else if (team.isFetching || overview.isFetching) {
    content = (
      <LoadingState label={t("loading")}>
        <SkeletonLines lines={6} />
      </LoadingState>
    );
  } else {
    const error = team.error ?? overview.error;
    content = (
      <>
        <ErrorState title={t("loadError")} onRetry={() => void (repositoryId ? overview : team).refetch()}>
          {error?.code === "network_error"
            ? tErrors("network_error")
            : error?.code === "conflict" && error.hasServerMessage
              ? error.message
              : tErrors("internal_error")}
        </ErrorState>
        <Button variant="secondary" size="md" className="mt-4" onClick={onCancel}>
          {t("cancel")}
        </Button>
      </>
    );
  }

  return (
    <section aria-labelledby="add-question-title" className="mt-5 border-t border-ink pt-4">
      <h3 id="add-question-title" ref={heading} tabIndex={-1} className="m-0 text-16 font-semibold">
        {t("title", { name: student.name })}
      </h3>
      <p className="m-0 mt-1 max-w-measure text-ink-muted">{t("intro")}</p>
      {content}
    </section>
  );
}

function Fields({
  assignmentId,
  teamId,
  repositoryId,
  overview,
  student,
  onAdded,
  onCancel,
}: {
  assignmentId: string;
  teamId: string;
  repositoryId: string;
  overview: AuthorshipOverview;
  student: Student;
  onAdded: (question: PoolQuestion) => void;
  onCancel: () => void;
}) {
  const t = useTranslations("questions.add");
  const tTypes = useTranslations("questions.types");
  const tDifficulty = useTranslations("questions.question.difficulty");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const addQuestion = useAddQuestion(assignmentId, student.id);
  const [formError, setFormError] = useState<FormError | null>(null);

  const schema = useMemo(() => {
    const line = z.string().regex(/^\s*[1-9]\d*\s*$/, t("lineRequired"));
    return z
      .object({
        file_path: z.string().min(1, t("fileRequired")),
        start_line: line,
        end_line: line,
        text: z
          .string()
          .trim()
          .min(TEXT_MIN, t("textRequired", { min: TEXT_MIN }))
          .max(TEXT_MAX, t("tooLong", { max: TEXT_MAX })),
        type: z.enum(TYPES),
        difficulty: z.enum(DIFFICULTIES),
        points: z.array(z.string().trim().max(TEXT_MAX, t("tooLong", { max: TEXT_MAX }))),
      })
      .refine((values) => Number(values.end_line) >= Number(values.start_line), {
        message: t("lineOrder"),
        path: ["end_line"],
      })
      .refine((values) => values.points[0], { message: t("pointRequired"), path: ["points", 0] })
      .refine((values) => values.points[1], { message: t("pointRequired"), path: ["points", 1] });
  }, [t]);
  type Values = z.infer<typeof schema>;

  const {
    register,
    control,
    handleSubmit,
    setError,
    setFocus,
    setValue,
    clearErrors,
    formState: { errors },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      file_path: "",
      start_line: "",
      end_line: "",
      text: "",
      type: "explain",
      difficulty: "medium",
      points: POINTS.map(() => ""),
    },
  });
  const [path, startLine, endLine] = useWatch({ control, name: ["file_path", "start_line", "end_line"] });
  const range = rangeOf(startLine, endLine);
  const file = useFileAuthorship(teamId, repositoryId, path);

  // The student's own files first: most of the lines must be theirs.
  const files = overview.files.filter((f) => !f.skip_reason);
  const theirs = files.filter((f) => percentOf(f.shares, student.id) > 0);
  const others = files.filter((f) => !theirs.includes(f));
  const functions = file.data?.functions ?? [];
  const lineAuthors = file.data?.line_authors;

  function setLines(start: string, end: string) {
    setValue("start_line", start);
    setValue("end_line", end);
    clearErrors(["start_line", "end_line"]);
  }

  const busy = addQuestion.isPending;
  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    // Points left empty are not sent, so the server's third point can be the form's fourth.
    const filled = POINTS.filter((i) => values.points[i]);
    addQuestion.mutate(
      {
        text: values.text,
        type: values.type,
        difficulty: values.difficulty,
        file_path: values.file_path,
        start_line: Number(values.start_line),
        end_line: Number(values.end_line),
        expected_points: filled.map((i) => values.points[i]!),
      },
      {
        onSuccess: onAdded,
        onError: (error) => {
          if (!(error instanceof ApiError)) {
            setFormError({ message: tErrors("internal_error") });
            return;
          }
          switch (error.code) {
            case "validation_error": {
              const named = [
                ...FIELDS.map((name) => ({ name, message: error.fields[name] })),
                ...filled.map((i, sent) => ({
                  name: `points.${i}` as const,
                  message: error.fields[`expected_points.${sent}`],
                })),
              ].filter((field) => field.message);
              for (const { name, message } of named) setError(name, { message });
              if (named.length === 0) {
                setFormError({ message: error.hasServerMessage ? error.message : tErrors("internal_error") });
              } else {
                setFocus(named[0]!.name);
              }
              break;
            }
            case "unauthenticated":
              window.location.assign(signInPathFor(window.location.pathname + window.location.search));
              break;
            case "network_error":
              setFormError({ message: tErrors("network_error") });
              break;
            default:
              // For example a conflict: the student's viva has opened, or their questions are being generated.
              setFormError({
                message: error.hasServerMessage ? error.message : tErrors("internal_error"),
                requestId: error.code === "internal_error" ? error.requestId : null,
              });
          }
        },
      },
    );
  }, () => setFormError(null));

  const fileOption = (f: AuthorshipOverview["files"][number]) => {
    const percent = percentOf(f.shares, student.id);
    return (
      <NativeSelectOption key={f.path} value={f.path}>
        {percent > 0 ? t("fileOption", { path: f.path, name: student.name, percent }) : f.path}
      </NativeSelectOption>
    );
  };

  return (
    <div className="mt-4 grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,0.9fr)]">
      <form
        noValidate
        aria-labelledby="add-question-title"
        aria-busy={busy}
        onSubmit={onSubmit}
        className="flex min-w-0 flex-col gap-4.5"
      >
        <Field id="new-question-file" label={t("file")} error={errors.file_path?.message}>
          <NativeSelect {...register("file_path", { onChange: () => setLines("", "") })}>
            <NativeSelectOption value="">{t("filePlaceholder")}</NativeSelectOption>
            {theirs.length > 0 ? (
              <NativeSelectOptGroup label={t("theirFiles", { name: student.name })}>{theirs.map(fileOption)}</NativeSelectOptGroup>
            ) : null}
            {others.length > 0 ? (
              <NativeSelectOptGroup label={t("otherFiles")}>{others.map(fileOption)}</NativeSelectOptGroup>
            ) : null}
          </NativeSelect>
        </Field>

        {functions.length > 0 ? (
          <Field id="new-question-function" label={t("function")} help={t("functionHelp")}>
            {/* Not sent: it only fills in the lines, and shows the function whose lines are typed in. */}
            <NativeSelect
              value={functions.find((f) => f.start_line === range?.start && f.end_line === range.end)?.id ?? ""}
              onChange={(event) => {
                const chosen = functions.find((f) => f.id === event.target.value);
                setLines(String(chosen?.start_line ?? ""), String(chosen?.end_line ?? ""));
              }}
            >
              <NativeSelectOption value="">{t("functionPlaceholder")}</NativeSelectOption>
              {functions.map((f) => (
                <NativeSelectOption key={f.id} value={f.id}>
                  {t("functionOption", {
                    function: f.name,
                    start: f.start_line,
                    end: f.end_line,
                    name: student.name,
                    percent: percentOf(f.shares, student.id),
                  })}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
        ) : null}

        <div className="flex flex-col gap-1.5">
          <div className="grid grid-cols-2 gap-4">
            <Field id="new-question-start" label={t("startLine")} error={errors.start_line?.message}>
              <Input type="number" inputMode="numeric" min={1} {...register("start_line")} />
            </Field>
            <Field id="new-question-end" label={t("endLine")} error={errors.end_line?.message}>
              <Input type="number" inputMode="numeric" min={1} {...register("end_line")} />
            </Field>
          </div>
          <p role="status" className="type-meta m-0">
            {!lineAuthors
              ? null
              : range && range.end <= lineAuthors.length
                ? t("owned", {
                    name: student.name,
                    owned: lineAuthors.slice(range.start - 1, range.end).filter((id) => id === student.id).length,
                    count: range.end - range.start + 1,
                  })
                : t("lineCount", { count: lineAuthors.length })}
          </p>
        </div>

        <Field id="new-question-text" label={t("text")} help={t("textHelp")} error={errors.text?.message}>
          <Textarea rows={3} {...register("text")} />
        </Field>

        <div className="grid grid-cols-2 gap-4">
          <Field id="new-question-type" label={t("type")} error={errors.type?.message}>
            <NativeSelect {...register("type")}>
              {TYPES.map((type) => (
                <NativeSelectOption key={type} value={type}>
                  {tTypes(type)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <Field id="new-question-difficulty" label={t("difficulty")} error={errors.difficulty?.message}>
            <NativeSelect {...register("difficulty")}>
              {DIFFICULTIES.map((difficulty) => (
                <NativeSelectOption key={difficulty} value={difficulty}>
                  {tDifficulty(difficulty)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
        </div>

        <fieldset className="m-0 min-w-0 border-0 p-0" aria-describedby="new-question-points-help">
          <legend className="font-semibold">{t("points")}</legend>
          <p id="new-question-points-help" className="type-meta m-0 mt-1.5">
            {t("pointsHelp")}
          </p>
          <div className="mt-2.5 flex flex-col gap-3">
            {POINTS.map((i) => (
              <Field
                key={i}
                id={`new-question-point-${i + 1}`}
                label={t(i < POINTS_REQUIRED ? "point" : "pointOptional", { number: i + 1 })}
                error={errors.points?.[i]?.message}
              >
                <Input autoComplete="off" {...register(`points.${i}`)} />
              </Field>
            ))}
          </div>
        </fieldset>

        {/* Beside the button, not above the form, so it is in view when the button is pressed. */}
        {formError ? (
          <Notice tone="error">
            {formError.message}
            {formError.requestId ? (
              <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
            ) : null}
          </Notice>
        ) : null}
        <div className="flex flex-wrap gap-3">
          <Button type="submit" disabled={busy}>
            {busy ? t("submitting") : t("submit")}
          </Button>
          <Button variant="secondary" disabled={busy} onClick={onCancel}>
            {t("cancel")}
          </Button>
        </div>
      </form>

      <div className="min-w-0 lg:sticky lg:top-4 lg:self-start">
        {path === "" ? (
          <p className="m-0 bg-sunken px-3.5 py-3 text-ink-soft">{t("codeEmpty")}</p>
        ) : file.data ? (
          <ChosenCode file={file.data} members={overview.members} range={range} />
        ) : file.isFetching ? (
          <LoadingState label={t("loadingFile")} className="mt-0">
            <SkeletonLines lines={8} />
          </LoadingState>
        ) : (
          <ErrorState title={t("fileError")} onRetry={() => void file.refetch()}>
            {tErrors(file.error?.code === "network_error" ? "network_error" : "internal_error")}
          </ErrorState>
        )}
      </div>
    </div>
  );
}

/* The chosen file with who wrote each line; the chosen lines are marked and scrolled to. */
function ChosenCode({
  file,
  members,
  range,
}: {
  file: FileAuthorship;
  members: AuthorshipOverview["members"];
  range: Range | null;
}) {
  const t = useTranslations("questions.add");
  const highlighted = useHighlightedCode({ path: file.path, first_line: 1, text: file.code });
  const lines = useMemo(() => {
    const authors = new Map(members.map((m, index) => [m.id, { name: m.name, initial: initialOf(m.name), index }]));
    return highlighted.map((line, i) => ({ ...line, author: authors.get(file.line_authors[i] ?? "") }));
  }, [highlighted, file.line_authors, members]);

  const start = range?.start;
  useEffect(() => {
    const line = start ? document.getElementById(`${LINE_ID}${start}`) : null;
    const panel = line?.closest<HTMLElement>('[role="group"]');
    // Only the panel scrolls: scrollIntoView would also move the page away from the field being typed in.
    if (line && panel) panel.scrollTop += line.getBoundingClientRect().top - panel.getBoundingClientRect().top - 48;
  }, [start]);

  const slash = file.path.lastIndexOf("/");
  return (
    <CodeViewer
      fileName={file.path.slice(slash + 1)}
      directory={slash > 0 ? file.path.slice(0, slash) : undefined}
      lines={lines}
      highlight={range ? [range] : undefined}
      label={
        range
          ? range.start === range.end
            ? t("chosenOne", { line: range.start })
            : t("chosen", { start: range.start, end: range.end })
          : undefined
      }
      ariaLabel={t("codeLabel")}
      lineIdPrefix={LINE_ID}
      className="max-h-[640px]"
    />
  );
}
