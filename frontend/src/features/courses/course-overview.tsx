"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { DataTable, type Column } from "@/components/data-table";
import { InlinePanel } from "@/components/inline-panel";
import { Notice } from "@/components/notice";
import { Breadcrumbs, PageHeader, SectionTabs } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState, TableSkeleton } from "@/components/page-states";
import { NewAssignmentForm } from "@/features/courses/new-assignment-form";
import { useCourse } from "@/lib/api/courses";
import type { AssignmentSummary, CourseDetail } from "@/lib/api/types";
import { formatDateRangeEnds, formatDateTime } from "@/lib/time";

/*
 * L2 · Course overview, /courses/[courseId] (design section 13).
 *
 * - Header: code and name, the term, then its lecturers (owner marked) and
 *   tutors; the data mode badge on the right.
 * - Tabs: Assignments (this page), People (L3), Settings (L4). Tutors have
 *   no Settings tab, since course settings are for lecturers only (M1).
 * - A row per assignment: title (opens it), deadline, viva window, and four
 *   progress bars: repos imported, questions approved, vivas done, reviewed.
 * - Lecturers add assignments in the inline New assignment panel; tutors
 *   cannot (M1), so they see neither the button nor the panel.
 * - Exactly one of loading, not found, error, empty or the table shows.
 *   Until the course is loaded there is no code for the breadcrumb, so the
 *   breadcrumb shows with the course.
 */

const PROGRESS_STEPS = ["repos_imported", "questions_approved", "vivas_done", "vivas_reviewed"] as const;

export function CourseOverview({ courseId }: { courseId: string }) {
  const t = useTranslations("course");
  const tErrors = useTranslations("apiErrors");
  const course = useCourse(courseId);

  if (course.isPending || (course.isError && course.isFetching)) {
    return (
      <LoadingState label={t("loading")} className="mt-0">
        <CourseSkeleton columns={[t("columns.assignment"), t("columns.deadline"), t("columns.vivaWindow"), t("columns.progress")]} />
      </LoadingState>
    );
  }

  if (course.isError) {
    // 404 also stands in for "not yours" (design section 12).
    if (course.error.code === "not_found") {
      return (
        <EmptyState
          title={t("notFoundTitle")}
          className="mt-0"
          action={
            <Button asChild>
              <Link href="/courses">{t("backToCourses")}</Link>
            </Button>
          }
        >
          {t("notFoundBody")}
        </EmptyState>
      );
    }
    return (
      <ErrorState
        title={t("loadError")}
        className="mt-0"
        onRetry={() => void course.refetch()}
        requestId={course.error.code === "internal_error" ? (course.error.requestId ?? undefined) : undefined}
      >
        {tErrors(course.error.code === "network_error" ? "network_error" : "internal_error")}
      </ErrorState>
    );
  }

  return <LoadedCourse course={course.data} />;
}

