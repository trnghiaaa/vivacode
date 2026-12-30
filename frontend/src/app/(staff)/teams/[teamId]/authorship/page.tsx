import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { Button } from "@/components/ui/button";
import type { CodeLine } from "@/components/code-viewer";
import { Breadcrumbs, PageHeader } from "@/components/page-header";
import { EmptyState, ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { TeamShell } from "@/components/staff-shell";
import { AuthorshipMap, initialOf, type AuthorshipSelection } from "@/features/teams/authorship-map";
import { ApiError } from "@/lib/api/client";
import { serverGet } from "@/lib/api/server";
import type { AnalysisFlag, AuthorshipOverview, FileAuthorship, HotSpot, TeamDetail } from "@/lib/api/types";
import { loadSignedInUser } from "@/lib/auth/current-user";
import { signInPathFor } from "@/lib/auth/routes";
import { highlightLines } from "@/lib/code/highlight";

/*
 * L8 · Authorship map, /teams/[teamId]/authorship (design section 13, M4).
 * Lecturers and tutors. Everything loads on the server, where the code is
 * highlighted (engineering guide 4.3); the address says which student, file
 * and lines are shown, so the page is just links (see AuthorshipMap).
 *
 * Hot spots (GET /repositories/{id}/hotspots, M5) and flags
 * (GET /repositories/{id}/flags, M4 and M5) load with the overview. If either
 * one fails, the whole page says so: a map without its flags would look clean.
 */
type Search = { student?: string | string[]; file?: string | string[]; lines?: string | string[] };

const one = (value: string | string[] | undefined) => (Array.isArray(value) ? value[0] : value) ?? null;

/** A 409 from the hot spots or the flags alone means "not analysed yet" (null), not a failed page. */
async function getUnlessNotAnalysed<T>(path: string): Promise<T | null> {
  try {
    return await serverGet<T>(path);
  } catch (error) {
    if (error instanceof ApiError && error.code === "conflict") return null;
    throw error;
  }
}

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("authorship");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function AuthorshipPage({
  params,
  searchParams,
}: {
  params: Promise<{ teamId: string }>;
  searchParams: Promise<Search>;
}) {
  const [{ teamId }, search] = await Promise.all([params, searchParams]);
  const range = /^(\d+)-(\d+)$/.exec(one(search.lines) ?? "");
  const selection: AuthorshipSelection = {
    student: one(search.student),
    file: one(search.file),
    lines: range ? { start: Number(range[1]), end: Number(range[2]) } : null,
  };
  const query = new URLSearchParams(
    Object.entries({ student: selection.student, file: selection.file, lines: one(search.lines) }).filter(
      (entry): entry is [string, string] => entry[1] !== null,
    ),
  ).toString();
  const path = `/teams/${encodeURIComponent(teamId)}/authorship${query ? `?${query}` : ""}`;

  const [tErrors, loaded] = await Promise.all([getTranslations("apiErrors"), loadSignedInUser(path)]);
  if (loaded.kind === "error") {
    return (
      <PublicShell width="page">
        <ServerErrorState requestId={loaded.requestId ?? undefined}>
          {tErrors(loaded.unreachable ? "network_error" : "internal_error")}
        </ServerErrorState>
      </PublicShell>
    );
  }

  return (
    <TeamShell user={loaded.me} teamId={teamId}>
      <AuthorshipContent teamId={teamId} selection={selection} path={path} />
    </TeamShell>
  );
}

async function AuthorshipContent({ teamId, selection, path }: { teamId: string; selection: AuthorshipSelection; path: string }) {
  const [t, tTeam, tNav, tErrors] = await Promise.all([
    getTranslations("authorship"),
    getTranslations("team"),
    getTranslations("nav"),
    getTranslations("apiErrors"),
  ]);

  function failure(error: unknown, title: string) {
    if (error instanceof ApiError && error.code === "unauthenticated") redirect(signInPathFor(path));
    const apiError = error instanceof ApiError ? error : null;
    return (
      <ServerErrorState title={title} requestId={apiError?.code === "internal_error" ? (apiError.requestId ?? undefined) : undefined} className="mt-0">
        {tErrors(apiError?.code === "network_error" ? "network_error" : "internal_error")}
      </ServerErrorState>
    );
  }

  let team: TeamDetail;
  try {
    team = await serverGet<TeamDetail>(`/teams/${encodeURIComponent(teamId)}`);
  } catch (error) {
    if (error instanceof ApiError && error.code === "not_found") {
      return (
        <EmptyState
          title={tTeam("notFoundTitle")}
          className="mt-0"
          action={
            <Button asChild>
              <Link href="/courses">{tTeam("backToCourses")}</Link>
            </Button>
          }
        >
          {tTeam("notFoundBody")}
        </EmptyState>
      );
    }
    return failure(error, tTeam("loadError"));
  }

  // No successful import yet: from the team, or from the server's 409 if an import finished since.
  const notReady = () => (
    <>
      <Breadcrumbs
        items={[
          { label: tNav("courses"), href: "/courses" },
          { label: team.course.code, href: `/courses/${team.course.id}` },
          { label: team.assignment.title, href: `/assignments/${team.assignment.id}` },
          { label: team.name, href: `/teams/${team.id}` },
          { label: t("crumb") },
        ]}
      />
      <PageHeader title={t("title", { team: team.name })} />
      <EmptyState
        title={t("notReadyTitle")}
        action={
          <Button asChild>
            <Link href={`/teams/${team.id}`}>{t("toTeam", { team: team.name })}</Link>
          </Button>
        }
      >
        {t("notReadyBody")}
      </EmptyState>
    </>
  );

  const repository = team.repository;
  if (!repository?.assessed) return notReady();

  const repo = `/repositories/${encodeURIComponent(repository.id)}`;
  let overview: AuthorshipOverview;
  let hotSpots: HotSpot[] | null;
  let flags: AnalysisFlag[] | null;
  let file: FileAuthorship | null = null;
  let lines: CodeLine[] = [];
  try {
    [overview, hotSpots, flags] = await Promise.all([
      serverGet<AuthorshipOverview>(`${repo}/authorship`),
      getUnlessNotAnalysed<HotSpot[]>(`${repo}/hotspots`),
      getUnlessNotAnalysed<AnalysisFlag[]>(`${repo}/flags`),
    ]);

    // The file asked for, even outside the student's files (a flag's "Show
    // line" can point there); otherwise the first listed file that was read
    // (not skipped). A student who is not a member is ignored, as
    // AuthorshipMap ignores them.
    const student = overview.members.some((m) => m.id === selection.student) ? selection.student : null;
    const listed = student
      ? overview.files.filter((f) => f.shares.some((s) => s.user_id === student && s.percent > 0))
      : overview.files;
    const chosen =
      listed.find((f) => f.path === selection.file) ??
      overview.files.find((f) => f.path === selection.file) ??
      listed.find((f) => !f.skip_reason) ??
      listed[0];
    if (chosen) {
      file = await serverGet<FileAuthorship>(`${repo}/authorship?file=${encodeURIComponent(chosen.path)}`);
    }
    if (file && !file.skip_reason) {
      const members = new Map(overview.members.map((m, index) => [m.id, { ...m, index }]));
      lines = (await highlightLines(file.code, file.path)).map((line, i) => {
        const author = members.get(file!.line_authors[i] ?? "");
        return author
          ? { ...line, author: { name: author.name, initial: initialOf(author.name), index: author.index } }
          : line;
      });
    }
  } catch (error) {
    if (error instanceof ApiError && error.code === "conflict") return notReady();
    return failure(error, t("loadError"));
  }

  return (
    <AuthorshipMap
      team={team}
      overview={overview}
      file={file}
      lines={lines}
      hotSpots={hotSpots}
      flags={flags}
      // Lines asked for in another file (one that is not there) are not highlighted in this one.
      selection={{
        ...selection,
        file: file?.path ?? null,
        lines: file && file.path === selection.file ? selection.lines : null,
      }}
    />
  );
}
