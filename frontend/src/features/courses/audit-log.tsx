"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { DataTable, type Column } from "@/components/data-table";
import { EmptyState, ErrorState, LoadingState, TableSkeleton } from "@/components/page-states";
import { SectionHeading } from "@/components/section-heading";
import { useAuditLog, type AuditFilters } from "@/lib/api/course-settings";
import type { AuditEntry, AuditPerson, AuditType, CourseDetail } from "@/lib/api/types";
import { formatDateTime } from "@/lib/time";

/*
 * Audit log on Course settings (L4, M18): what changed in the course, newest
 * first. Read-only: the app cannot edit it. The server writes each line. The
 * two filters (person, type of change) go to the API; "Show more" loads the
 * next page.
 */

const TYPES: readonly AuditType[] = [
  "question_edit",
  "score_override",
  "decision",
  "author_mapping",
  "viva_reset",
  "viva_change",
  "people_change",
  "review_mark",
  "course_data",
  "other",
];

/** The course's staff, then everyone else with an entry: people who left, and students. */
function filterPeople(staff: CourseDetail["staff"], people: AuditPerson[]): AuditPerson[] {
  return [...staff, ...people.filter((p) => !staff.some((s) => s.id === p.id))];
}

/** A change made while "Show more" loads moves entries to the next page, so one can come twice. */
function withoutRepeats(entries: AuditEntry[]): AuditEntry[] {
  return [...new Map(entries.map((e) => [e.id, e])).values()];
}

export function AuditLog({ course }: { course: CourseDetail }) {
  const t = useTranslations("settings.audit");
  const tErrors = useTranslations("apiErrors");
  const [filters, setFilters] = useState<AuditFilters>({ actor: null, type: null });
  const log = useAuditLog(course.id, filters);

  // Kept while another filter's entries load, so the chosen person stays in the list.
  const [people, setPeople] = useState<AuditPerson[]>([]);
  const latestPeople = log.data?.pages.at(-1)?.people;
  if (latestPeople && latestPeople !== people) setPeople(latestPeople);

  const columnNames = [t("columns.when"), t("columns.who"), t("columns.what"), t("columns.change")];
  const columns: Column<AuditEntry>[] = [
    { key: "when", header: columnNames[0], headClassName: "w-[130px]", cellClassName: "whitespace-nowrap", cell: (e) => formatDateTime(e.at) },
    { key: "who", header: columnNames[1], headClassName: "w-[130px]", cell: (e) => e.actor?.display_name ?? t(e.automatic ? "automatic" : "deletedAccount") },
    { key: "what", header: columnNames[2], headClassName: "w-[150px]", cell: (e) => t(`types.${e.type}`) },
    { key: "change", header: columnNames[3], cellClassName: "break-words", cell: (e) => e.summary },
  ];

  const entries = log.data && withoutRepeats(log.data.pages.flatMap((p) => p.items));
  const total = log.data?.pages.at(-1)?.total ?? 0;
  const filtered = filters.actor !== null || filters.type !== null;
  // Only a failed first page replaces the table; a failed "Show more" keeps what is shown.
  const firstPageFailed = log.isError && !log.data;
  const loadingFirstPage = log.isPending || (firstPageFailed && log.isFetching);

  return (
    <section aria-labelledby="audit-log-title">
      <SectionHeading
        aside={
          <>
            <NativeSelect
              aria-label={t("person")}
              className="w-[160px]"
              value={filters.actor ?? ""}
              onChange={(event) => setFilters((f) => ({ ...f, actor: event.target.value || null }))}
            >
              <NativeSelectOption value="">{t("everyone")}</NativeSelectOption>
              {filterPeople(course.staff, people).map((p) => (
                <NativeSelectOption key={p.id} value={p.id}>
                  {p.display_name}
                </NativeSelectOption>
              ))}
            </NativeSelect>
            <NativeSelect
              aria-label={t("type")}
              className="w-[180px]"
              value={filters.type ?? ""}
              onChange={(event) => setFilters((f) => ({ ...f, type: (event.target.value || null) as AuditType | null }))}
            >
              <NativeSelectOption value="">{t("allTypes")}</NativeSelectOption>
              {TYPES.map((type) => (
                <NativeSelectOption key={type} value={type}>
                  {t(`types.${type}`)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </>
        }
        className="items-center"
      >
        <span id="audit-log-title">{t("title")}</span>
      </SectionHeading>

      {loadingFirstPage ? (
        <LoadingState label={t("loading")}>
          <TableSkeleton columns={columnNames} rows={3} gridClassName="grid-cols-[130px_130px_150px_1fr]" />
        </LoadingState>
      ) : firstPageFailed ? (
        <ErrorState
          title={t("loadError")}
          onRetry={() => void log.refetch()}
          requestId={log.error.code === "internal_error" ? (log.error.requestId ?? undefined) : undefined}
        >
          {tErrors(log.error.code === "network_error" ? "network_error" : "internal_error")}
        </ErrorState>
      ) : entries && entries.length === 0 ? (
        <EmptyState title={filtered ? t("emptyFilteredTitle") : t("emptyTitle")} className="mt-4 border-t-0">
          {filtered ? t("emptyFilteredBody") : t("emptyBody")}
        </EmptyState>
      ) : (
        <>
          <DataTable label={t("title")} columns={columns} rows={entries} getRowKey={(e) => e.id} />
          <div className="mt-2.5 flex flex-wrap items-center gap-4 text-ink-muted">
            <span>{t("showing", { shown: entries?.length ?? 0, total })}</span>
            {log.hasNextPage ? (
              // Never disabled: that would drop the keyboard focus. A click while a page loads does nothing.
              <Button variant="link" onClick={() => void log.fetchNextPage({ cancelRefetch: false })}>
                {log.isFetchingNextPage ? t("loadingMore") : t("more")}
              </Button>
            ) : null}
            {log.isFetchNextPageError ? (
              <span role="alert" className="text-danger">
                {tErrors(log.error?.code === "network_error" ? "network_error" : "internal_error")}
              </span>
            ) : null}
          </div>
        </>
      )}
    </section>
  );
}
