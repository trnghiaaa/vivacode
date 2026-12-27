"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioItem } from "@/components/ui/radio-group";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { ApiError } from "@/lib/api/client";
import type { ResetRequest, ResetResult, VivaRow } from "@/lib/api/types";
import { useResetViva } from "@/lib/api/vivas-review";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDateTime, vietnamInputToUtc } from "@/lib/time";

/*
 * Reset a viva (M20), inside an inline panel on the Vivas list (L10) and the
 * review page (L11): a reason type, a required note and an optional closing
 * date. The attempt closes and a new one starts with questions the student has
 * not seen; earlier attempts stay readable on the review page.
 *
 * The date is not filled in with the default: one sent that way could pass
 * before the new attempt opens, while an empty one gives 48 hours from then.
 */
const NOTE_MAX = 500;

export function ResetVivaForm({
  assignmentId,
  row,
  onDone,
}: {
  assignmentId: string;
  row: Pick<VivaRow, "id" | "student" | "paused" | "attempt">;
  onDone: (result: ResetResult) => void;
}) {
  const t = useTranslations("vivas.reset");
  const tErrors = useTranslations("apiErrors");
  const reset = useResetViva(assignmentId);
  const [type, setType] = useState<ResetRequest["type"]>(row.paused ? "technical" : "second_chance");
  const [note, setNote] = useState("");
  const [noteError, setNoteError] = useState<string | null>(null);
  const [closes, setCloses] = useState("");
  const [closesError, setClosesError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const noteInput = useRef<HTMLInputElement>(null);
  const closesInput = useRef<HTMLInputElement>(null);

  // The panel opens on a click: start on the note.
  useEffect(() => noteInput.current?.focus(), []);

  function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    const text = note.trim();
    const badNote = !text || text.length > NOTE_MAX;
    // A half-filled date reads as empty: only the browser knows that something was typed.
    const badDate = closesInput.current?.validity.badInput === true || (closes !== "" && vietnamInputToUtc(closes) === null);
    setNoteError(badNote ? (text ? t("noteTooLong", { max: NOTE_MAX }) : t("noteRequired")) : null);
    setClosesError(badDate ? t("closesIncomplete") : null);
    if (badNote || badDate) {
      (badNote ? noteInput : closesInput).current?.focus();
      return;
    }
    const closesAt = vietnamInputToUtc(closes);
    reset.mutate(
      { vivaId: row.id!, body: { type, note: text, ...(closesAt ? { closes_at: closesAt } : {}) } },
      {
        onSuccess: onDone,
        onError: (caught) => {
          if (caught instanceof ApiError && caught.code === "unauthenticated") {
            window.location.assign(signInPathFor(window.location.pathname));
            return;
          }
          if (caught instanceof ApiError && (caught.fields.note || caught.fields.closes_at)) {
            setNoteError(caught.fields.note ?? null);
            setClosesError(caught.fields.closes_at ?? null);
            (caught.fields.note ? noteInput : closesInput).current?.focus();
            return;
          }
          const apiError = caught instanceof ApiError ? caught : null;
          setError(
            apiError?.code === "network_error"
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
    <form noValidate onSubmit={submit} aria-busy={reset.isPending} className="mt-3 flex flex-col gap-4">
      <p className="m-0 max-w-prose text-ink-soft">{t("body", { name: row.student.name })}</p>
      {error ? <Notice tone="error">{error}</Notice> : null}
      <RadioGroup legend={t("reason")} direction="row">
        <RadioItem name="reset-type" label={t("technical")} checked={type === "technical"} onChange={() => setType("technical")} />
        <RadioItem
          name="reset-type"
          label={t("secondChance")}
          checked={type === "second_chance"}
          onChange={() => setType("second_chance")}
        />
      </RadioGroup>
      <Field id="reset-note" label={t("note")} help={t("noteHelp")} error={noteError ?? undefined} className="max-w-prose">
        <Input
          ref={noteInput}
          autoComplete="off"
          value={note}
          onChange={(event) => {
            setNote(event.target.value);
            setNoteError(null);
          }}
        />
      </Field>
      <Field
        id="reset-closes"
        label={t("closes")}
        help={row.attempt > 1 ? `${t("closesHelp")} ${t("closesKept")}` : t("closesHelp")}
        error={closesError ?? undefined}
        className="max-w-prose"
      >
        <Input
          ref={closesInput}
          type="datetime-local"
          value={closes}
          onChange={(event) => {
            setCloses(event.target.value);
            setClosesError(null);
          }}
        />
      </Field>
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={reset.isPending}>
          {reset.isPending ? t("saving") : t("submit")}
        </Button>
        {row.paused ? <span className="text-ink-muted">{t("orContinue")}</span> : null}
      </div>
    </form>
  );
}

/** What happened after a reset, on L10 and L11: open until a date, or waiting for questions and a lecturer. */
export function ResetDone({
  assignmentId,
  student,
  result,
}: {
  assignmentId: string;
  student: VivaRow["student"];
  result: ResetResult;
}) {
  const t = useTranslations("vivas.done");
  if (!result.needs_questions) {
    return t("reset", { name: student.name, date: formatDateTime(result.closes_at) });
  }
  return t.rich("resetNeedsQuestions", {
    name: student.name,
    questions: (chunks) => (
      <Link href={`/assignments/${assignmentId}/questions?student=${encodeURIComponent(student.id)}`}>{chunks}</Link>
    ),
    teams: (chunks) => <Link href={`/assignments/${assignmentId}`}>{chunks}</Link>,
  });
}
