import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { QuestionReview } from "@/features/questions/question-review";
import type {
  AssignmentDetail,
  AuthorshipOverview,
  FileAuthorship,
  PoolQuestion,
  QuestionPool,
} from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
let search = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/assignments/a2/questions",
  useSearchParams: () => search,
}));
vi.mock("@/lib/code/highlight-action", () => ({ highlightCode: () => new Promise(() => {}) }));

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  search = new URLSearchParams();
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
  router.replace.mockReset();
});

const ASSIGNMENT = {
  id: "a2",
  title: "Assignment 2",
  course: { id: "c1", code: "ISYS2101" },
  my_role: "owner",
  deadline: "2026-11-10T16:59:00Z",
  viva_opens_at: "2026-11-12T01:00:00Z",
  viva_closes_at: "2026-11-21T16:59:00Z",
  teams: [],
  generate_job: null,
  students: [
    { id: "sA", name: "Student A", team: "Team 1", questions_approved: true, viva_open: false, question_status: "approved", questions_selected: 8 },
    { id: "sD", name: "Student D", team: "Team 2", questions_approved: false, viva_open: false, question_status: "needs_approval", questions_selected: 7 },
    { id: "sU", name: "Student U", team: "Team 5", questions_approved: false, viva_open: false, question_status: "waiting", questions_selected: 0 },
  ],
} as unknown as AssignmentDetail;

const q = (id: string, over: Partial<PoolQuestion>): PoolQuestion => ({
  id,
  type: "explain",
  difficulty: "easy",
  text: `Question ${id}`,
  file_path: "src/main/java/shop/Cart.java",
  start_line: 46,
  end_line: 50,
  code: { path: "src/main/java/shop/Cart.java", first_line: 40, text: Array.from({ length: 12 }, (_, i) => `line ${40 + i}`).join("\n") },
  expected_points: ["First point", "Second point"],
  source: "ai",
  validator: { passed: true, message: null },
  selected: false,
  locked: false,
  ...over,
});

const QUESTIONS: PoolQuestion[] = [
  q("e1", { type: "explain", selected: true, text: "Explain what sumOfLines() returns." }),
  q("e2", { type: "explain", selected: true }),
  q("w1", { type: "why", selected: true, text: "Why do you cap the discount at the subtotal?" }),
  q("w2", { type: "why", selected: true }),
  q("w3", { type: "why", selected: false, text: "Why is Money final?" }),
  q("w4", {
    type: "why",
    validator: { passed: false, message: "Validator failed: \"Money\" is not in lines owned by Student D." },
  }),
  q("f1", { type: "what_if", selected: true }),
  q("f2", { type: "what_if", selected: true, locked: true, text: "What if Money.of() got a negative amount?" }),
  q("t1", { type: "trace", selected: true }),
];

const POOL: QuestionPool = {
  student: { id: "sD", name: "Student D", team: "Team 2" },
  status: "needs_approval",
  mix: { explain: 2, why: 3, what_if: 2, trace: 1 },
  questions: QUESTIONS,
  approved_at: null,
  low_contribution: { flagged: false, detail: null },
  short_viva_questions: null,
  regenerate_job: null,
};

// Team 5 after the generation job: Student U was left without questions.
const MISSED_TEAM = {
  id: "t5",
  name: "Team 5",
  members: [{ id: "sU", name: "Student U" }],
  steps: { questions_generated: "failed" },
};

