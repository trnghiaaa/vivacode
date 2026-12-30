"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { DeleteButton } from "@/components/delete-button";
import { LoadingState, SkeletonLines } from "@/components/page-states";
import { SectionHeading } from "@/components/section-heading";
import { TeamAuthors } from "@/features/teams/team-authors";
import { TeamFrame } from "@/features/teams/team-frame";
import { TeamMembers } from "@/features/teams/team-members";
import { TeamRepository } from "@/features/teams/team-repository";
import { assignmentQueryKey } from "@/lib/api/assignments";
import { ApiError } from "@/lib/api/client";
import { useLeaveDeleted } from "@/lib/api/deleted";
import { useJob } from "@/lib/api/jobs";
import { peopleQueryKey } from "@/lib/api/people";
import { teamQueryKey, useAuthors, useDeleteTeam, useRetryImport } from "@/lib/api/teams";
import type { Job, TeamDetail } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * L7 · Team and repo setup, /teams/[teamId] (design section 13). The
 * lecturer's page for one team; tutors see it read-only (M1).
 *
 * 1 · Members, 2 · Repository, 3 · Import, 4 · Author mapping, then the
 * paths the analysis skips for this team and, for lecturers, Delete team (M2).
 * The page follows the team's import job; the Git authors show once an import
 * has succeeded (an import saves them only at its end). Once the team is
 * deleted, back to the assignment (L5).
 */
export function TeamSetup({ teamId }: { teamId: string }) {
  const t = useTranslations("team.delete");
  const { leaving, leave } = useLeaveDeleted();
  if (leaving) {
    return (
      <LoadingState label={leaving.message} className="mt-0">
        <SkeletonLines lines={8} />
      </LoadingState>
    );
  }

  const deleted = ({ name, course, assignment }: TeamDetail) =>
    leave({
      href: `/assignments/${assignment.id}`,
      message: t("done", { team: name }),
      keep: assignmentQueryKey(assignment.id),
      // The people list (L3) names each student's teams.
      forget: peopleQueryKey(course.id),
    });

  return (
    <TeamFrame teamId={teamId} skeleton={<SkeletonLines lines={8} />}>
      {(team) => <Setup key={team.id} team={team} onDeleted={() => deleted(team)} />}
    </TeamFrame>
  );
}

/**
 * The Git authors exist once an import has succeeded: during a re-import, or
 * after one fails, they are the last good import's, like the map (L8).
 */
const authorsReady = (team: TeamDetail, job: Job | null) =>
  team.repository !== null && (team.repository.imported_at !== null || job?.status === "done");

/** The server refuses to save a mapping while an import is queued or running (409). */
const importing = (job: Job | null) => job?.status === "queued" || job?.status === "running";

function Setup({ team, onDeleted }: { team: TeamDetail; onDeleted: () => void }) {
  const [jobId, setJobId] = useState<string | undefined>(team.import_job?.id);
  const job = useJob(jobId, teamQueryKey(team.id));
  const retry = useRetryImport({ id: team.id, assignmentId: team.assignment.id });
  const tErrors = useTranslations("apiErrors");
  const currentJob = job.data ?? null;
  const authors = useAuthors(team.id, team.repository?.id, authorsReady(team, currentJob));

  return (
    <>
      <TeamMembers team={team} />
      <TeamRepository
        team={team}
        job={currentJob}
        retrying={retry.isPending}
        retryError={retry.error ? retryMessage(retry.error, tErrors) : null}
        onStarted={(id) => {
          retry.reset();
          setJobId(id);
        }}
        onRetry={(id) =>
          retry.mutate(id, {
            onSuccess: (started) => setJobId(started.id),
            onError: (error) => {
              if (error instanceof ApiError && error.code === "unauthenticated") {
                window.location.assign(signInPathFor(window.location.pathname));
              }
            },
          })
        }
      />
      <TeamAuthors team={team} authors={authors} importing={importing(currentJob)} />
      <ExcludedPaths team={team} />
      {team.my_role === "tutor" ? null : <DeleteTeam team={team} onDeleted={onDeleted} />}
    </>
  );
}

/**
 * Why Retry was refused, in words safe to show: the server's own message for a
 * refusal such as "This job has reached the maximum of 3 retries." (409).
 */
function retryMessage(error: Error, tErrors: (key: "network_error" | "internal_error") => string) {
  if (!(error instanceof ApiError)) return tErrors("internal_error");
  if (error.code === "network_error") return tErrors("network_error");
  return error.hasServerMessage ? error.message : tErrors("internal_error");
}

/* Every path the analysis skips for this team: the assignment's, this team's, and the repo's .vivaignore (M3). */
function ExcludedPaths({ team }: { team: TeamDetail }) {
  const t = useTranslations("team.exclude");
  const own = [...team.assignment.exclude_patterns, ...(team.repository?.exclude_patterns ?? [])];
  const vivaignore = team.repository?.vivaignore ?? [];
  const parts = [...own, ...(vivaignore.length > 0 ? [t("vivaignore", { paths: vivaignore.join(" · ") })] : [])];
  return (
    <section aria-labelledby="exclude-title">
      <SectionHeading>
        <span id="exclude-title">{t("title")}</span>
      </SectionHeading>
      <p className="m-0 mt-3 font-mono text-13 text-ink-soft">{parts.length > 0 ? parts.join(" · ") : t("none")}</p>
    </section>
  );
}

function DeleteTeam({ team, onDeleted }: { team: TeamDetail; onDeleted: () => void }) {
  const t = useTranslations("team.delete");
  const deleteTeam = useDeleteTeam({ id: team.id, assignmentId: team.assignment.id });
  return (
    <section aria-labelledby="delete-team-title">
      <SectionHeading>
        <span id="delete-team-title">{t("title")}</span>
      </SectionHeading>
      <p className="m-0 mt-4 mb-3 text-ink-soft">{t("body")}</p>
      <DeleteButton
        label={t("submit")}
        title={t("confirmTitle", { team: team.name })}
        description={t("confirmBody", { assignment: team.assignment.title })}
        onDelete={async () => {
          await deleteTeam.mutateAsync();
          onDeleted();
        }}
      />
    </section>
  );
}
