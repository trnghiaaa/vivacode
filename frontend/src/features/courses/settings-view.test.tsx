import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SettingsView } from "@/features/courses/settings-view";
import type { AuditEntry, AuditLogPage, AuditPerson, CourseDetail, CoursePeople } from "@/lib/api/types";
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

const COURSE: CourseDetail = {
  id: "c1",
  code: "ISYS2101",
  name: "Software Engineering Project",
  term: "2026C",
  data_mode: "real",
  retention_until: "2099-05-31",
  my_role: "owner",
  staff: [
    { id: "u1", display_name: "Lecturer 1", role: "owner" },
    { id: "u2", display_name: "Lecturer 2", role: "co_owner" },
    { id: "u3", display_name: "Tutor 1", role: "tutor" },
  ],
  assignments: [],
};

const PEOPLE: CoursePeople = {
  students: [
    { id: "s3", name: "Student C", student_id: "s3900003", email: "c@x.edu", team: null, invite_status: "joined", invite_id: null, invite_sent_at: null },
  ],
  staff: [],
  removed_students: [],
};

const entry = (n: number, extra: Partial<AuditEntry> = {}): AuditEntry => ({
  id: `e${n}`,
  at: "2026-11-16T09:20:00Z", // 16 Nov, 16:20 in Vietnam
  actor: { id: "u1", display_name: "Lecturer 1" },
  automatic: false,
  type: "decision",
  summary: `Student B, Assignment 2: Accept (${n})`,
  ...extra,
});

const auditPage = (
  items: AuditEntry[],
  page: number,
  total: number,
  page_size = 25,
  people: AuditPerson[] = [],
): AuditLogPage => ({ items, total, page, page_size, people });

const notFound = () => jsonResponse({ error: { code: "not_found", message: "Not found." } }, { status: 404 });

type Handler = (url: string, init: RequestInit | undefined) => Response | Promise<Response>;

/**
 * GET /courses/c1 answers from `courses` in turn (the last one repeats; "gone"
 * is a 404, "offline" a lost connection), and people the same; the audit log has a default; anything else must be in `routes`,
 * keyed "METHOD path" (without the query).
 */
function backend({
  courses = [COURSE],
  people = [PEOPLE],
  audit = () => jsonResponse(auditPage([entry(1)], 1, 1)),
  routes = {},
}: {
  courses?: (CourseDetail | "gone" | "offline")[];
  people?: CoursePeople[];
  audit?: Handler;
  routes?: Record<string, Handler>;
}) {
  let courseCalls = 0;
  let peopleCalls = 0;
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input).replace(/^\/api\/v1/, "");
    const path = url.split("?")[0]!;
    const method = init?.method ?? "GET";
    if (method === "GET" && path === "/courses/c1") {
      const course = courses[Math.min(courseCalls, courses.length - 1)]!;
      courseCalls += 1;
      if (course === "offline") throw new TypeError("Failed to fetch");
      return course === "gone" ? notFound() : jsonResponse(course);
    }
    if (method === "GET" && path === "/courses/c1/people") {
      return jsonResponse(people[Math.min(peopleCalls++, people.length - 1)]!);
    }
    if (method === "GET" && path === "/courses/c1/audit-log") return audit(url, init);
    if (method === "GET" && path === "/courses") return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
    const handler = routes[`${method} ${path}`];
    if (handler) return handler(url, init);
    throw new Error(`Unexpected request ${method} ${url}`);
  });
}

const calls = (method: string, path: string) =>
  fetchMock.mock.calls.filter(([input, init]) => String(input).startsWith(`/api/v1${path}`) && (init?.method ?? "GET") === method);
const bodyOf = (method: string, path: string, n = 0) => JSON.parse(calls(method, path)[n]![1]!.body as string) as unknown;

