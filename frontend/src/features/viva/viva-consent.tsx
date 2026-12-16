"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/checkbox";
import { Notice } from "@/components/notice";
import { StepContent, VivaShell } from "@/components/student-shell";
import { BackHome, VivaStepFrame } from "@/features/viva/viva-step-frame";
import { ApiError } from "@/lib/api/client";
import type { StudentViva } from "@/lib/api/types";
import { useDeclineConsent, useGiveConsent } from "@/lib/api/vivas";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDate, formatDateTime } from "@/lib/time";

/*
 * ST2 · Viva consent, /viva/[vivaId]/consent (design section 13, M9).
 *
 * A plain-language page before every viva attempt: what is recorded, which
 * AI services process it, who reviews it, when it is deleted, and what
 * happens without consent, with a link to the full privacy notice.
 * - Continue (enabled once the box is ticked) records consent to this
 *   version of the text, then the mic check (ST3) follows.
 * - I do not consent tells the lecturer, who arranges an in-person viva.
 *   The student can still consent later while the window is open.
 *
 * Nothing has started yet, so leaving this page does not ask first.
 */
export function VivaConsent({ vivaId }: { vivaId: string }) {
  const t = useTranslations("vivaConsent");
  return (
    <VivaShell status={t("status")} warnOnLeave={false}>
      <VivaStepFrame vivaId={vivaId} step="consent">
        {(viva) => <Consent key={viva.id} viva={viva} />}
      </VivaStepFrame>
    </VivaShell>
  );
}

type Outcome = { message: string; requestId?: string | null };

function Consent({ viva }: { viva: StudentViva }) {
  const t = useTranslations("vivaConsent");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const give = useGiveConsent(viva.id);
  const decline = useDeclineConsent(viva.id);
  const [agreed, setAgreed] = useState(false);
  const [declined, setDeclined] = useState(false);
  const [error, setError] = useState<Outcome | null>(null);
  const busy = give.isPending || decline.isPending;

  function failed(caught: unknown) {
    if (caught instanceof ApiError && caught.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname));
      return;
    }
    const apiError = caught instanceof ApiError ? caught : null;
    setError({
      message:
        apiError?.code === "network_error"
          ? tErrors("network_error")
          : apiError?.hasServerMessage
            ? apiError.message
            : tErrors("internal_error"),
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
    });
  }

  if (declined) {
    return (
      <StepContent>
        <h1 className="type-page-title">{t("declined.title")}</h1>
        <p role="status" className="m-0 mt-3 max-w-prose text-ink-soft">
          {t("declined.body", { title: viva.assignment.title, date: formatDateTime(viva.closes_at, { withYear: true }) })}
        </p>
        <div className="mt-6">
          <BackHome />
        </div>
      </StepContent>
    );
  }

  const reviewers = new Intl.ListFormat("en", { type: "conjunction" }).format([
    ...viva.reviewers.lecturers,
    ...(viva.reviewers.tutors ? [t("rows.tutors", { code: viva.course.code })] : []),
  ]);
  const rows = [
    { term: t("rows.recordedTerm"), detail: t("rows.recorded") },
    { term: t("rows.processedTerm"), detail: t(viva.vertex_ai ? "rows.processedVertex" : "rows.processed") },
    { term: t("rows.reviewedTerm"), detail: t("rows.reviewed", { reviewers }) },
    { term: t("rows.deletedTerm"), detail: t("rows.deleted", { date: formatDate(viva.course.retention_until) }) },
    { term: t("rows.declineTerm"), detail: t("rows.decline") },
  ];

  return (
    <StepContent>
      <span className="text-ink-muted">{t("eyebrow", { title: viva.assignment.title })}</span>
      <h1 className="mt-1.5 type-page-title">{t("title")}</h1>
      {viva.state === "declined" ? (
        <Notice lead={t("declinedEarlierLead")} className="mt-5">
          {t("declinedEarlier", { date: formatDateTime(viva.closes_at, { withYear: true }) })}
        </Notice>
      ) : null}
      <dl className="m-0 mt-6 border-t border-ink">
        {rows.map((row) => (
          <div
            key={row.term}
            className="grid grid-cols-1 gap-x-6 gap-y-1 border-b border-line py-3.5 md:grid-cols-[200px_minmax(0,1fr)]"
          >
            <dt className="font-semibold">{row.term}</dt>
            <dd className="m-0 text-ink-soft">{row.detail}</dd>
          </div>
        ))}
      </dl>
      <p className="m-0 mt-3.5">
        <a href="/privacy" target="_blank" rel="noopener">
          {t("privacy")}
        </a>
      </p>

      <form
        noValidate
        aria-busy={busy}
        className="mt-7 flex flex-col gap-4.5 border-t border-ink pt-4.5"
        onSubmit={(event) => {
          event.preventDefault();
          if (!agreed) return;
          setError(null);
          // On success the viva moves to the mic check, and the frame takes the student there.
          // GET /vivas/{id} always sends the current version; without one the server answers
          // conflict ("the consent text has changed"), which the page shows.
          give.mutate({ consent_version: viva.consent.version ?? "" }, { onError: failed });
        }}
      >
        {error ? (
          <Notice tone="error">
            {error.message}
            {error.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: error.requestId })}</span> : null}
          </Notice>
        ) : null}
        <CheckboxField
          label={t("agree")}
          labelClassName="font-semibold"
          checked={agreed}
          onChange={(event) => setAgreed(event.target.checked)}
        />
        <div className="flex flex-wrap items-center gap-6">
          <Button type="submit" disabled={!agreed || busy}>
            {give.isPending ? t("saving") : t("continue")}
          </Button>
          <Button
            variant="link"
            disabled={busy}
            onClick={() => {
              setError(null);
              decline.mutate(undefined, { onSuccess: () => setDeclined(true), onError: failed });
            }}
          >
            {decline.isPending ? t("declining") : t("decline")}
          </Button>
        </div>
      </form>
    </StepContent>
  );
}
