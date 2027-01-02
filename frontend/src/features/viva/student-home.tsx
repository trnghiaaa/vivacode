"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Notice } from "@/components/notice";
import { EmptyState, ErrorState, LoadingState } from "@/components/page-states";
import { StatRow, type Stat } from "@/components/stat-row";
import { StudentShell } from "@/components/student-shell";
import { VivaResult } from "@/features/viva/viva-result";
import { useSignOutAction } from "@/lib/api/auth";
import type { Me, MyViva } from "@/lib/api/types";
import { useMyVivas } from "@/lib/api/vivas";
import { formatDateRangeEnds, formatDateTime, formatTime } from "@/lib/time";

/*
 * ST1 · Student home, /home (design section 13).
 *
 * - One card per assignment with a viva: title, course and status; while it
 *   can be taken, the window with a countdown, the expected length and the
 *   answer limit, then Start viva (to Consent, ST2), Resume viva (to the
 *   viva, ST4, which carries on with the time left), or Go to the waiting
 *   room (ST4 too) while waiting for a place (M19).
 * - Cards that need the student come first.
 * - "Your viva has been reopened" with the new deadline (M20).
 * - Beside the cards, How the viva works, with the timings of the next viva.
 * - On a reviewed viva, the decision, one appeal note and the reply (S19).
 * - Never scores or flags.
 *
 * Not here, as they are beyond the 20 core features: the practice viva (S1),
 * slot booking (S13), Safe Exam Browser (S12) and My data (S15).
 */

/** How often the countdowns move on. */
const TICK_MS = 30_000;

const STARTABLE = new Set<MyViva["status"]>(["ready", "declined"]);

/** Start viva was pressed: the card leads back to the viva page, not to Consent. */
const UNDER_WAY = new Set<MyViva["status"]>(["waiting", "started", "interrupted"]);

/** Now, moved on every 30 seconds for the countdowns. */
function useNow() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), TICK_MS);
    return () => window.clearInterval(id);
  }, []);
  return now;
}

/**
 * Can be started or resumed now. The window is only for starting: a viva under way
 * can be finished in the grace period after it (design section 10), and the server
 * changes its status when that ends.
 */
const takeable = (viva: MyViva, now: number) =>
  viva.id !== null &&
  (UNDER_WAY.has(viva.status) ||
    (STARTABLE.has(viva.status) && Date.parse(viva.opens_at) <= now && now < Date.parse(viva.closes_at)));

/** Cards that need the student first: one under way or in the queue, then ready, paused, not open yet, finished. */
function rank(viva: MyViva, now: number) {
  if (takeable(viva, now)) return UNDER_WAY.has(viva.status) ? 0 : 1;
  if (viva.status === "paused") return 2;
  if (viva.status === "not_open" || (viva.status === "ready" && now < Date.parse(viva.opens_at))) return 3;
  if (viva.status === "submitted" || viva.status === "reviewed") return 4;
  return 5;
}

