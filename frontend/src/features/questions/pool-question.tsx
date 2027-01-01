"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Field } from "@/components/form-field";
import type { PoolQuestion } from "@/lib/api/types";
import { cn } from "@/lib/utils";

/*
 * One question in a student's pool on Question review (L9, M8): the select
 * box, the text (which opens it), the cited lines, the difficulty and the
 * validator's mark. Open, it shows the validator's result, the expected
 * points and Edit, Regenerate and Drop. A question written by hand (S8) says
 * so and can't be regenerated. A question a student has seen in a
 * viva is locked; a question that failed the validator cannot be selected.
 * Once the student's viva is open (`frozen`) the selection is fixed: no
 * select box, and a selected question can't be dropped or replaced, only
 * reworded (M8).
 */

const TEXT_MAX = 500;

export function PoolQuestionRow({
  question,
  open,
  busy,
  frozen,
  studentName,
  onOpen,
  onSelect,
  onSave,
  onRegenerate,
  onDrop,
}: {
  question: PoolQuestion;
  open: boolean;
  /** A change to this question is being saved. */
  busy: boolean;
  /** The student's viva is open: the selection can't change. */
  frozen: boolean;
  studentName: string;
  onOpen: () => void;
  onSelect: (selected: boolean) => void;
  /** Resolves when saved; rejects to keep the editor open. */
  onSave: (text: string) => Promise<void>;
  onRegenerate: () => void;
  onDrop: () => void;
}) {
  const t = useTranslations("questions.question");
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(question.text);
  const [error, setError] = useState<string | null>(null);
  const failed = !question.validator.passed;
  const byHand = question.source === "manual";
  // A selected question of an open viva stays in it: it can be reworded, not dropped or replaced.
  const fixedInViva = frozen && question.selected;
  const ref = `${question.file_path.slice(question.file_path.lastIndexOf("/") + 1)} ${question.start_line}${
    question.end_line !== question.start_line ? `–${question.end_line}` : ""
  }`;

  async function save(event: React.FormEvent) {
    event.preventDefault();
    const text = draft.trim();
    if (!text) return setError(t("textRequired"));
    if (text.length > TEXT_MAX) return setError(t("tooLong", { max: TEXT_MAX }));
    setError(null);
    try {
      await onSave(text);
      setEditing(false);
    } catch {
      // The page shows what went wrong; the editor stays open with the draft.
    }
  }

  return (
    <div role="listitem" className={cn("border-b border-line", open && "bg-surface shadow-selected")}>
      <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-x-3 gap-y-1 px-3 py-2.5 md:grid-cols-[auto_minmax(0,1fr)_auto_auto_auto]">
        <input
          type="checkbox"
          aria-label={t("select", { text: question.text })}
          checked={question.selected}
          disabled={busy || (failed && !question.selected) || question.locked || frozen}
          onChange={(event) => onSelect(event.target.checked)}
          className="m-0 mt-1 size-4 accent-ink disabled:cursor-not-allowed"
        />
        <button
          type="button"
          aria-expanded={open}
          onClick={onOpen}
          className={cn("cursor-pointer border-0 bg-transparent p-0 text-left text-ink", open && "font-semibold")}
        >
          {question.text}
        </button>
        <span className="font-mono text-12 whitespace-nowrap text-ink-muted max-md:col-start-2">{ref}</span>
        <span className="flex flex-col text-13 text-ink-muted max-md:col-start-2">
          <span>{t(`difficulty.${question.difficulty}`)}</span>
          {byHand ? <span>{t("byHand")}</span> : null}
        </span>
        <span
          role="img"
          aria-label={failed ? t("validatorFailed") : t("validatorPassed")}
          className={cn("w-4 text-center", failed ? "text-danger" : "text-ink-soft")}
        >
          {failed ? "✕" : "✓"}
        </span>
      </div>

      {open ? (
        <div className="flex flex-col gap-2.5 px-3 pb-3.5 pl-10">
          <span className={cn("text-13", failed ? "text-danger" : "text-ink-soft")}>
            {failed ? (question.validator.message ?? t("failedDefault")) : t("passed", { name: studentName })}
          </span>
          {editing ? (
            <form noValidate onSubmit={(event) => void save(event)} className="flex flex-col gap-2.5">
              <Field id={`edit-${question.id}`} label={t("editLabel")} help={t("editHelp")} error={error ?? undefined}>
                <Textarea rows={3} value={draft} onChange={(event) => setDraft(event.target.value)} autoFocus />
              </Field>
              <div className="flex gap-3">
                <Button type="submit" size="md" disabled={busy}>
                  {busy ? t("saving") : t("save")}
                </Button>
                <Button
                  variant="secondary"
                  size="md"
                  disabled={busy}
                  onClick={() => {
                    setEditing(false);
                    setDraft(question.text);
                    setError(null);
                  }}
                >
                  {t("cancel")}
                </Button>
              </div>
            </form>
          ) : (
            <>
              <span className="text-13 font-semibold">{t("expected")}</span>
              <ul className="m-0 flex list-disc flex-col gap-1 pl-4.5 text-ink-soft">
                {question.expected_points.map((point) => (
                  <li key={point}>{point}</li>
                ))}
              </ul>
              {question.locked ? (
                <span className="text-13 text-ink-muted">{t("locked")}</span>
              ) : (
                <div className="flex flex-wrap gap-4">
                  <Button variant="link" disabled={busy} onClick={() => setEditing(true)}>
                    {t("edit")}
                  </Button>
                  {byHand ? null : (
                    <Button variant="link" disabled={busy || fixedInViva} onClick={onRegenerate}>
                      {busy ? t("working") : t("regenerate")}
                    </Button>
                  )}
                  <Button variant="link" disabled={busy || fixedInViva} onClick={onDrop}>
                    {t("drop")}
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
