import { Fragment } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { CodeViewer, type CodeLine, type CodeOutline } from "@/components/code-viewer";
import { FlagBadge, type FlagKind } from "@/components/flag-badge";
import { AuthorSwatch, OwnershipBar, type OwnershipShare } from "@/components/ownership-bar";
import { Notice } from "@/components/notice";
import { Breadcrumbs, PageHeader } from "@/components/page-header";
import { StudentFilter } from "@/features/teams/student-filter";
import type {
  AnalysisFlag,
  AuthorshipFileSummary,
  AuthorshipOverview,
  FileAuthorship,
  FileFunction,
  HotSpot,
  OwnershipPart,
  TeamDetail,
} from "@/lib/api/types";
import { formatDateTime } from "@/lib/time";
import { cn } from "@/lib/utils";

/*
 * L8 · Authorship map, /teams/[teamId]/authorship (design section 13, M4).
 * Rendered on the server: the code is highlighted there (Shiki). What is
 * shown lives in the address, so every file and hot spot is a plain link:
 *   ?student=<id>  the filter: only their files, and their summary
 *   ?file=<path>   the file in the code panel (the first file otherwise)
 *   ?lines=40-51   a function to highlight, jumped to with #L40
 *
 * - Left: the files, by folder, each with its ownership bar. Skipped files
 *   (LFS, submodules, binaries, too large) are listed with why, never
 *   analysed; files read without a tested grammar say "best effort".
 * - Centre: the file's code, each line marked with its author (none for
 *   template code or an unmapped or ignored Git email), each function,
 *   notebook cell or 30-line block outlined with its owner; under it,
 *   the analysis flags (commit mismatches, late pushes, instruction-like
 *   comments, low contribution), each linked to its line, or to its file when
 *   it is about a whole commit.
 * - Right: the chosen student's lines, owned and shared functions, and hot
 *   spots with their signals; with no student chosen, every student.
 * Not here: approving claimed code (S4), beyond the 20 core features.
 *
 * During a re-import, or after one failed, the server keeps serving the last
 * successful import; a note above the map says so.
 */

export type AuthorshipSelection = { student: string | null; file: string | null; lines: { start: number; end: number } | null };

type Person = { name: string; initial: string; index: number };

/** Also the order they show in: what to review first, and late pushes next to commit mismatches. */
const FLAG_KIND: Record<AnalysisFlag["type"], FlagKind> = {
  low_contribution: "review",
  commit_mismatch: "review",
  late_push: "info",
  instruction_comment: "info",
};
const FLAG_TYPES = Object.keys(FLAG_KIND) as AnalysisFlag["type"][];
/** How many flags of one type show before the rest are folded away. */
const FLAGS_SHOWN = 3;

/** The address of this page with a new selection; a jump to a line goes to its anchor. */
export function authorshipHref(teamId: string, selection: Partial<AuthorshipSelection>) {
  const params = new URLSearchParams();
  if (selection.student) params.set("student", selection.student);
  if (selection.file) params.set("file", selection.file);
  if (selection.lines) params.set("lines", `${selection.lines.start}-${selection.lines.end}`);
  const query = params.toString();
  return `/teams/${teamId}/authorship${query ? `?${query}` : ""}${selection.lines ? `#L${selection.lines.start}` : ""}`;
}

const dirOf = (path: string) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/") + 1) : "");
const baseOf = (path: string) => path.slice(path.lastIndexOf("/") + 1);

