"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { DataTable, type Column } from "@/components/data-table";
import { InlinePanel } from "@/components/inline-panel";
import { Notice } from "@/components/notice";
import { EmptyState, TableSkeleton } from "@/components/page-states";
import { CourseFrame } from "@/features/courses/course-frame";
import { NewAssignmentForm } from "@/features/courses/new-assignment-form";
import type { AssignmentSummary, CourseDetail } from "@/lib/api/types";
import { formatDateRangeEnds, formatDateTime } from "@/lib/time";

/*
 * L2 · Course overview, /courses/[courseId] (design section 13).
 *
 * - The course header and tabs come from CourseFrame, with Assignments current.
 * - A row per assignment: title (opens it), deadline, viva window, and four
 *   progress bars: repos imported, questions approved, vivas done, reviewed.
 * - Lecturers add assignments in the inline New assignment panel; tutors
 *   cannot (M1), so they see neither the button nor the panel.
 * - Exactly one of loading, not found, error, empty or the table shows.
 */

const PROGRESS_STEPS = ["repos_imported", "questions_approved", "vivas_done", "vivas_reviewed"] as const;

export function CourseOverview({ courseId }: { courseId: string }) {
  const t = useTranslations("course");
  const columns = [t("columns.assignment"), t("columns.deadline"), t("columns.vivaWindow"), t("columns.progress")];
  return (
    <CourseFrame
      courseId={courseId}
      section="assignments"
      skeleton={<TableSkeleton columns={columns} rows={2} gridClassName="grid-cols-[150px_130px_160px_1fr]" />}
    >
      {(course) => <Assignments course={course} />}
    </CourseFrame>
  );
}

function Assignments({ course }: { course: CourseDetail }) {
  const t = useTranslations("course");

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

  const empty = course.assignments.length === 0;

  const newAssignmentButtonEl = (
    <Button ref={newAssignmentButton} onClick={openPanel}>
      {t("newAssignment")}
    </Button>
  );

  return (
    <>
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
