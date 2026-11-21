"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { InlinePanel } from "@/components/inline-panel";
import { Notice } from "@/components/notice";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/page-states";
import { StatRow } from "@/components/stat-row";
import { NewCourseForm } from "@/features/courses/new-course-form";
import { useCourses } from "@/lib/api/courses";
import type { CourseSummary } from "@/lib/api/types";

/*
 * L1 · Courses, /courses (design section 13).
 *
 * - A block per course: code and name (opens the course), data mode badge,
 *   term, the person's role, then Students, Assignments and Vivas waiting
 *   for review.
 * - Lecturers create courses in the inline New course panel; tutors cannot
 *   (M1), so they see neither the button nor the panel.
 * - Exactly one of loading, error, empty or the list shows. While the panel
 *   is open it takes the empty state's place.
 */
export function CoursesView({ canCreate }: { canCreate: boolean }) {
  const t = useTranslations("courses");
  const tErrors = useTranslations("apiErrors");
  const courses = useCourses();

  const [panelOpen, setPanelOpen] = useState(false);
  const [created, setCreated] = useState<CourseSummary | null>(null);
  const returnFocus = useRef(false);
  // Only one New course button shows at a time (header or empty state).
  const newCourseButton = useRef<HTMLButtonElement>(null);

  // When the panel closes, put focus back on the button that opened it.
  useEffect(() => {
    if (!panelOpen && returnFocus.current) {
      returnFocus.current = false;
      newCourseButton.current?.focus();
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

  const items = courses.data?.items;
  const retrying = courses.isError && courses.isFetching;
  const empty = items !== undefined && items.length === 0;
  const showHeaderButton = canCreate && !panelOpen && items !== undefined && items.length > 0;

  const newCourseButtonEl = (
    <Button ref={newCourseButton} onClick={openPanel}>
      {t("newCourse")}
    </Button>
  );

  return (
    <>
      <PageHeader title={t("title")} actions={showHeaderButton ? newCourseButtonEl : undefined} />

      {panelOpen ? (
        <InlinePanel title={t("form.title")} onCancel={closePanel}>
          <NewCourseForm
            onCreated={(course) => {
              setCreated(course);
              closePanel();
            }}
          />
        </InlinePanel>
      ) : null}

      {created ? (
        <Notice status className="mt-5.5">
          {t.rich("created", {
            code: created.code,
            link: (chunks) => <Link href={`/courses/${created.id}`}>{chunks}</Link>,
          })}
        </Notice>
      ) : null}

      {courses.isPending || retrying ? (
        <LoadingState label={t("loading")} className="mt-6.5">
          <CourseListSkeleton />
        </LoadingState>
      ) : courses.isError ? (
        <ErrorState
          title={t("loadError")}
          onRetry={() => void courses.refetch()}
          requestId={courses.error.code === "internal_error" ? (courses.error.requestId ?? undefined) : undefined}
        >
          {tErrors(courses.error.code === "network_error" ? "network_error" : "internal_error")}
        </ErrorState>
      ) : empty ? (
        panelOpen ? null : canCreate ? (
          <EmptyState title={t("emptyTitle")} action={newCourseButtonEl}>
            {t("emptyBody")}
          </EmptyState>
        ) : (
          <EmptyState title={t("emptyTutorTitle")}>{t("emptyTutorBody")}</EmptyState>
        )
      ) : (
        items?.map((course) => <CourseBlock key={course.id} course={course} />)
      )}
    </>
  );
}

function CourseBlock({ course }: { course: CourseSummary }) {
  const t = useTranslations("courses");
  const headingId = `course-${course.id}`;
  return (
    <section aria-labelledby={headingId} className="mt-6.5">
      <div className="flex flex-wrap items-baseline gap-x-3.5 gap-y-1.5">
        <h2 id={headingId} className="type-list-title">
          <Link href={`/courses/${course.id}`} className="no-underline">
            {course.code} · {course.name}
          </Link>
        </h2>
        <Badge>{t(`dataMode.${course.data_mode}`)}</Badge>
        <span className="text-ink-muted">{t("term", { term: course.term })}</span>
        <span className="ml-auto text-ink-muted">{t(`role.${course.my_role}`)}</span>
      </div>
      <StatRow
        className="mt-3"
        label={t("statsLabel", { code: course.code })}
        stats={[
          { label: t("stats.students"), value: course.student_count },
          { label: t("stats.assignments"), value: course.assignment_count },
          { label: t("stats.toReview"), value: course.vivas_to_review },
        ]}
      />
    </section>
  );
}

/* Two course blocks in outline: a title bar, then three stat cells under an ink rule. */
function CourseListSkeleton() {
  return (
    <div aria-hidden="true" className="flex flex-col gap-6.5">
      {[0, 1].map((block) => (
        <div key={block}>
          <Skeleton className="w-[40%]" />
          <div className="mt-3 grid grid-cols-3 border-t border-b border-t-ink border-b-line">
            {[0, 1, 2].map((cell) => (
              <div key={cell} className="flex flex-col gap-3 pt-3 pr-4.5 pb-3.5 [&:not(:first-child)]:pl-4.5">
                <Skeleton className="w-[50%]" />
                <Skeleton className="w-[20%]" />
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
