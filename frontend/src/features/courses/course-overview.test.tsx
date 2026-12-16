import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CourseOverview } from "@/features/courses/course-overview";
import type { AssignmentSummary, CourseDetail } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const A2: AssignmentSummary = {
  id: "a2",
  title: "Assignment 2",
  deadline: "2026-11-10T16:59:00Z", // 10 Nov, 23:59 in Vietnam
  viva_opens_at: "2026-11-12T01:00:00Z",
  viva_closes_at: "2026-11-21T10:00:00Z",
  progress: {
    repos_imported: { done: 5, total: 6 },
    questions_approved: { done: 16, total: 24 },
    vivas_done: { done: 9, total: 16 },
    vivas_reviewed: { done: 4, total: 9 },
  },
};

const A1: AssignmentSummary = {
  ...A2,
  id: "a1",
  title: "Assignment 1",
  deadline: "2026-10-06T16:59:00Z",
  viva_opens_at: "2026-10-08T01:00:00Z",
  viva_closes_at: "2026-10-15T10:00:00Z",
};

const ISYS: CourseDetail = {
  id: "c1",
  code: "ISYS2101",
  name: "Software Engineering Project",
  term: "2026C",
  data_mode: "real",
  retention_until: "2027-05-31",
  my_role: "owner",
  staff: [
    { id: "u2", display_name: "Lecturer 2", role: "co_owner" },
    { id: "u1", display_name: "Lecturer 1", role: "owner" },
    { id: "u3", display_name: "Tutor 1", role: "tutor" },
    { id: "u4", display_name: "Tutor 2", role: "tutor" },
  ],
  assignments: [A2, A1],
};

/** Answers GET /courses/c1 from `gets` in turn (the last one repeats) and POST …/assignments with `create`. */
function backend({ gets, create }: { gets: Array<() => Response>; create?: () => Response }) {
  let getCalls = 0;
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url === "/api/v1/courses/c1" && method === "GET") {
      const answer = gets[Math.min(getCalls, gets.length - 1)]!;
      getCalls += 1;
      return answer();
    }
    if (url === "/api/v1/courses/c1/assignments" && method === "POST" && create) return create();
    // The course list, refreshed after a create.
    if (url.startsWith("/api/v1/courses?")) return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
    throw new Error(`Unexpected request ${method} ${url}`);
  });
}

function postedBody() {
  const call = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  return JSON.parse(call?.[1]?.body as string) as unknown;
}

