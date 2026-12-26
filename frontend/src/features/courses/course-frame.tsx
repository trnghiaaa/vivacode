"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Breadcrumbs, PageHeader, SectionTabs } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/page-states";
import { useCourse } from "@/lib/api/courses";
import type { CourseDetail } from "@/lib/api/types";

/*
 * CourseFrame: the top of every page inside a course (L2 Assignments, L3
 * People, L4 Settings) and the states before the course is there.
 *
 * - Header: code and name, the term, then its lecturers (owner marked) and
 *   tutors; the data mode badge on the right.
 * - Tabs: Assignments, People, Settings. Tutors have no Settings tab, since
 *   course settings are for lecturers only (M1).
 * - Until the course loads, exactly one of loading, not found or error
 *   shows. There is no code for the breadcrumb yet, so it comes with the course.
 * - Once it has loaded, a failed reload keeps the page (and what the person
 *   typed on it, or was just told), unless the course is no longer theirs.
 */

export type CourseSection = "assignments" | "people" | "settings";

export function CourseFrame({
  courseId,
  section,
  skeleton,
  children,
}: {
  courseId: string;
  section: CourseSection;
  /** The section's own content in outline, shown under the header's outline while loading. */
  skeleton: React.ReactNode;
  children: (course: CourseDetail) => React.ReactNode;
}) {
  const t = useTranslations("course");
  const tErrors = useTranslations("apiErrors");
  const course = useCourse(courseId);

  const failed = course.isError && (course.data === undefined || course.error.code === "not_found");

  if (course.isPending || (failed && course.isFetching)) {
    return (
      <LoadingState label={t("loading")} className="mt-0">
        <div aria-hidden="true">
          <Skeleton className="h-8 w-[45%]" />
          <Skeleton className="mt-2.5 w-[35%]" />
          <div className="mt-6 border-b border-line pb-2.5">
            <Skeleton className="w-[25%]" />
          </div>
          <div className="mt-6">{skeleton}</div>
        </div>
      </LoadingState>
    );
  }

  if (failed) {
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

  return (
    <>
      <CourseHeader course={course.data} section={section} />
      {children(course.data)}
    </>
  );
}

function CourseHeader({ course, section }: { course: CourseDetail; section: CourseSection }) {
  const t = useTranslations("course");
  const tNav = useTranslations("nav");
  const tCourses = useTranslations("courses");

  const lecturers = course.staff.filter((s) => s.role !== "tutor");
  const tutors = course.staff.filter((s) => s.role === "tutor");
  // The owner first, then co-owners in the order the server sends them.
  const lecturerNames = [...lecturers]
    .sort((a, b) => Number(b.role === "owner") - Number(a.role === "owner"))
    .map((s) => (s.role === "owner" ? t("owner", { name: s.display_name }) : s.display_name));
  const meta = [t("term", { term: course.term }), lecturerNames.join(", "), tutors.map((s) => s.display_name).join(", ")]
    .filter(Boolean)
    .join(" · ");

  const base = `/courses/${course.id}`;
  const sections: { id: CourseSection; href: string }[] = [
    { id: "assignments", href: base },
    { id: "people", href: `${base}/people` },
    ...(course.my_role !== "tutor" ? [{ id: "settings" as const, href: `${base}/settings` }] : []),
  ];

  // On Assignments the course itself is the current page; below it, the course links back.
  const crumbs =
    section === "assignments"
      ? [{ label: tNav("courses"), href: "/courses" }, { label: course.code }]
      : [{ label: tNav("courses"), href: "/courses" }, { label: course.code, href: base }, { label: t(`tabs.${section}`) }];

  return (
    <>
      <Breadcrumbs items={crumbs} />
      <PageHeader
        title={`${course.code} ${course.name}`}
        meta={meta}
        actions={<Badge>{tCourses(`dataMode.${course.data_mode}`)}</Badge>}
      />
      <SectionTabs
        items={sections.map((s) => ({ label: t(`tabs.${s.id}`), href: s.href, current: s.id === section }))}
      />
    </>
  );
}