export function AuthorshipMap({
  team,
  overview,
  file,
  lines,
  hotSpots,
  flags,
  selection,
}: {
  team: TeamDetail;
  overview: AuthorshipOverview;
  file: FileAuthorship | null;
  /** The file's lines, highlighted on the server, each with its author. */
  lines: CodeLine[];
  /** Every student's hot spots (GET /repositories/{id}/hotspots); null while none are picked (not analysed yet). */
  hotSpots: HotSpot[] | null;
  /** The analysis flags (GET /repositories/{id}/flags); null while the code is not analysed yet. */
  flags: AnalysisFlag[] | null;
  selection: AuthorshipSelection;
}) {
  const t = useTranslations("authorship");
  const tNav = useTranslations("nav");

  const people = peopleOf(overview.members);
  const person = (id: string): Person => people.get(id) ?? { name: t("formerMember"), initial: "?", index: 9 };
  const sharesText = (parts: OwnershipPart[]) => parts.map((p) => `${person(p.user_id).initial} ${Math.round(p.percent)}%`).join(", ");
  const toShares = (parts: OwnershipPart[]): OwnershipShare[] =>
    parts.map((p) => ({ ...person(p.user_id), percent: p.percent }));

  const student = selection.student && people.has(selection.student) ? selection.student : null;
  const files = student
    ? overview.files.filter((f) => f.shares.some((s) => s.user_id === student && s.percent > 0))
    : overview.files;
  const fn = file && selection.lines
    ? file.functions.find((f) => f.start_line === selection.lines!.start && f.end_line === selection.lines!.end)
    : undefined;
  const importJob = team.import_job;
  const previous = importJob?.status === "failed" ? "failed" : importJob && importJob.status !== "done" ? "running" : null;

  // "Cart.total() · owned by Student A, 72% · best effort", linked to highlight it.
  const outlineOf = (f: FileFunction): CodeOutline => {
    const owner = f.owner ? person(f.owner) : null;
    const share = f.owner ? f.shares.find((p) => p.user_id === f.owner)?.percent ?? 0 : 0;
    const parts = [
      f.kind === "function" ? null : t(`outline.${f.kind}`),
      owner
        ? t("outline.owned", { name: owner.name, percent: Math.round(share) })
        : f.shares.length > 0
          ? t("outline.shared", { shares: sharesText(f.shares) })
          : t("outline.nobody"),
      f.best_effort ? t("bestEffort") : null,
    ];
    return {
      start: f.start_line,
      end: f.end_line,
      label: (
        <>
          <Link
            href={authorshipHref(team.id, { student, file: file!.path, lines: { start: f.start_line, end: f.end_line } })}
            className="font-mono"
          >
            {f.name}
          </Link>
          {` · ${parts.filter(Boolean).join(" · ")}`}
        </>
      ),
    };
  };

  return (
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
      <PageHeader
        title={t("title", { team: team.name })}
        meta={t("meta", {
          sha: overview.commit.sha.slice(0, 7),
          date: formatDateTime(overview.commit.committed_at, { withYear: true }),
          files: overview.totals.files,
          lines: overview.totals.lines.toLocaleString("en"),
        })}
        actions={
          <StudentFilter
            teamId={team.id}
            file={selection.file}
            value={student}
            options={overview.members.map((m) => ({ id: m.id, name: m.name }))}
          />
        }
      />
      {previous ? (
        <Notice className="mt-3.5">{t(`previous.${previous}`)}</Notice>
      ) : null}
      <div role="note" aria-label={t("legend")} className="mt-3.5 flex flex-wrap gap-x-4.5 gap-y-1.5 text-13">
        {overview.members.map((m, index) => (
          <AuthorSwatch key={m.id} name={m.name} index={index} />
        ))}
      </div>

      <div className="mt-5 grid grid-cols-1 gap-6 lg:grid-cols-[220px_minmax(0,1fr)_260px]">
        <nav aria-label={t("files")} className="flex flex-col border-t border-ink pt-1.5">
          {files.length === 0 ? <p className="m-0 mt-2 text-ink-muted">{t("noFiles")}</p> : null}
          {files.map((f, i) => {
            const current = file?.path === f.path;
            const showDir = i === 0 || dirOf(files[i - 1]!.path) !== dirOf(f.path);
            return (
              <div key={f.path} className="contents">
                {showDir && dirOf(f.path) ? (
                  <span className="pt-2.5 pb-1 font-mono text-12 text-ink-muted">{dirOf(f.path)}</span>
                ) : null}
                <Link
                  href={authorshipHref(team.id, { student, file: f.path })}
                  aria-current={current ? "true" : undefined}
                  className={cn(
                    "-mx-2 flex flex-col gap-1 px-2 py-[7px] no-underline",
                    current && "bg-surface shadow-selected",
                  )}
                >
                  <span className={cn("break-all", current && "font-semibold")}>{baseOf(f.path)}</span>
                  <FileShares file={f} shares={toShares(f.shares)} text={sharesText(f.shares)} />
                </Link>
              </div>
            );
          })}
        </nav>

        <div className="min-w-0">
          {file?.skip_reason ? (
            <section aria-label={t("code", { file: baseOf(file.path) })} className="rounded-control border border-line bg-surface px-3.5 py-3">
              <p className="m-0 font-mono text-13">{file.path}</p>
              <p className="m-0 mt-1.5 text-ink-soft">
                <strong className="font-semibold text-ink">{t(`skipped.${file.skip_reason}`)}.</strong> {t("skippedBody")}
              </p>
            </section>
          ) : file ? (
            <CodeViewer
              fileName={baseOf(file.path)}
              directory={dirOf(file.path).replace(/\/$/, "")}
              lines={lines}
              highlight={selection.lines ? [selection.lines] : undefined}
              outlines={file.functions.map(outlineOf)}
              // A hot spot's function is named on the right; a single line from a flag needs no label.
              label={
                [
                  fn ? t("function", { name: fn.name, shares: sharesText(fn.shares) }) : null,
                  file.best_effort ? (file.language ? t("bestEffortLanguage", { language: file.language }) : t("bestEffort")) : null,
                ]
                  .filter(Boolean)
                  .join(" · ") || <></>
              }
              caption
              lineIdPrefix="L"
              ariaLabel={t("code", { file: baseOf(file.path) })}
              className="max-h-[640px]"
            />
          ) : null}
          <Flags flags={flags} teamId={team.id} student={student} person={person} />
        </div>

        {student ? (
          <StudentPanel
            teamId={team.id}
            student={student}
            person={person(student)}
            stats={overview.students.find((s) => s.user_id === student)}
            // By the server's rank (1 is best): score order, with ties broken the same way the picker breaks them.
            hotSpots={hotSpots && hotSpots.filter((h) => h.user_id === student).sort((a, b) => a.rank - b.rank)}
          />
        ) : (
          <AllStudents teamId={team.id} overview={overview} file={selection.file} />
        )}
      </div>
    </>
  );
}