describe("CourseOverview", () => {
  it("shows a loading line, then the course with a row per assignment", async () => {
    backend({ gets: [() => jsonResponse(ISYS)] });
    renderWithProviders(<CourseOverview courseId="c1" />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading course…");

    expect(await screen.findByRole("heading", { level: 1, name: "ISYS2101 Software Engineering Project" })).toBeInTheDocument();
    expect(screen.getByText("Term 2026C · Lecturer 1 (owner), Lecturer 2 · Tutor 1, Tutor 2")).toBeInTheDocument();
    expect(screen.getByText("Real students")).toBeInTheDocument();
    expect(screen.getByText("2 assignments")).toBeInTheDocument();

    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "Courses" })).toHaveAttribute("href", "/courses");
    expect(within(crumbs).getByText("ISYS2101")).toHaveAttribute("aria-current", "page");

    const rows = within(screen.getByRole("table", { name: "Assignments" })).getAllByRole("row");
    expect(rows).toHaveLength(3);
    const first = rows[1]!;
    expect(within(first).getByRole("link", { name: "Assignment 2" })).toHaveAttribute("href", "/assignments/a2");
    expect(first).toHaveTextContent("10 Nov, 23:59");
    expect(first).toHaveTextContent("12 to 21 Nov");
    expect(first).toHaveTextContent("Repos imported 5/6");
    expect(first).toHaveTextContent("Questions approved 16/24");
    expect(first).toHaveTextContent("Vivas done 9/16");
    expect(first).toHaveTextContent("Reviewed 4/9");
    expect(rows[2]).toHaveTextContent("8 to 15 Oct");
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/v1/courses/c1");
  });

  it("gives lecturers the Assignments, People and Settings tabs", async () => {
    backend({ gets: [() => jsonResponse(ISYS)] });
    renderWithProviders(<CourseOverview courseId="c1" />);

    const tabs = within(await screen.findByRole("navigation", { name: "Sections" })).getAllByRole("link");
    expect(tabs.map((tab) => [tab.textContent, tab.getAttribute("href")])).toEqual([
      ["Assignments", "/courses/c1"],
      ["People", "/courses/c1/people"],
      ["Settings", "/courses/c1/settings"],
    ]);
    expect(tabs[0]).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "New assignment" })).toBeInTheDocument();
  });

  it("shows tutors no Settings tab and no New assignment", async () => {
    backend({ gets: [() => jsonResponse({ ...ISYS, my_role: "tutor" })] });
    renderWithProviders(<CourseOverview courseId="c1" />);

    const tabs = within(await screen.findByRole("navigation", { name: "Sections" })).getAllByRole("link");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["Assignments", "People"]);
    expect(screen.queryByRole("button", { name: "New assignment" })).not.toBeInTheDocument();
  });

  it("offers a lecturer with no assignments to add the first one", async () => {
    backend({ gets: [() => jsonResponse({ ...ISYS, assignments: [] })] });
    renderWithProviders(<CourseOverview courseId="c1" />);

    expect(await screen.findByRole("heading", { name: "Add the first assignment" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "New assignment" })).toHaveLength(1);
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("tells a tutor with no assignments who adds them", async () => {
    backend({ gets: [() => jsonResponse({ ...ISYS, my_role: "tutor", assignments: [] })] });
    renderWithProviders(<CourseOverview courseId="c1" />);

    expect(await screen.findByRole("heading", { name: "No assignments yet" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New assignment" })).not.toBeInTheDocument();
  });

  it("says when the course is not found, with a way back to Courses", async () => {
    backend({ gets: [() => jsonResponse({ error: { code: "not_found", message: "Not found." } }, { status: 404 })] });
    renderWithProviders(<CourseOverview courseId="c1" />);

    expect(await screen.findByRole("heading", { name: "Course not found" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to Courses" })).toHaveAttribute("href", "/courses");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows an error with Try again, which loads the course again", async () => {
    backend({
      gets: [
        () => jsonResponse({ error: { code: "internal_error", message: "x" } }, { status: 500, headers: { "X-Request-ID": "req-7" } }),
        () => jsonResponse(ISYS),
      ],
    });
    renderWithProviders(<CourseOverview courseId="c1" />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This course could not be loaded");
    expect(alert).toHaveTextContent("Something went wrong on our side.");
    expect(alert).toHaveTextContent("req-7");

    await userEvent.setup().click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table", { name: "Assignments" })).toBeInTheDocument();
  });
});

describe("New assignment", () => {
  async function openPanel() {
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New assignment" }));
    return user;
  }

  /** datetime-local inputs take a whole value at once, as a browser's picker gives it. */
  function setTime(label: string, value: string) {
    fireEvent.input(screen.getByLabelText(label), { target: { value } });
  }

  async function fillIn(user: ReturnType<typeof userEvent.setup>, title = "Assignment 3") {
    await user.type(screen.getByLabelText("Title"), title);
    setTime("Code deadline", "2026-12-08T23:59");
    setTime("Viva window opens", "2026-12-10T08:00");
    setTime("Viva window closes", "2026-12-18T17:00");
  }

  it("opens on the title field and closes with Cancel, back on New assignment", async () => {
    backend({ gets: [() => jsonResponse(ISYS)] });
    renderWithProviders(<CourseOverview courseId="c1" />);
    const user = await openPanel();

    const panel = screen.getByRole("region", { name: "New assignment" });
    expect(within(panel).getByLabelText("Title")).toHaveFocus();
    expect(within(panel).getByText(/All times are Vietnam time\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New assignment" })).not.toBeInTheDocument();

    await user.click(within(panel).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("region", { name: "New assignment" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New assignment" })).toHaveFocus();
  });

  it("asks for the title and all three times before calling the server", async () => {
    backend({ gets: [() => jsonResponse(ISYS)] });
    renderWithProviders(<CourseOverview courseId="c1" />);
    const user = await openPanel();

    await user.click(screen.getByRole("button", { name: "Create assignment" }));
    expect(await screen.findByText("Enter the assignment title.")).toBeInTheDocument();
    expect(screen.getByText("Enter the code deadline: a date and a time.")).toBeInTheDocument();
    expect(screen.getByText("Enter when the viva window opens: a date and a time.")).toBeInTheDocument();
    expect(screen.getByText("Enter when the viva window closes: a date and a time.")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("refuses a viva window that closes before it opens", async () => {
    backend({ gets: [() => jsonResponse(ISYS)] });
    renderWithProviders(<CourseOverview courseId="c1" />);
    const user = await openPanel();

    await fillIn(user);
    setTime("Viva window closes", "2026-12-09T17:00");
    await user.click(screen.getByRole("button", { name: "Create assignment" }));

    expect(await screen.findByText("The viva window must close after it opens.")).toBeInTheDocument();
    expect(screen.getByLabelText("Viva window closes")).toHaveAttribute("aria-invalid", "true");
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("sends the times as UTC, closes the panel and shows the new row", async () => {
    const created: AssignmentSummary = {
      ...A2,
      id: "a3",
      title: "Assignment 3",
      deadline: "2026-12-08T16:59:00.000Z",
      viva_opens_at: "2026-12-10T01:00:00.000Z",
      viva_closes_at: "2026-12-18T10:00:00.000Z",
      progress: {
        repos_imported: { done: 0, total: 0 },
        questions_approved: { done: 0, total: 0 },
        vivas_done: { done: 0, total: 0 },
        vivas_reviewed: { done: 0, total: 0 },
      },
    };
    backend({
      gets: [() => jsonResponse(ISYS), () => jsonResponse({ ...ISYS, assignments: [created, A2, A1] })],
      create: () => jsonResponse(created, { status: 201 }),
    });
    renderWithProviders(<CourseOverview courseId="c1" />);
    const user = await openPanel();

    await fillIn(user, "  Assignment 3 ");
    await user.click(screen.getByRole("button", { name: "Create assignment" }));

    const notice = await screen.findByRole("status");
    expect(notice).toHaveTextContent("Assignment 3 is created. Open it to add teams and their repositories.");
    expect(within(notice).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "/assignments/a3");
    expect(postedBody()).toEqual({
      title: "Assignment 3",
      deadline: "2026-12-08T16:59:00.000Z",
      viva_opens_at: "2026-12-10T01:00:00.000Z",
      viva_closes_at: "2026-12-18T10:00:00.000Z",
    });
    expect(screen.queryByRole("region", { name: "New assignment" })).not.toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Assignment 3" })).toHaveAttribute("href", "/assignments/a3");
    expect(screen.getByText("3 assignments")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "New assignment" })).toHaveFocus());
  });

  it("puts the server's field errors on the fields", async () => {
    backend({
      gets: [() => jsonResponse(ISYS)],
      create: () =>
        jsonResponse(
          { error: { code: "validation_error", message: "x", fields: { viva_opens_at: "Open the window after the deadline." } } },
          { status: 422 },
        ),
    });
    renderWithProviders(<CourseOverview courseId="c1" />);
    const user = await openPanel();

    await fillIn(user);
    await user.click(screen.getByRole("button", { name: "Create assignment" }));

    expect(await screen.findByText("Open the window after the deadline.")).toBeInTheDocument();
    expect(screen.getByLabelText("Viva window opens")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Viva window opens")).toHaveFocus();
  });

  it("shows the server's message when the assignment cannot be created", async () => {
    backend({
      gets: [() => jsonResponse(ISYS)],
      create: () =>
        jsonResponse({ error: { code: "conflict", message: "Assignment 2 already exists in ISYS2101." } }, { status: 409 }),
    });
    renderWithProviders(<CourseOverview courseId="c1" />);
    const user = await openPanel();

    await fillIn(user, "Assignment 2");
    await user.click(screen.getByRole("button", { name: "Create assignment" }));

    const panel = screen.getByRole("region", { name: "New assignment" });
    expect(await within(panel).findByRole("alert")).toHaveTextContent("Assignment 2 already exists in ISYS2101.");
    expect(within(panel).getByRole("button", { name: "Create assignment" })).toBeEnabled();
  });
});
