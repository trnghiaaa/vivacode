import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TeamSetup } from "@/features/teams/team-setup";
import type { GitAuthor, Job, TeamDetail } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const router = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
  router.replace.mockReset();
});

const member = (letter: string, n: number) => ({ id: `s${letter}`, name: `Student ${letter}`, student_id: `s39000${n}` });

const importJob = (status: Job["status"], extra: Partial<Job> = {}): Job => ({
  id: "j1",
  type: "import",
  target_id: "t6",
  status,
  progress: 80,
  current_step: "picking_hot_spots",
  steps: ["cloning", "mapping", "picking_hot_spots"],
  error: null,
  retries_left: 3,
  ...extra,
});

const TEAM: TeamDetail = {
  id: "t6",
  name: "Team 6",
  my_role: "owner",
  course: { id: "c1", code: "ISYS2101" },
  assignment: { id: "a2", title: "Assignment 2", exclude_patterns: ["node_modules/", "build/"] },
  members: [member("U", 21), member("V", 22), member("W", 23), member("X", 24)],
  available: [member("Y", 25)],
  other_teams: [
    { id: "t1", name: "Team 1" },
    { id: "t7", name: "Team 7" },
  ],
  repository: {
    id: "r6",
    url: "https://github.com/isys2101-team6/shop-app",
    has_token: true,
    commit: { kind: "before_deadline", value: null },
    assessed: { sha: "7c2e91a4d0b1", committed_at: "2026-11-10T16:41:00Z" }, // 10 Nov, 23:41
    template_commit: null,
    exclude_patterns: ["vendor/"],
    vivaignore: ["docs/diagrams/"],
    imported_at: "2026-11-12T07:20:00Z", // 12 Nov, 14:20
  },
  import_job: importJob("running"),
  questions_generated: false,
  viva_started: false,
};

const author = (id: string, name: string, email: string, extra: Partial<GitAuthor> = {}): GitAuthor => ({
  id,
  name,
  email,
  commits: 10,
  lines: 1200,
  user_id: null,
  ignored: false,
  ...extra,
});

const AUTHORS: GitAuthor[] = [
  author("g1", "Student U", "u.student@student.example.edu", { user_id: "sU", commits: 64, lines: 2140 }),
  author("g4", "laptop-user", "user@laptop.local", { commits: 12, lines: 418 }),
  author("g5", "dependabot[bot]", "support@github.com", { ignored: true }),
];

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

function backend({
  team = TEAM,
  jobs = { j1: () => jsonResponse(importJob("running")) },
  authors = () => AUTHORS,
  routes = {},
}: {
  team?: TeamDetail;
  jobs?: Record<string, () => Response>;
  /** Called on every GET, so a test can change what the server holds. */
  authors?: () => GitAuthor[];
  routes?: Record<string, Handler>;
}) {
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input).replace(/^\/api\/v1/, "");
    const method = init?.method ?? "GET";
    if (method === "GET" && url === "/teams/t6") return jsonResponse(team);
    if (method === "GET" && url === "/repositories/r6/authors") return jsonResponse(authors());
    const jobMatch = url.match(/^\/jobs\/([^/]+)$/);
    if (method === "GET" && jobMatch && jobs[jobMatch[1]!]) return jobs[jobMatch[1]!]!();
    if (method === "GET" && url.startsWith("/courses") || (method === "GET" && url.startsWith("/assignments"))) {
      return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
    }
    const handler = routes[`${method} ${url}`];
    if (handler) return handler(init);
    throw new Error(`Unexpected request ${method} ${url}`);
  });
}

const callsTo = (method: string, path: string) =>
  fetchMock.mock.calls.filter(([input, init]) => String(input) === `/api/v1${path}` && (init?.method ?? "GET") === method);
const bodyOf = (method: string, path: string) => JSON.parse(callsTo(method, path)[0]![1]!.body as string) as unknown;
const membersTable = () => screen.findByRole("table", { name: "Members" });

