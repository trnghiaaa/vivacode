import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PeopleView } from "@/features/courses/people-view";
import type { CourseDetail, CoursePeople, CourseStudent, StudentImportPreview } from "@/lib/api/types";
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
  retention_until: "2027-05-31",
  my_role: "owner",
  staff: [
    { id: "u1", display_name: "Lecturer 1", role: "owner" },
    { id: "u3", display_name: "Tutor 1", role: "tutor" },
  ],
  assignments: [],
};

const student = (n: string, extra: Partial<CourseStudent> = {}): CourseStudent => ({
  id: `s${n}`,
  name: `Student ${n}`,
  student_id: `s390000${n}`,
  email: `s390000${n}@student.example.edu`,
  team: "Team 1",
  invite_status: "joined",
  invite_id: `i${n}`,
  invite_sent_at: "2026-11-01T02:00:00Z",
  ...extra,
});

const PEOPLE: CoursePeople = {
  students: [
    student("1"),
    student("5", { invite_status: "sent", invite_sent_at: "2026-11-03T02:00:00Z" }),
    student("7", { invite_status: "not_sent", invite_id: null, invite_sent_at: null, team: null }),
  ],
  removed_students: [],
  staff: [
    { id: "u1", display_name: "Lecturer 1", email: "lecturer1@uni.example.edu", role: "owner", invite_status: "joined", invite_id: null, invite_sent_at: null },
    { id: "u2", display_name: "Lecturer 2", email: "lecturer2@uni.example.edu", role: "co_owner", invite_status: "joined", invite_id: null, invite_sent_at: null },
    { id: "u3", display_name: "Tutor 1", email: "tutor1@uni.example.edu", role: "tutor", invite_status: "joined", invite_id: null, invite_sent_at: null },
    { id: "inv9", display_name: null, email: "tutor2@uni.example.edu", role: "tutor", invite_status: "sent", invite_id: "i9", invite_sent_at: "2026-11-04T02:00:00Z" },
  ],
};

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

/**
 * GET /courses/c1 answers with `course`; GET …/people with `people` in turn
 * (the last one repeats); anything else must be in `routes`, keyed "METHOD path".
 */
function backend({
  course = COURSE,
  people = [() => jsonResponse(PEOPLE)],
  routes = {},
}: {
  course?: CourseDetail;
  people?: Array<() => Response>;
  routes?: Record<string, Handler>;
}) {
  let peopleCalls = 0;
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input).replace(/^\/api\/v1/, "");
    const method = init?.method ?? "GET";
    if (method === "GET" && url === "/courses/c1") return jsonResponse(course);
    if (method === "GET" && url === "/courses/c1/people") {
      const answer = people[Math.min(peopleCalls, people.length - 1)]!;
      peopleCalls += 1;
      return answer();
    }
    if (method === "GET" && url.startsWith("/courses?")) return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
    const handler = routes[`${method} ${url}`];
    if (handler) return handler(init);
    throw new Error(`Unexpected request ${method} ${url}`);
  });
}

const calls = (method: string, path: string) =>
  fetchMock.mock.calls.filter(([input, init]) => String(input) === `/api/v1${path}` && (init?.method ?? "GET") === method);

const studentsTable = () => screen.findByRole("table", { name: "Students" });
const rowOf = async (name: string) =>
  within(await studentsTable())
    .getAllByRole("row")
    .find((row) => within(row).queryByText(name))!;