type Route = (init: RequestInit | undefined) => Response | Promise<Response>;
function backend(routes: Record<string, Route>) {
  fetchMock.mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input).replace("/api/v1", "")}`;
    const route = routes[key];
    if (!route) throw new Error(`No fake for ${key}`);
    return route(init);
  });
}
const calls = (key: string) =>
  fetchMock.mock.calls.filter(([input, init]) => `${init?.method ?? "GET"} ${String(input).replace("/api/v1", "")}` === key);
const body = (key: string, i = 0) => JSON.parse(String(calls(key)[i]![1]?.body));

const POOL_URL = "GET /students/sD/questions?assignment=a2";

describe("QuestionReview", () => {
  it("opens on the first student who needs approval, with the mix, the pool by type and the code", async () => {
    backend({ "GET /assignments/a2": () => jsonResponse(ASSIGNMENT), [POOL_URL]: () => jsonResponse(POOL) });
    renderWithProviders(<QuestionReview assignmentId="a2" />);

    expect(await screen.findByRole("heading", { level: 2, name: "Student D" })).toBeInTheDocument();
    expect(screen.getByText("Team 2 · needs approval · 7 of 8 selected")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Go to student" })).toHaveValue("sD");

    const mix = await screen.findByRole("status", { name: "Selected per type, against the mix" });
    expect(mix).toHaveTextContent("Why2of 31 more needed");
    expect(mix).toHaveTextContent("Explain2of 2Fits the mix");
    expect(within(mix).getByRole("button", { name: "Approve 8 questions" })).toBeDisabled();
    expect(mix).toHaveTextContent("7 selected. Fit the mix to approve.");

    // The first selected question is open, with its code beside it.
    const list = screen.getByRole("region", { name: "Question pool" });
    expect(within(list).getByRole("button", { name: "Explain what sumOfLines() returns." })).toHaveAttribute("aria-expanded", "true");
    expect(list).toHaveTextContent("First point");
    const code = screen.getByRole("region", { name: "Code for the open question" });
    expect(code).toHaveTextContent("Cited: lines 46 to 50");

    // A question that failed the validator cannot be selected; one seen in a viva is locked.
    expect(within(list).getByRole("checkbox", { name: "Select: Question w4" })).toBeDisabled();
    await userEvent.setup().click(within(list).getByRole("button", { name: "What if Money.of() got a negative amount?" }));
    expect(list).toHaveTextContent("A student has seen this question in a viva");
    expect(within(list).queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
  });

  it("selects a question, and approves once the mix fits", async () => {
    const user = userEvent.setup();
    let pool = POOL;
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      [POOL_URL]: () => jsonResponse(pool),
      "PATCH /questions/w3": () => {
        pool = { ...POOL, questions: QUESTIONS.map((x) => (x.id === "w3" ? { ...x, selected: true } : x)) };
        return jsonResponse(pool.questions.find((x) => x.id === "w3"));
      },
      "POST /students/sD/questions/selection?assignment=a2": () => {
        pool = { ...pool, status: "approved", approved_at: "2026-11-14T03:20:00Z" };
        return jsonResponse(pool);
      },
      "GET /courses": () => jsonResponse({ items: [], total: 0, page: 1, page_size: 25 }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);

    await user.click(await screen.findByRole("checkbox", { name: "Select: Why is Money final?" }));
    expect(body("PATCH /questions/w3")).toEqual({ selected: true });
    const approve = await screen.findByRole("button", { name: "Approve 8 questions" });
    await waitFor(() => expect(approve).toBeEnabled());
    await user.click(approve);
    expect(body("POST /students/sD/questions/selection?assignment=a2")).toEqual({ action: "approve" });
    expect(await screen.findByText("Student D's 8 questions are approved.")).toBeInTheDocument();
    expect(await screen.findByText("Approved 14 Nov, 10:20")).toBeInTheDocument();
  });

  it("edits a question's text, which is checked again", async () => {
    const user = userEvent.setup();
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      [POOL_URL]: () => jsonResponse(POOL),
      "PATCH /questions/e1": () => jsonResponse({ ...QUESTIONS[0], text: "Explain sumOfLines() for two items." }),
      "GET /courses": () => jsonResponse({ items: [], total: 0, page: 1, page_size: 25 }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const box = screen.getByRole("textbox", { name: "Question" });
    await user.clear(box);
    await user.type(box, "Explain sumOfLines() for two items.");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(body("PATCH /questions/e1")).toEqual({ text: "Explain sumOfLines() for two items." });
    expect(await screen.findByText("Question saved and checked again.")).toBeInTheDocument();
  });

  it("drops a question after asking first", async () => {
    const user = userEvent.setup();
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      [POOL_URL]: () => jsonResponse(POOL),
      "PATCH /questions/e1": () => jsonResponse(QUESTIONS[0]),
      "GET /courses": () => jsonResponse({ items: [], total: 0, page: 1, page_size: 25 }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);
    await user.click(await screen.findByRole("button", { name: "Drop" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Drop this question?");
    await user.click(within(dialog).getByRole("button", { name: "Drop question" }));
    await waitFor(() => expect(calls("PATCH /questions/e1")).toHaveLength(1));
    expect(body("PATCH /questions/e1")).toEqual({ dropped: true });
  });

  describe("once the student has seen questions (M20)", () => {
    /** 12 questions, 3 explain, 4 why, 3 what if and 2 trace, of which some were seen. */
    const poolWith = (seen: string[], over: Partial<QuestionPool> = {}): QuestionPool => ({
      ...POOL,
      questions: (["explain", "why", "what_if", "trace"] as const).flatMap((type, i) =>
        Array.from({ length: [3, 4, 3, 2][i]! }, (_, n) => q(`${type}${n + 1}`, { type, locked: seen.includes(`${type}${n + 1}`) })),
      ),
      ...over,
    });
    const FINISHED = ["explain1", "explain2", "why1", "why2", "why3", "what_if1", "what_if2", "trace1"];
    const LEAD = "Not enough unseen questions for a full viva yet.";
    const show = async (pool: QuestionPool, assignment: AssignmentDetail = ASSIGNMENT) => {
      search = new URLSearchParams("student=sD");
      backend({
        "GET /assignments/a2": () => jsonResponse(assignment),
        [POOL_URL]: () => jsonResponse(pool),
        "POST /students/sD/questions/selection?assignment=a2": () =>
          jsonResponse({ ...pool, questions: pool.questions.map((x) => ({ ...x, selected: !x.locked })) }),
        "GET /courses": () => jsonResponse({ items: [], total: 0, page: 1, page_size: 25 }),
      });
      renderWithProviders(<QuestionReview assignmentId="a2" />);
      await screen.findByRole("region", { name: "Question pool" });
    };

    it("says which types are short, and still auto-selects what is left", async () => {
      const user = userEvent.setup();
      await show(poolWith(FINISHED));
      expect(screen.getByText(LEAD).parentElement).toHaveTextContent(`${LEAD} Still missing: 1 explain, 2 why, 1 what if.`);
      expect(screen.getByRole("button", { name: "Regenerate pool" })).toBeDisabled();
      await user.click(screen.getByRole("button", { name: "Auto-select 8" }));
      expect(await screen.findByText("4 questions are selected, but the mix is not full yet.")).toBeInTheDocument();
    });

    it("does not count a question that failed the validator", async () => {
      const pool = poolWith(["trace1"]);
      pool.questions.find((x) => x.id === "trace2")!.validator = { passed: false, message: "Failed." };
      await show(pool);
      expect(screen.getByText(LEAD).parentElement).toHaveTextContent("Still missing: 1 trace.");
    });

    it.each([
      ["one question was seen and the rest still fill the mix", poolWith(["explain1"]), ASSIGNMENT],
      ["nothing was seen, even when the pool is short", { ...POOL, questions: [QUESTIONS[0]!] }, ASSIGNMENT],
      ["a shorter viva is approved", poolWith(FINISHED, { approved_at: "2026-11-11T03:00:00Z", short_viva_questions: 4 }), ASSIGNMENT],
      [
        "the viva is open",
        poolWith(FINISHED),
        { ...ASSIGNMENT, students: ASSIGNMENT.students.map((s) => ({ ...s, viva_open: true })) } as AssignmentDetail,
      ],
    ])("shows no notice when %s", async (_when, pool, assignment) => {
      await show(pool, assignment);
      expect(screen.queryByText(LEAD)).not.toBeInTheDocument();
    });

    it("does not promise a new pool when a question is dropped", async () => {
      const user = userEvent.setup();
      await show(poolWith(["explain1"]));
      await user.click(screen.getByRole("button", { name: "Question explain2" }));
      await user.click(await screen.findByRole("button", { name: "Drop" }));
      expect(await screen.findByRole("alertdialog")).toHaveTextContent(
        "The pool can't be regenerated, because Student D has already seen some of its questions.",
      );
    });
  });

  it("offers a shorter viva for low contribution (M5)", async () => {
    const user = userEvent.setup();
    const few = QUESTIONS.slice(0, 4).map((x) => ({ ...x, selected: true }));
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      [POOL_URL]: () =>
        jsonResponse({ ...POOL, questions: few, low_contribution: { flagged: true, detail: "Student D wrote 6% of the code." } }),
      "PUT /students/sD/accommodation?assignment=a2": () => new Response(null, { status: 204 }),
      "GET /courses": () => jsonResponse({ items: [], total: 0, page: 1, page_size: 25 }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);
    expect(await screen.findByText("Low contribution.")).toBeInTheDocument();
    expect(screen.getByText(/Student D wrote 6% of the code/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Approve a shorter viva of 4 questions" }));
    expect(body("PUT /students/sD/accommodation?assignment=a2")).toEqual({ short_viva_questions: 4 });
    expect(await screen.findByText("A shorter viva of 4 questions is approved for Student D.")).toBeInTheDocument();
  });

  it("moves between students through the address", async () => {
    const user = userEvent.setup();
    search = new URLSearchParams("student=sU");
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /students/sU/questions?assignment=a2": () =>
        jsonResponse({ ...POOL, student: { id: "sU", name: "Student U", team: "Team 5" }, status: "waiting", questions: [] }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);
    expect(await screen.findByRole("heading", { name: "No questions yet" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next to approve: next student who needs approval" }));
    expect(router.replace).toHaveBeenCalledWith("/assignments/a2/questions?student=sD", { scroll: false });
    await user.click(screen.getByRole("button", { name: "Previous student" }));
    expect(router.replace).toHaveBeenCalledWith("/assignments/a2/questions?student=sD", { scroll: false });
  });

  it("offers Generate pool to a student left without questions after the generation job", async () => {
    const user = userEvent.setup();
    search = new URLSearchParams("student=sU");
    const job = { id: "j1", type: "generate", status: "failed", progress: 100, step: null, error: null, log: [] };
    backend({
      "GET /assignments/a2": () => jsonResponse({ ...ASSIGNMENT, teams: [MISSED_TEAM] }),
      "GET /students/sU/questions?assignment=a2": () =>
        jsonResponse({
          ...POOL,
          student: { id: "sU", name: "Student U", team: "Team 5" },
          status: "waiting",
          questions: [],
          regenerate_job: { ...job, id: "j2", error: "The model did not answer." },
        }),
      "POST /students/sU/questions/regenerate?assignment=a2": () =>
        jsonResponse({ ...job, id: "j3", status: "queued", progress: 0, error: null }, { status: 202 }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);

    expect(await screen.findByText(/Student U has no questions yet/)).toBeInTheDocument();
    expect(screen.getByText("Generating the pool failed: The model did not answer.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Generate pool" }));
    await waitFor(() => expect(calls("POST /students/sU/questions/regenerate?assignment=a2")).toHaveLength(1));
  });

  it.each([
    [0, true],
    [1, false],
  ])("with a failed generation and %i retries left, offers Generate pool: %s", async (retries_left, offered) => {
    search = new URLSearchParams("student=sU");
    backend({
      "GET /assignments/a2": () =>
        jsonResponse({ ...ASSIGNMENT, teams: [MISSED_TEAM], generate_job: { id: "j1", status: "failed", retries_left } }),
      "GET /students/sU/questions?assignment=a2": () =>
        jsonResponse({ ...POOL, student: { id: "sU", name: "Student U", team: "Team 5" }, status: "waiting", questions: [] }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);

    expect(await screen.findByRole("heading", { name: "No questions yet" })).toBeInTheDocument();
    expect(screen.queryAllByRole("button", { name: "Generate pool" })).toHaveLength(offered ? 1 : 0);
  });

  it("sends a student without questions to Teams before the generation job", async () => {
    search = new URLSearchParams("student=sU");
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /students/sU/questions?assignment=a2": () =>
        jsonResponse({ ...POOL, student: { id: "sU", name: "Student U", team: "Team 5" }, status: "waiting", questions: [] }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);

    expect(await screen.findByText(/Generate them from Teams/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Generate pool" })).not.toBeInTheDocument();
  });

  it("leaves out course students in no team of the assignment", async () => {
    const noTeam = { id: "sZ", name: "Student Z", team: null, questions_approved: false, viva_open: false, question_status: "waiting", questions_selected: 0 };
    backend({
      "GET /assignments/a2": () => jsonResponse({ ...ASSIGNMENT, students: [...ASSIGNMENT.students, noTeam] }),
      [POOL_URL]: () => jsonResponse(POOL),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);

    const goTo = await screen.findByRole("combobox", { name: "Go to student" });
    expect(within(goTo).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["sA", "sD", "sU"]);
  });

  it("shows no students while nobody is in a team", async () => {
    backend({
      "GET /assignments/a2": () =>
        jsonResponse({ ...ASSIGNMENT, students: ASSIGNMENT.students.map((s) => ({ ...s, team: null, question_status: "waiting" })) }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);

    expect(await screen.findByRole("heading", { name: "No students yet" })).toBeInTheDocument();
  });
});

describe("QuestionReview once the student's viva is open", () => {
  const OPEN = {
    ...ASSIGNMENT,
    students: ASSIGNMENT.students.map((s) =>
      s.id === "sD" ? { ...s, viva_open: true, questions_approved: true, question_status: "approved" as const, questions_selected: 8 } : s,
    ),
  } as AssignmentDetail;
  const APPROVED: QuestionPool = { ...POOL, status: "approved", approved_at: "2026-11-11T03:00:00Z" };

  it("fixes the selection but still lets an unseen question be reworded", async () => {
    const user = userEvent.setup();
    search = new URLSearchParams("student=sD");
    backend({
      "GET /assignments/a2": () => jsonResponse(OPEN),
      [POOL_URL]: () => jsonResponse(APPROVED),
      "PATCH /questions/e1": (init) => jsonResponse({ ...QUESTIONS[0]!, text: JSON.parse(String(init?.body)).text }),
    });
    renderWithProviders(<QuestionReview assignmentId="a2" />);

    expect(await screen.findByText(/Student D's viva is open, so the selected questions are fixed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Auto-select 8" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Regenerate pool" })).toBeDisabled();

    const list = screen.getByRole("region", { name: "Question pool" });
    expect(within(list).getByRole("checkbox", { name: "Select: Explain what sumOfLines() returns." })).toBeDisabled();
    expect(within(list).getByRole("checkbox", { name: "Select: Why is Money final?" })).toBeDisabled();

    // The open selected question: no Drop or Regenerate, but Edit works.
    expect(within(list).getByRole("button", { name: "Drop" })).toBeDisabled();
    expect(within(list).getByRole("button", { name: "Regenerate" })).toBeDisabled();
    await user.click(within(list).getByRole("button", { name: "Edit" }));
    const box = within(list).getByRole("textbox");
    await user.clear(box);
    await user.type(box, "What does sumOfLines() add up?");
    await user.click(within(list).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PATCH /questions/e1")).toHaveLength(1));
    expect(body("PATCH /questions/e1")).toEqual({ text: "What does sumOfLines() add up?" });

    // An unselected question can still be dropped or replaced: it is not in the viva.
    await user.click(within(list).getByRole("button", { name: "Why is Money final?" }));
    expect(within(list).getByRole("button", { name: "Drop" })).toBeEnabled();
  });
});

describe("Add question (S8)", () => {
  const TEAM = { id: "t2", name: "Team 2", members: [{ id: "sD", name: "Student D" }], steps: { analysed: "done" } };
  const WITH_CODE = { ...ASSIGNMENT, teams: [TEAM] } as unknown as AssignmentDetail;
  const CART = "src/main/java/shop/Cart.java";
  const OVERVIEW = {
    commit: { sha: "9f3c2ab", committed_at: "2026-11-09T08:00:00Z" },
    totals: { files: 3, lines: 62 },
    members: [
      { id: "sC", name: "Student C" },
      { id: "sD", name: "Student D" },
    ],
    files: [
      { path: "src/main/java/shop/App.java", lines: 50, shares: [{ user_id: "sC", percent: 100 }], best_effort: false },
      { path: CART, lines: 12, shares: [{ user_id: "sD", percent: 66.7 }], best_effort: false },
      { path: "logo.png", lines: 0, shares: [], best_effort: false, skip_reason: "binary" },
    ],
    students: [],
  } as unknown as AuthorshipOverview;
  const FILE = {
    path: CART,
    language: "java",
    best_effort: false,
    code: Array.from({ length: 12 }, (_, i) => `code ${i + 1}`).join("\n"),
    line_authors: Array.from({ length: 12 }, (_, i) => (i < 8 ? "sD" : "sC")),
    functions: [
      { id: "fn1", name: "total()", kind: "function", best_effort: false, start_line: 3, end_line: 6, owner: "sD", shares: [{ user_id: "sD", percent: 100 }] },
      { id: "fn2", name: "clear()", kind: "function", best_effort: false, start_line: 7, end_line: 10, owner: null, shares: [{ user_id: "sD", percent: 50 }] },
    ],
  } as unknown as FileAuthorship;
  const MINE = q("m1", { type: "why", source: "manual", text: "Why does total() add the lines up?", start_line: 3, end_line: 6, file_path: CART });
  const ADD = "POST /students/sD/questions?assignment=a2";
  const refuse = (status: number, code: string, message: string, fields: Record<string, string> = {}) => () =>
    jsonResponse({ error: { code, message, fields } }, { status });

  function show(routes: Record<string, Route> = {}, pool: () => QuestionPool = () => POOL, assignment = WITH_CODE) {
    search = new URLSearchParams("student=sD");
    backend({
      "GET /assignments/a2": () => jsonResponse(assignment),
      [POOL_URL]: () => jsonResponse(pool()),
      "GET /teams/t2": () => jsonResponse({ id: "t2", repository: { id: "r2" } }),
      "GET /repositories/r2/authorship": () => jsonResponse(OVERVIEW),
      [`GET /repositories/r2/authorship?file=${encodeURIComponent(CART)}`]: () => jsonResponse(FILE),
      "GET /courses": () => jsonResponse({ items: [], total: 0, page: 1, page_size: 25 }),
      ...routes,
    });
    return renderWithProviders(<QuestionReview assignmentId="a2" />);
  }
  const openForm = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole("button", { name: "Add question" }));
    return screen.findByRole("form", { name: "Add a question for Student D" });
  };
  const fill = async (user: ReturnType<typeof userEvent.setup>) => {
    const form = await openForm(user);
    await user.selectOptions(within(form).getByRole("combobox", { name: "File" }), CART);
    await user.selectOptions(await within(form).findByRole("combobox", { name: "Function (optional)" }), "fn1");
    await user.type(within(form).getByRole("textbox", { name: "Question" }), "Why does total() add the lines up?");
    await user.selectOptions(within(form).getByRole("combobox", { name: "Type" }), "why");
    await user.type(within(form).getByRole("textbox", { name: "Point 1" }), "It sums the lines");
    await user.type(within(form).getByRole("textbox", { name: "Point 2" }), "It returns Money");
    return form;
  };
  const expectFilled = (form: HTMLElement) => {
    expect(within(form).getByRole("combobox", { name: "File" })).toHaveValue(CART);
    expect(within(form).getByRole("spinbutton", { name: "First line" })).toHaveValue(3);
    expect(within(form).getByRole("spinbutton", { name: "Last line" })).toHaveValue(6);
    expect(within(form).getByRole("textbox", { name: "Question" })).toHaveValue("Why does total() add the lines up?");
    expect(within(form).getByRole("combobox", { name: "Type" })).toHaveValue("why");
    expect(within(form).getByRole("textbox", { name: "Point 2" })).toHaveValue("It returns Money");
  };

  it("shows the code to choose from, the student's files first, and adds the question", async () => {
    const user = userEvent.setup();
    let pool = POOL;
    show(
      {
        [ADD]: () => {
          pool = { ...POOL, questions: [...QUESTIONS, MINE] };
          return jsonResponse(MINE, { status: 201 });
        },
      },
      () => pool,
    );
    const form = await openForm(user);

    // Files that were skipped hold no code to ask about.
    const files = within(form).getByRole("combobox", { name: "File" });
    expect(within(files).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Choose a file",
      `${CART} · Student D 67%`,
      "src/main/java/shop/App.java",
    ]);
    await user.selectOptions(files, CART);
    const code = await screen.findByRole("region", { name: "Code for the new question" });
    expect(code).toHaveTextContent("code 12");
    expect(within(code).getAllByLabelText("Written by Student C")).toHaveLength(4);

    // A function fills in its lines; typing other lines lets go of it.
    const fn = within(form).getByRole("combobox", { name: "Function (optional)" });
    await user.selectOptions(fn, "fn2");
    expect(within(form).getByText("Student D wrote 2 of the 4 chosen lines. Most of them should be theirs.")).toBeInTheDocument();
    expect(code).toHaveTextContent("Chosen: lines 7 to 10");
    const last = within(form).getByRole("spinbutton", { name: "Last line" });
    await user.clear(last);
    await user.type(last, "8");
    expect(fn).toHaveValue("");
    expect(within(form).getByText("Student D wrote 2 of the 2 chosen lines. Most of them should be theirs.")).toBeInTheDocument();

    await user.type(within(form).getByRole("textbox", { name: "Question" }), " Why does total() add the lines up? ");
    await user.selectOptions(within(form).getByRole("combobox", { name: "Type" }), "why");
    await user.selectOptions(within(form).getByRole("combobox", { name: "Difficulty" }), "hard");
    await user.type(within(form).getByRole("textbox", { name: "Point 1" }), "It sums the lines");
    await user.type(within(form).getByRole("textbox", { name: "Point 2" }), "It returns Money");
    await user.type(within(form).getByRole("textbox", { name: "Point 4 (optional)" }), "An empty cart is zero");
    await user.click(within(form).getByRole("button", { name: "Add question" }));

    expect(await screen.findByText("Question added. It passed the validator. Select it to use it in the viva.")).toBeInTheDocument();
    expect(body(ADD)).toEqual({
      text: "Why does total() add the lines up?",
      type: "why",
      difficulty: "hard",
      file_path: CART,
      start_line: 7,
      end_line: 8,
      expected_points: ["It sums the lines", "It returns Money", "An empty cart is zero"],
    });

    // The pool is back with the new question open: written by hand, unselected, and never regenerated.
    const list = screen.getByRole("region", { name: "Question pool" });
    expect(within(list).getByRole("button", { name: MINE.text })).toHaveAttribute("aria-expanded", "true");
    expect(within(list).getAllByText("Written by hand")).toHaveLength(1);
    expect(within(list).getByRole("checkbox", { name: `Select: ${MINE.text}` })).not.toBeChecked();
    expect(within(list).getByRole("button", { name: "Edit" })).toBeEnabled();
    expect(within(list).getByRole("button", { name: "Drop" })).toBeEnabled();
    expect(within(list).queryByRole("button", { name: "Regenerate" })).not.toBeInTheDocument();
  });

  it("checks what is missing before sending anything", async () => {
    const user = userEvent.setup();
    show();
    const form = await openForm(user);
    const submit = within(form).getByRole("button", { name: "Add question" });
    await user.click(submit);

    const file = within(form).getByRole("combobox", { name: "File" });
    expect(await within(form).findByText("Choose the file the question is about.")).toBeInTheDocument();
    expect(file).toHaveAccessibleDescription("Choose the file the question is about.");
    expect(file).toHaveFocus();
    expect(within(form).getAllByText("Enter a line number.")).toHaveLength(2);
    expect(within(form).getByText("Write the question in at least 10 characters.")).toBeInTheDocument();
    expect(within(form).getAllByText("Enter at least 2 points.")).toHaveLength(2);

    await user.selectOptions(file, CART);
    await user.type(within(form).getByRole("spinbutton", { name: "First line" }), "6");
    await user.type(within(form).getByRole("spinbutton", { name: "Last line" }), "3");
    await user.click(submit);
    expect(await within(form).findByText("The last line can't be before the first.")).toBeInTheDocument();
    expect(calls(ADD)).toHaveLength(0);
  });

  it("shows each failed check on its field and keeps everything typed", async () => {
    const user = userEvent.setup();
    show({
      [ADD]: refuse(422, "validation_error", "The question was not saved, because it fails the validator: …", {
        start_line: "1/4 cited lines are owned or claimed; 60% required.",
        text: "Question contains identifiers absent from the cited snippet and source file.",
      }),
    });
    const form = await fill(user);
    await user.click(within(form).getByRole("button", { name: "Add question" }));

    const first = within(form).getByRole("spinbutton", { name: "First line" });
    await waitFor(() => expect(first).toHaveAccessibleDescription("1/4 cited lines are owned or claimed; 60% required."));
    expect(first).toHaveFocus();
    expect(within(form).getByRole("textbox", { name: "Question" })).toHaveAccessibleDescription(
      /^Question contains identifiers absent from the cited snippet and source file\./,
    );
    expectFilled(form);
  });

  it("keeps everything typed when the server refuses, even if the viva has opened since", async () => {
    const user = userEvent.setup();
    const { queryClient } = show({
      [ADD]: refuse(409, "conflict", "This student's viva is open, so their selected questions can't change."),
    });
    const form = await fill(user);
    await user.click(within(form).getByRole("button", { name: "Add question" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent("This student's viva is open");
    expectFilled(form);

    // A refresh in the background finds the pool being generated: the form stays.
    queryClient.setQueryData(["assignments", "a2", "questions", "sD"], { ...POOL, status: "generating", questions: [] });
    expectFilled(screen.getByRole("form", { name: "Add a question for Student D" }));
  });

  it("marks each line with the same letters as the authorship map", async () => {
    const user = userEvent.setup();
    const members = [{ id: "sC", name: "An Nguyen" }, { id: "sD", name: "Binh Nguyen" }];
    show({ "GET /repositories/r2/authorship": () => jsonResponse({ ...OVERVIEW, members }) });
    await user.selectOptions(within(await openForm(user)).getByRole("combobox", { name: "File" }), CART);

    expect((await screen.findAllByLabelText("Written by Binh Nguyen")).map((line) => line.textContent)).toEqual(Array(8).fill("BN"));
    expect(screen.getAllByLabelText("Written by An Nguyen").map((line) => line.textContent)).toEqual(Array(4).fill("AN"));
  });

  it("works with the keyboard alone, and gives the focus back", async () => {
    const user = userEvent.setup();
    show({ [ADD]: () => jsonResponse(MINE, { status: 201 }) });
    const add = await screen.findByRole("button", { name: "Add question" });
    add.focus();
    await user.keyboard("{Enter}");
    const form = await screen.findByRole("form", { name: "Add a question for Student D" });
    expect(screen.getByRole("heading", { name: "Add a question for Student D" })).toHaveFocus();
    await user.tab();
    expect(within(form).getByRole("combobox", { name: "File" })).toHaveFocus();
    await user.tab();
    await user.tab();
    await user.tab();
    expect(within(form).getByRole("textbox", { name: "Question" })).toHaveFocus();
    await user.keyboard("Why does it?");
    for (let i = 0; i < 8; i++) await user.tab();
    expect(within(form).getByRole("button", { name: "Cancel" })).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add question" })).toHaveFocus();

    // Enter in a field sends the form.
    const again = await fill(user);
    await user.click(within(again).getByRole("textbox", { name: "Point 2" }));
    await user.keyboard("{Enter}");
    await waitFor(() => expect(calls(ADD)).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "Add question" })).toHaveFocus());
    expect(screen.getByRole("region", { name: "Question pool" })).toBeInTheDocument();
  });

  it("says when the code can't be loaded, and tries again", async () => {
    const user = userEvent.setup();
    let down = true;
    show({
      "GET /repositories/r2/authorship": () =>
        down ? refuse(500, "internal_error", "Something went wrong.")() : jsonResponse(OVERVIEW),
    });
    await user.click(await screen.findByRole("button", { name: "Add question" }));
    expect(await screen.findByRole("heading", { name: /The team's code could not be loaded/ })).toBeInTheDocument();
    down = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("combobox", { name: "File" })).toBeInTheDocument();
  });

  it("is offered to a student who has no questions at all", async () => {
    show({}, () => ({ ...POOL, status: "waiting", questions: [] }));
    expect(await screen.findByRole("heading", { name: "No questions yet" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add question" })).toBeEnabled();
  });

  it("is off while the viva is open, and not shown before the team's code is analysed", async () => {
    const open = { ...WITH_CODE, students: WITH_CODE.students.map((s) => ({ ...s, viva_open: true })) } as AssignmentDetail;
    const { unmount } = show({}, undefined, open);
    expect(await screen.findByRole("button", { name: "Add question" })).toBeDisabled();
    unmount();

    show({}, undefined, { ...WITH_CODE, teams: [{ ...TEAM, steps: { analysed: "running" } }] } as unknown as AssignmentDetail);
    await screen.findByRole("region", { name: "Question pool" });
    expect(screen.queryByRole("button", { name: "Add question" })).not.toBeInTheDocument();
  });
});
