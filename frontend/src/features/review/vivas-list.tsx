"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { DataTable, type Column } from "@/components/data-table";
import { FlagCount } from "@/components/flag-badge";
import { InlinePanel } from "@/components/inline-panel";
import { Notice } from "@/components/notice";
import {
  EmptyState,
  ErrorState,
  TableSkeleton,
} from "@/components/page-states";
import { StatusLabel, type MarkerState } from "@/components/status-marker";
import { AssignmentFrame } from "@/features/assignments/assignment-frame";
import { ResetDone, ResetVivaForm } from "@/features/review/reset-viva-form";
import { ApiError } from "@/lib/api/client";
import type { AssignmentDetail, VivaRow, VivaRowStatus } from "@/lib/api/types";
import {
  isLive,
  useContinueViva,
  useExportVivas,
  useVivaList,
} from "@/lib/api/vivas-review";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDateTime } from "@/lib/time";

/*
 * L10 · Vivas list, /assignments/[assignmentId]/vivas (design section 13).
 * Lecturers and tutors.
 *
 * - A live counter: vivas in progress, students waiting for a place,
 *   vivas paused. While any can still start or change, the list is checked
 *   every 10 seconds.
 * - Filters: status, team and flags, all combined; sort by flagged first (the
 *   default, S3), date or student. Both happen here, on the whole class: the
 *   API sends every row, already flagged first, as Previous and Next on L11
 *   follow that same order.
 * - A row per student: status, date, duration, average scores, flags,
 *   decision, with "Appeal waiting" until someone replies (S19); Review opens
 *   the viva (L11), and so does Earlier attempts after a reset, where each
 *   attempt has its tab.
 * - Reset (M20) from a row, with a reason, a required note and an optional
 *   closing date, and Continue for a paused viva, which keeps its remaining time.
 * - Download CSV (S7): the whole class and every attempt, whatever the filters.
 */

const STATUSES: readonly VivaRowStatus[] = [
  "not_started",
  "waiting",
  "in_progress",
  "interrupted",
  "paused",
  "submitted",
  "reviewed",
  "expired",
  "declined",
  "cancelled",
];

const MARKER: Record<VivaRowStatus, MarkerState> = {
  not_started: "todo",
  waiting: "partial",
  in_progress: "partial",
  interrupted: "partial",
  paused: "partial",
  submitted: "done",
  reviewed: "done",
  expired: "failed",
  declined: "todo",
  cancelled: "todo",
};

type FlagFilter = "any" | "review" | "info" | "none";
type Sort = "flagged" | "date" | "student";
type Outcome = {
  tone: "info" | "error";
  message: React.ReactNode;
  requestId?: string | null;
  /** The button that was pressed may be gone: move the focus to the message. */
  focus?: boolean;
  /** The session has ended: offer Sign in, which comes back to this page. */
  signIn?: boolean;
};

export function VivasList({ assignmentId }: { assignmentId: string }) {
  const t = useTranslations("vivas");
  const columns = [
    t("columns.student"),
    t("columns.team"),
    t("columns.status"),
    t("columns.date"),
    t("columns.duration"),
  ];
  return (
    <AssignmentFrame
      assignmentId={assignmentId}
      section="vivas"
      skeleton={<TableSkeleton columns={columns} rows={6} />}
    >
      {(assignment) => <List assignment={assignment} />}
    </AssignmentFrame>
  );
}

const byStudent = (a: VivaRow, b: VivaRow) => a.student.name.localeCompare(b.student.name);

/** Latest first; vivas not started yet go last. */
const byDate = (a: VivaRow, b: VivaRow) =>
  Date.parse(b.started_at ?? "1970-01-01") -
    Date.parse(a.started_at ?? "1970-01-01") || byStudent(a, b);

