"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { DataTable, type Column } from "@/components/data-table";
import { InlinePanel } from "@/components/inline-panel";
import { JobProgress, type JobStep } from "@/components/job-progress";
import { Notice } from "@/components/notice";
import { EmptyState, TableSkeleton } from "@/components/page-states";
import { StatRow } from "@/components/stat-row";
import { StatusLegend } from "@/components/status-marker";
import { StatusPipeline, StatusPipelineHeader } from "@/components/status-pipeline";
import { AddTeamForm } from "@/features/assignments/add-team-form";
import { AssignmentFrame } from "@/features/assignments/assignment-frame";
import { ImportTeams } from "@/features/assignments/import-teams";
import { OpenVivasForm } from "@/features/assignments/open-vivas-form";
import { assignmentQueryKey, useGenerateQuestions, useRetryJob } from "@/lib/api/assignments";
import { ApiError } from "@/lib/api/client";
import { useJob } from "@/lib/api/jobs";
import type { AssignmentDetail, Job, PipelineStepKey, TeamPipeline } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * L5 · Assignment overview, /assignments/[assignmentId] (design section 13).
 *
 * - The header and tabs come from AssignmentFrame, with Teams current.
 * - Numbers: repos imported, questions approved, vivas done, reviewed.
 * - Actions: Add team and Import teams from CSV (lecturers; tutors are
 *   read-only on teams, M1); Generate questions for every team that is
 *   ready (lecturers and tutors); Open vivas (lecturers).
 * - A row per team: name (opens Team and repo setup, L7), members, and its
 *   pipeline: Repo added → Analysed → Authors mapped → Questions generated →
 *   Questions approved → Vivas done → Reviewed. Under it, one line: a failed
 *   job with Retry (or Re-import, once its retries are used up), a repo with no
 *   student commits, Git authors still to map, or how many vivas are done.
 * - While a step is in progress the assignment is checked every 2 seconds;
 *   a question generation job shows its own steps until it ends.
 */

const STEPS: readonly PipelineStepKey[] = [
  "repo_added",
  "analysed",
  "authors_mapped",
  "questions_generated",
  "questions_approved",
  "vivas_done",
  "reviewed",
];

type Panel = "add" | "import" | "open";
type Outcome = { tone: "info" | "error"; content: React.ReactNode; requestId?: string | null };

/**
 * Questions are generated for the whole assignment once (M6). A team is ready
 * for that while its authors are mapped and it has no questions yet. A failed
 * job is retried from its panel instead; once its retries are used up, pools are
 * built one student at a time with Generate pool on Questions (L9).
 */
const isReady = (team: TeamPipeline) =>
  team.steps.authors_mapped === "done" && team.steps.questions_generated === "not_started";

/**
 * After the generation job has finished, a team is marked failed when a member
 * still has no questions (added later, or skipped by the job). Generating
 * again doesn't help: their pools are built one student at a time with
 * Regenerate pool on Questions (L9). A team with no Git authors is left out: it
 * needs another commit first, as its own line says.
 */
const needsPools = (team: TeamPipeline, assignment: AssignmentDetail) =>
  team.steps.questions_generated === "failed" &&
  team.steps.authors_mapped !== "failed" &&
  assignment.generate_job?.status !== "failed";

export function AssignmentOverview({ assignmentId }: { assignmentId: string }) {
  const t = useTranslations("assignment");
  const columns = [t("columns.team"), t("columns.members"), t("columns.pipeline")];
  return (
    <AssignmentFrame
      assignmentId={assignmentId}
      section="teams"
      skeleton={<TableSkeleton columns={columns} rows={4} gridClassName="grid-cols-[90px_110px_1fr]" />}
    >
      {(assignment) => <Teams assignment={assignment} />}
    </AssignmentFrame>
  );
}

