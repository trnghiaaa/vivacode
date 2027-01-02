import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AssignmentOverview } from "@/features/assignments/assignment-overview";
import type { AssignmentDetail, Job, PipelineState, TeamImportPreview, TeamPipeline } from "@/lib/api/types";
import { assignmentSettings } from "@/test/assignment-settings";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const steps = (...states: PipelineState[]): TeamPipeline["steps"] => ({
  repo_added: states[0] ?? "not_started",
  analysed: states[1] ?? "not_started",
  authors_mapped: states[2] ?? "not_started",
  questions_generated: states[3] ?? "not_started",
  questions_approved: states[4] ?? "not_started",
  vivas_done: states[5] ?? "not_started",
  reviewed: states[6] ?? "not_started",
});

const TEAM_1: TeamPipeline = {
  id: "t1",
  name: "Team 1",
  members: [
    { id: "s5", name: "Student E" },
    { id: "s6", name: "Student F" },
  ],
  steps: steps("done", "done", "done", "done", "done", "running", "running"),
  vivas: { done: 3, total: 4 },
  unmapped_authors: 0,
  failed_job: null,
};

const TEAM_5: TeamPipeline = {
  id: "t5",
  name: "Team 5",
  members: [{ id: "s17", name: "Student Q" }],
  steps: steps("done", "failed"),
  vivas: { done: 0, total: 0 },
  unmapped_authors: 0,
  failed_job: { id: "j5", message: "Clone failed: repository not found. Check the URL or token.", retries_left: 3 },
};

const TEAM_6: TeamPipeline = {
  id: "t6",
  name: "Team 6",
  members: [],
  steps: steps("done", "done", "running"),
  vivas: { done: 0, total: 0 },
  unmapped_authors: 1,
  failed_job: null,
};

/** Authors mapped and no questions yet: ready to generate. */
const TEAM_7: TeamPipeline = { ...TEAM_6, id: "t7", name: "Team 7", steps: steps("done", "done", "done"), unmapped_authors: 0 };

const A2: AssignmentDetail = {
  id: "a2",
  title: "Assignment 2",
  deadline: "2026-11-10T16:59:00Z", // 10 Nov 2026, 23:59 in Vietnam
  viva_opens_at: "2026-11-12T01:00:00Z", // 12 Nov, 08:00
  viva_closes_at: "2026-11-21T16:59:00Z", // 21 Nov, 23:59
  vivas_opened_at: null,
  course: { id: "c1", code: "ISYS2101", name: "Software Engineering Project" },
  my_role: "owner",
  progress: {
    repos_imported: { done: 5, total: 6 },
    questions_approved: { done: 16, total: 24 },
    vivas_done: { done: 9, total: 16 },
    vivas_reviewed: { done: 4, total: 9 },
  },
  teams: [TEAM_1, TEAM_5, TEAM_6],
  students: [
    { id: "s5", name: "Student E", team: "Team 1", questions_approved: true, viva_open: true, question_status: "approved", questions_selected: 8 },
    { id: "s6", name: "Student F", team: "Team 1", questions_approved: true, viva_open: false, question_status: "approved", questions_selected: 8 },
    { id: "s7", name: "Student G", team: "Team 1", questions_approved: true, viva_open: false, question_status: "approved", questions_selected: 8 },
    { id: "s17", name: "Student Q", team: "Team 5", questions_approved: false, viva_open: false, question_status: "waiting", questions_selected: 0 },
  ],
  generate_job: null,
  settings: assignmentSettings({ exclude_patterns: ["node_modules/"] }),
  settings_locked_at: "2026-11-12T02:00:00Z",
  vivas_started: 9,
};

const job = (status: Job["status"], extra: Partial<Job> = {}): Job => ({
  id: "g1",
  type: "generate",
  target_id: "a2",
  status,
  progress: status === "done" ? 100 : 40,
  current_step: "validating",
  steps: ["generating", "validating"],
  error: null,
  retries_left: 3,
  ...extra,
});

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

