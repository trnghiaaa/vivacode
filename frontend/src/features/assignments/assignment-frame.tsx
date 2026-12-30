"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Breadcrumbs, PageHeader, SectionTabs } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/page-states";
import { useAssignment } from "@/lib/api/assignments";
import { useIsDeleting } from "@/lib/api/deleted";
import type { AssignmentDetail } from "@/lib/api/types";
import { formatDateTime } from "@/lib/time";

/*
 * AssignmentFrame: the top of every page inside an assignment (L5 Teams,
 * L9 Questions, L10 Vivas, L6 Settings) and the states before the assignment
 * is there.
 *
 * - Breadcrumb: Courses / course code / assignment title.
 * - Header: the title, then the deadline and the viva window.
 * - Tabs: Teams, Questions, Vivas, Settings. Tutors have no Settings tab,
 *   since assignment settings are for lecturers only (M1).
 * - Until the assignment loads, exactly one of loading, not found or error
 *   shows; the breadcrumb comes with the assignment.
 */

export type AssignmentSection = "teams" | "questions" | "vivas" | "settings";

export function AssignmentFrame({
  assignmentId,
  section,
  skeleton,
  children,
}: {
  assignmentId: string;
  section: AssignmentSection;
  /** The section's own content in outline, shown under the header's outline while loading. */
  skeleton: React.ReactNode;
  children: (assignment: AssignmentDetail) => React.ReactNode;
}) {
  const t = useTranslations("assignment");
  const tErrors = useTranslations("apiErrors");
  const assignment = useAssignment(assignmentId);
  const deleting = useIsDeleting(assignmentId);

  // While it is being deleted, a reload can already find it gone: what is shown stays until the delete answers.
  const failed = assignment.isError && (assignment.data === undefined || !deleting);

  if (assignment.isPending || (failed && assignment.isFetching)) {
    return (
      <LoadingState label={t("loading")} className="mt-0">
        <div aria-hidden="true">
          <Skeleton className="h-8 w-[30%]" />
          <Skeleton className="mt-2.5 w-[50%]" />
          <div className="mt-6 border-b border-line pb-2.5">
            <Skeleton className="w-[35%]" />
          </div>
          <div className="mt-6">{skeleton}</div>
        </div>
      </LoadingState>
    );
  }

  if (failed) {
    // 404 also stands in for "not yours" (design section 12).
    if (assignment.error.code === "not_found") {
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
        onRetry={() => void assignment.refetch()}
        requestId={assignment.error.code === "internal_error" ? (assignment.error.requestId ?? undefined) : undefined}
      >
        {tErrors(assignment.error.code === "network_error" ? "network_error" : "internal_error")}
      </ErrorState>
    );
  }

  return (
    <>
      <AssignmentHeader assignment={assignment.data} section={section} />
      {children(assignment.data)}
    </>
  );
}

function AssignmentHeader({ assignment, section }: { assignment: AssignmentDetail; section: AssignmentSection }) {
  const t = useTranslations("assignment");
  const tNav = useTranslations("nav");

  const base = `/assignments/${assignment.id}`;
  const sections: { id: AssignmentSection; href: string }[] = [
    { id: "teams", href: base },
    { id: "questions", href: `${base}/questions` },
    { id: "vivas", href: `${base}/vivas` },
    ...(assignment.my_role !== "tutor" ? [{ id: "settings" as const, href: `${base}/settings` }] : []),
  ];

  const courseCrumbs = [
    { label: tNav("courses"), href: "/courses" },
    { label: assignment.course.code, href: `/courses/${assignment.course.id}` },
  ];
  // On Teams the assignment itself is the current page; below it, the assignment links back.
  const crumbs =
    section === "teams"
      ? [...courseCrumbs, { label: assignment.title }]
      : [...courseCrumbs, { label: assignment.title, href: base }, { label: t(`tabs.${section}`) }];

  return (
    <>
      <Breadcrumbs items={crumbs} />
      <PageHeader
        title={assignment.title}
        meta={t("meta", {
          deadline: formatDateTime(assignment.deadline, { withYear: true }),
          start: formatDateTime(assignment.viva_opens_at),
          end: formatDateTime(assignment.viva_closes_at),
        })}
      />
      <SectionTabs
        items={sections.map((s) => ({ label: t(`tabs.${s.id}`), href: s.href, current: s.id === section }))}
      />
    </>
  );
}
