"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Breadcrumbs, PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/page-states";
import { useTeam } from "@/lib/api/teams";
import { useIsDeleting } from "@/lib/api/deleted";
import type { TeamDetail } from "@/lib/api/types";

/*
 * TeamFrame: the top of Team and repo setup (L7) and the states before the
 * team is there. The authorship map (L8) is drawn on the server, with its
 * own header.
 *
 * - Breadcrumb: Courses / course code / assignment / team.
 * - Header: the team's name, then its assignment and member count.
 * - Until the team loads, exactly one of loading, not found or error shows.
 */
export function TeamFrame({
  teamId,
  skeleton,
  children,
}: {
  teamId: string;
  skeleton: React.ReactNode;
  children: (team: TeamDetail) => React.ReactNode;
}) {
  const t = useTranslations("team");
  const tErrors = useTranslations("apiErrors");
  const team = useTeam(teamId);
  const deleting = useIsDeleting(teamId);

  // While it is being deleted, a reload can already find it gone: what is shown stays until the delete answers.
  const failed = team.isError && (team.data === undefined || !deleting);

  if (team.isPending || (failed && team.isFetching)) {
    return (
      <LoadingState label={t("loading")} className="mt-0">
        <div aria-hidden="true">
          <Skeleton className="h-8 w-[20%]" />
          <Skeleton className="mt-2.5 w-[30%]" />
          <div className="mt-8">{skeleton}</div>
        </div>
      </LoadingState>
    );
  }

  if (failed) {
    // 404 also stands in for "not yours" (design section 12).
    if (team.error.code === "not_found") {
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
        onRetry={() => void team.refetch()}
        requestId={team.error.code === "internal_error" ? (team.error.requestId ?? undefined) : undefined}
      >
        {tErrors(team.error.code === "network_error" ? "network_error" : "internal_error")}
      </ErrorState>
    );
  }

  return (
    <>
      <TeamHeader team={team.data} />
      {children(team.data)}
    </>
  );
}

function TeamHeader({ team }: { team: TeamDetail }) {
  const t = useTranslations("team");
  const tNav = useTranslations("nav");
  const crumbs = [
    { label: tNav("courses"), href: "/courses" },
    { label: team.course.code, href: `/courses/${team.course.id}` },
    { label: team.assignment.title, href: `/assignments/${team.assignment.id}` },
    { label: team.name },
  ];
  return (
    <>
      <Breadcrumbs items={crumbs} />
      <PageHeader title={team.name} meta={t("meta", { assignment: team.assignment.title, count: team.members.length })} />
    </>
  );
}