function Teams({ assignment }: { assignment: AssignmentDetail }) {
  const t = useTranslations("assignment");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const canManage = assignment.my_role !== "tutor";

  const generate = useGenerateQuestions(assignment.id);
  const retryJob = useRetryJob(assignment.id);

  const [panel, setPanel] = useState<Panel | null>(null);
  const returnFocus = useRef<Panel | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const importButton = useRef<HTMLButtonElement>(null);
  const openButton = useRef<HTMLButtonElement>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  /** The generation job this page follows: one it started, or one already running when it opened. */
  const [jobId, setJobId] = useState<string | undefined>(assignment.generate_job?.id);
  const job = useJob(jobId, assignmentQueryKey(assignment.id));

  // When a panel closes, put focus back on the button that opened it.
  useEffect(() => {
    if (panel === null && returnFocus.current) {
      const opener = { add: addButton, import: importButton, open: openButton }[returnFocus.current];
      opener.current?.focus();
      returnFocus.current = null;
    }
  }, [panel]);

  function openPanel(which: Panel) {
    setOutcome(null);
    setPanel(which);
  }

  function closePanel() {
    returnFocus.current = panel;
    setPanel(null);
  }

  function failed(error: unknown) {
    if (error instanceof ApiError && error.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname));
      return;
    }
    const apiError = error instanceof ApiError ? error : null;
    setOutcome({
      tone: "error",
      content:
        apiError?.code === "network_error"
          ? tErrors("network_error")
          : apiError?.code === "rate_limited"
            ? tErrors("rate_limited")
            : apiError?.hasServerMessage
              ? apiError.message
              : tErrors("internal_error"),
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
    });
  }

  const currentJob = job.data;
  const generating = currentJob?.status === "queued" || currentJob?.status === "running" || generate.isPending;
  const readyCount = assignment.teams.filter(isReady).length;
  const needPoolsCount = assignment.teams.filter((team) => needsPools(team, assignment)).length;
  // `students` lists the whole course; only those in a team of this assignment can have a viva.
  const inTeams = assignment.students.filter((s) => s.team || s.viva_open);
  const allOpen = inTeams.length > 0 && inTeams.every((s) => s.viva_open);
  const { progress } = assignment;

  function startGeneration() {
    setOutcome(null);
    generate.mutate(undefined, { onSuccess: (started) => setJobId(started.id), onError: failed });
  }

  function retry(jobToRetry: string) {
    setOutcome(null);
    retryJob.mutate(jobToRetry, {
      onSuccess: (started) => {
        // A retried generation is followed here; a retried import shows in its team's row.
        if (started.type === "generate") setJobId(started.id);
        else setOutcome({ tone: "info", content: t("done.retrying") });
      },
      onError: failed,
    });
  }

  return (
    <>
      <StatRow
        className="mt-5"
        label={t("stats.label", { title: assignment.title })}
        stats={[
          {
            label: t("stats.repos"),
            value: progress.repos_imported.done,
            unit: t("stats.reposOf", { total: progress.repos_imported.total }),
          },
          {
            label: t("stats.questions"),
            value: progress.questions_approved.done,
            unit: t("stats.questionsOf", { total: progress.questions_approved.total }),
          },
          {
            label: t("stats.vivas"),
            value: progress.vivas_done.done,
            unit: t("stats.vivasOf", { total: progress.vivas_done.total }),
          },
          {
            label: t("stats.reviewed"),
            value: progress.vivas_reviewed.done,
            unit: t("stats.reviewedOf", { total: progress.vivas_reviewed.total }),
          },
        ]}
      />

      <div className="mt-5.5 flex flex-wrap items-center gap-2.5">
        {canManage && panel === null ? (
          <>
            <Button ref={addButton} variant="secondary" onClick={() => openPanel("add")}>
              {t("addTeam")}
            </Button>
            <Button ref={importButton} variant="secondary" onClick={() => openPanel("import")}>
              {t("importTeams")}
            </Button>
          </>
        ) : null}
        <span className="ml-auto text-ink-muted">
          {generating
            ? null
            : readyCount > 0
              ? t("readyCount", { count: readyCount })
              : needPoolsCount > 0
                ? t.rich("needPools", {
                    count: needPoolsCount,
                    link: (chunks) => <Link href={`/assignments/${assignment.id}/questions`} className="underline">{chunks}</Link>,
                  })
                : t("readyNone")}
        </span>
        <Button variant="secondary" disabled={generating || readyCount === 0} onClick={startGeneration}>
          {generating ? t("generating") : t("generate")}
        </Button>
        {canManage && !allOpen && inTeams.length > 0 && panel !== "open" ? (
          <Button ref={openButton} onClick={() => openPanel("open")}>
            {t("openVivas")}
          </Button>
        ) : null}
      </div>

      {panel === "add" ? (
        <InlinePanel title={t("addForm.title")} onCancel={closePanel} className="mt-4">
          <AddTeamForm
            assignmentId={assignment.id}
            onAdded={(team) => {
              closePanel();
              setOutcome({
                tone: "info",
                content: t.rich("done.teamAdded", {
                  name: team.name,
                  link: (chunks) => <Link href={`/teams/${team.id}`}>{chunks}</Link>,
                }),
              });
            }}
          />
        </InlinePanel>
      ) : panel === "import" ? (
        <InlinePanel title={t("importForm.title")} onCancel={closePanel} className="mt-4">
          <ImportTeams
            assignmentId={assignment.id}
            onImported={(result) => {
              closePanel();
              setOutcome({ tone: "info", content: t("done.imported", result) });
            }}
          />
        </InlinePanel>
      ) : panel === "open" ? (
        <InlinePanel title={t("openForm.title")} onCancel={closePanel} className="mt-4">
          <OpenVivasForm
            assignment={assignment}
            onOpened={(count) => {
              closePanel();
              setOutcome({ tone: "info", content: t("done.opened", { count }) });
            }}
          />
        </InlinePanel>
      ) : null}

      {currentJob ? (
        <GenerationJob
          job={currentJob}
          retrying={retryJob.isPending}
          onRetry={() => retry(currentJob.id)}
          assignmentId={assignment.id}
        />
      ) : null}

      {outcome ? (
        <Notice tone={outcome.tone} status={outcome.tone === "info"} className="mt-4">
          {outcome.content}
          {outcome.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}

      {assignment.teams.length === 0 ? (
        panel === "add" || panel === "import" ? null : canManage ? (
          <EmptyState title={t("emptyTitle")}>{t("emptyBody")}</EmptyState>
        ) : (
          <EmptyState title={t("emptyTutorTitle")}>{t("emptyTutorBody")}</EmptyState>
        )
      ) : (
        <>
          <StatusLegend className="mt-4.5" />
          <TeamsTable
            teams={assignment.teams}
            canRetry={canManage}
            retrying={retryJob.isPending}
            onRetry={retry}
          />
        </>
      )}
    </>
  );
}

/* The generation job's steps while it runs; its error and Retry if it failed; a pointer to Questions when done or out of retries. */
function GenerationJob({
  job,
  retrying,
  onRetry,
  assignmentId,
}: {
  job: Job;
  retrying: boolean;
  onRetry: () => void;
  assignmentId: string;
}) {
  const t = useTranslations("assignment");
  const tJob = useTranslations("job");

  if (job.status === "done") {
    return (
      <Notice status className="mt-4">
        {t.rich("job.done", { link: (chunks) => <Link href={`/assignments/${assignmentId}/questions`}>{chunks}</Link> })}
      </Notice>
    );
  }

  const current = job.current_step ? job.steps.indexOf(job.current_step) : -1;
  const steps: JobStep[] = job.steps.map((name, i) => ({
    label: tJob.has(`stepNames.${name}`) ? tJob(`stepNames.${name}`) : name.replaceAll("_", " "),
    state:
      job.status === "queued" || i > current
        ? "waiting"
        : i < current
          ? "done"
          : job.status === "failed"
            ? "failed"
            : "running",
  }));

  return (
    <section aria-label={t("job.title")} className="mt-4 border border-line bg-surface px-5.5 py-4">
      <h2 className="type-panel-title">{t("job.title")}</h2>
      <JobProgress
        steps={steps}
        progress={job.status === "failed" ? undefined : job.progress}
        error={
          job.status === "failed" ? (
            <>
              {t("job.failed", { message: job.error ?? "" })}{" "}
              {job.retries_left > 0 ? (
                <Button variant="link" disabled={retrying} onClick={onRetry}>
                  {retrying ? t("retrying") : t("retry")}
                </Button>
              ) : (
                t.rich("job.noRetries", {
                  link: (chunks) => <Link href={`/assignments/${assignmentId}/questions`} className="underline">{chunks}</Link>,
                })
              )}
            </>
          ) : undefined
        }
      />
    </section>
  );
}

function TeamsTable({
  teams,
  canRetry,
  retrying,
  onRetry,
}: {
  teams: TeamPipeline[];
  canRetry: boolean;
  retrying: boolean;
  onRetry: (jobId: string) => void;
}) {
  const t = useTranslations("assignment");
  const stepLabels = STEPS.map((step) => t(`steps.${step}`));

  const columns: Column<TeamPipeline>[] = [
    {
      key: "team",
      header: t("columns.team"),
      headClassName: "w-[90px]",
      cell: (team) => (
        <Link href={`/teams/${team.id}`} className="font-semibold">
          {team.name}
        </Link>
      ),
    },
    {
      key: "members",
      header: t("columns.members"),
      headClassName: "w-[160px]",
      cell: (team) =>
        team.members.length > 0 ? (
          team.members.map((m) => m.name).join(", ")
        ) : (
          <span className="text-ink-muted">{t("noMembers")}</span>
        ),
    },
    {
      key: "pipeline",
      header: (
        <>
          <span className="sr-only">{t("columns.pipeline")}</span>
          <span aria-hidden="true">
            <StatusPipelineHeader labels={stepLabels} />
          </span>
        </>
      ),
      cell: (team) => {
        // One line under the cells: what went wrong, what blocks the team, or how far its vivas are.
        const noAuthors = team.steps.authors_mapped === "failed";
        const note = team.failed_job || noAuthors
          ? null
          : team.unmapped_authors > 0
            ? t("unmapped", { count: team.unmapped_authors })
            : team.vivas.total > 0
              ? t("vivasDone", { done: team.vivas.done, total: team.vivas.total })
              : null;
        return (
          <div className="flex flex-col gap-1.5">
            <StatusPipeline
              steps={STEPS.map((step, i) => ({ label: stepLabels[i]!, state: team.steps[step] }))}
              error={
                team.failed_job ? (
                  <>
                    <span aria-hidden="true">✕ </span>
                    {team.failed_job.message}{" "}
                    {!canRetry ? null : team.failed_job.retries_left > 0 ? (
                      <Button variant="link" disabled={retrying} onClick={() => onRetry(team.failed_job!.id)}>
                        {t("retry")}
                      </Button>
                    ) : (
                      t.rich("noRetries", {
                        link: (chunks) => <Link href={`/teams/${team.id}`} className="underline">{chunks}</Link>,
                      })
                    )}
                  </>
                ) : noAuthors ? (
                  <>
                    <span aria-hidden="true">✕ </span>
                    {t("noAuthors")}
                  </>
                ) : undefined
              }
            />
            {note ? <span className="text-ink-soft">{note}</span> : null}
          </div>
        );
      },
    },
  ];

  return (
    <DataTable
      className="mt-3"
      label={t("teamsLabel")}
      columns={columns}
      rows={teams}
      getRowKey={(team) => team.id}
    />
  );
}
