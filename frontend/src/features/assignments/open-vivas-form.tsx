"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/checkbox";
import { Notice } from "@/components/notice";
import { useOpenVivas } from "@/lib/api/assignments";
import { ApiError } from "@/lib/api/client";
import type { AssignmentDetail } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDateTime } from "@/lib/time";

/*
 * Open vivas, inside the inline panel on Assignment overview (L5).
 * Lecturers only (M1).
 *
 * A viva can open only for a student whose questions are approved (M8), so
 * the panel lists those students, all chosen to start with, and says how
 * many others are not ready yet. Opening emails the chosen students
 * ("Vivas are open"); they can start inside the viva window.
 */
export function OpenVivasForm({
  assignment,
  onOpened,
}: {
  assignment: AssignmentDetail;
  onOpened: (count: number) => void;
}) {
  const t = useTranslations("assignment.openForm");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const openVivas = useOpenVivas(assignment.id);
  const [error, setError] = useState<{ message: string; requestId?: string | null } | null>(null);

  const waiting = assignment.students.filter((s) => !s.viva_open);
  const ready = waiting.filter((s) => s.questions_approved);
  // The list has every student in the course; one in no team of this assignment has no questions to approve.
  const noTeam = waiting.filter((s) => !s.questions_approved && !s.team).length;
  const notReady = waiting.length - ready.length - noTeam;
  const alreadyOpen = assignment.students.length - waiting.length;

  const [chosen, setChosen] = useState<Set<string>>(() => new Set(ready.map((s) => s.id)));
  const firstBox = useRef<HTMLInputElement>(null);

  // The panel opens on a click: start on the first student.
  useEffect(() => firstBox.current?.focus(), []);

  const busy = openVivas.isPending;

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (chosen.size === 0) return;
    setError(null);
    // Only students still listed as ready are sent, in their list order.
    const studentIds = ready.filter((s) => chosen.has(s.id)).map((s) => s.id);
    openVivas.mutate(
      { student_ids: studentIds },
      {
        onSuccess: (result) => onOpened(result.opened),
        onError: (caught) => {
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
        },
      },
    );
  }

  const others = (
    <>
      {notReady > 0 ? <p className="m-0 text-ink-soft">{t("notReady", { count: notReady })}</p> : null}
      {noTeam > 0 ? <p className="m-0 text-ink-soft">{t("noTeam", { count: noTeam })}</p> : null}
      {alreadyOpen > 0 ? <p className="m-0 text-ink-soft">{t("alreadyOpen", { count: alreadyOpen })}</p> : null}
    </>
  );

  if (ready.length === 0) {
    return (
      <div className="mt-4 flex flex-col gap-2.5">
        <p className="m-0 max-w-measure">{t("noneReady")}</p>
        {others}
      </div>
    );
  }

  return (
    <form noValidate onSubmit={submit} aria-busy={busy} className="mt-4 flex flex-col gap-4">
      {error ? (
        <Notice tone="error">
          {error.message}
          {error.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: error.requestId })}</span> : null}
        </Notice>
      ) : null}
      <fieldset className="m-0 border-0 p-0">
        <legend className="mb-2 font-semibold">{t("ready")}</legend>
        <div className="grid grid-cols-1 gap-x-6 gap-y-2.5 sm:grid-cols-2 lg:grid-cols-3">
          {ready.map((student, i) => (
            <CheckboxField
              key={student.id}
              ref={i === 0 ? firstBox : undefined}
              label={student.team ? `${student.name} · ${student.team}` : student.name}
              checked={chosen.has(student.id)}
              onChange={(event) =>
                setChosen((current) => {
                  const next = new Set(current);
                  if (event.target.checked) next.add(student.id);
                  else next.delete(student.id);
                  return next;
                })
              }
            />
          ))}
        </div>
      </fieldset>
      {others}
      <p className="m-0 max-w-measure text-ink-muted">
        {t("when", { start: formatDateTime(assignment.viva_opens_at), end: formatDateTime(assignment.viva_closes_at) })}
      </p>
      <div>
        <Button type="submit" disabled={busy || chosen.size === 0}>
          {busy ? t("submitting") : t("submit", { count: chosen.size })}
        </Button>
      </div>
    </form>
  );
}
