import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { CodeLine } from "@/components/code-viewer";
import { AuthorshipMap, authorshipHref, peopleOf, type AuthorshipSelection } from "@/features/teams/authorship-map";
import type { AnalysisFlag, AuthorshipOverview, FileAuthorship, HotSpot, Job, TeamDetail } from "@/lib/api/types";
import { renderWithProviders } from "@/test/render";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const TEAM = {
  id: "t2",
  name: "Team 2",
  my_role: "owner",
  course: { id: "c1", code: "ISYS2101" },
  assignment: { id: "a2", title: "Assignment 2", exclude_patterns: [] },
  members: [],
  available: [],
  other_teams: [],
  repository: null,
  import_job: null,
  questions_generated: true,
  viva_started: true,
} satisfies TeamDetail;

const OVERVIEW: AuthorshipOverview = {
  commit: { sha: "a1f3c9e7d2", committed_at: "2026-11-10T16:41:00Z" }, // 10 Nov, 23:41
  totals: { files: 3, lines: 3920 },
  members: [
    { id: "sA", name: "Student A" },
    { id: "sB", name: "Student B" },
    { id: "sD", name: "Student D" },
  ],
  // As the server sends them: by folder, then name; skipped files have no lines or shares.
  files: [
    { path: "docs/diagram.png", lines: 0, shares: [], language: null, best_effort: false, skip_reason: "binary" },
    { path: "scripts/report.py", lines: 30, shares: [{ user_id: "sB", percent: 90 }], language: "python", best_effort: true, skip_reason: null },
    {
      path: "src/main/java/shop/Cart.java",
      lines: 120,
      shares: [{ user_id: "sA", percent: 70 }, { user_id: "sD", percent: 22 }, { user_id: "sB", percent: 8 }],
      language: "java",
      best_effort: false,
      skip_reason: null,
    },
    { path: "src/main/java/shop/Money.java", lines: 40, shares: [{ user_id: "sD", percent: 100 }], language: "java", best_effort: false, skip_reason: null },
    { path: "src/main/java/shop/Starter.java", lines: 12, shares: [], language: "java", best_effort: false, skip_reason: null },
    {
      path: "src/test/java/shop/CartTest.java",
      lines: 60,
      shares: [{ user_id: "sA", percent: 50 }, { user_id: "sB", percent: 50 }],
      language: "java",
      best_effort: false,
      skip_reason: null,
    },
  ],
  students: [
    { user_id: "sA", lines: 1034, owned: 9, shared: 2 },
    { user_id: "sB", lines: 640, owned: 4, shared: 1 },
    { user_id: "sD", lines: 900, owned: 6, shared: 2 },
  ],
};

const FILE: FileAuthorship = {
  path: "src/main/java/shop/Cart.java",
  language: "java",
  best_effort: false,
  skip_reason: null,
  code: "public Money total(Coupon coupon) {\n  return sum;\n}",
  line_authors: ["sA", "sD", null],
  functions: [
    {
      id: "fn1",
      name: "total()",
      kind: "function",
      best_effort: false,
      start_line: 1,
      end_line: 3,
      owner: "sA",
      shares: [{ user_id: "sA", percent: 67 }, { user_id: "sD", percent: 33 }],
    },
  ],
};

const PY_FILE: FileAuthorship = {
  path: "scripts/report.py",
  language: "python",
  best_effort: true,
  skip_reason: null,
  code: "x = 1\ny = 2",
  line_authors: ["sB", "sD"],
  functions: [
    { id: "b1", name: "block 1", kind: "block", best_effort: true, start_line: 1, end_line: 2, owner: null, shares: [{ user_id: "sB", percent: 50 }, { user_id: "sD", percent: 50 }] },
  ],
};

const SKIPPED: FileAuthorship = {
  path: "docs/diagram.png",
  language: null,
  best_effort: false,
  skip_reason: "binary",
  code: "",
  line_authors: [],
  functions: [],
};

const LINES: CodeLine[] = [
  { number: 1, tokens: [{ content: "public Money total(Coupon coupon) {" }], author: { name: "Student A", initial: "A", index: 0 } },
  { number: 2, tokens: [{ content: "  return sum;" }], author: { name: "Student D", initial: "D", index: 2 } },
  { number: 3, tokens: [{ content: "}" }] },
];