/* Under a file's name: its ownership bar and shares, why it was skipped, or that no student wrote it; and "best effort". */
function FileShares({ file, shares, text }: { file: AuthorshipFileSummary; shares: OwnershipShare[]; text: string }) {
  const t = useTranslations("authorship");
  if (file.skip_reason) return <span className="text-12 text-ink-muted">{t(`skipped.${file.skip_reason}`)}</span>;
  return (
    <>
      {shares.length > 0 ? <OwnershipBar shares={shares} /> : null}
      <span className="text-12 text-ink-muted">
        {[shares.length > 0 ? text : t("noShares"), file.best_effort ? t("bestEffort") : null].filter(Boolean).join(" · ")}
      </span>
    </>
  );
}

/** "Student A" → "A"; "Nguyen Van An" → "A": the given name comes last. */
function initialOf(name: string): string {
  const last = name.trim().split(/\s+/).at(-1) ?? "";
  return last.charAt(0).toUpperCase() || "?";
}

/**
 * Two letters, for a name whose one letter is not enough: its first or its
 * middle name's letter, then the last one's ("Nguyen Van An" → "NA" or "VA").
 * A one-word name gives its first two.
 */
function twoLetters(name: string, word: "first" | "middle"): string {
  const words = name.trim().split(/\s+/);
  if (words.length === 1) return words[0]!.slice(0, 2).toUpperCase() || "?";
  return words.at(word === "first" ? 0 : -2)!.charAt(0).toUpperCase() + initialOf(name);
}

