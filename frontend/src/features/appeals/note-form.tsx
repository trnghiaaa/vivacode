"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { ApiError } from "@/lib/api/client";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * The one note of an appeal (S19): the student's on Student home (ST1), the
 * reply on Viva review (L11). Each can be sent once, so what was typed is never
 * lost: it stays after an error, and once someone else got there first
 * (`closed`) it is still there to copy, but can no longer be sent.
 */
export const NOTE_MAX = 1000;

type Failure = { message: string; requestId?: string | null; signIn?: boolean };

/** Characters as the server counts them: an emoji is one, not two. */
const count = (text: string) => [...text].length;

export function NoteForm({
  id,
  field,
  label,
  help,
  min = 1,
  tooShort,
  submitLabel,
  closed = false,
  closedNote,
  autoFocus = false,
  onSend,
  onCancel,
}: {
  id: string;
  /** The body field the server names in a validation error. */
  field: string;
  label: string;
  help: string;
  min?: number;
  tooShort: string;
  submitLabel: string;
  closed?: boolean;
  closedNote: string;
  autoFocus?: boolean;
  onSend: (text: string) => Promise<unknown>;
  onCancel?: () => void;
}) {
  const t = useTranslations("noteForm");
  const tCommon = useTranslations("common");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [sending, setSending] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (autoFocus) input.current?.focus();
  }, [autoFocus]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (sending) return;
    setFailure(null);
    const note = text.trim();
    const length = count(note);
    if (length < min || length > NOTE_MAX) {
      setError(length < min ? tooShort : t("tooLong", { max: NOTE_MAX, count: length }));
      input.current?.focus();
      return;
    }
    setSending(true);
    try {
      await onSend(note);
      setText("");
    } catch (caught) {
      const apiError = caught instanceof ApiError ? caught : null;
      const wrong = apiError?.fields[field];
      if (wrong) {
        setError(wrong);
        input.current?.focus();
      } else if (apiError?.code === "unauthenticated") {
        // Going to Sign in at once would lose the note.
        setFailure({ message: t("signedOut"), signIn: true });
      } else {
        setFailure({
          message:
            apiError?.code === "network_error"
              ? tErrors("network_error")
              : apiError?.hasServerMessage
                ? apiError.message
                : tErrors("internal_error"),
          requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
        });
      }
    } finally {
      setSending(false);
    }
  }

  const over = closed && !sending;
  // Someone else was first and there is nothing typed to keep.
  if (over && text.trim() === "") return null;

  return (
    <form noValidate onSubmit={submit} aria-busy={sending} aria-label={label} className="mt-3 flex max-w-prose flex-col gap-3">
      <Field id={id} label={label} help={over ? closedNote : help} error={error ?? undefined}>
        <Textarea
          ref={input}
          rows={4}
          value={text}
          readOnly={over || sending}
          // Keeps the field clear of the decision bar fixed at the bottom of L11.
          className="scroll-mb-40"
          onChange={(event) => {
            setText(event.target.value);
            setError(null);
          }}
        />
      </Field>
      {failure ? (
        <Notice tone="error">
          {failure.message}
          {failure.signIn ? (
            <>
              {" "}
              {/* A full page load, as the session has ended. */}
              <a href={signInPathFor(window.location.pathname)} className="underline">
                {t("signIn")}
              </a>
            </>
          ) : null}
          {failure.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: failure.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}
      <div className="flex flex-wrap items-center gap-4">
        {over ? null : (
          <Button type="submit" aria-disabled={sending} className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50">
            {sending ? t("sending") : submitLabel}
          </Button>
        )}
        {over ? (
          <Button
            variant="secondary"
            onClick={() => {
              setText("");
              setFailure(null);
              onCancel?.();
            }}
          >
            {t("discard")}
          </Button>
        ) : onCancel ? (
          <Button variant="secondary" disabled={sending} onClick={onCancel}>
            {tCommon("cancel")}
          </Button>
        ) : null}
      </div>
    </form>
  );
}

/** A note as it was written: plain text with its line breaks. */
export function NoteText({ children }: { children: string }) {
  return <p className="m-0 max-w-prose border-l-2 border-line-strong pl-3.5 break-words whitespace-pre-wrap">{children}</p>;
}