describe("TeamSetup", () => {
  it("shows the team, its repository, the import and the Git authors", async () => {
    backend({});
    renderWithProviders(<TeamSetup teamId="t6" />);

    expect(await screen.findByRole("heading", { level: 1, name: "Team 6" })).toBeInTheDocument();
    expect(screen.getByText("Assignment 2 · 4 members")).toBeInTheDocument();
    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "Assignment 2" })).toHaveAttribute("href", "/assignments/a2");
    expect(within(crumbs).getByText("Team 6")).toHaveAttribute("aria-current", "page");

    const rows = within(await membersTable()).getAllByRole("row");
    expect(rows).toHaveLength(5);
    expect(within(rows[1]!).getByRole("group", { name: "Actions for Student U" })).toHaveTextContent("Move to another teamRemove");

    expect(screen.getByLabelText("GitHub URL")).toHaveValue("https://github.com/isys2101-team6/shop-app");
    expect(screen.getByLabelText("Read-only token")).toHaveValue("");
    expect(screen.getByText("Saved. Shown masked. Leave it to keep it, or paste a new one.")).toBeInTheDocument();
    // A re-import is running, so the assessed commit is the last successful import's, not the current choice.
    expect(screen.getByLabelText("Commit to assess")).toHaveDisplayValue("Last commit before the deadline");
    expect(screen.getByRole("button", { name: "Re-import" })).toBeInTheDocument();
    expect(
      screen.getByText(
        "Last successful import: commit 7c2e91a (10 Nov 2026, 23:41), imported 12 Nov, 14:20. It stays in use until a new import succeeds.",
      ),
    ).toBeInTheDocument();

    const steps = await screen.findByRole("list", { name: "Steps" });
    await waitFor(() => expect(steps).toHaveTextContent("Picking hot spots"));
    expect(steps).toHaveTextContent("Mapping functions");
    // The import never waits for the mapping (only question generation does).
    expect(steps).not.toHaveTextContent("waits for author mapping");

    // The last successful import's authors, which cannot be saved until the re-import ends (409).
    const authors = await screen.findByRole("table", { name: "Git authors" });
    expect(screen.getByRole("button", { name: "Save mapping" })).toBeDisabled();
    expect(screen.getByText("An import is running. Save the mapping once it ends.")).toBeInTheDocument();
    expect(screen.getByText("2 of 3 mapped")).toBeInTheDocument();
    const laptop = within(authors).getByText(/laptop-user/).closest("tr")!;
    expect(laptop).toHaveTextContent("Not mapped. Blocks question generation.");
    expect(within(laptop).getByRole("combobox")).toHaveDisplayValue("Choose a team member or Ignore");
    expect(within(authors).getByText(/dependabot/).closest("tr")!).not.toHaveTextContent("Not mapped");

    expect(screen.getByText("node_modules/ · build/ · vendor/ · from .vivaignore: docs/diagrams/")).toBeInTheDocument();
  });

  it("shows tutors everything without anything to change", async () => {
    backend({ team: { ...TEAM, my_role: "tutor" } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    await membersTable();
    expect(screen.queryByRole("button", { name: "Add a member" })).not.toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /Actions for/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Read-only token")).not.toBeInTheDocument();
    expect(screen.getByLabelText("GitHub URL")).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: "Re-import" })).not.toBeInTheDocument();
    const authors = await screen.findByRole("table", { name: "Git authors" });
    expect(within(authors).queryByRole("combobox")).not.toBeInTheDocument();
    expect(authors).toHaveTextContent("Student U");
    expect(authors).toHaveTextContent("Ignored");
    expect(screen.queryByRole("button", { name: "Save mapping" })).not.toBeInTheDocument();
  });

  it("waits for a repository before showing the import and the authors", async () => {
    backend({ team: { ...TEAM, repository: null, import_job: null } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    expect(await screen.findByText("Add the repository above to import it.")).toBeInTheDocument();
    expect(screen.getByText(/show here once an import has finished/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Import" })).toBeInTheDocument();
    expect(callsTo("GET", "/repositories/r6/authors")).toHaveLength(0);
  });

  it("says what to do when the import found no student commits", async () => {
    backend({
      team: { ...TEAM, import_job: importJob("done") },
      jobs: { j1: () => jsonResponse(importJob("done")) },
      authors: () => [],
    });
    renderWithProviders(<TeamSetup teamId="t6" />);

    const notice = await screen.findByText(/No student commits were found in this repository up to the chosen commit/);
    expect(notice).toHaveTextContent("Pick another commit or check the repository, then import it again.");
  });

  it("does not blame the repository once all course data was deleted", async () => {
    // The old import job is still there, but its result is gone (L4).
    backend({
      team: { ...TEAM, import_job: importJob("done"), repository: { ...TEAM.repository!, assessed: null, imported_at: null } },
      jobs: { j1: () => jsonResponse(importJob("done")) },
      authors: () => [],
    });
    renderWithProviders(<TeamSetup teamId="t6" />);

    await waitFor(() => expect(callsTo("GET", "/repositories/r6/authors")).toHaveLength(1));
    expect(await screen.findByText(/show here once an import has finished/)).toBeInTheDocument();
    expect(screen.queryByText(/No student commits were found/)).not.toBeInTheDocument();
  });

  it("waits for the first import to end before loading the authors", async () => {
    const first = { ...TEAM, repository: { ...TEAM.repository!, assessed: null, imported_at: null } };
    backend({ team: first, jobs: { j1: () => jsonResponse(importJob("running", { current_step: "mapping", progress: 60 })) } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    expect(await screen.findByText(/show here once an import has finished/)).toBeInTheDocument();
    expect(await screen.findByRole("list", { name: "Steps" })).toHaveTextContent("Mapping functions");
    expect(callsTo("GET", "/repositories/r6/authors")).toHaveLength(0);
    expect(screen.queryByRole("link", { name: "Open the authorship map" })).not.toBeInTheDocument();
  });
});

describe("Members", () => {
  it("adds a student who is in no team yet", async () => {
    backend({ routes: { "POST /teams/t6/members": () => new Response(null, { status: 204 }) } });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Add a member" }));
    const panel = screen.getByRole("region", { name: "Add a member" });
    await user.click(within(panel).getByRole("button", { name: "Add to Team 6" }));
    expect(await within(panel).findByText("Choose a student.")).toBeInTheDocument();

    await user.selectOptions(within(panel).getByLabelText("Student"), "Student Y (s3900025)");
    await user.click(within(panel).getByRole("button", { name: "Add to Team 6" }));

    expect(await screen.findByText("Student Y is in Team 6 now.")).toBeInTheDocument();
    expect(bodyOf("POST", "/teams/t6/members")).toEqual({ user_id: "sY" });
  });

  it("moves a member to another team with their Git emails", async () => {
    backend({ routes: { "POST /teams/t6/members/sV/move": () => new Response(null, { status: 204 }) } });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    await membersTable();
    await user.click(within(screen.getByRole("group", { name: "Actions for Student V" })).getByRole("button", { name: "Move to another team" }));
    const panel = screen.getByRole("region", { name: "Move Student V" });
    expect(panel).toHaveTextContent("Their mapped Git emails move with them.");
    await user.selectOptions(within(panel).getByLabelText("Move to"), "Team 7");
    await user.click(within(panel).getByRole("button", { name: "Move" }));

    expect(await screen.findByText("Student V moved to Team 7, with their Git emails.")).toBeInTheDocument();
    expect(bodyOf("POST", "/teams/t6/members/sV/move")).toEqual({ team_id: "t7" });
  });

  it("asks before removing a member", async () => {
    backend({ routes: { "DELETE /teams/t6/members/sX": () => new Response(null, { status: 204 }) } });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    await membersTable();
    await user.click(within(screen.getByRole("group", { name: "Actions for Student X" })).getByRole("button", { name: "Remove" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Remove Student X from Team 6?" });
    await user.click(within(dialog).getByRole("button", { name: "Remove" }));

    expect(await screen.findByText("Student X is no longer in Team 6.")).toBeInTheDocument();
    expect(callsTo("DELETE", "/teams/t6/members/sX")).toHaveLength(1);
  });

  it("fixes the members once questions are generated", async () => {
    backend({ team: { ...TEAM, questions_generated: true } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    await membersTable();
    expect(screen.getByText("Members are fixed once questions are generated.")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /Actions for/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add a member" })).toBeInTheDocument();
  });
});

describe("Repository", () => {
  it("checks the URL and the commit, then saves and follows the import", async () => {
    backend({
      team: { ...TEAM, repository: null, import_job: null },
      jobs: { j2: () => jsonResponse(importJob("running", { id: "j2", current_step: "cloning", progress: 10 })) },
      routes: { "POST /teams/t6/repository": () => jsonResponse(importJob("queued", { id: "j2", current_step: null }), { status: 202 }) },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    const url = await screen.findByLabelText("GitHub URL");
    await user.type(url, "gitlab.com/x/y");
    await user.selectOptions(screen.getByLabelText("Commit to assess"), "Branch");
    await user.click(screen.getByRole("button", { name: "Import" }));
    expect(await screen.findByText("Use a GitHub URL like https://github.com/owner/repository.")).toBeInTheDocument();
    expect(screen.getByText("Enter the branch name.")).toBeInTheDocument();

    await user.clear(url);
    await user.type(url, "https://github.com/isys2101-team6/shop-app");
    await user.type(screen.getByLabelText("Branch name"), "main");
    await user.type(screen.getByLabelText("Also skip for this team (optional)"), "vendor/\nvendor/");
    await user.click(screen.getByRole("button", { name: "Import" }));

    expect(await screen.findByText("The import has started. Its progress shows below.")).toBeInTheDocument();
    expect(bodyOf("POST", "/teams/t6/repository")).toEqual({
      url: "https://github.com/isys2101-team6/shop-app",
      commit: { kind: "branch", value: "main" },
      template_commit: null,
      exclude_patterns: ["vendor/"],
    });
    const steps = await screen.findByRole("list", { name: "Steps" });
    await waitFor(() => expect(steps).toHaveTextContent("Cloning"));
  });

  it("asks before re-importing a team that has questions", async () => {
    backend({
      team: { ...TEAM, questions_generated: true },
      routes: { "POST /teams/t6/repository": () => jsonResponse(importJob("queued", { id: "j2" }), { status: 202 }) },
      jobs: { j1: () => jsonResponse(importJob("running")), j2: () => jsonResponse(importJob("running", { id: "j2" })) },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Read-only token"), "github_pat_123");
    await user.click(screen.getByRole("button", { name: "Re-import" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Re-import Team 6's repository?" });
    expect(callsTo("POST", "/teams/t6/repository")).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "Re-import" }));

    await waitFor(() => expect(callsTo("POST", "/teams/t6/repository")).toHaveLength(1));
    expect(bodyOf("POST", "/teams/t6/repository")).toMatchObject({ token: "github_pat_123", commit: { kind: "before_deadline", value: null } });
    await waitFor(() => expect(screen.getByLabelText("Read-only token")).toHaveValue(""));
  });

  it("stops re-imports once a member has started a viva", async () => {
    backend({ team: { ...TEAM, viva_started: true, questions_generated: true } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    expect(await screen.findByText("A member has started a viva, so the repository can no longer be re-imported.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Re-import" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("GitHub URL")).toHaveAttribute("readonly");
  });

  it("shows a failed import with Retry", async () => {
    const failed = importJob("failed", { current_step: "cloning", error: "Clone failed: repository not found. Check the URL or token." });
    backend({
      team: { ...TEAM, import_job: failed },
      jobs: { j1: () => jsonResponse(failed), j3: () => jsonResponse(importJob("running", { id: "j3", current_step: "cloning" })) },
      routes: { "POST /jobs/j1/retry": () => jsonResponse(importJob("queued", { id: "j3" }), { status: 202 }) },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The import stopped: Clone failed: repository not found. Check the URL or token.");
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(callsTo("POST", "/jobs/j1/retry")).toHaveLength(1);
  });
});

describe("Repository against the real routes", () => {
  const apiError = (status: number, code: string, message: string, fields?: Record<string, string>) =>
    jsonResponse({ error: { code, message, ...(fields ? { fields } : {}) } }, { status });

  it("keeps, removes or replaces the saved token", async () => {
    backend({
      jobs: { j1: () => jsonResponse(importJob("done")), j2: () => jsonResponse(importJob("running", { id: "j2" })) },
      routes: { "POST /teams/t6/repository": () => jsonResponse(importJob("queued", { id: "j2" }), { status: 202 }) },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    expect(await screen.findByLabelText("Read-only token")).toHaveAttribute("placeholder", "••••••••••••");
    await user.click(screen.getByLabelText("Remove the saved token when importing"));
    expect(screen.getByLabelText("Read-only token")).toHaveAttribute("readonly");
    await user.click(screen.getByRole("button", { name: "Re-import" }));

    await waitFor(() => expect(callsTo("POST", "/teams/t6/repository")).toHaveLength(1));
    expect(bodyOf("POST", "/teams/t6/repository")).toMatchObject({ token: "" });
    await waitFor(() => expect(screen.getByLabelText("Remove the saved token when importing")).not.toBeChecked());
  });

  it("leaves the token out when it is not changed, and checks the exclude patterns", async () => {
    backend({
      jobs: { j1: () => jsonResponse(importJob("done")), j2: () => jsonResponse(importJob("running", { id: "j2" })) },
      routes: { "POST /teams/t6/repository": () => jsonResponse(importJob("queued", { id: "j2" }), { status: 202 }) },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    const extra = await screen.findByLabelText("Also skip for this team (optional)");
    await user.clear(extra);
    await user.click(extra);
    await user.paste(`${"a".repeat(256)}\n`);
    await user.click(screen.getByRole("button", { name: "Re-import" }));
    expect(await screen.findByText("Each pattern can be at most 255 characters.")).toBeInTheDocument();

    await user.clear(extra);
    await user.click(extra);
    await user.paste(Array.from({ length: 201 }, (_, i) => `dir${i}/`).join("\n"));
    await user.click(screen.getByRole("button", { name: "Re-import" }));
    expect(await screen.findByText("Use at most 200 patterns.")).toBeInTheDocument();
    expect(callsTo("POST", "/teams/t6/repository")).toHaveLength(0);

    await user.clear(extra);
    await user.click(extra);
    await user.paste("vendor/\n  \nvendor/\ndist/");
    await user.click(screen.getByRole("button", { name: "Re-import" }));
    await waitFor(() => expect(callsTo("POST", "/teams/t6/repository")).toHaveLength(1));
    const body = bodyOf("POST", "/teams/t6/repository") as Record<string, unknown>;
    expect(body).not.toHaveProperty("token");
    expect(body).toEqual({
      url: "https://github.com/isys2101-team6/shop-app",
      commit: { kind: "before_deadline", value: null },
      template_commit: null,
      exclude_patterns: ["vendor/", "dist/"],
    });
  });

  it("puts the server's field errors under their inputs", async () => {
    backend({
      jobs: { j1: () => jsonResponse(importJob("done")) },
      routes: {
        "POST /teams/t6/repository": () =>
          apiError(422, "validation_error", "Invalid request.", {
            "commit.value": "Invalid commit reference.",
            exclude_patterns: "Each exclude pattern must be a single line up to 255 characters.",
          }),
      },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    await user.selectOptions(await screen.findByLabelText("Commit to assess"), "Tag");
    await user.type(screen.getByLabelText("Tag name"), "v1.0");
    await user.click(screen.getByRole("button", { name: "Re-import" }));

    expect(await screen.findByText("Invalid commit reference.")).toBeInTheDocument();
    expect(screen.getByText("Each exclude pattern must be a single line up to 255 characters.")).toBeInTheDocument();
    expect(screen.getByLabelText("Tag name")).toHaveFocus();
  });

  it("says when an import is already running", async () => {
    backend({
      routes: {
        "POST /teams/t6/repository": () => apiError(409, "conflict", "An import is already in progress for this repository."),
      },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Re-import" }));
    expect(await screen.findByText("An import is already in progress for this repository.")).toBeInTheDocument();
  });

  it("says why a retry was refused", async () => {
    const failed = importJob("failed", { current_step: "cloning", progress: 10, error: "The chosen tag was not found in this repository." });
    backend({
      team: { ...TEAM, import_job: failed },
      jobs: { j1: () => jsonResponse(failed) },
      routes: { "POST /jobs/j1/retry": () => apiError(409, "conflict", "A newer job has already been created for this item.") },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The import stopped: The chosen tag was not found in this repository.");
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await within(alert).findByText("A newer job has already been created for this item.")).toBeInTheDocument();
  });

  it("points to Re-import instead of Retry when no retry is left", async () => {
    const failed = importJob("failed", { current_step: "cloning", error: "Clone failed.", retries_left: 0 });
    backend({ team: { ...TEAM, import_job: failed }, jobs: { j1: () => jsonResponse(failed) } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "The import stopped: Clone failed. No retries are left. Check the repository settings above, then use Re-import.",
    );
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Re-import" })).toBeEnabled();
  });

  it("doesn't point to Re-import once a viva has started", async () => {
    const failed = importJob("failed", { current_step: "cloning", error: "Clone failed.", retries_left: 0 });
    backend({ team: { ...TEAM, import_job: failed, viva_started: true }, jobs: { j1: () => jsonResponse(failed) } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("No retries are left.");
    expect(alert).not.toHaveTextContent("Re-import");
  });

  it("labels the last successful import after a re-import fails", async () => {
    const failed = importJob("failed", { current_step: "cloning", progress: 10, error: "The chosen commit was not found in this repository." });
    backend({ team: { ...TEAM, import_job: failed }, jobs: { j1: () => jsonResponse(failed) } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("The chosen commit was not found in this repository.");
    expect(
      screen.getByText(
        "Last successful import: commit 7c2e91a (10 Nov 2026, 23:41), imported 12 Nov, 14:20. It stays in use until a new import succeeds.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Commit to assess")).toHaveDisplayValue("Last commit before the deadline");
    expect(screen.getByRole("link", { name: "Open the authorship map" })).toHaveAttribute("href", "/teams/t6/authorship");
  });

  it("shows a finished import with all three steps done", async () => {
    backend({ jobs: { j1: () => jsonResponse(importJob("done", { progress: 100 })) } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    expect(await screen.findByText("Imported 12 Nov, 14:20")).toBeInTheDocument();
    expect(screen.getByLabelText("Commit to assess")).toHaveDisplayValue("Last commit before the deadline · 7c2e91a, 10 Nov 2026, 23:41");
    expect(screen.queryByText(/Last successful import/)).not.toBeInTheDocument();
    const steps = await screen.findByRole("list", { name: "Steps" });
    expect(steps).not.toHaveTextContent("waits for author mapping");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("Author mapping", () => {
  const DONE = { ...TEAM, import_job: importJob("done", { progress: 100 }) };
  const doneJobs = { j1: () => jsonResponse(importJob("done", { progress: 100 })) };
  const apiError = (status: number, code: string, message: string, fields?: Record<string, string>) =>
    jsonResponse({ error: { code, message, ...(fields ? { fields } : {}) } }, { status });

  async function mapLaptopTo(name: string) {
    const user = userEvent.setup();
    const authors = await screen.findByRole("table", { name: "Git authors" });
    await user.selectOptions(within(authors).getByLabelText("Maps to, for laptop-user <user@laptop.local>"), name);
    await user.click(screen.getByRole("button", { name: "Save mapping" }));
  }

  it("says why the server refused a mapping: a student not in the team (422)", async () => {
    backend({
      team: DONE,
      jobs: doneJobs,
      routes: {
        "PUT /repositories/r6/authors": () =>
          apiError(422, "validation_error", "Invalid request.", { authors: "Selected student is not a member of this team." }),
      },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    await mapLaptopTo("Student W");
    expect(await screen.findByRole("alert")).toHaveTextContent("Selected student is not a member of this team.");
  });

  it("says why the server refused a mapping: an import started meanwhile (409)", async () => {
    backend({
      team: DONE,
      jobs: doneJobs,
      routes: {
        "PUT /repositories/r6/authors": () => apiError(409, "conflict", "Cannot update author mappings while an import is in progress."),
      },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    await mapLaptopTo("Student W");
    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot update author mappings while an import is in progress.");
  });

  it("loads the authors again when the server no longer has one (404)", async () => {
    backend({
      team: DONE,
      jobs: doneJobs,
      routes: { "PUT /repositories/r6/authors": () => apiError(404, "not_found", "Not found.") },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    await mapLaptopTo("Student W");
    expect(await screen.findByRole("alert")).toHaveTextContent("One of these Git authors is no longer in the repository.");
    await waitFor(() => expect(callsTo("GET", "/repositories/r6/authors").length).toBeGreaterThan(1));
  });

  it("saves every author's mapping, and says so once the saved mapping is back", async () => {
    let held = AUTHORS;
    backend({
      team: DONE,
      jobs: doneJobs,
      authors: () => held,
      routes: {
        "PUT /repositories/r6/authors": (init) => {
          const sent = (JSON.parse(init!.body as string) as { authors: { id: string; user_id: string | null; ignored: boolean }[] }).authors;
          held = AUTHORS.map((a) => ({ ...a, ...sent.find((x) => x.id === a.id) }));
          return jsonResponse(held);
        },
      },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    const authors = await screen.findByRole("table", { name: "Git authors" });
    await user.selectOptions(within(authors).getByLabelText("Maps to, for laptop-user <user@laptop.local>"), "Student W");
    await user.click(screen.getByRole("button", { name: "Save mapping" }));

    expect(await screen.findByText("3 of 3 mapped")).toBeInTheDocument();
    expect(screen.getByText("Mapping saved.")).toBeInTheDocument();
    expect(screen.queryByText("Not mapped. Blocks question generation.")).not.toBeInTheDocument();
    expect(bodyOf("PUT", "/repositories/r6/authors")).toEqual({
      authors: [
        { id: "g1", user_id: "sU", ignored: false },
        { id: "g4", user_id: "sW", ignored: false },
        { id: "g5", user_id: null, ignored: true },
      ],
    });
  });
});

describe("Delete team", () => {
  const DELETE = "DELETE /teams/t6";

  async function openDialog(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole("button", { name: "Delete team" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete Team 6?" });
    return { dialog, confirm: within(dialog).getByRole("button", { name: "Delete team" }) };
  }

  it("is not offered to a tutor", async () => {
    backend({ team: { ...TEAM, my_role: "tutor" } });
    renderWithProviders(<TeamSetup teamId="t6" />);

    await membersTable();
    expect(screen.queryByRole("button", { name: "Delete team" })).not.toBeInTheDocument();
  });

  it("asks a co-owner first, and deletes nothing when cancelled", async () => {
    backend({ team: { ...TEAM, my_role: "co_owner" } });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    const { dialog } = await openDialog(user);
    expect(dialog).toHaveAccessibleDescription(
      "This deletes the team with its repository, and its students' questions and unstarted vivas for Assignment 2. The students stay in the course. It cannot be undone.",
    );
    expect(within(dialog).queryByRole("textbox")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete team" })).toHaveFocus();
    expect(callsTo("DELETE", "/teams/t6")).toHaveLength(0);
  });

  it("deletes it once, goes to the assignment without it, and drops it from the cache", async () => {
    let answer: (response: Response) => void = () => {};
    backend({ routes: { [DELETE]: () => new Promise<Response>((resolve) => (answer = resolve)) } });
    const { queryClient, unmount } = renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();
    const teams = [{ id: "t1", name: "Team 1" }, { id: "t6", name: "Team 6" }];
    const students = [{ id: "sU", team: "Team 6" }, { id: "sA", team: "Team 1" }];
    queryClient.setQueryData(["assignments", "a2"], { id: "a2", teams, students });
    queryClient.setQueryData(["assignments", "a2", "vivas"], []);
    queryClient.setQueryData(["teams", "t1"], { other_teams: [{ id: "t6", name: "Team 6" }] });

    const { confirm } = await openDialog(user);
    await user.dblClick(confirm);
    const readsBefore = callsTo("GET", "/teams/t6").length;
    await act(async () => answer(new Response(null, { status: 204 })));

    expect(await screen.findByText("Team 6 is deleted. Opening the assignment…")).toBeInTheDocument();
    expect(callsTo("DELETE", "/teams/t6")).toHaveLength(1);
    expect(router.replace).toHaveBeenCalledExactlyOnceWith("/assignments/a2");
    expect(callsTo("GET", "/teams/t6")).toHaveLength(readsBefore);
    expect(queryClient.getQueryState(["assignments", "a2"])?.isInvalidated).toBe(true);

    unmount(); // The assignment opens.
    expect(queryClient.getQueryData(["assignments", "a2"])).toEqual({
      id: "a2",
      teams: [{ id: "t1", name: "Team 1" }],
      students: [{ id: "sU", team: null }, { id: "sA", team: "Team 1" }],
    });
    for (const key of [["teams", "t6"], ["teams", "t1"], ["assignments", "a2", "vivas"]]) {
      expect(queryClient.getQueryData(key)).toBeUndefined();
    }
  });

  it("shows the server's reason when it is refused, and can be closed", async () => {
    const refused =
      "This team cannot be deleted because a student in this assignment has already started a viva. Only an empty team with no repository can be deleted now.";
    backend({
      routes: { [DELETE]: () => jsonResponse({ error: { code: "conflict", message: refused } }, { status: 409 }) },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    const { dialog, confirm } = await openDialog(user);
    await user.click(confirm);

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(refused);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete team" })).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("gives the reference of an unexpected error", async () => {
    backend({
      routes: {
        [DELETE]: () =>
          jsonResponse(
            { error: { code: "internal_error", message: "Something went wrong on our side." } },
            { status: 500, headers: { "X-Request-ID": "req-9" } },
          ),
      },
    });
    renderWithProviders(<TeamSetup teamId="t6" />);
    const user = userEvent.setup();

    const { dialog, confirm } = await openDialog(user);
    await user.click(confirm);

    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side.");
    expect(alert).toHaveTextContent("req-9");
    expect(router.replace).not.toHaveBeenCalled();
  });
});