/**
 * A team's members by ID, each with the letters and the colour that mark their
 * code, here and on Add question (L9). A member has one letter, or two when a
 * teammate would get the same one. The middle name is used when the first
 * doesn't tell them apart ("Nguyen Van An" and "Nguyen Thi Anh" → "VA" and
 * "TA"); if that doesn't either, the colours still do.
 */
export function peopleOf(members: readonly { id: string; name: string }[]): Map<string, Person> {
  return new Map(
    members.map(({ id, name }, index) => {
      const alike = members.filter((m) => initialOf(m.name) === initialOf(name));
      const tellsApart = (word: "first" | "middle") =>
        new Set(alike.map((m) => twoLetters(m.name, word))).size === alike.length;
      const word = !tellsApart("first") && tellsApart("middle") ? "middle" : "first";
      return [id, { name, initial: alike.length > 1 ? twoLetters(name, word) : initialOf(name), index }];
    }),
  );
}

/*
 * The flags under the code, by type: a team that pushed everything late has one
 * flag per commit, so each type shows its first few and folds the rest away.
 */
function Flags({
  flags,
  teamId,
  student,
  person,
}: {
  flags: AnalysisFlag[] | null;
  teamId: string;
  student: string | null;
  person: (id: string) => Person;
}) {
  const t = useTranslations("authorship.flags");
  if (flags === null) return <p className="m-0 mt-4 text-ink-muted">{t("pending")}</p>;
  const shown = student ? flags.filter((f) => f.user_id === null || f.user_id === student) : flags;
  if (shown.length === 0) return null;
  const note = (flag: AnalysisFlag) => <FlagNote key={flag.id} flag={flag} teamId={teamId} student={student} person={person} />;
  return (
    <section aria-label={t("title")} className="mt-4 flex flex-col gap-2">
      {FLAG_TYPES.map((type) => {
        const ofType = shown.filter((f) => f.type === type);
        const more = ofType.slice(FLAGS_SHOWN);
        return (
          <Fragment key={type}>
            {ofType.slice(0, FLAGS_SHOWN).map(note)}
            {more.length > 0 ? (
              <details>
                <summary className="w-fit cursor-pointer">{t("more", { type: t(`types.${type}`), count: more.length })}</summary>
                <div className="mt-2 flex flex-col gap-2">{more.map(note)}</div>
              </details>
            ) : null}
          </Fragment>
        );
      })}
    </section>
  );
}

function FlagNote({
  flag,
  teamId,
  student,
  person,
}: {
  flag: AnalysisFlag;
  teamId: string;
  student: string | null;
  person: (id: string) => Person;
}) {
  const t = useTranslations("authorship.flags");
  const { file_path: file, line } = flag;
  return (
    <p className="m-0 bg-sunken px-3 py-2.5 text-ink-soft">
      <FlagBadge kind={FLAG_KIND[flag.type]} /> · <strong className="font-semibold text-ink">{t(`types.${flag.type}`)}</strong>
      {flag.user_id ? <> · {person(flag.user_id).name}</> : null}. {flag.detail}
      {file ? <> ({line ? t("where", { file: baseOf(file), line }) : baseOf(file)})</> : null}
      {flag.type === "instruction_comment" ? <> {t("instructionNote")}</> : null}
      {/* A commit flag has a file but no line: it is about a whole commit. */}
      {file ? (
        <>
          {" "}
          <Link
            href={authorshipHref(teamId, { student, file, lines: line ? { start: line, end: line } : null })}
            className="underline"
          >
            {t(line ? "showLine" : "showFile")}
          </Link>
        </>
      ) : null}
    </p>
  );
}

