"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Field } from "@/components/form-field";
import { JobProgress, type JobStep } from "@/components/job-progress";
import { Notice } from "@/components/notice";
import { SectionHeading } from "@/components/section-heading";
import { ApiError } from "@/lib/api/client";
import { useSaveRepository } from "@/lib/api/teams";
import type { CommitChoice, CommitKind, Job, SaveRepositoryRequest, TeamDetail } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDateTime } from "@/lib/time";

/*
 * 2 · Repository and 3 · Import, on Team and repo setup (L7, M3).
 *
 * - The GitHub URL, an optional read-only token (never shown again once
 *   saved; it can be kept, replaced or removed), the commit to assess, an
 *   optional template commit for starter code, and extra paths to skip for
 *   this team (at most 200, one per line, each up to 255 characters).
 * - Import (or Re-import) saves them and starts the import job. Re-importing
 *   replaces the team's questions, so once there are questions it asks
 *   first; once a member has started a viva it is no longer possible.
 * - The import's steps follow the job, checked every 2 seconds. "Picking hot
 *   spots" waits while Git authors are unmapped (M4). A failure shows its
 *   plain message and Retry. While a re-import runs or after it fails, the
 *   last successful import stays in use and is labelled as such; its commit
 *   only shows in the picker once an import has succeeded. Retry is for
 *   lecturers only, at most 3 times: the server
 *   says so when no retry is left).
 * - Tutors see the repository read-only, and the import without Retry.
 */

const COMMIT_KINDS = ["before_deadline", "branch", "tag", "hash"] as const satisfies readonly CommitKind[];

const GITHUB_URL = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+?(\.git)?\/?$/i;
const HASH = /^[0-9a-f]{7,40}$/i;
/** SaveRepositoryRequest.exclude_patterns limits. */
const MAX_PATTERNS = 200;
const MAX_PATTERN_LENGTH = 255;

/** The textarea's lines as the server keeps them: trimmed, without blanks or repeats. */
const patternsOf = (text: string) => [...new Set(text.split("\n").map((line) => line.trim()).filter(Boolean))];

type Outcome = { tone: "info" | "error"; message: string; requestId?: string | null };

export function TeamRepository({
  team,
  job,
  unmappedAuthors,
  retrying,
  retryError,
  onStarted,
  onRetry,
}: {
  team: TeamDetail;
  /** The import job the page follows. */
  job: Job | null;
  unmappedAuthors: number;
  retrying: boolean;
  /** Why the last Retry was refused, for example no retries left. */
  retryError: string | null;
  onStarted: (jobId: string) => void;
  onRetry: (jobId: string) => void;
}) {
  const t = useTranslations("team");
  const canManage = team.my_role !== "tutor";

  return (
    <>
      <section aria-labelledby="repo-title">
        <SectionHeading>
          <span id="repo-title">{t("repo.title")}</span>
        </SectionHeading>
        <RepositoryForm
          team={team}
          canManage={canManage}
          // The assessed commit belongs to the last successful import: only name it as the current choice once nothing newer is pending or failed.
          showAssessed={!job || job.status === "done"}
          onStarted={onStarted}
        />
      </section>

      <section aria-labelledby="import-title">
        <SectionHeading
          aside={
            // Once a commit has been assessed, the map (L8) has something to show.
            team.repository?.assessed ? <Link href={`/teams/${team.id}/authorship`}>{t("import.openMap")}</Link> : undefined
          }
        >
          <span id="import-title">{t("import.title")}</span>
        </SectionHeading>
        <ImportProgress
          team={team}
          job={job}
          unmappedAuthors={unmappedAuthors}
          canRetry={canManage}
          retrying={retrying}
          retryError={retryError}
          onRetry={onRetry}
        />
      </section>
    </>
  );
}

