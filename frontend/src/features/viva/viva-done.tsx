"use client";

import { useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { StatRow } from "@/components/stat-row";
import { StepContent, VivaShell } from "@/components/student-shell";
import { VivaStepFrame } from "@/features/viva/viva-step-frame";
import { ApiError } from "@/lib/api/client";
import type { StudentViva, VivaSurvey } from "@/lib/api/types";
import { useSendSurvey } from "@/lib/api/vivas";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDate, formatTime } from "@/lib/time";
import { cn } from "@/lib/utils";

/*
 * ST5 · Viva submitted, /viva/[vivaId]/done (design section 13).
 *
 * - The confirmation: when it was submitted, how many answers, and that the
 *   lecturer reviews it next. Never scores or flags.
 * - The optional fairness survey (objective O7): five statements on a 1 to 5
 *   scale and a comment, sent once. Once sent, a thank-you takes its place.
 * - Back to your vivas.
 *
 * The viva is over, so leaving does not ask first.
 */
export function VivaDone({ vivaId }: { vivaId: string }) {
  const t = useTranslations("vivaDone");
  return (
    <VivaShell status={t("status")} warnOnLeave={false}>
      <VivaStepFrame vivaId={vivaId} step="done">
        {(viva) => <Done key={viva.id} viva={viva} />}
      </VivaStepFrame>
    </VivaShell>
  );
}

const STATEMENTS = ["own_code", "enough_time", "clear_aloud", "transcript", "fair"] as const;
type Statement = (typeof STATEMENTS)[number];
/** Where each statement's rating goes in SurveyResponse.answers (design section 11: q1 to q5, in this order). */
const ANSWER_KEY = {
  own_code: "q1",
  enough_time: "q2",
  clear_aloud: "q3",
  transcript: "q4",
  fair: "q5",
} as const satisfies Record<Statement, keyof VivaSurvey["answers"]>;
/** The longest comment the server takes. */
const COMMENT_MAX = 1000;

function Done({ viva }: { viva: StudentViva }) {
  const t = useTranslations("vivaDone");
  const submitted = viva.submitted;
  const reviewed = viva.state === "reviewed";

  return (
    <StepContent>
      <span className="text-ink-muted">{t("eyebrow", { title: viva.assignment.title })}</span>
      <h1 className="mt-1.5 type-state-title">{t("title")}</h1>
      <StatRow
        className="mt-5.5"
        stats={[
          ...(submitted
            ? [
                { label: t("stats.submitted"), value: formatTime(submitted.at), unit: formatDate(submitted.at) },
                {
                  label: t("stats.answers"),
                  value: submitted.questions + submitted.follow_ups,
                  unit: t("stats.answersDetail", { questions: submitted.questions, followUps: submitted.follow_ups }),
                },
              ]
            : []),
          {
            label: t("stats.next"),
            value: reviewed ? t("stats.reviewed") : t("stats.review"),
            unit: t("stats.byLecturer"),
          },
        ]}
      />
      <p className="m-0 mt-4 max-w-prose text-ink-soft">{reviewed ? t("reviewedBody") : t("body")}</p>

      {viva.survey_sent ? (
        <p role="status" className="m-0 mt-10 border-t border-ink pt-3.5 text-ink-soft">
          {t("survey.thanks")}
        </p>
      ) : (
        <Survey viva={viva} />
      )}

      {viva.survey_sent ? (
        <p className="m-0 mt-6">
          <Link href="/home">{t("backHome")}</Link>
        </p>
      ) : null}
    </StepContent>
  );
}

/* The fairness survey: optional; sent once with whatever is answered. */
function Survey({ viva }: { viva: StudentViva }) {
  const t = useTranslations("vivaDone.survey");
  const tDone = useTranslations("vivaDone");
  const tErrors = useTranslations("apiErrors");
  const send = useSendSurvey(viva.id);
  const [ratings, setRatings] = useState<Partial<Record<Statement, number>>>({});
  const [comment, setComment] = useState("");
  const [error, setError] = useState<string | null>(null);
  const answered = Object.keys(ratings).length > 0 || comment.trim() !== "";

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!answered) return;
    setError(null);
    // A statement left unrated is left out.
    const answers: VivaSurvey["answers"] = {};
    for (const key of STATEMENTS) if (ratings[key] !== undefined) answers[ANSWER_KEY[key]] = ratings[key];
    const body: VivaSurvey = { answers, comment: comment.trim() || null };
    send.mutate(body, {
      onError: (caught) => {
        if (caught instanceof ApiError && caught.code === "unauthenticated") {
          window.location.assign(signInPathFor(window.location.pathname));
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
    });
  }

  return (
    <section aria-labelledby="survey-title" className="mt-10">
      <div className="flex flex-wrap items-baseline gap-x-3.5 gap-y-1 border-b border-ink pb-2">
        <h2 id="survey-title" className="m-0 text-18 font-semibold">
          {t("title")}
        </h2>
        <span className="text-ink-muted">{t("scale")}</span>
      </div>
      <form noValidate onSubmit={submit} aria-busy={send.isPending}>
        {STATEMENTS.map((key) => (
          <fieldset
            key={key}
            className="m-0 grid grid-cols-1 items-center gap-x-5 gap-y-2 border-0 border-b border-line px-0 py-3 sm:grid-cols-[minmax(0,1fr)_auto]"
          >
            <legend className="sr-only">{t(`statements.${key}`)}</legend>
            <span aria-hidden="true">{t(`statements.${key}`)}</span>
            <div className="flex gap-1.5">
              {[1, 2, 3, 4, 5].map((n) => (
                <label
                  key={n}
                  className={cn(
                    "flex h-control-md w-11 items-center justify-center gap-1 rounded-control border border-line-strong bg-surface",
                    ratings[key] === n && "border-ink font-semibold",
                  )}
                >
                  <input
                    type="radio"
                    name={key}
                    value={n}
                    checked={ratings[key] === n}
                    onChange={() => setRatings((r) => ({ ...r, [key]: n }))}
                    className="m-0 size-3.5 accent-ink"
                  />
                  {n}
                </label>
              ))}
            </div>
          </fieldset>
        ))}
        <Field id="survey-comment" label={t("comment")} className="mt-4">
          <Textarea rows={3} maxLength={COMMENT_MAX} value={comment} onChange={(event) => setComment(event.target.value)} />
        </Field>
        {error ? (
          <Notice tone="error" className="mt-4">
            {error}
          </Notice>
        ) : null}
        <div className="mt-4.5 flex flex-wrap items-center gap-5">
          <Button type="submit" disabled={!answered || send.isPending}>
            {send.isPending ? t("sending") : t("send")}
          </Button>
          <Link href="/home">{tDone("backHome")}</Link>
        </div>
      </form>
    </section>
  );
}