describe("Course and data", () => {
  it("starts from the course's values and saves every field", async () => {
    backend({
      routes: { "PATCH /courses/c1": (_, init) => jsonResponse({ ...COURSE, ...JSON.parse(init!.body as string) }) },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const name = await screen.findByLabelText("Name");
    expect(name).toHaveValue("Software Engineering Project");
    expect(screen.getByLabelText("Code")).toHaveValue("ISYS2101");
    expect(screen.getByLabelText("Term")).toHaveValue("2026C");
    expect(screen.getByRole("radio", { name: /^Real students/ })).toBeChecked();
    expect(screen.getByLabelText("Retention date")).toHaveValue("2099-05-31");

    await user.clear(name);
    await user.type(name, "Software Engineering Studio");
    fireEvent.input(screen.getByLabelText("Retention date"), { target: { value: "2099-06-30" } });
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
    expect(bodyOf("PATCH", "/courses/c1")).toEqual({
      name: "Software Engineering Studio",
      code: "ISYS2101",
      term: "2026C",
      data_mode: "real",
      retention_until: "2099-06-30",
    });
  });

  it("still says the changes are saved when reloading the course after it fails", async () => {
    backend({
      courses: [COURSE, "offline"],
      routes: { "PATCH /courses/c1": (_, init) => jsonResponse({ ...COURSE, ...JSON.parse(init!.body as string) }) },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Name"), " 2");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
    expect(calls("GET", "/courses/c1").filter(([url]) => String(url).endsWith("/courses/c1"))).toHaveLength(2);
    expect(screen.getByLabelText("Name")).toHaveValue("Software Engineering Project 2");
    expect(screen.queryByText("This course could not be loaded")).not.toBeInTheDocument();
  });

  it("asks for the fields and a retention date after today", async () => {
    backend({});
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.clear(await screen.findByLabelText("Name"));
    fireEvent.input(screen.getByLabelText("Retention date"), { target: { value: "2020-01-01" } });
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Enter the course name.")).toBeInTheDocument();
    expect(screen.getByText("Choose a date after today.")).toBeInTheDocument();
    expect(calls("PATCH", "/courses/c1")).toHaveLength(0);
  });

  it("keeps the code and term to 50 characters, as the server does", async () => {
    backend({});
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    fireEvent.input(await screen.findByLabelText("Code"), { target: { value: "C".repeat(51) } });
    fireEvent.input(screen.getByLabelText("Term"), { target: { value: "T".repeat(51) } });
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findAllByText("Use at most 50 characters.")).toHaveLength(2);
    expect(calls("PATCH", "/courses/c1")).toHaveLength(0);
  });

  it("still saves a course already past its retention date, if the date is left alone", async () => {
    const past = { ...COURSE, retention_until: "2020-01-01" };
    backend({
      courses: [past],
      routes: { "PATCH /courses/c1": (_, init) => jsonResponse({ ...past, ...JSON.parse(init!.body as string) }) },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Term"), "X");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
    expect(bodyOf("PATCH", "/courses/c1")).toMatchObject({ term: "2026CX" });
    expect(bodyOf("PATCH", "/courses/c1")).not.toHaveProperty("retention_until");
  });

  it("asks before switching a real course to Demo", async () => {
    backend({
      routes: { "PATCH /courses/c1": (_, init) => jsonResponse({ ...COURSE, ...JSON.parse(init!.body as string) }) },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("radio", { name: /^Demo/ }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    const dialog = await screen.findByRole("alertdialog", { name: "Switch ISYS2101 to Demo?" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(calls("PATCH", "/courses/c1")).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await user.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Switch to Demo and save" }),
    );
    expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
    expect(bodyOf("PATCH", "/courses/c1")).toMatchObject({ data_mode: "demo" });
    // Focus goes back to the button that opened the dialog, which works again by then.
    await waitFor(() => expect(screen.getByRole("button", { name: "Save changes" })).toHaveFocus());
  });

  it("shows the server's message when the change is refused", async () => {
    backend({
      routes: {
        "PATCH /courses/c1": () =>
          jsonResponse({ error: { code: "conflict", message: "COSC2200 already exists for 2026C." } }, { status: 409 }),
      },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const code = await screen.findByLabelText("Code");
    await user.clear(code);
    await user.type(code, "COSC2200");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("COSC2200 already exists for 2026C.");
  });
});

describe("Retention date", () => {
  const OWNER_ONLY = "Only the course's owner can choose an earlier date.";
  const refused = () =>
    jsonResponse(
      { error: { code: "validation_error", message: "Invalid request.", fields: { retention_until: OWNER_ONLY } } },
      { status: 422 },
    );
  const save = { "PATCH /courses/c1": (_: string, init: RequestInit | undefined) => jsonResponse({ ...COURSE, ...JSON.parse(init!.body as string) }) };

  it("lets the owner choose any date from tomorrow, with no note", async () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-27T05:00:00Z") });
    try {
      backend({ routes: save });
      renderWithProviders(<SettingsView courseId="c1" />);
      const user = userEvent.setup();

      const date = await screen.findByLabelText("Retention date");
      expect(date).toHaveAttribute("min", "2026-12-28");
      expect(date).toHaveAccessibleDescription("Audio, transcripts and repository copies are deleted on this date.");
      fireEvent.input(date, { target: { value: "2027-01-31" } });
      await user.click(screen.getByRole("button", { name: "Save changes" }));

      expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
      expect(bodyOf("PATCH", "/courses/c1")).toMatchObject({ retention_until: "2027-01-31" });
    } finally {
      vi.useRealTimers();
    }
  });

  it("tells a co-owner that only the owner can choose an earlier date, and offers none", async () => {
    backend({ courses: [{ ...COURSE, my_role: "co_owner" }] });
    renderWithProviders(<SettingsView courseId="c1" />);

    const date = await screen.findByLabelText("Retention date");
    expect(date).toHaveAttribute("min", "2099-05-31");
    expect(date).toHaveAccessibleDescription(/Only the course's owner can choose a date earlier than 31 May 2099\./);
  });

  it("offers a co-owner dates from tomorrow once the date has passed", async () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-27T05:00:00Z") });
    try {
      backend({ courses: [{ ...COURSE, my_role: "co_owner", retention_until: "2020-01-01" }] });
      renderWithProviders(<SettingsView courseId="c1" />);

      expect(await screen.findByLabelText("Retention date")).toHaveAttribute("min", "2026-12-28");
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the server's refusal on the field, and the date as it is now", async () => {
    const mine = { ...COURSE, my_role: "co_owner" as const };
    // The owner moved the date to 2100 after this page was opened.
    backend({ courses: [mine, { ...mine, retention_until: "2100-05-31" }], routes: { "PATCH /courses/c1": refused } });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const date = await screen.findByLabelText("Retention date");
    fireEvent.input(date, { target: { value: "2099-06-30" } });
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText(OWNER_ONLY)).toBeInTheDocument();
    expect(date).toHaveAttribute("aria-invalid", "true");
    expect(date).toHaveAccessibleDescription(/an earlier date\. .*earlier than 31 May 2100\./);
    expect(date).toHaveFocus();
    expect(date).toHaveAttribute("min", "2100-05-31");
    expect(date).toHaveValue("2099-06-30");
    expect(screen.queryByText("Changes saved.")).not.toBeInTheDocument();
  });

  it.each(["owner", "co_owner"] as const)("does not send a date the %s left alone, so a newer one stays", async (my_role) => {
    const now = { ...COURSE, my_role, retention_until: "2100-05-31" };
    backend({
      courses: [{ ...COURSE, my_role }, now],
      routes: { "PATCH /courses/c1": (_, init) => jsonResponse({ ...now, ...JSON.parse(init!.body as string) }) },
    });
    const { queryClient } = renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const name = await screen.findByLabelText("Name");
    // Someone else moved the date later, and the course is read again behind the form.
    await act(() => queryClient.invalidateQueries({ queryKey: ["courses", "c1"] }));
    expect(screen.getByLabelText("Retention date")).toHaveValue("2099-05-31");
    await user.type(name, " 2");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
    expect(bodyOf("PATCH", "/courses/c1")).toEqual({
      name: "Software Engineering Project 2",
      code: "ISYS2101",
      term: "2026C",
      data_mode: "real",
    });
    expect(screen.getByLabelText("Retention date")).toHaveValue("2100-05-31");

    // The date it was filled with after the save is the one a later change is told from.
    await user.type(name, "3");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls("PATCH", "/courses/c1")).toHaveLength(2));
    expect(bodyOf("PATCH", "/courses/c1", 1)).not.toHaveProperty("retention_until");
  });
});

describe("Transfer ownership", () => {
  it("asks first, then hands the course to the co-owner", async () => {
    backend({
      courses: [COURSE, { ...COURSE, my_role: "co_owner" }],
      routes: { "POST /courses/c1/transfer-ownership": () => new Response(null, { status: 204 }) },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    expect(await screen.findByRole("combobox", { name: "New owner" })).toHaveDisplayValue("Lecturer 2 (co-owner)");
    await user.click(screen.getByRole("button", { name: "Transfer" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Make Lecturer 2 the owner of ISYS2101?" });
    await user.click(within(dialog).getByRole("button", { name: "Transfer ownership" }));

    expect(await screen.findByText("Lecturer 2 is now the owner. You stay a co-owner.")).toBeInTheDocument();
    expect(bodyOf("POST", "/courses/c1/transfer-ownership")).toEqual({ user_id: "u2" });
    expect(screen.queryByRole("combobox", { name: "New owner" })).not.toBeInTheDocument();
    expect(screen.getByText("Only the course's owner can delete all course data.")).toBeInTheDocument();
    // The button that had the focus is gone; the outcome takes it.
    expect(screen.getByRole("region", { name: "Transfer ownership" })).toHaveFocus();
  });

  it("gives focus back to Transfer when the dialog is cancelled", async () => {
    backend({});
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const button = await screen.findByRole("button", { name: "Transfer" });
    await user.click(button);
    await user.click(await screen.findByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(button).toHaveFocus());
    expect(calls("POST", "/courses/c1/transfer-ownership")).toHaveLength(0);
  });

  it("offers the co-owners who are left when the chosen one was removed meanwhile", async () => {
    const third = { id: "u4", display_name: "Lecturer 4", role: "co_owner" as const };
    backend({
      courses: [
        { ...COURSE, staff: [...COURSE.staff, third] },
        { ...COURSE, staff: [COURSE.staff[0]!, third] },
      ],
      routes: {
        "POST /courses/c1/transfer-ownership": () =>
          jsonResponse(
            { error: { code: "validation_error", message: "Invalid request.", fields: { user_id: "Choose a co-owner of this course." } } },
            { status: 422 },
          ),
      },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.selectOptions(await screen.findByRole("combobox", { name: "New owner" }), "Lecturer 2 (co-owner)");
    await user.click(screen.getByRole("button", { name: "Transfer" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Transfer ownership" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Choose a co-owner of this course.");
    await waitFor(() => expect(screen.queryByRole("option", { name: "Lecturer 2 (co-owner)" })).not.toBeInTheDocument());
    expect(screen.getByRole("combobox", { name: "New owner" })).toHaveDisplayValue("Lecturer 4 (co-owner)");
    expect(screen.getByRole("button", { name: "Transfer" })).toBeEnabled();
  });

  it("points the owner to People when there is no co-owner", async () => {
    backend({ courses: [{ ...COURSE, staff: [COURSE.staff[0]!, COURSE.staff[2]!] }] });
    renderWithProviders(<SettingsView courseId="c1" />);

    const note = await screen.findByText(/first invite another lecturer as a co-owner/);
    expect(within(note).getByRole("link", { name: "People" })).toHaveAttribute("href", "/courses/c1/people");
  });

  it("is not shown to a co-owner", async () => {
    backend({ courses: [{ ...COURSE, my_role: "co_owner" }] });
    renderWithProviders(<SettingsView courseId="c1" />);

    await screen.findByLabelText("Name");
    expect(screen.queryByRole("heading", { name: "Transfer ownership" })).not.toBeInTheDocument();
  });
});

describe("Audit log", () => {
  it("lists changes newest first and loads more on request", async () => {
    backend({
      audit: (url) =>
        new URLSearchParams(url.split("?")[1]).get("page") === "1"
          ? jsonResponse(auditPage([entry(1), entry(2, { type: "score_override", actor: { id: "u3", display_name: "Tutor 1" } })], 1, 3, 2))
          : jsonResponse(auditPage([entry(3)], 2, 3, 2)),
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const table = await screen.findByRole("table", { name: "Audit log" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("16 Nov, 16:20");
    expect(rows[1]).toHaveTextContent("Lecturer 1");
    expect(rows[1]).toHaveTextContent("Decision");
    expect(rows[1]).toHaveTextContent("Student B, Assignment 2: Accept (1)");
    expect(rows[2]).toHaveTextContent("Score override");
    expect(screen.getByText("Showing 2 of 3")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Showing 3 of 3")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });

  it("asks the API for the chosen person and type", async () => {
    backend({
      audit: (url) => {
        const params = new URLSearchParams(url.split("?")[1]);
        return params.get("actor") || params.get("type")
          ? jsonResponse(auditPage([], 1, 0))
          : jsonResponse(auditPage([entry(1)], 1, 1));
      },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await screen.findByRole("table", { name: "Audit log" });
    await user.selectOptions(screen.getByRole("combobox", { name: "Filter by person" }), "Tutor 1");
    await user.selectOptions(screen.getByRole("combobox", { name: "Filter by type of change" }), "Viva reset");

    expect(await screen.findByRole("heading", { name: "No changes match these filters" })).toBeInTheDocument();
    const last = String(calls("GET", "/courses/c1/audit-log").at(-1)![0]);
    expect(new URLSearchParams(last.split("?")[1]).get("actor")).toBe("u3");
    expect(new URLSearchParams(last.split("?")[1]).get("type")).toBe("viva_reset");
  });

  it("names every type, and says who when there is no person", async () => {
    const types: [AuditEntry["type"], string][] = [
      ["question_edit", "Question change"],
      ["score_override", "Score override"],
      ["decision", "Decision"],
      ["author_mapping", "Author mapping"],
      ["viva_reset", "Viva reset"],
      ["viva_change", "Viva change"],
      ["people_change", "People change"],
      ["review_mark", "Review mark"],
      ["course_data", "Course data or owner"],
      ["other", "Other change"],
    ];
    const items = types.map(([type], n) => entry(n, { type }));
    items.push(entry(20, { type: "course_data", actor: null, automatic: true }), entry(21, { actor: null }));
    backend({ audit: () => jsonResponse(auditPage(items, 1, items.length)) });
    renderWithProviders(<SettingsView courseId="c1" />);

    const rows = within(await screen.findByRole("table", { name: "Audit log" })).getAllByRole("row").slice(1);
    const cells = rows.map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent));
    expect(cells.slice(0, 10).map((row) => row[2])).toEqual(types.map(([, name]) => name));
    expect(cells[10]![1]).toBe("Automatic");
    expect(cells[11]![1]).toBe("Deleted account");
    const filter = screen.getByRole("combobox", { name: "Filter by type of change" });
    expect(within(filter).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "All changes",
      ...types.map(([, name]) => name),
    ]);
  });

  it("offers people who left and students with an entry, and keeps the chosen one while it loads", async () => {
    const people = [
      { id: "u1", display_name: "Lecturer 1" },
      { id: "s3", display_name: "Student C" },
      { id: "u9", display_name: "Tutor 9" },
    ];
    let answer: (response: Response) => void = () => {};
    backend({
      audit: (url) =>
        new URLSearchParams(url.split("?")[1]).get("actor") === "u9"
          ? new Promise<Response>((resolve) => (answer = resolve))
          : jsonResponse(auditPage([entry(1)], 1, 1, 25, people)),
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await screen.findByRole("table", { name: "Audit log" });
    const filter = screen.getByRole("combobox", { name: "Filter by person" });
    // The course's staff first, each person once.
    expect(within(filter).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Everyone",
      "Lecturer 1",
      "Lecturer 2",
      "Tutor 1",
      "Student C",
      "Tutor 9",
    ]);

    await user.selectOptions(filter, "Tutor 9");
    expect(await screen.findByText("Loading the audit log…")).toBeInTheDocument();
    expect(filter).toHaveDisplayValue("Tutor 9");
    answer(jsonResponse(auditPage([entry(2, { summary: "By Tutor 9" })], 1, 1, 25, people)));
    expect(await screen.findByText("By Tutor 9")).toBeInTheDocument();
    expect(filter).toHaveDisplayValue("Tutor 9");
  });

  it("keeps the keyboard focus on Show more while a page loads, and asks for it once", async () => {
    let answer: (response: Response) => void = () => {};
    let asked = 0;
    backend({
      audit: (url) => {
        const page = Number(new URLSearchParams(url.split("?")[1]).get("page"));
        if (page === 1) return jsonResponse(auditPage([entry(1)], 1, 3, 1));
        asked += 1;
        return new Promise<Response>((resolve) => (answer = resolve));
      },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    (await screen.findByRole("button", { name: "Show more" })).focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("button", { name: "Loading…" })).toHaveFocus();
    expect(screen.getByRole("button", { name: "Loading…" })).toBeEnabled();
    await user.keyboard("{Enter}");
    answer(jsonResponse(auditPage([entry(2)], 2, 3, 1)));
    expect(await screen.findByText("Showing 2 of 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show more" })).toHaveFocus();
    expect(asked).toBe(1);
  });

  it("shows an entry once when a new change moved it to the next page", async () => {
    backend({
      audit: (url) =>
        new URLSearchParams(url.split("?")[1]).get("page") === "1"
          ? jsonResponse(auditPage([entry(1), entry(2)], 1, 3, 2))
          : jsonResponse(auditPage([entry(2), entry(3)], 2, 4, 2)),
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Student B, Assignment 2: Accept (3)")).toBeInTheDocument();
    expect(screen.getAllByText("Student B, Assignment 2: Accept (2)")).toHaveLength(1);
  });

  it("shows an error with Try again", async () => {
    let first = true;
    backend({
      audit: () => {
        if (first) {
          first = false;
          return jsonResponse({ error: { code: "internal_error", message: "x" } }, { status: 500 });
        }
        return jsonResponse(auditPage([entry(1)], 1, 1));
      },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The audit log could not be loaded");
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table", { name: "Audit log" })).toBeInTheDocument();
  });
});

describe("Delete data", () => {
  it("deletes one student's data once the student is chosen and the code typed", async () => {
    backend({ routes: { "DELETE /courses/c1/students/s3/data": () => new Response(null, { status: 204 }) } });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const button = await screen.findByRole("button", { name: "Delete this student's data" });
    expect(button).toBeDisabled();
    const student = screen.getByRole("combobox", { name: "Student" });
    await waitFor(() => expect(student).toBeEnabled());
    await user.selectOptions(student, "Student C (s3900003)");
    const [studentConfirm] = screen.getAllByLabelText("Type ISYS2101 to confirm");
    await user.type(studentConfirm!, "isys2101");
    expect(button).toBeDisabled();
    await user.clear(studentConfirm!);
    await user.type(studentConfirm!, "ISYS2101");
    await user.click(button);

    expect(await screen.findByText("Student C's recordings, transcripts and scores are deleted.")).toBeInTheDocument();
    expect(calls("DELETE", "/courses/c1/students/s3/data")).toHaveLength(1);
    expect(studentConfirm).toHaveValue("");
  });

  it("lets the owner delete all course data after typing the code", async () => {
    backend({ routes: { "DELETE /courses/c1/data": () => new Response(null, { status: 204 }) } });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const button = await screen.findByRole("button", { name: "Delete all course data" });
    expect(button).toBeDisabled();
    await user.type(screen.getAllByLabelText("Type ISYS2101 to confirm")[1]!, "ISYS2101");
    await user.click(button);

    expect(await screen.findByText("Every recording, transcript and repository copy in ISYS2101 is deleted.")).toBeInTheDocument();
    expect(calls("DELETE", "/courses/c1/data")).toHaveLength(1);
  });

  it.each([
    ["one student's data", "Delete this student's data", "DELETE /courses/c1/students/s3/data", /Student C's recordings/],
    ["all course data", "Delete all course data", "DELETE /courses/c1/data", /in ISYS2101 is deleted/],
  ])("forgets the pages read before deleting %s", async (_, button, route, done) => {
    backend({ routes: { [route]: () => new Response(null, { status: 204 }) } });
    const { queryClient } = renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();
    const read = [
      ["assignments", "a1"],
      ["assignments", "a1", "questions", "s3"],
      ["assignments", "a1", "vivas"],
      ["teams", "t1"],
      ["teams", "t1", "authors", "r1"],
      ["vivas", "v1", "review"],
      ["jobs", "j1"],
    ];
    for (const key of read) queryClient.setQueryData(key, { transcript: "deleted" });

    const student = await screen.findByRole("combobox", { name: "Student" });
    await waitFor(() => expect(student).toBeEnabled());
    await user.selectOptions(student, "Student C (s3900003)");
    for (const box of screen.getAllByLabelText("Type ISYS2101 to confirm")) await user.type(box, "ISYS2101");
    await user.click(screen.getByRole("button", { name: button }));

    expect(await screen.findByText(done)).toBeInTheDocument();
    for (const key of read) expect(queryClient.getQueryData(key)).toBeUndefined();
  });

  it("offers a removed student whose data is still in the course, until it is deleted", async () => {
    const removed = [{ id: "s9", name: "Student I", email: "i@x.edu" }];
    backend({
      people: [{ ...PEOPLE, removed_students: removed }, PEOPLE],
      routes: { "DELETE /courses/c1/students/s9/data": () => new Response(null, { status: 204 }) },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const student = await screen.findByRole("combobox", { name: "Student" });
    await waitFor(() => expect(student).toBeEnabled());
    await user.selectOptions(student, "Student I (i@x.edu, removed)");
    await user.type(screen.getAllByLabelText("Type ISYS2101 to confirm")[0]!, "ISYS2101");
    await user.click(screen.getByRole("button", { name: "Delete this student's data" }));

    expect(await screen.findByText("Student I's recordings, transcripts and scores are deleted.")).toBeInTheDocument();
    expect(calls("DELETE", "/courses/c1/students/s9/data")).toHaveLength(1);
    expect(within(student).queryByRole("option", { name: /Student I/ })).not.toBeInTheDocument();
  });

  it("says when the student left with no data meanwhile, and stops listing them", async () => {
    backend({ people: [PEOPLE, { ...PEOPLE, students: [] }], routes: { "DELETE /courses/c1/students/s3/data": notFound } });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const student = await screen.findByRole("combobox", { name: "Student" });
    await waitFor(() => expect(student).toBeEnabled());
    await user.selectOptions(student, "Student C (s3900003)");
    await user.type(screen.getAllByLabelText("Type ISYS2101 to confirm")[0]!, "ISYS2101");
    await user.click(screen.getByRole("button", { name: "Delete this student's data" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Student C has no data in this course any more. Nothing was deleted.",
    );
    await waitFor(() => expect(within(student).queryByRole("option", { name: /Student C/ })).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Delete this student's data" })).toBeDisabled();
  });

  it("keeps deleting all course data to the owner", async () => {
    backend({ courses: [{ ...COURSE, my_role: "co_owner" }] });
    renderWithProviders(<SettingsView courseId="c1" />);

    expect(await screen.findByText("Only the course's owner can delete all course data.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete all course data" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete this student's data" })).toBeInTheDocument();
  });

  it("shows the server's reason when the delete fails", async () => {
    backend({
      routes: {
        "DELETE /courses/c1/data": () =>
          jsonResponse(
            { error: { code: "internal_error", message: "Something went wrong on our side." } },
            { status: 500, headers: { "X-Request-ID": "req-5" } },
          ),
      },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.type((await screen.findAllByLabelText("Type ISYS2101 to confirm"))[1]!, "ISYS2101");
    await user.click(screen.getByRole("button", { name: "Delete all course data" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side.");
    expect(alert).toHaveTextContent("req-5");
  });
});

describe("Delete course", () => {
  const DELETE = "DELETE /courses/c1";
  const refused = "This course cannot be deleted because a student has already started a viva in it.";

  /** Opens the dialog and types `code` into it. */
  async function openDialog(user: ReturnType<typeof userEvent.setup>, code?: string) {
    await user.click(await screen.findByRole("button", { name: "Delete course" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete ISYS2101 Software Engineering Project?" });
    if (code) await user.type(within(dialog).getByLabelText("Type ISYS2101 to confirm"), code);
    return { dialog, confirm: within(dialog).getByRole("button", { name: "Delete course" }) };
  }

  it("is offered to the owner only", async () => {
    backend({ courses: [{ ...COURSE, my_role: "co_owner" }] });
    renderWithProviders(<SettingsView courseId="c1" />);

    expect(await screen.findByText("Only the course's owner can delete the course.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete course" })).not.toBeInTheDocument();
  });

  it("says what goes and how it differs from deleting the data, and waits for the course code", async () => {
    backend({});
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    expect(await screen.findByText(/Unlike "Delete all course data", which keeps the course/)).toBeInTheDocument();
    const { dialog, confirm } = await openDialog(user);
    expect(dialog).toHaveAccessibleDescription(/its people list and invites, assignments, teams, repositories, questions/);
    expect(dialog).toHaveAccessibleDescription(/It cannot be undone\.$/);
    expect(confirm).toBeDisabled();
    const code = within(dialog).getByLabelText("Type ISYS2101 to confirm");
    await user.type(code, "isys2101");
    expect(confirm).toBeDisabled();
    await user.clear(code);
    await user.type(code, "ISYS2101");
    expect(confirm).toBeEnabled();
  });

  it("deletes nothing when cancelled, and asks for the code again next time", async () => {
    backend({});
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const { dialog } = await openDialog(user, "ISYS2101");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete course" })).toHaveFocus();
    expect((await openDialog(user)).confirm).toBeDisabled();
    expect(calls("DELETE", "/courses/c1")).toHaveLength(0);
  });

  it("deletes it once, goes to Courses without it, and drops it from the cache", async () => {
    let answer: (response: Response) => void = () => {};
    backend({ routes: { [DELETE]: () => new Promise<Response>((resolve) => (answer = resolve)) } });
    const { queryClient, unmount } = renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();
    const summary = (id: string) => ({ id, code: id });
    queryClient.setQueryData(["courses"], { items: [summary("c1"), summary("c2")], total: 2, page: 1, page_size: 100 });
    queryClient.setQueryData(["assignments", "a1"], { id: "a1" });
    queryClient.setQueryData(["courses", "c2"], { id: "c2" });

    const { dialog, confirm } = await openDialog(user, "ISYS2101");
    await user.dblClick(confirm);

    // While it runs: no second request, and no way to miss the outcome.
    expect(confirm).toHaveTextContent("Deleting…");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled();
    await user.keyboard("{Escape}");
    expect(dialog).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();

    const courseReads = calls("GET", "/courses/c1").length;
    await act(async () => answer(new Response(null, { status: 204 })));

    expect(await screen.findByText("ISYS2101 is deleted. Opening your courses…")).toBeInTheDocument();
    expect(calls("DELETE", "/courses/c1")).toHaveLength(1);
    expect(router.replace).toHaveBeenCalledExactlyOnceWith("/courses");
    expect(queryClient.getQueryData(["courses"])).toMatchObject({ items: [{ id: "c2" }], total: 1 });
    expect(queryClient.getQueryState(["courses"])?.isInvalidated).toBe(true);
    expect(screen.queryByText("Course not found")).not.toBeInTheDocument();
    expect(calls("GET", "/courses/c1")).toHaveLength(courseReads);

    unmount(); // Courses opens.
    expect(queryClient.getQueryData(["courses", "c1"])).toBeUndefined();
    expect(queryClient.getQueryData(["assignments", "a1"])).toBeUndefined();
    expect(queryClient.getQueryData(["courses", "c2"])).toBeDefined();
  });

  it("shows the server's reason when it is refused, and can be closed", async () => {
    backend({
      routes: { [DELETE]: () => jsonResponse({ error: { code: "conflict", message: refused } }, { status: 409 }) },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const { dialog, confirm } = await openDialog(user, "ISYS2101");
    await user.click(confirm);

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(refused);
    expect(confirm).toHaveFocus();
    expect(router.replace).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    // The next time starts clean.
    expect(within((await openDialog(user)).dialog).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("gives the reference of an unexpected error", async () => {
    backend({
      routes: {
        [DELETE]: () =>
          jsonResponse(
            { error: { code: "internal_error", message: "Something went wrong on our side." } },
            { status: 500, headers: { "X-Request-ID": "req-7" } },
          ),
      },
    });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    const { dialog, confirm } = await openDialog(user, "ISYS2101");
    await user.click(confirm);

    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side.");
    expect(alert).toHaveTextContent("req-7");
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("is taken away from an owner who is a co-owner by now", async () => {
    backend({ courses: [COURSE, { ...COURSE, my_role: "co_owner" }], routes: { [DELETE]: notFound } });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.click((await openDialog(user, "ISYS2101")).confirm);

    expect(await screen.findByText("Only the course's owner can delete the course.")).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });
});

describe("A lecturer removed from the course while the page is open", () => {
  it("sees that the course is not theirs any more at the next change", async () => {
    backend({ courses: [COURSE, "gone"], routes: { "PATCH /courses/c1": notFound } });
    renderWithProviders(<SettingsView courseId="c1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Save changes" }));

    expect(await screen.findByRole("heading", { name: "Course not found" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
  });
});

describe("A lecturer who is a tutor in this course", () => {
  it("sees why there is nothing to change", async () => {
    backend({ courses: [{ ...COURSE, my_role: "tutor" }] });
    renderWithProviders(<SettingsView courseId="c1" />);

    expect(await screen.findByRole("heading", { name: "Course settings are for the course's lecturers" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to the course" })).toHaveAttribute("href", "/courses/c1");
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
  });
});
