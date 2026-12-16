"use client";

import { useEffect, useRef, useState } from "react";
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

/*
 * Reset a viva (M20), inside an inline panel on the Vivas list (L10) and the
 * review page (L11): a reason type and a required note. The attempt closes
 * and a new one opens with questions the student has not seen; the first
 * attempt stays readable on the review page.
 */
const NOTE_MAX = 500;

export function ResetVivaForm({
  assignmentId,
  row,
  onDone,
}: {
  assignmentId: string;
  row: Pick<VivaRow, "id" | "student" | "paused">;
  onDone: (result: ResetResult) => void;
}) {
  const t = useTranslations("vivas.reset");
  const tErrors = useTranslations("apiErrors");
  const reset = useResetViva(assignmentId);
  const [type, setType] = useState<ResetRequest["type"]>(row.paused ? "technical" : "second_chance");
  const [note, setNote] = useState("");
  const [noteError, setNoteError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const noteInput = useRef<HTMLInputElement>(null);

  // The panel opens on a click: start on the note.
  useEffect(() => noteInput.current?.focus(), []);

  function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    const text = note.trim();
    if (!text || text.length > NOTE_MAX) {
      setNoteError(text ? t("noteTooLong", { max: NOTE_MAX }) : t("noteRequired"));
      noteInput.current?.focus();
      return;
    }
    reset.mutate(
      { vivaId: row.id!, body: { type, note: text } },
      {
        onSuccess: onDone,
        onError: (caught) => {
          if (caught instanceof ApiError && caught.code === "unauthenticated") {
            window.location.assign(signInPathFor(window.location.pathname));
            return;
          }
          if (caught instanceof ApiError && caught.fields.note) {
            setNoteError(caught.fields.note);
            noteInput.current?.focus();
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
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={reset.isPending}>
          {reset.isPending ? t("saving") : t("submit")}
        </Button>
        {row.paused ? <span className="text-ink-muted">{t("orContinue")}</span> : null}
      </div>
    </form>
  );
}