function LoadedCourse({ course }: { course: CourseDetail }) {
  const t = useTranslations("course");
  const tNav = useTranslations("nav");
  const tCourses = useTranslations("courses");

  const canCreate = course.my_role !== "tutor";
  const [panelOpen, setPanelOpen] = useState(false);
  const [created, setCreated] = useState<AssignmentSummary | null>(null);
  const returnFocus = useRef(false);
  // Only one New assignment button shows at a time (above the table or in the empty state).
  const newAssignmentButton = useRef<HTMLButtonElement>(null);

  // When the panel closes, put focus back on the button that opened it.
  useEffect(() => {
    if (!panelOpen && returnFocus.current) {
      returnFocus.current = false;
      newAssignmentButton.current?.focus();
    }
  }, [panelOpen]);

  function openPanel() {
    setCreated(null);
    setPanelOpen(true);
  }

  function closePanel() {
    returnFocus.current = true;
    setPanelOpen(false);
  }

  const lecturers = course.staff.filter((s) => s.role !== "tutor");
  const tutors = course.staff.filter((s) => s.role === "tutor");
  // The owner first, then co-owners in the order the server sends them.
  const lecturerNames = [...lecturers]
    .sort((a, b) => Number(b.role === "owner") - Number(a.role === "owner"))
    .map((s) => (s.role === "owner" ? t("owner", { name: s.display_name }) : s.display_name));
  const meta = [
    t("term", { term: course.term }),
    lecturerNames.join(", "),
    tutors.map((s) => s.display_name).join(", "),
  ]
    .filter(Boolean)
    .join(" · ");

  const base = `/courses/${course.id}`;
  const tabs = [
    { label: t("tabs.assignments"), href: base, current: true },
    { label: t("tabs.people"), href: `${base}/people` },
    ...(canCreate ? [{ label: t("tabs.settings"), href: `${base}/settings` }] : []),
  ];

  const empty = course.assignments.length === 0;

  const newAssignmentButtonEl = (
    <Button ref={newAssignmentButton} onClick={openPanel}>
      {t("newAssignment")}
    </Button>
  );

  return (
    <>
      <Breadcrumbs items={[{ label: tNav("courses"), href: "/courses" }, { label: course.code }]} />
      <PageHeader
        title={`${course.code} ${course.name}`}
        meta={meta}
        actions={<Badge>{tCourses(`dataMode.${course.data_mode}`)}</Badge>}
      />
      <SectionTabs items={tabs} />

      {panelOpen ? (
        <InlinePanel title={t("form.title")} onCancel={closePanel} className="mt-4.5">
          <NewAssignmentForm
            courseId={course.id}
            onCreated={(assignment) => {
              setCreated(assignment);
              closePanel();
            }}
          />
        </InlinePanel>
      ) : null}

      {created ? (
        <Notice status className="mt-4.5">
          {t.rich("created", {
            title: created.title,
            link: (chunks) => <Link href={`/assignments/${created.id}`}>{chunks}</Link>,
          })}
        </Notice>
      ) : null}

      {empty ? (
        panelOpen ? null : canCreate ? (
          <EmptyState title={t("emptyTitle")} action={newAssignmentButtonEl}>
            {t("emptyBody")}
          </EmptyState>
        ) : (
          <EmptyState title={t("emptyTutorTitle")}>{t("emptyTutorBody")}</EmptyState>
        )
      ) : (
        <>
          <div className="mt-4.5 flex items-center">
            <span className="text-ink-muted">{t("assignmentCount", { count: course.assignments.length })}</span>
            {canCreate && !panelOpen ? <span className="ml-auto">{newAssignmentButtonEl}</span> : null}
          </div>
          <AssignmentTable assignments={course.assignments} />
        </>
      )}
    </>
  );
}

function AssignmentTable({ assignments }: { assignments: AssignmentSummary[] }) {
  const t = useTranslations("course");

  const columns: Column<AssignmentSummary>[] = [
    {
      key: "title",
      header: t("columns.assignment"),
      headClassName: "w-[150px]",
      cell: (a) => (
        <Link href={`/assignments/${a.id}`} className="font-semibold">
          {a.title}
        </Link>
      ),
    },
    {
      key: "deadline",
      header: t("columns.deadline"),
      headClassName: "w-[130px]",
      cell: (a) => formatDateTime(a.deadline),
    },
    {
      key: "window",
      header: t("columns.vivaWindow"),
      headClassName: "w-[160px]",
      cell: (a) => t("vivaWindow", formatDateRangeEnds(a.viva_opens_at, a.viva_closes_at)),
    },
    {
      key: "progress",
      header: t("columns.progress"),
      cell: (a) => <AssignmentProgress assignment={a} />,
    },
  ];

  return (
    <DataTable
      className="mt-3.5"
      label={t("tabs.assignments")}
      columns={columns}
      rows={assignments}
      getRowKey={(a) => a.id}
    />
  );
}

/* Four steps side by side: "Repos imported 5/6" over a thin bar. The words carry the numbers, so the bars are hidden from screen readers. */
function AssignmentProgress({ assignment }: { assignment: AssignmentSummary }) {
  const t = useTranslations("course");
  return (
    <div className="grid grid-cols-4 gap-4">
      {PROGRESS_STEPS.map((step) => {
        const { done, total } = assignment.progress[step];
        return (
          <div key={step} className="flex flex-col gap-1">
            <span className="text-13 text-ink-muted">
              {t(`progress.${step}`)} <strong className="font-semibold text-ink">{t("count", { done, total })}</strong>
            </span>
            {/* mt-auto: when a label wraps, the four bars still line up. */}
            <Progress className="mt-auto" value={total > 0 ? (done / total) * 100 : 0} />
          </div>
        );
      })}
    </div>
  );
}

/* The header in outline (title and meta line), the tabs' rule, then the table with its real column names. */
function CourseSkeleton({ columns }: { columns: string[] }) {
  return (
    <div aria-hidden="true">
      <Skeleton className="h-8 w-[45%]" />
      <Skeleton className="mt-2.5 w-[35%]" />
      <div className="mt-6 border-b border-line pb-2.5">
        <Skeleton className="w-[25%]" />
      </div>
      <div className="mt-6">
        <TableSkeleton columns={columns} rows={2} gridClassName="grid-cols-[150px_130px_160px_1fr]" />
      </div>
    </div>
  );
}