describe("PeopleView", () => {
  it("shows the numbers, each student's invite and the staff", async () => {
    backend({});
    renderWithProviders(<PeopleView courseId="c1" myUserId="u2" />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading course…");
    const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "ISYS2101" })).toHaveAttribute("href", "/courses/c1");
    expect(within(crumbs).getByText("People")).toHaveAttribute("aria-current", "page");

    const numbers = (await screen.findAllByRole("term")).map((term) => term.parentElement!.textContent);
    expect(numbers).toEqual(["Students3", "Joined1of 3", "Invites not sent1", "Staff32 lecturers, 1 tutor"]);

    const joined = await rowOf("Student 1");
    expect(joined).toHaveTextContent("Joined");
    expect(within(joined).getAllByRole("button").map((b) => b.textContent)).toEqual(["Remove"]);

    const sent = await rowOf("Student 5");
    expect(sent).toHaveTextContent("Sent 3 Nov");
    expect(within(sent).getAllByRole("button").map((b) => b.textContent)).toEqual(["Resend", "Copy link", "Remove"]);

    const notSent = await rowOf("Student 7");
    expect(notSent).toHaveTextContent("Not sent");
    expect(notSent).toHaveTextContent("None");
    expect(within(notSent).getAllByRole("button").map((b) => b.textContent)).toEqual(["Send invite", "Remove"]);

    expect(screen.getByRole("button", { name: "Send 1 invite" })).toBeInTheDocument();

    const staff = within(screen.getByRole("table", { name: "Staff" })).getAllByRole<HTMLTableRowElement>("row").slice(1);
    expect(staff.map((row) => [row.cells[0]!.textContent, row.cells[1]!.textContent, row.cells[3]!.textContent])).toEqual([
      ["Lecturer 1", "Owner", ""],
      ["Lecturer 2 (you)", "Co-owner", ""],
      ["Tutor 1", "Tutor", "Remove"],
      ["Invite sent 4 Nov", "Tutor", "ResendCopy link"],
    ]);
  });

  it("shows tutors the same tables with nothing to change", async () => {
    backend({ course: { ...COURSE, my_role: "tutor" } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u3" />);

    await studentsTable();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.queryByRole("textbox", { name: "Email of a lecturer or tutor" })).not.toBeInTheDocument();
    expect(within(screen.getByRole("navigation", { name: "Sections" })).queryByRole("link", { name: "Settings" })).toBeNull();
  });

  it("says how to add students when there are none", async () => {
    backend({ people: [() => jsonResponse({ ...PEOPLE, students: [] })] });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);

    expect(await screen.findByRole("heading", { name: "Add your students" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Import from CSV" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Send/ })).not.toBeInTheDocument();
  });

  it("shows an error with Try again when the people cannot be loaded", async () => {
    backend({
      people: [
        () => jsonResponse({ error: { code: "internal_error", message: "x" } }, { status: 500, headers: { "X-Request-ID": "req-3" } }),
        () => jsonResponse(PEOPLE),
      ],
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The people in this course could not be loaded");
    expect(alert).toHaveTextContent("req-3");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("ISYS2101 Software Engineering Project");

    await userEvent.setup().click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await studentsTable()).toBeInTheDocument();
  });
});

describe("Invites", () => {
  it("sends every invite not sent yet", async () => {
    backend({ routes: { "POST /courses/c1/invites": () => jsonResponse({ sent: 1 }) } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Send 1 invite" }));

    expect(await screen.findByText("1 invite sent.")).toBeInTheDocument();
    expect(JSON.parse(calls("POST", "/courses/c1/invites")[0]![1]!.body as string)).toEqual({ student_ids: ["s7"] });
  });

  it("sends one student's invite from their row", async () => {
    backend({ routes: { "POST /courses/c1/invites": () => jsonResponse({ sent: 1 }) } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(within(await rowOf("Student 7")).getByRole("button", { name: "Send invite" }));
    expect(await screen.findByText("Invite sent to Student 7.")).toBeInTheDocument();
  });

  it("says so when the invite email could not be sent", async () => {
    backend({ routes: { "POST /courses/c1/invites": () => jsonResponse({ sent: 0 }) } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(within(await rowOf("Student 7")).getByRole("button", { name: "Send invite" }));
    expect(
      await screen.findByText(
        "The invite email to Student 7 could not be sent. Try again later, or copy their invite link and send it yourself.",
      ),
    ).toBeInTheDocument();
  });

  it("resends an invite", async () => {
    backend({ routes: { "POST /invites/i5/resend": () => jsonResponse({ sent: 1 }) } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(within(await rowOf("Student 5")).getByRole("button", { name: "Resend" }));
    expect(await screen.findByText("Invite sent again to Student 5.")).toBeInTheDocument();
    expect(calls("POST", "/invites/i5/resend")).toHaveLength(1);
  });

  it.each([
    { who: "a student", table: "Students", group: "Actions for Student 5", id: "i5", name: "Student 5" },
    { who: "staff", table: "Staff", group: "Actions for tutor2@uni.example.edu", id: "i9", name: "tutor2@uni.example.edu" },
  ])("says so when a resent invite's email failed, and copies the link instead ($who)", async ({ table, group, id, name }) => {
    backend({
      routes: {
        [`POST /invites/${id}/resend`]: () => jsonResponse({ sent: 0 }),
        [`POST /invites/${id}/link`]: () =>
          jsonResponse({ url: "https://vivacode.example/invite/tok", expires_at: "2026-12-05T02:00:00Z" }),
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();
    const actions = async () => within(within(await screen.findByRole("table", { name: table })).getByRole("group", { name: group }));

    await user.click((await actions()).getByRole("button", { name: "Resend" }));
    expect(
      await screen.findByText(
        `The invite email to ${name} could not be sent. Try again later, or copy their invite link and send it yourself.`,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Invite sent again/)).not.toBeInTheDocument();

    await user.click((await actions()).getByRole("button", { name: "Copy link" }));
    expect(await screen.findByText(new RegExp(`Link for ${name} copied`))).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe("https://vivacode.example/invite/tok");
  });

  it("copies a fresh invite link", async () => {
    backend({
      routes: {
        "POST /invites/i5/link": () =>
          jsonResponse({ url: "https://vivacode.example/invite/tok", expires_at: "2026-12-05T02:00:00Z" }),
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(within(await rowOf("Student 5")).getByRole("button", { name: "Copy link" }));
    expect(await screen.findByText(/Link for Student 5 copied\. It works once, expires on 5 Dec 2026/)).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe("https://vivacode.example/invite/tok");
  });

  it("shows the link to copy by hand when the clipboard is blocked", async () => {
    backend({
      routes: {
        "POST /invites/i5/link": () =>
          jsonResponse({ url: "https://vivacode.example/invite/tok", expires_at: "2026-12-05T02:00:00Z" }),
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("blocked"));

    await user.click(within(await rowOf("Student 5")).getByRole("button", { name: "Copy link" }));
    const notice = await screen.findByText(/Copy this link and send it to Student 5/);
    expect(notice).toHaveTextContent("https://vivacode.example/invite/tok");
  });

  it("shows the server's reason when invites cannot be sent", async () => {
    const message = "Too many invites sent for this course. Please wait before sending more.";
    backend({
      routes: {
        "POST /courses/c1/invites": () =>
          jsonResponse({ error: { code: "rate_limited", message } }, { status: 429, headers: { "Retry-After": "600" } }),
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Send 1 invite" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
  });

  it("says to wait when a limit comes back without a message", async () => {
    backend({
      routes: { "POST /courses/c1/invites": () => new Response(null, { status: 429 }) },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Send 1 invite" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many tries. Wait a moment, then try again.");
  });

  it("sends at most 100 invites at once and says how many are left", async () => {
    const many = Array.from({ length: 123 }, (_, i) =>
      student(`x${i}`, { invite_status: "not_sent", invite_id: null, invite_sent_at: null }),
    );
    backend({
      people: [() => jsonResponse({ ...PEOPLE, students: many })],
      routes: { "POST /courses/c1/invites": () => jsonResponse({ sent: 100 }) },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Send 100 invites" }));

    expect(
      await screen.findByText(
        "100 invites sent. 23 students still need an invite. A course can send 100 invites an hour, so send the rest later.",
      ),
    ).toBeInTheDocument();
    const body = JSON.parse(calls("POST", "/courses/c1/invites")[0]![1]!.body as string) as { student_ids: string[] };
    expect(body.student_ids).toEqual(many.slice(0, 100).map((s) => s.id));
  });
});

describe("Removing people", () => {
  it("asks first, then removes the student", async () => {
    backend({ routes: { "DELETE /courses/c1/members/s7": () => new Response(null, { status: 204 }) } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(within(await rowOf("Student 7")).getByRole("button", { name: "Remove" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Remove Student 7 from ISYS2101?" });
    expect(calls("DELETE", "/courses/c1/members/s7")).toHaveLength(0);

    await user.click(within(dialog).getByRole("button", { name: "Remove student" }));
    expect(await screen.findByText("Student 7 is removed from the course.")).toBeInTheDocument();
    expect(calls("DELETE", "/courses/c1/members/s7")).toHaveLength(1);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  });

  it("keeps the student when Cancel is pressed", async () => {
    backend({});
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(within(await rowOf("Student 7")).getByRole("button", { name: "Remove" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false);
  });

  it("removes a tutor from the staff", async () => {
    backend({ routes: { "DELETE /courses/c1/members/u3": () => new Response(null, { status: 204 }) } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    const staff = await screen.findByRole("table", { name: "Staff" });
    await user.click(within(within(staff).getByRole("group", { name: "Actions for Tutor 1" })).getByRole("button", { name: "Remove" }));
    await user.click(within(await screen.findByRole("alertdialog", { name: "Remove Tutor 1 from ISYS2101?" })).getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("Tutor 1 is removed from the course.")).toBeInTheDocument();
  });
});

describe("Add a student", () => {
  it("checks the fields, adds the student and says the invite is not sent", async () => {
    backend({
      routes: {
        "POST /courses/c1/members": () => jsonResponse(student("8", { invite_status: "not_sent" }), { status: 201 }),
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Add a student" }));
    const panel = screen.getByRole("region", { name: "Add a student" });
    expect(within(panel).getByLabelText("Name")).toHaveFocus();

    await user.type(within(panel).getByLabelText("Email"), "not-an-email");
    await user.click(within(panel).getByRole("button", { name: "Add student" }));
    expect(await within(panel).findByText("Enter the student's name.")).toBeInTheDocument();
    expect(within(panel).getByText("Enter the student ID.")).toBeInTheDocument();
    expect(within(panel).getByText("Enter an email address like name@example.edu.")).toBeInTheDocument();

    await user.type(within(panel).getByLabelText("Name"), "Student 8");
    await user.type(within(panel).getByLabelText("Student ID"), "s3900008");
    await user.clear(within(panel).getByLabelText("Email"));
    await user.type(within(panel).getByLabelText("Email"), "s3900008@student.example.edu");
    await user.click(within(panel).getByRole("button", { name: "Add student" }));

    expect(await screen.findByText("Student 8 is added. Their invite is not sent yet.")).toBeInTheDocument();
    expect(JSON.parse(calls("POST", "/courses/c1/members")[0]![1]!.body as string)).toEqual({
      role: "student",
      name: "Student 8",
      student_id: "s3900008",
      email: "s3900008@student.example.edu",
    });
    expect(screen.queryByRole("region", { name: "Add a student" })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Add a student" })).toHaveFocus());
  });

  it("keeps the name to 100 characters and the student ID to 50, as the server does", async () => {
    backend({});
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Add a student" }));
    const panel = screen.getByRole("region", { name: "Add a student" });
    fireEvent.input(within(panel).getByLabelText("Name"), { target: { value: "N".repeat(101) } });
    fireEvent.input(within(panel).getByLabelText("Student ID"), { target: { value: "S".repeat(51) } });
    fireEvent.input(within(panel).getByLabelText("Email"), { target: { value: "s3900008@student.example.edu" } });
    await user.click(within(panel).getByRole("button", { name: "Add student" }));

    expect(await within(panel).findByText("Use at most 100 characters.")).toBeInTheDocument();
    expect(within(panel).getByText("Use at most 50 characters.")).toBeInTheDocument();
    expect(calls("POST", "/courses/c1/members")).toHaveLength(0);
  });

  it("shows the server's message when the student is already in the course", async () => {
    backend({
      routes: {
        "POST /courses/c1/members": () =>
          jsonResponse({ error: { code: "conflict", message: "s3900001@student.example.edu is already in ISYS2101." } }, { status: 409 }),
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Add a student" }));
    const panel = screen.getByRole("region", { name: "Add a student" });
    await user.type(within(panel).getByLabelText("Name"), "Student 1");
    await user.type(within(panel).getByLabelText("Student ID"), "s3900001");
    await user.type(within(panel).getByLabelText("Email"), "s3900001@student.example.edu");
    await user.click(within(panel).getByRole("button", { name: "Add student" }));

    expect(await within(panel).findByRole("alert")).toHaveTextContent("already in ISYS2101");

    // A later check that fails in the browser drops the server's old message.
    fireEvent.input(within(panel).getByLabelText("Name"), { target: { value: "N".repeat(101) } });
    await user.click(within(panel).getByRole("button", { name: "Add student" }));
    expect(await within(panel).findByText("Use at most 100 characters.")).toBeInTheDocument();
    expect(within(panel).queryByText(/already in ISYS2101/)).not.toBeInTheDocument();
  });
});

describe("Invite staff", () => {
  it("checks the email, then invites a co-owner", async () => {
    backend({ routes: { "POST /courses/c1/staff-invites": () => jsonResponse({ sent: 1 }, { status: 201 }) } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    const email = await screen.findByRole("textbox", { name: "Email of a lecturer or tutor" });
    await user.click(screen.getByRole("button", { name: "Invite" }));
    expect(await screen.findByText("Enter their email address.")).toBeInTheDocument();
    expect(email).toHaveAttribute("aria-invalid", "true");

    await user.type(email, "lecturer3@uni.example.edu");
    await user.selectOptions(screen.getByRole("combobox", { name: "Role" }), "Co-owner lecturer");
    await user.click(screen.getByRole("button", { name: "Invite" }));

    expect(
      await screen.findByText("Invite sent to lecturer3@uni.example.edu. They show as a co-owner once they accept."),
    ).toBeInTheDocument();
    expect(JSON.parse(calls("POST", "/courses/c1/staff-invites")[0]![1]!.body as string)).toEqual({
      email: "lecturer3@uni.example.edu",
      role: "lecturer",
    });
    expect(email).toHaveValue("");
  });

  it("says so when the invite is saved but its email could not be sent", async () => {
    backend({ routes: { "POST /courses/c1/staff-invites": () => jsonResponse({ sent: 0 }, { status: 201 }) } });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const user = userEvent.setup();

    await user.type(await screen.findByRole("textbox", { name: "Email of a lecturer or tutor" }), "tutor3@uni.example.edu");
    await user.click(screen.getByRole("button", { name: "Invite" }));

    expect(
      await screen.findByText(
        "The invite email to tutor3@uni.example.edu could not be sent. Try again later, or copy their invite link and send it yourself.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Invite sent to/)).not.toBeInTheDocument();
  });
});

describe("Import from CSV", () => {
  const PREVIEW: StudentImportPreview = {
    rows: [
      { line: 2, name: "Student 9", student_id: "s3900009", email: "s3900009@student.example.edu", action: "add", kept_name: null, errors: {} },
      { line: 3, name: "Student 1", student_id: "s3900001", email: "s3900001@student.example.edu", action: "update", kept_name: "Student One", errors: {} },
      { line: 4, name: "", student_id: "s3900010", email: "not-an-email", action: "add", kept_name: null, errors: { name: "Missing", email: "Not an email address" } },
    ],
  };
  const csv = () => new File(["name,student_id,email\n"], "students.csv", { type: "text/csv" });

  async function openImport() {
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Import from CSV" }));
    return { user, panel: screen.getByRole("region", { name: "Import students from CSV" }) };
  }

  it("asks for a file, and refuses one over 1 MB without uploading it", async () => {
    backend({});
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const { user, panel } = await openImport();

    expect(within(panel).getByLabelText("CSV file")).toHaveFocus();
    await user.click(within(panel).getByRole("button", { name: "Check file" }));
    expect(await within(panel).findByText("Choose a CSV file.")).toBeInTheDocument();

    const big = new File([new Uint8Array(1024 * 1024 + 1)], "big.csv", { type: "text/csv" });
    await user.upload(within(panel).getByLabelText("CSV file"), big);
    await user.click(within(panel).getByRole("button", { name: "Check file" }));
    expect(await within(panel).findByText("This file is larger than 1 MB. Split it into smaller files.")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("previews the rows, waits for the bad ones to be skipped, then imports", async () => {
    backend({
      routes: {
        "POST /courses/c1/students/import": (init) => {
          const form = init!.body as FormData;
          return form.get("dry_run") === "true"
            ? jsonResponse(PREVIEW)
            : jsonResponse({ added: 1, updated: 1, skipped: 1 });
        },
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const { user, panel } = await openImport();

    await user.upload(within(panel).getByLabelText("CSV file"), csv());
    await user.click(within(panel).getByRole("button", { name: "Check file" }));

    expect(await within(panel).findByText(/2 rows are ready: 1 new, 1 already in the course\./)).toBeInTheDocument();
    expect(within(panel).getByText(/1 row has a problem/)).toBeInTheDocument();
    const rows = within(within(panel).getByRole("table", { name: "Rows in the file" })).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("New");
    expect(rows[2]).toHaveTextContent("Updates the student ID. Keeps the name on their account: Student One");
    expect(rows[3]).toHaveTextContent("Name: Missing");
    expect(rows[3]).toHaveTextContent("Email: Not an email address");

    const importButton = within(panel).getByRole("button", { name: "Import 2 students" });
    expect(importButton).toBeDisabled();
    await user.click(within(panel).getByLabelText("Skip the row with a problem"));
    expect(importButton).toBeEnabled();
    await user.click(importButton);

    expect(await screen.findByText("Import done: 1 added, 1 updated, 1 skipped. Invites are not sent yet.")).toBeInTheDocument();
    const saved = calls("POST", "/courses/c1/students/import")[1]![1]!.body as FormData;
    expect(saved.get("skip_invalid")).toBe("true");
    expect((saved.get("file") as File).name).toBe("students.csv");
    expect(screen.queryByRole("region", { name: "Import students from CSV" })).not.toBeInTheDocument();
  });

  it("shows a file problem found only at import time at the top of the preview", async () => {
    backend({
      routes: {
        "POST /courses/c1/students/import": (init) =>
          (init!.body as FormData).get("dry_run") === "true"
            ? jsonResponse(PREVIEW)
            : jsonResponse(
                { error: { code: "validation_error", message: "x", fields: { file: "The file changed since it was checked." } } },
                { status: 422 },
              ),
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const { user, panel } = await openImport();

    await user.upload(within(panel).getByLabelText("CSV file"), csv());
    await user.click(within(panel).getByRole("button", { name: "Check file" }));
    await user.click(await within(panel).findByLabelText("Skip the row with a problem"));
    await user.click(within(panel).getByRole("button", { name: "Import 2 students" }));

    expect(await within(panel).findByRole("alert")).toHaveTextContent("The file changed since it was checked.");
  });

  it("puts a file the server cannot read on the file field", async () => {
    backend({
      routes: {
        "POST /courses/c1/students/import": () =>
          jsonResponse(
            { error: { code: "validation_error", message: "x", fields: { file: "The header must be name, student_id, email." } } },
            { status: 422 },
          ),
      },
    });
    renderWithProviders(<PeopleView courseId="c1" myUserId="u1" />);
    const { user, panel } = await openImport();

    await user.upload(within(panel).getByLabelText("CSV file"), csv());
    await user.click(within(panel).getByRole("button", { name: "Check file" }));

    expect(await within(panel).findByText("The header must be name, student_id, email.")).toBeInTheDocument();
    expect(within(panel).getByLabelText("CSV file")).toHaveAttribute("aria-invalid", "true");
  });
});