function List({ assignment }: { assignment: AssignmentDetail }) {
  const t = useTranslations("vivas");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const list = useVivaList(assignment.id);
  const continueViva = useContinueViva(assignment.id);
  const exportVivas = useExportVivas(assignment.id);
  const [status, setStatus] = useState<VivaRowStatus | "all">("all");
  const [team, setTeam] = useState("all");
  const [flags, setFlags] = useState<FlagFilter>("any");
  const [sort, setSort] = useState<Sort>("flagged");
  const [resetting, setResetting] = useState<VivaRow | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const returnFocus = useRef<string | null>(null);
  const outcomeNotice = useRef<HTMLParagraphElement>(null);

  // After Cancel, focus goes back to that row's Reset button, or to the first
  // filter when the row no longer has one (a colleague reset the viva first).
  useEffect(() => {
    if (resetting === null && returnFocus.current) {
      (
        document.getElementById(returnFocus.current) ??
        document.getElementById("vivas-status")
      )?.focus();
      returnFocus.current = null;
    }
  }, [resetting]);

  useEffect(() => {
    if (outcome?.focus) outcomeNotice.current?.focus();
  }, [outcome]);

  function failed(error: unknown, focus = false) {
    if (error instanceof ApiError && error.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname));
      return;
    }
    const apiError = error instanceof ApiError ? error : null;
    setOutcome({
      tone: "error",
      message:
        apiError?.code === "network_error"
          ? tErrors("network_error")
          : apiError?.hasServerMessage
            ? apiError.message
            : tErrors("internal_error"),
      requestId:
        apiError?.code === "internal_error" ? apiError.requestId : null,
      focus,
    });
  }

  function download() {
    // The button stays focusable while it works, so a second press lands here.
    if (exportVivas.isPending) return;
    setOutcome(null);
    exportVivas.mutate(undefined, {
      onSuccess: (file) =>
        setOutcome({ tone: "info", message: t("export.done", { file }) }),
      onError: (error) =>
        error.code === "unauthenticated"
          ? setOutcome({
              tone: "error",
              message: t("export.sessionEnded"),
              signIn: true,
            })
          : failed(error),
    });
  }

  const items = list.data?.items ?? [];
  const teams = [
    ...new Set(
      items.map((row) => row.team).filter((name): name is string => !!name),
    ),
  ].sort();
  const shown = items
    .filter((row) => status === "all" || row.status === status)
    .filter((row) => team === "all" || row.team === team)
    .filter((row) =>
      flags === "any"
        ? true
        : flags === "review"
          ? row.flags.review > 0
          : flags === "info"
            ? row.flags.info > 0
            : row.flags.review + row.flags.info === 0,
    );
  // The rows arrive flagged first, so that sort keeps them as they are.
  if (sort !== "flagged") shown.sort(sort === "date" ? byDate : byStudent);

  const columns: Column<VivaRow>[] = [
    {
      key: "student",
      header: t("columns.student"),
      cell: (row) =>
        row.id && (row.status === "submitted" || row.status === "reviewed") ? (
          <Link href={`/vivas/${row.id}/review`} className="font-semibold">
            {row.student.name}
          </Link>
        ) : (
          <span className="font-semibold">{row.student.name}</span>
        ),
    },
    {
      key: "team",
      header: t("columns.team"),
      cellClassName: "whitespace-nowrap",
      headClassName: "whitespace-nowrap",
      cell: (row) =>
        row.team ?? <span className="text-ink-muted">{t("noTeam")}</span>,
    },
    {
      key: "status",
      header: t("columns.status"),
      cellClassName: "whitespace-nowrap",
      cell: (row) => (
        <span className="flex flex-col">
          <StatusLabel state={MARKER[row.status]}>
            {t(`status.${row.status}`)}
          </StatusLabel>
          {row.attempt > 1 ? (
            <span className="text-12 text-ink-muted">
              {t("attempt", { attempt: row.attempt })}
            </span>
          ) : null}
          {row.attempt > 1 && row.id ? (
            <Link href={`/vivas/${row.id}/review`} className="text-12 underline">
              {t.rich("earlierAttempts", {
                name: row.student.name,
                hidden: (chunks) => <span className="sr-only">{chunks}</span>,
              })}
            </Link>
          ) : null}
        </span>
      ),
    },
    {
      key: "date",
      header: t("columns.date"),
      cellClassName: "whitespace-nowrap",
      headClassName: "whitespace-nowrap",
      cell: (row) => (row.started_at ? formatDateTime(row.started_at) : null),
    },
    {
      key: "duration",
      header: t("columns.duration"),
      cellClassName: "whitespace-nowrap",
      headClassName: "whitespace-nowrap",
      cell: (row) =>
        row.duration_seconds !== null
          ? t("duration", {
              minutes: Math.floor(row.duration_seconds / 60),
              seconds: row.duration_seconds % 60,
            })
          : null,
    },
    {
      key: "averages",
      cellClassName: "whitespace-nowrap",
      headClassName: "whitespace-nowrap",
      header: (
        <abbr title={t("columns.averagesFull")}>{t("columns.averages")}</abbr>
      ),
      cell: (row) =>
        row.averages ? (
          <span className="tabular-nums">
            {[
              row.averages.understanding,
              row.averages.reasoning,
              row.averages.ownership,
            ]
              .map((n) => n.toFixed(1))
              .join(" · ")}
          </span>
        ) : null,
    },
    {
      key: "flags",
      header: t("columns.flags"),
      cellClassName: "whitespace-nowrap",
      headClassName: "whitespace-nowrap",
      cell: (row) =>
        row.flags.review + row.flags.info > 0 ? (
          <FlagCount review={row.flags.review} info={row.flags.info} />
        ) : row.status === "submitted" || row.status === "reviewed" ? (
          <span className="text-ink-muted">{t("noFlags")}</span>
        ) : null,
    },
    {
      key: "decision",
      header: t("columns.decision"),
      cell: (row) =>
        row.decision ? (
          <span className="flex flex-col">
            {t(`decision.${row.decision}`)}
            {row.appeal_waiting ? (
              <span className="text-12 font-semibold">{t("appealWaiting")}</span>
            ) : null}
          </span>
        ) : row.paused ? (
          <span className="text-ink-soft">
            {t(`paused.${row.paused.reason}`, {
              question: row.paused.question,
            })}
          </span>
        ) : row.status === "declined" ? (
          <span className="text-ink-soft">{t("declinedNote")}</span>
        ) : row.status === "submitted" ? (
          <span className="text-ink-muted">{t("notDecided")}</span>
        ) : null,
    },
    {
      key: "actions",
      header: <span className="sr-only">{t("columns.actions")}</span>,
      cellClassName: "whitespace-nowrap text-right",
      cell: (row) => (
        <span
          role="group"
          aria-label={t("actionsFor", { name: row.student.name })}
          className="inline-flex gap-2"
        >
          {row.id &&
          (row.status === "submitted" || row.status === "reviewed") ? (
            <Button asChild variant="secondary" size="sm">
              <Link href={`/vivas/${row.id}/review`}>{t("review")}</Link>
            </Button>
          ) : null}
          {row.id && row.can_continue ? (
            <Button
              variant="secondary"
              size="sm"
              disabled={continueViva.isPending}
              onClick={() => {
                setOutcome(null);
                continueViva.mutate(row.id!, {
                  onSuccess: () =>
                    setOutcome({
                      tone: "info",
                      message: t("done.continued", { name: row.student.name }),
                      focus: true,
                    }),
                  onError: (error) => failed(error, true),
                });
              }}
            >
              {t("continue")}
            </Button>
          ) : null}
          {row.id && row.can_reset ? (
            <Button
              id={`reset-${row.id}`}
              variant="secondary"
              size="sm"
              onClick={() => {
                setOutcome(null);
                setResetting(row);
              }}
            >
              {t("resetButton")}
            </Button>
          ) : null}
        </span>
      ),
    },
  ];

  const live = list.data?.live;

  return (
    <>
      {live ? (
        <div
          role="status"
          className="mt-5 flex flex-wrap items-baseline gap-x-6 gap-y-1.5"
        >
          <span>
            {t.rich("live.inProgress", {
              count: live.in_progress,
              strong: (chunks) => <strong>{chunks}</strong>,
            })}
          </span>
          <span>
            {t.rich("live.waiting", {
              count: live.waiting,
              strong: (chunks) => <strong>{chunks}</strong>,
            })}
          </span>
          <span>
            {t.rich("live.paused", {
              count: live.paused,
              strong: (chunks) => <strong>{chunks}</strong>,
            })}
          </span>
          {list.data && isLive(list.data) ? (
            <span className="text-ink-muted">{t("live.updating")}</span>
          ) : null}
        </div>
      ) : null}

      <div className="mt-4 flex flex-wrap items-end gap-3.5">
        <Filter id="vivas-status" label={t("filters.status")}>
          <NativeSelect
            id="vivas-status"
            value={status}
            onChange={(e) => setStatus(e.target.value as VivaRowStatus | "all")}
          >
            <NativeSelectOption value="all">
              {t("filters.allStatuses")}
            </NativeSelectOption>
            {STATUSES.map((s) => (
              <NativeSelectOption key={s} value={s}>
                {t(`status.${s}`)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Filter>
        <Filter id="vivas-team" label={t("filters.team")}>
          <NativeSelect
            id="vivas-team"
            value={team}
            onChange={(e) => setTeam(e.target.value)}
          >
            <NativeSelectOption value="all">
              {t("filters.allTeams")}
            </NativeSelectOption>
            {teams.map((name) => (
              <NativeSelectOption key={name} value={name}>
                {name}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Filter>
        <Filter id="vivas-flags" label={t("filters.flags")}>
          <NativeSelect
            id="vivas-flags"
            value={flags}
            onChange={(e) => setFlags(e.target.value as FlagFilter)}
          >
            <NativeSelectOption value="any">
              {t("filters.anyFlag")}
            </NativeSelectOption>
            <NativeSelectOption value="review">
              {t("filters.reviewFlags")}
            </NativeSelectOption>
            <NativeSelectOption value="info">
              {t("filters.infoFlags")}
            </NativeSelectOption>
            <NativeSelectOption value="none">
              {t("filters.noFlags")}
            </NativeSelectOption>
          </NativeSelect>
        </Filter>
        <Filter id="vivas-sort" label={t("filters.sort")}>
          <NativeSelect
            id="vivas-sort"
            value={sort}
            onChange={(e) => setSort(e.target.value as Sort)}
          >
            <NativeSelectOption value="flagged">
              {t("filters.byFlags")}
            </NativeSelectOption>
            <NativeSelectOption value="date">
              {t("filters.byDate")}
            </NativeSelectOption>
            <NativeSelectOption value="student">
              {t("filters.byStudent")}
            </NativeSelectOption>
          </NativeSelect>
        </Filter>
        {items.length > 0 ? (
          <Button
            variant="secondary"
            aria-disabled={exportVivas.isPending}
            aria-describedby="vivas-export-note"
            className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
            onClick={download}
          >
            {exportVivas.isPending ? t("export.pending") : t("export.button")}
          </Button>
        ) : null}
      </div>
      {items.length > 0 ? (
        <p
          id="vivas-export-note"
          className="m-0 mt-2 text-13 text-ink-muted"
        >
          {t("export.note")}
        </p>
      ) : null}

      {resetting ? (
        <InlinePanel
          title={t("reset.title", { name: resetting.student.name })}
          onCancel={() => {
            returnFocus.current = `reset-${resetting.id}`;
            setResetting(null);
          }}
          className="mt-4"
        >
          <ResetVivaForm
            assignmentId={assignment.id}
            row={resetting}
            onDone={(result) => {
              setResetting(null);
              setOutcome({
                tone: "info",
                message: (
                  <ResetDone
                    assignmentId={assignment.id}
                    student={resetting.student}
                    result={result}
                  />
                ),
                focus: true,
              });
            }}
          />
        </InlinePanel>
      ) : null}

      {outcome ? (
        <Notice
          ref={outcomeNotice}
          tone={outcome.tone}
          status={outcome.tone === "info"}
          className="mt-4"
        >
          {outcome.message}
          {outcome.signIn ? (
            <>
              {" "}
              <Link
                href={signInPathFor(`/assignments/${assignment.id}/vivas`)}
                className="underline"
              >
                {t("export.signIn")}
              </Link>
            </>
          ) : null}
          {outcome.requestId ? (
            <span className="mt-1 block text-13">
              {tStates("requestId", { id: outcome.requestId })}
            </span>
          ) : null}
        </Notice>
      ) : null}

      <DataTable
        className="mt-3"
        label={t("tableLabel")}
        columns={columns}
        rows={
          list.isPending || (list.isError && list.isFetching)
            ? undefined
            : shown
        }
        getRowKey={(row) => row.id ?? row.student.id}
        loading={list.isPending}
        error={
          list.isError && !list.isFetching ? (
            <ErrorState
              title={t("loadError")}
              onRetry={() => void list.refetch()}
              requestId={
                list.error.code === "internal_error"
                  ? (list.error.requestId ?? undefined)
                  : undefined
              }
            >
              {tErrors(
                list.error.code === "network_error"
                  ? "network_error"
                  : "internal_error",
              )}
            </ErrorState>
          ) : undefined
        }
        empty={
          items.length === 0 ? (
            <EmptyState title={t("emptyTitle")}>{t("emptyBody")}</EmptyState>
          ) : (
            <EmptyState title={t("noMatchTitle")}>
              {t("noMatchBody")}
            </EmptyState>
          )
        }
      />
      {list.data && shown.length > 0 ? (
        <>
          <p className="m-0 mt-3 text-ink-muted">
            {t("showing", { shown: shown.length, total: items.length })}
          </p>
          <p className="m-0 mt-1.5 text-13 text-ink-muted">{t("legend")}</p>
        </>
      ) : null}
    </>
  );
}

function Filter({
  id,
  label,
  children,
}: {
  id: string;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex w-[180px] flex-col gap-1.5">
      <label htmlFor={id} className="text-13 font-semibold">
        {label}
      </label>
      {children}
    </div>
  );
}
