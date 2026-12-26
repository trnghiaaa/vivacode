import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SettingsView } from "@/features/courses/settings-view";
import type { AuditEntry, CourseDetail, CoursePeople, Page } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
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
  type: "decision",
  summary: `Student B, Assignment 2: Accept (${n})`,
  ...extra,
});

const auditPage = (items: AuditEntry[], page: number, total: number, page_size = 25): Page<AuditEntry> => ({
  items,
  total,
  page,
  page_size,
});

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
    expect(bodyOf("PATCH", "/courses/c1")).toMatchObject({ term: "2026CX", retention_until: "2020-01-01" });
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