export function StudentHome({ user }: { user: Me }) {
  const t = useTranslations("studentHome");
  const tErrors = useTranslations("apiErrors");
  const signOutAction = useSignOutAction();
  const vivas = useMyVivas();
  const now = useNow();

  const list = [...(vivas.data ?? [])].sort(
    (a, b) => rank(a, now) - rank(b, now) || Date.parse(a.closes_at) - Date.parse(b.closes_at),
  );
  // The top bar names the course when every viva is in the same one.
  const courses = new Set(list.map((v) => v.course.id));
  const courseName = courses.size === 1 ? `${list[0]!.course.code} ${list[0]!.course.name}` : undefined;

  let body: React.ReactNode;
  if (vivas.isPending || (vivas.isError && vivas.isFetching)) {
    body = (
      <LoadingState label={t("loading")} className="mt-7">
        <div aria-hidden="true" className="flex flex-col gap-3">
          <Skeleton className="h-6 w-[30%]" />
          <Skeleton className="h-16 w-full" />
          <Skeleton className="w-[20%]" />
        </div>
      </LoadingState>
    );
  } else if (vivas.isError) {
    body = (
      <ErrorState
        title={t("loadError")}
        onRetry={() => void vivas.refetch()}
        requestId={vivas.error.code === "internal_error" ? (vivas.error.requestId ?? undefined) : undefined}
      >
        {tErrors(vivas.error.code === "network_error" ? "network_error" : "internal_error")}
      </ErrorState>
    );
  } else if (list.length === 0) {
    body = <EmptyState title={t("emptyTitle")}>{t("emptyBody")}</EmptyState>;
  } else {
    const reopened = list.filter((v) => v.reopened && takeable(v, now) && now < Date.parse(v.closes_at));
    body = (
      <div className="flex flex-col gap-x-12 lg:flex-row lg:items-start">
        <div className="min-w-0 flex-1">
          {reopened.map((v) => (
            <Notice key={v.assignment.id} lead={t("reopenedLead")} className="mt-7">
              {t("reopened", { title: v.assignment.title, deadline: formatDateTime(v.closes_at, { withYear: true }) })}
            </Notice>
          ))}
          {list.map((v) => (
            <VivaCard key={v.assignment.id} viva={v} now={now} />
          ))}
        </div>
        <HowItWorks viva={list[0]!} />
      </div>
    );
  }

  return (
    <StudentShell user={{ name: user.display_name }} courseName={courseName} signOutAction={signOutAction}>
      <h1 className="type-page-title">{t("title")}</h1>
      {body}
    </StudentShell>
  );
}

/** The one line a card shows in place of the numbers. */
const LINE = "m-0 mt-3.5 border-t border-b border-t-ink border-b-line py-3.5 text-ink-soft";

function VivaCard({ viva, now }: { viva: MyViva; now: number }) {
  const t = useTranslations("studentHome");
  const title = t("cardTitle", { title: viva.assignment.title });
  const canTake = takeable(viva, now);
  const early = (viva.status === "ready" || viva.status === "not_open") && now < Date.parse(viva.opens_at);
  // A viva opened for the student but whose window has not started counts as not open yet.
  const status = viva.status === "ready" && early ? "not_open" : viva.status;
  const closed = now >= Date.parse(viva.closes_at);

  let content: React.ReactNode;
  if (canTake || (viva.status === "ready" && early)) {
    content = (
      <>
        {canTake && closed ? (
          <p className={LINE}>{t("lines.grace", { date: formatDateTime(viva.closes_at, { withYear: true }) })}</p>
        ) : (
          <VivaStats viva={viva} now={now} />
        )}
        {canTake ? <Actions viva={viva} /> : null}
      </>
    );
  } else {
    content = (
      <>
        <p className={LINE}>{line(viva, early, closed, t)}</p>
        {viva.status === "reviewed" && viva.id ? <VivaResult key={viva.id} viva={{ ...viva, id: viva.id }} /> : null}
      </>
    );
  }

  return (
    <section aria-label={title} className="mt-7">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1.5">
        <h2 className="type-list-title">{title}</h2>
        <span className="text-ink-muted">{viva.course.code}</span>
        <span className="ml-auto font-semibold">{t(`status.${status}`)}</span>
      </div>
      {content}
    </section>
  );
}

/** The one line a card shows when the viva cannot be taken now. */
function line(viva: MyViva, early: boolean, closed: boolean, t: ReturnType<typeof useTranslations<"studentHome">>) {
  const closes = formatDateTime(viva.closes_at, { withYear: true });
  switch (viva.status) {
    case "not_open":
      return early ? t("lines.opensOn", { date: formatDateTime(viva.opens_at, { withYear: true }) }) : t("lines.notOpened");
    case "paused":
      return t("lines.paused");
    case "submitted":
    case "reviewed":
      return t(viva.status === "reviewed" ? "lines.reviewed" : "lines.submitted", {
        date: viva.submitted_at ? formatDateTime(viva.submitted_at, { withYear: true }) : "",
      });
    case "declined":
      return t("lines.declinedClosed");
    default:
      // Expired, or a viva whose window closed before it was started.
      return closed ? t("lines.closed", { date: closes }) : t("lines.notOpened");
  }
}