function RepositoryForm({
  team,
  canManage,
  showAssessed,
  onStarted,
}: {
  team: TeamDetail;
  canManage: boolean;
  showAssessed: boolean;
  onStarted: (jobId: string) => void;
}) {
  const t = useTranslations("team.repo");
  const tTeam = useTranslations("team");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const save = useSaveRepository({ id: team.id, assignmentId: team.assignment.id });
  const repo = team.repository;
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [confirming, setConfirming] = useState<SaveRepositoryRequest | null>(null);

  const schema = useMemo(
    () =>
      z
        .object({
          url: z.string().trim().min(1, t("urlRequired")).regex(GITHUB_URL, t("urlInvalid")),
          token: z.string(),
          clearToken: z.boolean(),
          kind: z.enum(COMMIT_KINDS),
          value: z.string().trim(),
          template: z.string().trim().refine((v) => v === "" || HASH.test(v), t("hashInvalid")),
          extra: z
            .string()
            .refine((v) => patternsOf(v).length <= MAX_PATTERNS, t("extraTooMany", { max: MAX_PATTERNS }))
            .refine((v) => patternsOf(v).every((p) => p.length <= MAX_PATTERN_LENGTH), t("extraTooLong", { max: MAX_PATTERN_LENGTH })),
        })
        .superRefine((values, ctx) => {
          if (values.kind === "before_deadline") return;
          if (!values.value) {
            ctx.addIssue({ code: "custom", path: ["value"], message: t(`valueRequired.${values.kind}`) });
          } else if (values.kind === "hash" && !HASH.test(values.value)) {
            ctx.addIssue({ code: "custom", path: ["value"], message: t("hashInvalid") });
          }
        }),
    [t],
  );
  type Values = z.infer<typeof schema>;

  const {
    register,
    handleSubmit,
    setError,
    setFocus,
    resetField,
    control,
    formState: { errors },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      url: repo?.url ?? "",
      token: "",
      clearToken: false,
      kind: repo?.commit.kind ?? "before_deadline",
      value: repo?.commit.value ?? "",
      template: repo?.template_commit ?? "",
      extra: (repo?.exclude_patterns ?? []).join("\n"),
    },
  });
  const kind = useWatch({ control, name: "kind" });
  const clearToken = useWatch({ control, name: "clearToken" });

  const locked = repo !== null && team.viva_started;
  const readOnly = !canManage || locked;
  const busy = save.isPending;

  function start(body: SaveRepositoryRequest) {
    setOutcome(null);
    save.mutate(body, {
      onSuccess: (job) => {
        // The token is never shown again once saved.
        resetField("token");
        resetField("clearToken");
        onStarted(job.id);
        setOutcome({ tone: "info", message: tTeam("done.importing") });
      },
      onError: (error) => {
        if (!(error instanceof ApiError)) {
          setOutcome({ tone: "error", message: tErrors("internal_error") });
          return;
        }
        if (error.code === "unauthenticated") {
          window.location.assign(signInPathFor(window.location.pathname));
          return;
        }
        // The server's field keys (validation_error) and the inputs they belong to.
        const fields = {
          url: "url",
          token: "token",
          commit: "value",
          "commit.value": "value",
          template_commit: "template",
          exclude_patterns: "extra",
        } as const;
        const named = (Object.keys(fields) as (keyof typeof fields)[]).filter((key) => error.fields[key]);
        for (const key of named) setError(fields[key], { message: error.fields[key] });
        if (named.length > 0) {
          setFocus(fields[named[0]!]);
          return;
        }
        setOutcome({
          tone: "error",
          message:
            error.code === "network_error"
              ? tErrors("network_error")
              : error.hasServerMessage
                ? error.message
                : tErrors("internal_error"),
          requestId: error.code === "internal_error" ? error.requestId : null,
        });
      },
    });
  }

  const onSubmit = handleSubmit((values) => {
    const commit: CommitChoice =
      values.kind === "before_deadline" ? { kind: "before_deadline", value: null } : { kind: values.kind, value: values.value };
    const body: SaveRepositoryRequest = {
      url: values.url,
      // Left out keeps the saved token; "" removes it; a new one replaces it.
      ...(values.clearToken ? { token: "" } : values.token ? { token: values.token } : {}),
      commit,
      template_commit: values.template || null,
      exclude_patterns: patternsOf(values.extra),
    };
    // Re-importing replaces the team's questions: ask first when there are some.
    if (team.questions_generated) setConfirming(body);
    else start(body);
  });

  const assessed =
    showAssessed && repo?.assessed && repo.commit.kind === "before_deadline"
      ? t("assessed", {
          choice: t("kinds.before_deadline"),
          sha: repo.assessed.sha.slice(0, 7),
          // A commit can be from any year, unlike the recent times elsewhere on the page.
          date: formatDateTime(repo.assessed.committed_at, { withYear: true }),
        })
      : t("kinds.before_deadline");

  return (
    <form noValidate onSubmit={onSubmit} aria-busy={busy} className="mt-4 flex flex-col gap-4">
      {outcome ? (
        <Notice tone={outcome.tone} status={outcome.tone === "info"}>
          {outcome.message}
          {outcome.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span> : null}
        </Notice>
      ) : null}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-[2fr_1fr]">
        <Field id="repo-url" label={t("url")} error={errors.url?.message}>
          <Input
            type="url"
            placeholder={t("urlPlaceholder")}
            autoComplete="off"
            spellCheck={false}
            readOnly={readOnly}
            {...register("url")}
          />
        </Field>
        {canManage ? (
          <div className="flex flex-col gap-2">
            <Field
              id="repo-token"
              label={t("token")}
              help={repo?.has_token ? t("tokenSaved") : t("tokenHelp")}
              error={errors.token?.message}
            >
              <Input
                type="password"
                autoComplete="off"
                placeholder={repo?.has_token && !clearToken ? "••••••••••••" : undefined}
                readOnly={readOnly || clearToken}
                {...register("token")}
              />
            </Field>
            {repo?.has_token && !readOnly ? <CheckboxField label={t("tokenClear")} {...register("clearToken")} /> : null}
          </div>
        ) : (
          <span aria-hidden="true" className="hidden md:block" />
        )}
        <Field id="repo-commit" label={t("commit")}>
          <NativeSelect disabled={readOnly} {...register("kind")}>
            {COMMIT_KINDS.map((k) => (
              <NativeSelectOption key={k} value={k}>
                {k === "before_deadline" ? assessed : t(`kinds.${k}`)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Field>
        {kind !== "before_deadline" ? (
          <Field id="repo-commit-value" label={t(`value.${kind}`)} error={errors.value?.message}>
            <Input autoComplete="off" spellCheck={false} readOnly={readOnly} {...register("value")} />
          </Field>
        ) : (
          <span aria-hidden="true" className="hidden md:block" />
        )}
        <Field id="repo-template" label={t("template")} error={errors.template?.message}>
          <Input
            placeholder={readOnly ? undefined : t("templatePlaceholder")}
            autoComplete="off"
            spellCheck={false}
            readOnly={readOnly}
            {...register("template")}
          />
        </Field>
      </div>
      <Field id="repo-extra" label={t("extra")} help={t("extraHelp")} error={errors.extra?.message}>
        <Textarea mono rows={3} spellCheck={false} readOnly={readOnly} {...register("extra")} />
      </Field>

      {canManage ? (
        locked ? (
          <p className="m-0 text-ink-muted">{t("reimportLocked")}</p>
        ) : (
          <div className="flex flex-wrap items-center gap-4">
            <Button type="submit" variant={repo ? "secondary" : "primary"} disabled={busy}>
              {busy ? t("starting") : repo ? t("reimport") : t("import")}
            </Button>
            {repo ? <span className="text-ink-muted">{t("reimportNote")}</span> : null}
          </div>
        )
      ) : null}

      <ConfirmDialog
        open={confirming !== null}
        onOpenChange={(isOpen) => {
          if (!isOpen) setConfirming(null);
        }}
        title={t("confirmTitle", { team: team.name })}
        description={t("confirmBody")}
        confirmLabel={t("confirm")}
        onConfirm={() => {
          if (confirming) start(confirming);
        }}
      />
    </form>
  );
}

function ImportProgress({
  team,
  job,
  unmappedAuthors,
  canRetry,
  retrying,
  retryError,
  onRetry,
}: {
  team: TeamDetail;
  job: Job | null;
  unmappedAuthors: number;
  canRetry: boolean;
  retrying: boolean;
  retryError: string | null;
  onRetry: (jobId: string) => void;
}) {
  const t = useTranslations("team.import");
  const tJob = useTranslations("job");

  if (!job) {
    return (
      <p className="m-0 mt-4 text-ink-muted">
        {team.repository?.imported_at ? t("importedAt", { date: formatDateTime(team.repository.imported_at) }) : t("none")}
      </p>
    );
  }

  const current = job.current_step ? job.steps.indexOf(job.current_step) : -1;
  // The last step, picking hot spots, needs every Git author mapped (M4, M5).
  const waiting = job.status === "running" && job.current_step === "picking_hot_spots" && unmappedAuthors > 0;
  const steps: JobStep[] = job.steps.map((name, i) => {
    const done = job.status === "done" || i < current;
    const here = i === current && job.status !== "done";
    return {
      label: tJob.has(`stepNames.${name}`) ? tJob(`stepNames.${name}`) : name.replaceAll("_", " "),
      state: done
        ? "done"
        : here && job.status === "failed"
          ? "failed"
          : here && job.status === "running" && !waiting
            ? "running"
            : "waiting",
      detail: here && waiting ? t("waitsForMapping") : undefined,
    };
  });

  const repo = team.repository;
  return (
    <div className="mt-4">
      {job.status === "done" && repo?.imported_at ? (
        <p className="m-0 text-ink-muted">{t("importedAt", { date: formatDateTime(repo.imported_at) })}</p>
      ) : repo?.assessed && repo.imported_at ? (
        // A re-import is under way or failed: the last good one is still what the map and questions use.
        <p className="m-0 text-ink-muted">
          {t("lastGood", {
            sha: repo.assessed.sha.slice(0, 7),
            date: formatDateTime(repo.assessed.committed_at, { withYear: true }),
            imported: formatDateTime(repo.imported_at),
          })}
        </p>
      ) : null}
      <JobProgress
        steps={steps}
        progress={job.status === "queued" || (job.status === "running" && !waiting) ? job.progress : undefined}
        error={
          job.status === "failed" ? (
            <>
              {t("failed", { message: job.error ?? "" })}{" "}
              {canRetry ? (
                <Button variant="link" disabled={retrying} onClick={() => onRetry(job.id)}>
                  {retrying ? t("retrying") : t("retry")}
                </Button>
              ) : null}
              {retryError ? <span className="mt-1 block">{retryError}</span> : null}
            </>
          ) : undefined
        }
      />
    </div>
  );
}
