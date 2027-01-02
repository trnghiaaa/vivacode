"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState, SkeletonLines } from "@/components/page-states";
import { StepContent } from "@/components/student-shell";
import type { StudentViva } from "@/lib/api/types";
import { useStudentViva } from "@/lib/api/vivas";
import { formatDateTime } from "@/lib/time";
import { stepFor, vivaStepPath, type VivaStep } from "@/lib/viva/paths";
import { forgetAnswer } from "@/lib/viva/saved-answer";

/*
 * VivaStepFrame: what every step page from Consent to Submitted (ST2 to ST5)
 * shows before its own content, inside VivaShell:
 * - while the viva loads, loading; if it is not this student's, not found; if
 *   it was deleted, or they left the course, while the page was open, that;
 *   if it fails, the error with Try again;
 * - a viva at another step sends the student there (a bookmark, Back);
 * - a viva no step shows (not open, paused, expired…) says why, with a way
 *   back to Student home.
 * Otherwise it draws `children` with the viva. `wrap` puts the frame's own
 * states in a shell, for a page whose content draws its own (the viva, ST4).
 */
export function VivaStepFrame({
  vivaId,
  step,
  wrap = (node) => node,
  children,
}: {
  vivaId: string;
  step: VivaStep;
  wrap?: (node: React.ReactNode) => React.ReactNode;
  children: (viva: StudentViva) => React.ReactNode;
}) {
  const t = useTranslations("vivaStep");
  const tErrors = useTranslations("apiErrors");
  const router = useRouter();
  const viva = useStudentViva(vivaId);
  const target = viva.data ? stepFor(viva.data) : null;
  const elsewhere = target !== null && target !== step;

  useEffect(() => {
    if (elsewhere) router.replace(vivaStepPath(vivaId, target));
  }, [elsewhere, router, target, vivaId]);

  // A paused viva is checked every few seconds: one failed check keeps the paused
  // message, unless the viva is gone.
  const gone = viva.error?.code === "not_found";
  const failed = viva.isError && (gone || viva.data?.state !== "paused");

  // It was theirs, but they were removed from the course or its data was deleted (L4), and a 404 does not say which: an answer still kept in this browser goes too.
  const deleted = gone && viva.data !== undefined;
  useEffect(() => {
    if (deleted) void forgetAnswer(vivaId);
  }, [deleted, vivaId]);

  // Staff reset this attempt (M20): an answer it never got is not wanted any more, and there is nothing left to do in fullscreen.
  const wasReset = viva.data?.state === "reset";
  useEffect(() => {
    if (!wasReset) return;
    void forgetAnswer(vivaId);
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
  }, [wasReset, vivaId]);

  // The viva paused while this page was running it: what had the focus is gone, so the message takes it.
  const paused = viva.data?.state === "paused";
  const ranHere = useRef(false);
  const pausedMessage = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (paused && ranHere.current) pausedMessage.current?.focus();
    ranHere.current = target === step;
  }, [paused, step, target]);

  if (viva.isPending || (failed && viva.isFetching) || elsewhere) {
    return wrap(
      <StepContent>
        <LoadingState label={t("loading")} className="mt-0">
          <SkeletonLines lines={5} />
        </LoadingState>
      </StepContent>,
    );
  }

  if (failed || !viva.data) {
    return wrap(
      <StepContent>
        {gone ? (
          <EmptyState title={t(deleted ? "deletedTitle" : "notFoundTitle")} className="mt-0" action={<BackHome />}>
            {t(deleted ? "deletedBody" : "notFoundBody")}
          </EmptyState>
        ) : (
          <ErrorState
            title={t("loadError")}
            className="mt-0"
            onRetry={() => void viva.refetch()}
            requestId={viva.error.code === "internal_error" ? (viva.error.requestId ?? undefined) : undefined}
          >
            {tErrors(viva.error.code === "network_error" ? "network_error" : "internal_error")}
          </ErrorState>
        )}
      </StepContent>,
    );
  }

  if (target === null) {
    const { state } = viva.data;
    const known = ["not_open", "paused", "expired", "reset", "cancelled"].includes(state);
    return wrap(
      <StepContent>
        <div ref={pausedMessage} tabIndex={-1} className="outline-none">
          <EmptyState
            title={t(`closed.${known ? state : "other"}.title`)}
            className="mt-0"
            action={<BackHome />}
          >
            {t(`closed.${known ? state : "other"}.body`, { date: formatDateTime(viva.data.closes_at, { withYear: true }) })}
          </EmptyState>
        </div>
      </StepContent>,
    );
  }

  return <>{children(viva.data)}</>;
}

/** The way out of the locked layout: back to Student home. */
export function BackHome({ variant = "primary" }: { variant?: "primary" | "secondary" }) {
  const t = useTranslations("vivaStep");
  return (
    <Button asChild variant={variant}>
      <Link href="/home">{t("backHome")}</Link>
    </Button>
  );
}