/* Window, the countdown, the expected length and the answer limit. */
function VivaStats({ viva, now }: { viva: MyViva; now: number }) {
  const t = useTranslations("studentHome");
  const range = formatDateRangeEnds(viva.opens_at, viva.closes_at);
  const before = now < Date.parse(viva.opens_at);
  const left = countdown(Date.parse(before ? viva.opens_at : viva.closes_at) - now, t);
  const { timings } = viva;

  const stats: Stat[] = [
    {
      label: t("stats.window"),
      value: t("stats.windowRange", range),
      note: t("stats.windowTimes", { opens: formatTime(viva.opens_at), closes: formatTime(viva.closes_at) }),
    },
    { label: before ? t("stats.opensIn") : t("stats.closesIn"), value: left.value, unit: left.unit },
    {
      label: t("stats.length"),
      value: timings.standard_minutes,
      unit: t("stats.minutes"),
      note: t("stats.upTo", { minutes: timings.longest_minutes }),
    },
    {
      label: t("stats.answer"),
      value: timings.answer_seconds,
      unit: t("stats.seconds"),
      note:
        timings.thinking_seconds > 0
          ? t("stats.thinking", { seconds: timings.thinking_seconds })
          : t("stats.noThinking"),
    },
  ];
  return (
    <StatRow
      label={t("stats.label", { title: viva.assignment.title })}
      stats={stats}
      // The window takes a little more room: "23 Oct – 22 Nov" stays on one line.
      // On a narrow screen, two by two: the second row starts flush, with no rule after the second cell.
      columnsClassName="grid-cols-2 md:grid-cols-[minmax(0,1.35fr)_repeat(3,minmax(0,1fr))]"
      className="mt-3.5 max-md:[&>div:nth-child(2)]:border-r-0 max-md:[&>div:nth-child(3)]:pl-0"
    />
  );
}

function Actions({ viva }: { viva: MyViva }) {
  const t = useTranslations("studentHome");
  const resume = UNDER_WAY.has(viva.status);
  const href = resume ? `/viva/${viva.id}` : `/viva/${viva.id}/consent`;
  const note =
    viva.status === "interrupted"
      ? t("notes.interrupted")
      : viva.status === "waiting"
        ? t("notes.waiting")
        : viva.status === "started"
          ? t("notes.started")
          : viva.status === "declined"
            ? t("notes.declined", { date: formatDateTime(viva.closes_at, { withYear: true }) })
            : null;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-3">
      <Button asChild>
        <Link href={href}>{viva.status === "waiting" ? t("backToWaiting") : resume ? t("resume") : t("start")}</Link>
      </Button>
      {note ? <span className="max-w-prose text-ink-muted">{note}</span> : null}
    </div>
  );
}

/* The steps of a viva, with the timings of the first card (the one to take next). */
function HowItWorks({ viva }: { viva: MyViva }) {
  const t = useTranslations("studentHome.how");
  const { thinking_seconds: thinking, answer_seconds: answer } = viva.timings;
  const points = [
    t("read"),
    thinking > 0 ? t("thinking", { seconds: thinking }) : t("noThinking"),
    t("answer", { seconds: answer }),
    t("followUps"),
    t("fullscreen"),
    t("room"),
  ];
  return (
    <aside aria-label={t("title")} className="mt-7 flex-none self-start border-t border-ink pt-3.5 lg:w-[300px]">
      <h2 className="m-0 text-16 font-semibold">{t("title")}</h2>
      <ul className="m-0 mt-3 flex list-disc flex-col gap-2 pl-4.5 text-ink-soft">
        {points.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ul>
    </aside>
  );
}

/** Time left as a big number and its words: 4 · "days 13 hours", 5 · "hours 20 minutes", 12 · "minutes". */
function countdown(ms: number, t: ReturnType<typeof useTranslations<"studentHome">>) {
  const minutesLeft = Math.max(1, Math.ceil(ms / 60_000));
  const days = Math.floor(minutesLeft / 1440);
  const hours = Math.floor((minutesLeft % 1440) / 60);
  const minutes = minutesLeft % 60;
  if (days > 0) return { value: days, unit: t("countdown.days", { days, hours }) };
  if (hours > 0) return { value: hours, unit: t("countdown.hours", { hours, minutes }) };
  return { value: minutes, unit: t("countdown.minutes", { minutes }) };
}
