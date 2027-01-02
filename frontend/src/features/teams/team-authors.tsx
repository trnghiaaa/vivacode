"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import type { UseQueryResult } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Notice } from "@/components/notice";
import { ErrorState, LoadingState, TableSkeleton } from "@/components/page-states";
import { SectionHeading } from "@/components/section-heading";
import { ApiError } from "@/lib/api/client";
import { useSaveAuthors } from "@/lib/api/teams";
import type { GitAuthor, TeamDetail } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { cn } from "@/lib/utils";

/*
 * 4 · Author mapping, on Team and repo setup (L7, M4). Every Git name and
 * email the import found, with its commits and lines, mapped to a team
 * member or marked Ignore (a bot, for example). An unmapped author blocks
 * question generation, so its row is highlighted until it is mapped and
 * saved. Tutors see the mapping without changing it. When the import found no
 * authors at all (only template commits, for example), it says what to do.
 *
 * The server refuses a save while an import is queued or running (409), so
 * Save waits for the import to end; a student who left the team (422) or an
 * author the list no longer has (404) gets its own message.
 */

const IGNORE = "ignore";

type Choice = string; // a member id, IGNORE, or "" for not mapped
type Outcome = { tone: "info" | "error"; message: string; requestId?: string | null };

const choiceOf = (author: GitAuthor): Choice => (author.ignored ? IGNORE : (author.user_id ?? ""));

export function TeamAuthors({
  team,
  authors,
  importing,
}: {
  team: TeamDetail;
  /** The authors query, from the page, which knows when an import has made them. */
  authors: UseQueryResult<GitAuthor[], ApiError>;
  /** An import is queued or running, so the mapping cannot be saved yet. */
  importing: boolean;
}) {
  const t = useTranslations("team.authors");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  // Kept here, not in the form: the form remounts when the saved mapping comes back.
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  let body: React.ReactNode;
  // "None found" is the last import's result: not while a new one runs, and not after all
  // course data was deleted (L4), which clears `imported_at`.
  const nothingYet = authors.data?.length === 0 && (importing || !team.repository?.imported_at);
  if (!team.repository || nothingYet || (authors.isPending && !authors.isFetching)) {
    body = <p className="m-0 mt-4 text-ink-muted">{t("waiting")}</p>;
  } else if (authors.isPending || (authors.isError && authors.isFetching)) {
    body = (
      <LoadingState label={t("loading")}>
        <TableSkeleton columns={[t("columns.author"), t("columns.commits"), t("columns.lines"), t("columns.mapsTo")]} rows={3} />
      </LoadingState>
    );
  } else if (authors.isError) {
    body = (
      <ErrorState
        title={t("loadError")}
        onRetry={() => void authors.refetch()}
        requestId={authors.error?.code === "internal_error" ? (authors.error.requestId ?? undefined) : undefined}
      >
        {tErrors(authors.error?.code === "network_error" ? "network_error" : "internal_error")}
      </ErrorState>
    );
  } else if (authors.data!.length === 0) {
    body = (
      <Notice tone="error" className="mt-4">
        {t("none")}
      </Notice>
    );
  } else {
    // Remounts with the saved mapping each time the list comes back.
    body = (
      <MappingForm
        key={authors.data!.map(choiceOf).join("|")}
        team={team}
        authors={authors.data!}
        importing={importing}
        onReload={() => void authors.refetch()}
        onOutcome={setOutcome}
        saved={
          outcome ? (
            <Notice tone={outcome.tone} status={outcome.tone === "info"} className="mt-4">
              {outcome.message}
              {outcome.requestId ? (
                <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span>
              ) : null}
            </Notice>
          ) : null
        }
      />
    );
  }

  const list = authors.data ?? [];
  const mapped = list.filter((a) => choiceOf(a) !== "").length;

  return (
    <section aria-labelledby="authors-title">
      <SectionHeading
        aside={list.length > 0 ? <span className="text-ink-muted">{t("count", { mapped, total: list.length })}</span> : undefined}
      >
        <span id="authors-title">{t("title")}</span>
      </SectionHeading>
      {body}
    </section>
  );
}