/** GET /assignments/a2 answers from `assignments` in turn (the last repeats); anything else must be in `routes`. */
function backend({ assignments = [A2], routes = {} }: { assignments?: AssignmentDetail[]; routes?: Record<string, Handler> }) {
  let calls = 0;
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input).replace(/^\/api\/v1/, "");
    const method = init?.method ?? "GET";
    if (method === "GET" && url === "/assignments/a2") {
      const a = assignments[Math.min(calls, assignments.length - 1)]!;
      calls += 1;
      return jsonResponse(a);
    }
    if (method === "GET" && url.startsWith("/courses")) return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
    const handler = routes[`${method} ${url}`];
    if (handler) return handler(init);
    throw new Error(`Unexpected request ${method} ${url}`);
  });
}

const callsTo = (method: string, path: string) =>
  fetchMock.mock.calls.filter(([input, init]) => String(input) === `/api/v1${path}` && (init?.method ?? "GET") === method);

const rowOf = async (team: string) =>
  within(await screen.findByRole("table", { name: "Teams" }))
    .getAllByRole("row")
    .find((row) => within(row).queryByRole("link", { name: team }))!;

describe("AssignmentOverview", () => {
  it("shows the header, the numbers and a pipeline per team", async () => {
    backend({});
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading assignment…");
    expect(await screen.findByRole("heading", { level: 1, name: "Assignment 2" })).toBeInTheDocument();
    expect(screen.getByText("Deadline 10 Nov 2026, 23:59 · Viva window 12 Nov, 08:00 to 21 Nov, 23:59")).toBeInTheDocument();

    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "ISYS2101" })).toHaveAttribute("href", "/courses/c1");
    expect(within(crumbs).getByText("Assignment 2")).toHaveAttribute("aria-current", "page");
    const tabs = within(screen.getByRole("navigation", { name: "Sections" })).getAllByRole("link");
    expect(tabs.map((tab) => [tab.textContent, tab.getAttribute("href")])).toEqual([
      ["Teams", "/assignments/a2"],
      ["Questions", "/assignments/a2/questions"],
      ["Vivas", "/assignments/a2/vivas"],
      ["Settings", "/assignments/a2/settings"],
    ]);

    const numbers = screen.getAllByRole("term").map((term) => term.parentElement!.textContent);
    expect(numbers).toEqual([
      "Repos imported5of 6 teams",
      "Questions approved16of 24 students",
      "Vivas done9of 16 open",
      "Reviewed4of 9 done",
    ]);

    const team1 = await rowOf("Team 1");
    expect(within(team1).getByRole("link", { name: "Team 1" })).toHaveAttribute("href", "/teams/t1");
    expect(team1).toHaveTextContent("Student E, Student F");
    expect(within(team1).getByRole("img", { name: "Repo added: done" })).toBeInTheDocument();
    expect(within(team1).getByRole("img", { name: "Vivas done: in progress" })).toBeInTheDocument();
    expect(team1).toHaveTextContent("3 of 4 open vivas done");

    const team5 = await rowOf("Team 5");
    expect(within(team5).getByRole("img", { name: "Analysed: failed" })).toBeInTheDocument();
    expect(team5).toHaveTextContent("Clone failed: repository not found. Check the URL or token.");
    expect(within(team5).getByRole("button", { name: "Retry" })).toBeInTheDocument();

    const team6 = await rowOf("Team 6");
    expect(team6).toHaveTextContent("No members yet");
    expect(team6).toHaveTextContent("1 Git author not mapped yet");

    expect(screen.getByRole("note", { name: "Status key" })).toBeInTheDocument();
    expect(screen.getByText("No team is ready to generate")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate questions" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Open vivas" })).toBeInTheDocument();
  });

  it("says what to do when a team's repo has no student commits", async () => {
    // The generation has run, so the team is also left without questions.
    const team9: TeamPipeline = { ...TEAM_7, id: "t9", name: "Team 9", steps: steps("done", "done", "failed", "failed") };
    backend({ assignments: [{ ...A2, teams: [TEAM_1, team9] }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    const row = await rowOf("Team 9");
    expect(within(row).getByRole("img", { name: "Authors mapped: failed" })).toBeInTheDocument();
    expect(row).toHaveTextContent(
      "No student commits were found. Pick another commit or check the repository on the team's page.",
    );
    expect(within(row).queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    // Generate pool would not help: there is no student code to ask about.
    expect(screen.queryByText(/students without questions/)).not.toBeInTheDocument();
    expect(screen.getByText("No team is ready to generate")).toBeInTheDocument();
  });

  it("lets tutors generate questions but not change teams or open vivas", async () => {
    backend({ assignments: [{ ...A2, my_role: "tutor", teams: [TEAM_1, TEAM_5, TEAM_7] }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    await screen.findByRole("table", { name: "Teams" });
    const tabs = within(screen.getByRole("navigation", { name: "Sections" })).getAllByRole("link");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["Teams", "Questions", "Vivas"]);
    expect(screen.queryByRole("button", { name: "Add team" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Import teams from CSV" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open vivas" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate questions" })).toBeEnabled();
  });

  it("asks a lecturer with no teams to add them", async () => {
    backend({ assignments: [{ ...A2, teams: [], students: [] }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    expect(await screen.findByRole("heading", { name: "Add the teams" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add team" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open vivas" })).not.toBeInTheDocument();
  });

  it("says when the assignment is not found", async () => {
    fetchMock.mockImplementation(async () =>
      jsonResponse({ error: { code: "not_found", message: "Not found." } }, { status: 404 }),
    );
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    expect(await screen.findByRole("heading", { name: "Assignment not found" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to Courses" })).toHaveAttribute("href", "/courses");
  });

  it("shows an error with Try again", async () => {
    let first = true;
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/v1/assignments/a2" && first) {
        first = false;
        return jsonResponse({ error: { code: "internal_error", message: "x" } }, { status: 500, headers: { "X-Request-ID": "req-2" } });
      }
      return String(input).startsWith("/api/v1/courses")
        ? jsonResponse({ items: [], total: 0, page: 1, page_size: 100 })
        : jsonResponse(A2);
    });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This assignment could not be loaded");
    expect(alert).toHaveTextContent("req-2");
    await userEvent.setup().click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table", { name: "Teams" })).toBeInTheDocument();
  });
});

describe("Live updates", () => {
  it("checks again every 2 seconds while a repo import runs", async () => {
    const importing = { ...TEAM_6, steps: steps("done", "running"), unmapped_authors: 0 };
    backend({ assignments: [{ ...A2, teams: [importing] }, { ...A2, teams: [TEAM_6] }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    expect(within(await rowOf("Team 6")).getByRole("img", { name: "Analysed: in progress" })).toBeInTheDocument();
    await waitFor(async () => expect(within(await rowOf("Team 6")).getByRole("img", { name: "Analysed: done" })).toBeInTheDocument(), {
      timeout: 4000,
    });
  });

  it("does not keep checking while only people are at work (vivas, reviews, author mapping)", async () => {
    backend({ assignments: [{ ...A2, teams: [TEAM_1, TEAM_6] }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    await screen.findByRole("table", { name: "Teams" });
    await new Promise((resolve) => setTimeout(resolve, 2500));
    expect(callsTo("GET", "/assignments/a2")).toHaveLength(1);
  });
});

describe("Generate questions", () => {
  it("starts a job for the ready teams and follows it to the end", async () => {
    let jobCalls = 0;
    backend({
      assignments: [{ ...A2, teams: [TEAM_1, TEAM_7] }],
      routes: {
        "POST /assignments/a2/questions/generate": () => jsonResponse(job("queued", { current_step: null })),
        "GET /jobs/g1": () => {
          jobCalls += 1;
          return jsonResponse(jobCalls === 1 ? job("running") : job("done"));
        },
      },
    });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    expect(await screen.findByText("1 team is ready to generate")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Generate questions" }));

    const panel = await screen.findByRole("region", { name: "Generating questions" });
    const stepList = await within(panel).findByRole("list", { name: "Steps" });
    await waitFor(() => expect(stepList).toHaveTextContent("Writing questions"));
    expect(stepList).toHaveTextContent("Checking line references");
    expect(screen.getByRole("button", { name: "Generating…" })).toBeDisabled();

    // The page checks the job again every 2 seconds.
    const done = await screen.findByText(/Questions are generated for the teams that were ready/, {}, { timeout: 4000 });
    expect(within(done).getByRole("link", { name: "Questions" })).toHaveAttribute("href", "/assignments/a2/questions");
    expect(callsTo("POST", "/assignments/a2/questions/generate")).toHaveLength(1);
  });

  it("points teams left without questions after the generation to Generate pool on Questions", async () => {
    // The job finished, but Team 8 has a student added afterwards with no pool.
    const team8: TeamPipeline = { ...TEAM_7, id: "t8", name: "Team 8", steps: steps("done", "done", "done", "failed") };
    backend({ assignments: [{ ...A2, teams: [TEAM_1, team8], generate_job: null }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    const note = await screen.findByText(/1 team has students without questions/);
    expect(note).toHaveTextContent("Build their pools with Generate pool on Questions.");
    expect(within(note).getByRole("link", { name: "Questions" })).toHaveAttribute("href", "/assignments/a2/questions");
    // Generating for the whole assignment again would not help.
    expect(screen.getByRole("button", { name: "Generate questions" })).toBeDisabled();
  });

  it("shows a failed generation with Retry", async () => {
    backend({
      assignments: [{ ...A2, generate_job: job("failed", { error: "The AI service is busy." }) }],
      routes: {
        "GET /jobs/g1": () => jsonResponse(job("failed", { error: "The AI service is busy." })),
        "POST /jobs/g1/retry": () => jsonResponse(job("running", { id: "g2" })),
        "GET /jobs/g2": () => jsonResponse(job("running", { id: "g2" })),
      },
    });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    const panel = await screen.findByRole("region", { name: "Generating questions" });
    const alert = await within(panel).findByRole("alert");
    expect(alert).toHaveTextContent("Question generation stopped: The AI service is busy.");

    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(within(panel).queryByRole("alert")).not.toBeInTheDocument());
    expect(callsTo("POST", "/jobs/g1/retry")).toHaveLength(1);
  });

  it("points to Generate pool when a failed generation has no retry left", async () => {
    const failed = job("failed", { error: "The AI service is busy.", retries_left: 0 });
    backend({ assignments: [{ ...A2, generate_job: failed }], routes: { "GET /jobs/g1": () => jsonResponse(failed) } });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    const panel = await screen.findByRole("region", { name: "Generating questions" });
    const alert = await within(panel).findByRole("alert");
    expect(alert).toHaveTextContent("No retries are left. Build each student's questions with Generate pool on Questions.");
    expect(within(alert).getByRole("link", { name: "Questions" })).toHaveAttribute("href", "/assignments/a2/questions");
    expect(within(alert).queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });
});

describe("Team actions", () => {
  it("retries a team's failed import", async () => {
    backend({ routes: { "POST /jobs/j5/retry": () => jsonResponse(job("running", { id: "j6", type: "import" })) } });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    await user.click(within(await rowOf("Team 5")).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Trying again. The team's progress updates by itself.")).toBeInTheDocument();
  });

  it("points to Re-import when a team's failed import has no retry left", async () => {
    const team5 = { ...TEAM_5, failed_job: { ...TEAM_5.failed_job!, retries_left: 0 } };
    backend({ assignments: [{ ...A2, teams: [team5] }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    const row = await rowOf("Team 5");
    expect(row).toHaveTextContent("No retries are left. Use Re-import on the team's page.");
    expect(within(row).getByRole("link", { name: "team's page" })).toHaveAttribute("href", "/teams/t5");
    expect(within(row).queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("adds a team and links to it", async () => {
    backend({ routes: { "POST /assignments/a2/teams": () => jsonResponse({ id: "t8", name: "Team 8" }, { status: 201 }) } });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Add team" }));
    const panel = screen.getByRole("region", { name: "Add team" });
    expect(within(panel).getByLabelText("Team name")).toHaveFocus();
    await user.click(within(panel).getByRole("button", { name: "Add team" }));
    expect(await within(panel).findByText("Enter the team name.")).toBeInTheDocument();

    await user.type(within(panel).getByLabelText("Team name"), "Team 8");
    await user.click(within(panel).getByRole("button", { name: "Add team" }));

    const notice = await screen.findByText(/Team 8 is added\./);
    expect(within(notice).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "/teams/t8");
    expect(JSON.parse(callsTo("POST", "/assignments/a2/teams")[0]![1]!.body as string)).toEqual({ name: "Team 8" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Add team" })).toHaveFocus());
  });

  it("imports teams from a CSV, with what each row does", async () => {
    const preview: TeamImportPreview = {
      rows: [
        { line: 2, team: "Team 8", email: "a@x.edu", student_name: "Student A", action: "add", new_team: true, from_team: null, errors: {} },
        { line: 3, team: "Team 1", email: "b@x.edu", student_name: "Student B", action: "move", new_team: false, from_team: "Team 2", errors: {} },
        { line: 4, team: "Team 1", email: "c@x.edu", student_name: "Student C", action: "add", new_team: false, from_team: null, errors: {} },
        { line: 5, team: "Team 1", email: "d@x.edu", student_name: "Student D", action: "none", new_team: false, from_team: null, errors: {} },
      ],
    };
    backend({
      routes: {
        "POST /assignments/a2/teams/import": (init) =>
          (init!.body as FormData).get("dry_run") === "true"
            ? jsonResponse(preview)
            : jsonResponse({ teams_created: 1, students_placed: 3, skipped: 0 }),
      },
    });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Import teams from CSV" }));
    const panel = screen.getByRole("region", { name: "Import teams from CSV" });
    await user.upload(within(panel).getByLabelText("CSV file"), new File(["team,email\n"], "teams.csv", { type: "text/csv" }));
    await user.click(within(panel).getByRole("button", { name: "Check file" }));

    expect(await within(panel).findByText("3 rows are ready, with 1 new team. 1 student is already in their team.")).toBeInTheDocument();
    const rows = within(within(panel).getByRole("table", { name: "Rows in the file" })).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Creates Team 8");
    expect(rows[2]).toHaveTextContent("Moves from Team 2 to Team 1");
    expect(rows[3]).toHaveTextContent("Joins Team 1");
    expect(rows[4]).toHaveTextContent("Already in Team 1");

    await user.click(within(panel).getByRole("button", { name: "Place 3 students" }));
    expect(await screen.findByText("Import done: 1 team created, 3 students placed, 0 skipped.")).toBeInTheDocument();
  });

  it("offers nothing to import when every student is already in their team", async () => {
    const preview: TeamImportPreview = {
      rows: ["a", "b"].map((id, i) => ({
        line: i + 2, team: "Team 1", email: `${id}@x.edu`, student_name: id, action: "none", new_team: false, from_team: null, errors: {},
      })),
    };
    backend({ routes: { "POST /assignments/a2/teams/import": () => jsonResponse(preview) } });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Import teams from CSV" }));
    const panel = screen.getByRole("region", { name: "Import teams from CSV" });
    await user.upload(within(panel).getByLabelText("CSV file"), new File(["team,email\n"], "teams.csv", { type: "text/csv" }));
    await user.click(within(panel).getByRole("button", { name: "Check file" }));

    expect(await within(panel).findByText("Nothing to change: 2 students are already in their team.")).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: /^Place/ })).not.toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Choose another file" })).toBeInTheDocument();
  });
});

describe("Open vivas", () => {
  it("opens the vivas of the students chosen among those ready", async () => {
    backend({ routes: { "POST /assignments/a2/vivas/open": () => jsonResponse({ opened: 1 }) } });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Open vivas" }));
    const panel = screen.getByRole("region", { name: "Open vivas" });
    const f = within(panel).getByLabelText("Student F · Team 1");
    const g = within(panel).getByLabelText("Student G · Team 1");
    expect(f).toBeChecked();
    expect(f).toHaveFocus();
    expect(g).toBeChecked();
    expect(within(panel).queryByLabelText(/Student Q/)).not.toBeInTheDocument();
    expect(panel).toHaveTextContent("1 more student is not ready: their questions are not approved yet.");
    expect(panel).toHaveTextContent("1 student already has an open viva.");
    // A viva that was reset gets another email and can have its own closing date.
    expect(panel).toHaveTextContent(
      "Each student chosen gets an email now. They can start between 12 Nov, 08:00 and 21 Nov, 23:59. After a reset, a viva can have its own closing date, which is in the email.",
    );

    await user.click(g);
    await user.click(within(panel).getByRole("button", { name: "Open the viva for 1 student" }));

    expect(await screen.findByText("The viva is open for 1 student, who has been emailed.")).toBeInTheDocument();
    expect(JSON.parse(callsTo("POST", "/assignments/a2/vivas/open")[0]![1]!.body as string)).toEqual({ student_ids: ["s6"] });
    await waitFor(() => expect(screen.getByRole("button", { name: "Open vivas" })).toHaveFocus());
  });

  it("explains why no viva can open yet", async () => {
    backend({
      assignments: [{ ...A2, students: A2.students.map((s) => ({ ...s, questions_approved: false, viva_open: false })) }],
    });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Open vivas" }));
    const panel = screen.getByRole("region", { name: "Open vivas" });
    expect(panel).toHaveTextContent("No student is ready yet.");
    expect(within(panel).queryByRole("button", { name: /^Open/ })).not.toBeInTheDocument();
  });

  it("is gone once every viva is open", async () => {
    backend({ assignments: [{ ...A2, students: A2.students.map((s) => ({ ...s, viva_open: true })) }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    await screen.findByRole("table", { name: "Teams" });
    expect(screen.queryByRole("button", { name: "Open vivas" })).not.toBeInTheDocument();
  });

  it("counts course students in no team apart from those waiting for questions", async () => {
    const noTeam = { id: "s99", name: "Student Z", team: null, questions_approved: false, viva_open: false, question_status: "waiting" as const, questions_selected: 0 };
    backend({ assignments: [{ ...A2, students: [...A2.students, noTeam] }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Open vivas" }));
    const panel = screen.getByRole("region", { name: "Open vivas" });
    expect(panel).toHaveTextContent("1 more student is not ready: their questions are not approved yet.");
    expect(panel).toHaveTextContent("1 student is in no team for this assignment, so has no questions.");
  });

  it("is not offered while no student is in a team", async () => {
    backend({ assignments: [{ ...A2, students: A2.students.map((s) => ({ ...s, team: null, questions_approved: false, viva_open: false })) }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    await screen.findByRole("table", { name: "Teams" });
    expect(screen.queryByRole("button", { name: "Open vivas" })).not.toBeInTheDocument();
  });

  it("is gone once every student in a team has an open viva, whatever the students in no team", async () => {
    const noTeam = { id: "s99", name: "Student Z", team: null, questions_approved: false, viva_open: false, question_status: "waiting" as const, questions_selected: 0 };
    backend({ assignments: [{ ...A2, students: [...A2.students.map((s) => ({ ...s, viva_open: true })), noTeam] }] });
    renderWithProviders(<AssignmentOverview assignmentId="a2" />);

    await screen.findByRole("table", { name: "Teams" });
    expect(screen.queryByRole("button", { name: "Open vivas" })).not.toBeInTheDocument();
  });
});