function StatGrid({ stats }: { stats: { lines: number; owned: number; shared: number } | undefined }) {
  const t = useTranslations("authorship.stats");
  const cells = [
    { label: t("lines"), value: (stats?.lines ?? 0).toLocaleString("en") },
    { label: t("owned"), value: stats?.owned ?? 0 },
    { label: t("shared"), value: stats?.shared ?? 0 },
  ];
  return (
    <dl className="m-0 grid grid-cols-3 border-b border-line">
      {cells.map((cell) => (
        <div key={cell.label} className="flex flex-col gap-1 py-2.5">
          <dt className="text-13 text-ink-muted">{cell.label}</dt>
          <dd className="m-0 text-20 tabular-nums">{cell.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function StudentPanel({
  teamId,
  student,
  person,
  stats,
  hotSpots,
}: {
  teamId: string;
  student: string;
  person: Person;
  stats: { lines: number; owned: number; shared: number } | undefined;
  hotSpots: HotSpot[] | null;
}) {
  const t = useTranslations("authorship");
  return (
    <aside aria-label={person.name} className="border-t border-ink">
      <div className="flex items-baseline gap-2.5 py-2.5">
        <h2 className="m-0 text-16 font-semibold">{person.name}</h2>
        <span className="text-13 text-ink-muted">{t("changeHint")}</span>
      </div>
      <StatGrid stats={stats} />
      <h3 className="m-0 mt-4 text-14 font-semibold">{t("hotSpots")}</h3>
      {hotSpots === null ? (
        <p className="m-0 mt-2 text-ink-muted">{t("hotSpotsPending")}</p>
      ) : hotSpots.length === 0 ? (
        <p className="m-0 mt-2 text-ink-muted">{t("noHotSpots")}</p>
      ) : (
        <ul className="m-0 mt-1.5 list-none p-0">
          {hotSpots.map((h) => (
            <li key={h.id} className="flex flex-col gap-0.5 border-b border-line py-2">
              <div className="flex items-baseline gap-2">
                <Link
                  href={authorshipHref(teamId, { student, file: h.file_path, lines: { start: h.start_line, end: h.end_line } })}
                  className="break-all font-mono text-13"
                >
                  {h.name}
                </Link>
                <span className="ml-auto font-semibold tabular-nums">{h.score.toFixed(2)}</span>
              </div>
              {/* Two hot spots can share a name ("load", "block 2"); the path tells them apart. */}
              <span className="break-all font-mono text-12 text-ink-muted">{h.file_path}</span>
              <span className="text-13 text-ink-muted">
                <Signals hotSpot={h} initial={person.initial} />
              </span>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}

/* "Complexity 4 · changed 7 times · late commit", or "Shared, A wrote 38% · changed 4 times". */
function Signals({ hotSpot, initial }: { hotSpot: HotSpot; initial: string }) {
  const t = useTranslations("authorship.signals");
  const { signals } = hotSpot;
  const parts = [
    signals.shared
      ? t("shared", { initial, percent: Math.round(signals.ownership * 100) })
      : signals.complexity !== null
        ? t("complexity", { value: signals.complexity })
        : null,
    t("churn", { count: signals.churn }),
    signals.late_commit ? t("late") : null,
  ];
  return <>{parts.filter(Boolean).join(" · ")}</>;
}

function AllStudents({ teamId, overview, file }: { teamId: string; overview: AuthorshipOverview; file: string | null }) {
  const t = useTranslations("authorship");
  return (
    <aside aria-label={t("students")} className="border-t border-ink">
      <h2 className="m-0 py-2.5 text-16 font-semibold">{t("students")}</h2>
      <p className="m-0 text-13 text-ink-muted">{t("filterHint")}</p>
      {overview.members.map((m, index) => (
        <section key={m.id} aria-label={m.name} className="mt-3">
          <AuthorSwatch name={m.name} index={index} />
          <StatGrid stats={overview.students.find((s) => s.user_id === m.id)} />
          <Link href={authorshipHref(teamId, { student: m.id, file })} className="mt-1.5 inline-block text-13">
            {t("showStudent", { name: m.name })}
          </Link>
        </section>
      ))}
    </aside>
  );
}