// As GET /repositories/{id}/hotspots sends them; out of rank order here to check the sort.
const HOT_SPOTS: HotSpot[] = [
  {
    id: "h3",
    user_id: "sA",
    name: "render_receipt",
    file_path: "templates/receipt.hbs",
    start_line: 1,
    end_line: 30,
    // Same score as h2, ranked after it by the picker; lizard can't measure the language.
    score: 0.64,
    rank: 3,
    signals: { complexity: null, lines: 30, churn: 2, late_commit: false, shared: false, ownership: 0.9 },
  },
  {
    id: "h2",
    user_id: "sA",
    name: "CouponService.apply()",
    file_path: "src/main/java/shop/CouponService.java",
    start_line: 10,
    end_line: 30,
    score: 0.64,
    rank: 2,
    signals: { complexity: 5, lines: 21, churn: 4, late_commit: false, shared: true, ownership: 0.38 },
  },
  {
    id: "h1",
    user_id: "sA",
    name: "Cart.total()",
    file_path: "src/main/java/shop/Cart.java",
    start_line: 1,
    end_line: 3,
    score: 0.82,
    rank: 1,
    signals: { complexity: 4, lines: 3, churn: 7, late_commit: true, shared: false, ownership: 0.67 },
  },
  {
    id: "h9",
    user_id: "sB",
    name: "CartItem.price()",
    file_path: "src/main/java/shop/CartItem.java",
    start_line: 5,
    end_line: 9,
    score: 0.5,
    rank: 1,
    signals: { complexity: 2, lines: 5, churn: 1, late_commit: false, shared: false, ownership: 1 },
  },
];

// As GET /repositories/{id}/flags sends them: a commit flag names a file at most, never a line.
const LATE_PUSH: AnalysisFlag = {
  id: "f3",
  type: "late_push",
  user_id: "sD",
  file_path: "src/main/java/shop/Money.java",
  line: null,
  detail: "Commit 8a97f3a is dated 2026-10-09 07:40 UTC (before the deadline) but was pushed at 2026-10-21 02:00 UTC (after the deadline).",
};

const FLAGS: AnalysisFlag[] = [
  { id: "f1", type: "instruction_comment", user_id: null, file_path: "src/main/java/shop/CouponService.java", line: 12, detail: "A comment reads like an instruction to the AI." },
  { id: "f2", type: "commit_mismatch", user_id: "sB", file_path: null, line: null, detail: "3 commits were pushed by another member's account." },
];

function render(
  selection: Partial<AuthorshipSelection> = {},
  props: { file?: FileAuthorship; lines?: CodeLine[]; hotSpots?: HotSpot[] | null; flags?: AnalysisFlag[] | null; team?: TeamDetail; overview?: AuthorshipOverview } = {},
) {
  const file = props.file ?? FILE;
  return renderWithProviders(
    <AuthorshipMap
      team={props.team ?? TEAM}
      overview={props.overview ?? OVERVIEW}
      file={file}
      lines={props.lines ?? LINES}
      hotSpots={props.hotSpots === undefined ? HOT_SPOTS : props.hotSpots}
      flags={props.flags === undefined ? FLAGS : props.flags}
      selection={{ student: null, file: file.path, lines: null, ...selection }}
    />,
  );
}

describe("authorshipHref", () => {
  it("puts the selection in the address and jumps to the first line", () => {
    expect(authorshipHref("t2", {})).toBe("/teams/t2/authorship");
    expect(authorshipHref("t2", { student: "sA", file: "src/A.java", lines: { start: 40, end: 51 } })).toBe(
      "/teams/t2/authorship?student=sA&file=src%2FA.java&lines=40-51#L40",
    );
  });
});

describe("peopleOf", () => {
  const letters = (...names: string[]) =>
    [...peopleOf(names.map((name, i) => ({ id: `s${i}`, name }))).values()].map((p) => p.initial);

  it("gives one letter, from the last part of a name", () => {
    expect(letters("Student A", "Nguyen Van binh", "")).toEqual(["A", "B", "?"]);
  });

  it("gives two letters to the members who would share one, and only to them", () => {
    expect(letters("An Nguyen", "Binh Nguyen", "Chi Tran")).toEqual(["AN", "BN", "T"]);
    expect(letters("An", "Tran Thi Anh")).toEqual(["AN", "TA"]);
  });

  it("uses the middle name when the first one is the same too", () => {
    expect(letters("Nguyen Van An", "Nguyen Thi Anh")).toEqual(["VA", "TA"]);
    // Nothing tells these apart but their colours.
    expect(letters("Nguyen Van An", "Nguyen Van Anh")).toEqual(["NA", "NA"]);
  });

  it("keeps each member's name and place in the team", () => {
    expect(peopleOf([{ id: "s1", name: "An Nguyen" }, { id: "s2", name: "Binh Nguyen" }]).get("s2")).toEqual({
      name: "Binh Nguyen",
      initial: "BN",
      index: 1,
    });
  });
});