function MappingForm({
  team,
  authors,
  importing,
  onReload,
  onOutcome,
  saved,
}: {
  team: TeamDetail;
  authors: GitAuthor[];
  importing: boolean;
  /** Loads the authors again, after the server no longer knew one of them. */
  onReload: () => void;
  onOutcome: (outcome: Outcome | null) => void;
  /** The last save's message, drawn under the table. */
  saved: React.ReactNode;
}) {
  const t = useTranslations("team.authors");
  const tTeam = useTranslations("team");
  const tErrors = useTranslations("apiErrors");
  const canManage = team.my_role !== "tutor";
  const repositoryId = team.repository!.id;
  const save = useSaveAuthors({ id: team.id, assignmentId: team.assignment.id }, repositoryId);
  const [choices, setChoices] = useState<Record<string, Choice>>(() =>
    Object.fromEntries(authors.map((a) => [a.id, choiceOf(a)])),
  );
  const memberName = (id: string) => team.members.find((m) => m.id === id)?.name ?? id;
  // Saved choices decide the highlight: a row stays marked until its mapping is saved.
  const savedUnmapped = (author: GitAuthor) => choiceOf(author) === "";

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    onOutcome(null);
    // Awaited rather than given callbacks: saving refreshes the list, which
    // remounts this form, and a remounted form's callbacks would not run.
    try {
      await save.mutateAsync({
        authors: authors.map((a) => {
          const choice = choices[a.id] ?? "";
          return { id: a.id, user_id: choice && choice !== IGNORE ? choice : null, ignored: choice === IGNORE };
        }),
      });
      onOutcome({ tone: "info", message: tTeam("done.mappingSaved") });
    } catch (error) {
      if (error instanceof ApiError && error.code === "unauthenticated") {
        window.location.assign(signInPathFor(window.location.pathname));
        return;
      }
      const apiError = error instanceof ApiError ? error : null;
      // 404: an author the server no longer has, so the list is loaded again.
      if (apiError?.code === "not_found") onReload();
      onOutcome({
        tone: "error",
        message:
          apiError?.code === "network_error"
            ? tErrors("network_error")
            : apiError?.code === "not_found"
              ? t("goneAuthor")
              : apiError?.code === "validation_error" && apiError.fields.authors
                ? apiError.fields.authors
                : apiError?.hasServerMessage
                  ? apiError.message
                  : tErrors("internal_error"),
        requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
      });
    }
  }

  return (
    <form noValidate onSubmit={(event) => void submit(event)} aria-busy={save.isPending}>
      <Table aria-label={t("label")} className="mt-1">
        <TableHeader>
          <TableRow>
            <TableHead className="pl-3">{t("columns.author")}</TableHead>
            <TableHead className="w-[90px] text-right">{t("columns.commits")}</TableHead>
            <TableHead className="w-[90px] text-right">{t("columns.lines")}</TableHead>
            <TableHead className="w-[290px] pl-4">{t("columns.mapsTo")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {authors.map((author) => {
            const unmapped = savedUnmapped(author);
            const label = `${author.name} <${author.email}>`;
            return (
              <TableRow key={author.id} className={cn(unmapped && "bg-highlight shadow-selected")}>
                <TableCell className="pl-3">
                  <span className="break-all font-mono text-13">{label}</span>
                  {unmapped ? <strong className="block font-semibold">{t("unmapped")}</strong> : null}
                </TableCell>
                <TableCell className="text-right">{author.commits.toLocaleString("en")}</TableCell>
                <TableCell className="text-right">{author.lines.toLocaleString("en")}</TableCell>
                <TableCell className="pl-4">
                  {canManage ? (
                    <NativeSelect
                      aria-label={t("mapsToFor", { author: label })}
                      value={choices[author.id] ?? ""}
                      onChange={(event) => setChoices((c) => ({ ...c, [author.id]: event.target.value }))}
                    >
                      <NativeSelectOption value="">{t("choose")}</NativeSelectOption>
                      {team.members.map((m) => (
                        <NativeSelectOption key={m.id} value={m.id}>
                          {m.name}
                        </NativeSelectOption>
                      ))}
                      <NativeSelectOption value={IGNORE}>{t("ignore")}</NativeSelectOption>
                    </NativeSelect>
                  ) : author.ignored ? (
                    <span className="text-ink-muted">{t("ignored")}</span>
                  ) : author.user_id ? (
                    memberName(author.user_id)
                  ) : (
                    <span className="text-ink-muted">{t("notMapped")}</span>
                  )}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      {saved}
      {canManage ? (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={save.isPending || importing} aria-describedby={importing ? "authors-importing" : undefined}>
            {save.isPending ? t("saving") : t("save")}
          </Button>
          {importing ? (
            <span id="authors-importing" className="text-13 text-ink-muted">
              {t("importing")}
            </span>
          ) : null}
        </div>
      ) : null}
    </form>
  );
}