describe("AuthorshipMap", () => {
  it("shows the commit, the files by folder, the code by author, the flags and every student", () => {
    render();

    expect(screen.getByRole("heading", { level: 1, name: "Team 2 authorship" })).toBeInTheDocument();
    expect(screen.getByText("Commit a1f3c9e, 10 Nov 2026, 23:41 · 3 files, 3,920 lines")).toBeInTheDocument();
    expect(within(screen.getByRole("navigation", { name: "Breadcrumb" })).getByRole("link", { name: "Team 2" })).toHaveAttribute(
      "href",
      "/teams/t2",
    );

    const files = screen.getByRole("navigation", { name: "Files" });
    expect(files).toHaveTextContent("src/main/java/shop/");
    expect(files).toHaveTextContent("src/test/java/shop/");
    const cart = within(files).getByRole("link", { name: /Cart\.java/ });
    expect(cart).toHaveAttribute("aria-current", "true");
    expect(cart).toHaveTextContent("A 70%, D 22%, B 8%");
    expect(within(files).getByRole("link", { name: /Money\.java/ })).toHaveAttribute(
      "href",
      "/teams/t2/authorship?file=src%2Fmain%2Fjava%2Fshop%2FMoney.java",
    );

    const code = screen.getByRole("region", { name: "Code: Cart.java" });
    expect(within(code).getByLabelText("Written by Student A")).toHaveTextContent("A");
    expect(within(code).getByLabelText("Written by Student D")).toHaveTextContent("D");
    expect(code.querySelector("#L2")).not.toBeNull();

    const flags = screen.getByRole("region", { name: "Flags" });
    expect(flags).toHaveTextContent("Instruction-like comment. A comment reads like an instruction to the AI. (CouponService.java, line 12)");
    expect(flags).toHaveTextContent("it is never sent to the AI as an instruction.");
    expect(within(flags).getByRole("link", { name: "Show line" })).toHaveAttribute(
      "href",
      "/teams/t2/authorship?file=src%2Fmain%2Fjava%2Fshop%2FCouponService.java&lines=12-12#L12",
    );
    expect(flags).toHaveTextContent("Commit mismatch · Student B. 3 commits were pushed by another member's account.");

    const students = screen.getByRole("complementary", { name: "Students" });
    expect(within(students).getByRole("link", { name: "Show Student A's hot spots" })).toHaveAttribute(
      "href",
      "/teams/t2/authorship?student=sA&file=src%2Fmain%2Fjava%2Fshop%2FCart.java",
    );
  });

  it("narrows to one student: their files, numbers and hot spots, by rank", () => {
    render({ student: "sA" });

    const files = screen.getByRole("navigation", { name: "Files" });
    expect(within(files).queryByRole("link", { name: /Money\.java/ })).not.toBeInTheDocument();
    expect(within(files).getByRole("link", { name: /CartTest\.java/ })).toBeInTheDocument();

    const panel = screen.getByRole("complementary", { name: "Student A" });
    expect(panel).toHaveTextContent("Lines1,034");
    expect(panel).toHaveTextContent("Owned9");
    expect(panel).toHaveTextContent("Shared2");
    const spots = within(panel).getAllByRole("listitem");
    expect(spots.map((li) => li.textContent)).toEqual([
      "Cart.total()0.82src/main/java/shop/Cart.javaComplexity 4 · changed 7 times · late commit",
      "CouponService.apply()0.64src/main/java/shop/CouponService.javaShared, A wrote 38% · changed 4 times",
      // No complexity where lizard can't measure it.
      "render_receipt0.64templates/receipt.hbschanged 2 times",
    ]);
    expect(within(spots[0]!).getByRole("link", { name: "Cart.total()" })).toHaveAttribute(
      "href",
      "/teams/t2/authorship?student=sA&file=src%2Fmain%2Fjava%2Fshop%2FCart.java&lines=1-3#L1",
    );

    // A flag about another student is left out; one about no student stays.
    const flags = screen.getByRole("region", { name: "Flags" });
    expect(flags).not.toHaveTextContent("Commit mismatch");
    expect(flags).toHaveTextContent("Instruction-like comment");
  });

  it("shows a late push as an info flag, with its reason and a link to its file", () => {
    render({}, { flags: [LATE_PUSH] });
    const flags = screen.getByRole("region", { name: "Flags" });
    expect(flags).toHaveTextContent(`○ Info · Late push · Student D. ${LATE_PUSH.detail} (Money.java) Show file`);
    expect(within(flags).getByRole("link", { name: "Show file" })).toHaveAttribute(
      "href",
      "/teams/t2/authorship?file=src%2Fmain%2Fjava%2Fshop%2FMoney.java",
    );
  });

  it("links a late push to its line when the server sends one", () => {
    render({ student: "sD" }, { flags: [{ ...LATE_PUSH, line: 7 }] });
    const flags = screen.getByRole("region", { name: "Flags" });
    expect(flags).toHaveTextContent("(Money.java, line 7)");
    expect(within(flags).getByRole("link", { name: "Show line" })).toHaveAttribute(
      "href",
      "/teams/t2/authorship?student=sD&file=src%2Fmain%2Fjava%2Fshop%2FMoney.java&lines=7-7#L7",
    );
  });

  it("filters late pushes by student, keeping the ones about nobody", () => {
    const flags = [LATE_PUSH, { ...LATE_PUSH, id: "f4", user_id: null, file_path: null, detail: "Pushed by an unmapped author." }];
    const { unmount } = render({ student: "sD" }, { flags });
    expect(screen.getByRole("region", { name: "Flags" })).toHaveTextContent("Late push · Student D. Commit 8a97f3a");
    unmount();

    render({ student: "sA" }, { flags });
    const forA = screen.getByRole("region", { name: "Flags" });
    expect(forA).not.toHaveTextContent("Student D");
    expect(forA).toHaveTextContent("Late push. Pushed by an unmapped author.");
    expect(within(forA).queryByRole("link")).not.toBeInTheDocument();
  });

  it("shows three flags of a type, folds the rest, and never hides another type behind them", () => {
    const late = Array.from({ length: 40 }, (_, i) => ({ ...LATE_PUSH, id: `late${i}`, detail: `Late commit ${i}.` }));
    const low: AnalysisFlag = { id: "low", type: "low_contribution", user_id: "sB", file_path: null, line: null, detail: "Too little code." };
    render({}, { flags: [FLAGS[1]!, ...late, low] });

    const flags = screen.getByRole("region", { name: "Flags" });
    expect(within(flags).getByText("Late commit 2.", { exact: false })).toBeVisible();
    expect(within(flags).getByText("Late commit 3.", { exact: false })).not.toBeVisible();
    expect(within(flags).getByText("Late push: 37 more")).toBeVisible();
    // What to review comes first.
    expect(flags).toHaveTextContent(/^◆ Review · Low contribution · Student B.*◆ Review · Commit mismatch · Student B.*○ Info · Late push/);
  });

  it("says the code is not checked for flags yet, and shows no section when there are none", () => {
    const { unmount } = render({}, { flags: null });
    expect(screen.getByText("The code is not checked for flags yet.")).toBeInTheDocument();
    unmount();
    render({}, { flags: [] });
    expect(screen.queryByText("The code is not checked for flags yet.")).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Flags" })).not.toBeInTheDocument();
  });

  it("shows a shared hot spot with a late commit, the student's smaller share rounded, linked to its own file", () => {
    // As the picker's 30% fallback sends it (even_split: Binh wrote 4 of Cart.total's 9 lines).
    const shared: HotSpot = {
      id: "h4",
      user_id: "sD",
      name: "Cart.total()",
      file_path: "src/main/java/shop/Order.java",
      start_line: 31,
      end_line: 39,
      score: 0.39,
      rank: 1,
      signals: { complexity: 2, lines: 9, churn: 2, late_commit: true, shared: true, ownership: 0.4444 },
    };
    render({ student: "sD" }, { hotSpots: [shared] });

    const spot = within(screen.getByRole("complementary", { name: "Student D" })).getByRole("listitem");
    expect(spot).toHaveTextContent("Shared, D wrote 44% · changed 2 times · late commit");
    // Not the loaded file (Cart.java): the link opens Order.java at the hot spot.
    expect(within(spot).getByRole("link", { name: "Cart.total()" })).toHaveAttribute(
      "href",
      "/teams/t2/authorship?student=sD&file=src%2Fmain%2Fjava%2Fshop%2FOrder.java&lines=31-39#L31",
    );
  });

  it("names the function a hot spot jumps to, with its shares", () => {
    render({ student: "sA", lines: { start: 1, end: 3 } });
    expect(screen.getByRole("region", { name: "Code: Cart.java" })).toHaveTextContent("total() · A 67%, D 33%");
  });

  it("lists skipped files with why, files no student wrote, and best-effort files", () => {
    render();
    const files = screen.getByRole("navigation", { name: "Files" });
    const png = within(files).getByRole("link", { name: /diagram\.png/ });
    expect(png).toHaveTextContent("Skipped: binary file");
    expect(within(png).queryByRole("img")).not.toBeInTheDocument();
    expect(within(files).getByRole("link", { name: /Starter\.java/ })).toHaveTextContent("No student lines");
    expect(within(files).getByRole("link", { name: /report\.py/ })).toHaveTextContent("B 90% · best effort");
  });

  it("outlines each function with its owner and links it", () => {
    render();
    const code = screen.getByRole("region", { name: "Code: Cart.java" });
    expect(code).toHaveTextContent("total() · owned by Student A, 67%");
    expect(within(code).getByRole("link", { name: "total()" })).toHaveAttribute(
      "href",
      "/teams/t2/authorship?file=src%2Fmain%2Fjava%2Fshop%2FCart.java&lines=1-3#L1",
    );
    // Line 3 has no author (template code), but keeps the gutter.
    expect(code.querySelector("#L3")!.firstElementChild).toHaveAttribute("aria-hidden", "true");
  });

  it("labels a best-effort file and its 30-line blocks, shared by no owner", () => {
    render({}, {
      file: PY_FILE,
      lines: [
        { number: 1, tokens: [{ content: "x = 1" }], author: { name: "Student B", initial: "B", index: 1 } },
        { number: 2, tokens: [{ content: "y = 2" }], author: { name: "Student D", initial: "D", index: 2 } },
      ],
    });
    const code = screen.getByRole("region", { name: "Code: report.py" });
    expect(code).toHaveTextContent("python, best effort");
    expect(code).toHaveTextContent("block 1 · 30-line block · shared: B 50%, D 50% · best effort");
  });

  it("shows a skipped file as a note, not code", () => {
    render({}, { file: SKIPPED, lines: [] });
    const panel = screen.getByRole("region", { name: "Code: diagram.png" });
    expect(panel).toHaveTextContent("Skipped: binary file. It is listed but not read, so it has no authors and is never a hot spot.");
  });

  it("names the shares of two members with the same initial by two letters each", () => {
    const members = [{ id: "sA", name: "An Nguyen" }, { id: "sB", name: "Binh Nguyen" }, { id: "sD", name: "Chi Tran" }];
    render({}, { overview: { ...OVERVIEW, members } });
    const test = within(screen.getByRole("navigation", { name: "Files" })).getByRole("link", { name: /CartTest\.java/ });
    expect(test).toHaveTextContent("AN 50%, BN 50%");
    expect(screen.getByRole("region", { name: "Code: Cart.java" })).toHaveTextContent("total() · owned by An Nguyen, 67%");
  });

  it("says hot spots are not picked yet until the server has them", () => {
    render({ student: "sA" }, { hotSpots: null });
    expect(screen.getByRole("complementary", { name: "Student A" })).toHaveTextContent("Hot spots are not picked yet.");
  });

  it("says a student has no hot spots when the picker found none for them", () => {
    render({ student: "sD" });
    const panel = screen.getByRole("complementary", { name: "Student D" });
    expect(panel).toHaveTextContent("No hot spots for this student.");
    expect(within(panel).queryByRole("listitem")).not.toBeInTheDocument();
  });

  it("says the map is the last good import while a re-import runs or after it failed", () => {
    const job: Job = {
      id: "j1",
      type: "import",
      target_id: "r1",
      status: "running",
      progress: 40,
      current_step: "mapping",
      steps: ["cloning", "mapping", "picking_hot_spots"],
      error: null,
      retries_left: 3,
    };
    const { unmount } = render({}, { team: { ...TEAM, import_job: job } });
    expect(screen.getByText("A re-import is running. This map shows the last successful import until the new one succeeds.")).toBeInTheDocument();
    unmount();
    render({}, { team: { ...TEAM, import_job: { ...job, status: "failed", error: "The commit was not found." } } });
    expect(screen.getByText("The last re-import failed. This map shows the last successful import.")).toBeInTheDocument();
  });

  it("loads the page for the student chosen in the filter, keeping the file", async () => {
    render();
    await userEvent.setup().selectOptions(screen.getByRole("combobox", { name: "Filter by student" }), "Student D");
    expect(router.push).toHaveBeenCalledWith("/teams/t2/authorship?student=sD&file=src%2Fmain%2Fjava%2Fshop%2FCart.java");
  });
});
