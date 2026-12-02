import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CoursesView } from "@/features/courses/courses-view";
import type { CourseSummary } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const ISYS: CourseSummary = {
  id: "c1",
  code: "ISYS2101",
  name: "Software Engineering Project",
  term: "2026C",
  data_mode: "real",
  my_role: "owner",
  student_count: 24,
  assignment_count: 2,
  vivas_to_review: 5,
};

const DEMO: CourseSummary = {
  id: "c2",
  code: "DEMO101",
  name: "VivaCode demo course",
  term: "2026C",
  data_mode: "demo",
  my_role: "tutor",
  student_count: 6,
  assignment_count: 1,
  vivas_to_review: 0,
};

const page = (items: CourseSummary[]) => jsonResponse({ items, total: items.length, page: 1, page_size: 100 });

/** Answers GET /courses from `lists` in turn (the last one repeats) and POST /courses with `create`. */
function backend({ lists, create }: { lists: Array<() => Response>; create?: () => Response }) {
  let listCalls = 0;
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.startsWith("/api/v1/courses?") && (!init?.method || init.method === "GET")) {
      const answer = lists[Math.min(listCalls, lists.length - 1)]!;
      listCalls += 1;
      return answer();
    }
    if (url === "/api/v1/courses" && init?.method === "POST" && create) return create();
    throw new Error(`Unexpected request ${init?.method ?? "GET"} ${url}`);
  });
}

function postedBody() {
  const call = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  return JSON.parse(call?.[1]?.body as string) as unknown;
}

describe("CoursesView", () => {
  it("shows a loading line, then a block per course with its numbers", async () => {
    backend({ lists: [() => page([ISYS, DEMO])] });
    renderWithProviders(<CoursesView canCreate />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading courses…");

    const isys = await screen.findByRole("region", { name: "ISYS2101 · Software Engineering Project" });
    expect(within(isys).getByRole("link", { name: "ISYS2101 · Software Engineering Project" })).toHaveAttribute(
      "href",
      "/courses/c1",
    );
    expect(isys).toHaveTextContent("Real students");
    expect(isys).toHaveTextContent("Term 2026C");
    expect(isys).toHaveTextContent("Owner");
    expect(isys).toHaveTextContent("Students24");
    expect(isys).toHaveTextContent("Assignments2");
    expect(isys).toHaveTextContent("Vivas waiting for review5");

    const demo = screen.getByRole("region", { name: "DEMO101 · VivaCode demo course" });
    expect(demo).toHaveTextContent("Demo");
    expect(demo).toHaveTextContent("Tutor");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/v1/courses?page_size=100");
  });

  it("offers a lecturer with no courses to create the first one", async () => {
    backend({ lists: [() => page([])] });
    renderWithProviders(<CoursesView canCreate />);

    expect(await screen.findByRole("heading", { name: "Create your first course" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "New course" })).toHaveLength(1);
  });

  it("tells a tutor with no courses how they get one, with nothing to create", async () => {
    backend({ lists: [() => page([])] });
    renderWithProviders(<CoursesView canCreate={false} />);

    expect(await screen.findByRole("heading", { name: "No courses yet" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New course" })).not.toBeInTheDocument();
  });

  it("hides New course from tutors", async () => {
    backend({ lists: [() => page([DEMO])] });
    renderWithProviders(<CoursesView canCreate={false} />);

    await screen.findByRole("region", { name: "DEMO101 · VivaCode demo course" });
    expect(screen.queryByRole("button", { name: "New course" })).not.toBeInTheDocument();
  });

  it("shows an error with Try again, which loads the list again", async () => {
    backend({
      lists: [
        () => jsonResponse({ error: { code: "internal_error", message: "x" } }, { status: 500, headers: { "X-Request-ID": "req-9" } }),
        () => page([ISYS]),
      ],
    });
    renderWithProviders(<CoursesView canCreate />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Your courses could not be loaded");
    expect(alert).toHaveTextContent("req-9");
    expect(alert).toHaveTextContent("Something went wrong on our side.");

    await userEvent.setup().click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("region", { name: "ISYS2101 · Software Engineering Project" })).toBeInTheDocument();
  });

  it("says when VivaCode cannot be reached", async () => {
    backend({ lists: [() => new Response("Bad gateway", { status: 502 })] });
    renderWithProviders(<CoursesView canCreate />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach VivaCode.");
  });
});

describe("New course", () => {
  async function openPanel() {
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New course" }));
    return user;
  }

  it("opens on the name field and closes with Cancel, back on New course", async () => {
    backend({ lists: [() => page([ISYS])] });
    renderWithProviders(<CoursesView canCreate />);
    const user = await openPanel();

    const panel = screen.getByRole("region", { name: "New course" });
    expect(within(panel).getByLabelText("Name")).toHaveFocus();
    expect(screen.queryByRole("button", { name: "New course" })).not.toBeInTheDocument();
    expect(within(panel).getByRole("radio", { name: /^Real students/ })).toBeChecked();

    await user.click(within(panel).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("region", { name: "New course" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New course" })).toHaveFocus();
  });

  it("asks for name, code and term before calling the server", async () => {
    backend({ lists: [() => page([ISYS])] });
    renderWithProviders(<CoursesView canCreate />);
    const user = await openPanel();

    await user.click(screen.getByRole("button", { name: "Create course" }));
    expect(await screen.findByText("Enter the course name.")).toBeInTheDocument();
    expect(screen.getByText("Enter the course code, like ISYS2101.")).toBeInTheDocument();
    expect(screen.getByText("Enter the term, like 2027A.")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("keeps the code and term to 50 characters, as the server does", async () => {
    backend({ lists: [() => page([ISYS])] });
    renderWithProviders(<CoursesView canCreate />);
    const user = await openPanel();
    const panel = screen.getByRole("region", { name: "New course" });

    fireEvent.input(within(panel).getByLabelText("Name"), { target: { value: "Software Engineering Project" } });
    fireEvent.input(within(panel).getByLabelText("Code"), { target: { value: "C".repeat(51) } });
    fireEvent.input(within(panel).getByLabelText("Term"), { target: { value: "T".repeat(51) } });
    await user.click(within(panel).getByRole("button", { name: "Create course" }));

    expect(await within(panel).findAllByText("Use at most 50 characters.")).toHaveLength(2);
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("creates the course, closes the panel and shows it in the list", async () => {
    const created: CourseSummary = {
      ...ISYS,
      id: "c3",
      code: "COSC2200",
      name: "Data Structures",
      term: "2027A",
      data_mode: "demo",
      student_count: 0,
      assignment_count: 0,
      vivas_to_review: 0,
    };
    backend({
      lists: [() => page([ISYS]), () => page([ISYS, created])],
      create: () => jsonResponse(created, { status: 201 }),
    });
    renderWithProviders(<CoursesView canCreate />);
    const user = await openPanel();

    await user.type(screen.getByLabelText("Name"), "  Data Structures ");
    await user.type(screen.getByLabelText("Code"), "COSC2200");
    await user.type(screen.getByLabelText("Term"), "2027A");
    await user.click(screen.getByRole("radio", { name: /^Demo/ }));
    await user.click(screen.getByRole("button", { name: "Create course" }));

    const notice = await screen.findByRole("status");
    expect(notice).toHaveTextContent("COSC2200 is created. Open it to add assignments and people.");
    expect(within(notice).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "/courses/c3");
    expect(postedBody()).toEqual({ name: "Data Structures", code: "COSC2200", term: "2027A", data_mode: "demo" });
    expect(screen.queryByRole("region", { name: "New course" })).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "COSC2200 · Data Structures" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "New course" })).toHaveFocus());
  });

  it("creates the first course from the empty state", async () => {
    backend({
      lists: [() => page([]), () => page([ISYS])],
      create: () => jsonResponse(ISYS, { status: 201 }),
    });
    renderWithProviders(<CoursesView canCreate />);
    const user = await openPanel();

    expect(screen.queryByRole("heading", { name: "Create your first course" })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Name"), ISYS.name);
    await user.type(screen.getByLabelText("Code"), ISYS.code);
    await user.type(screen.getByLabelText("Term"), ISYS.term);
    await user.click(screen.getByRole("button", { name: "Create course" }));

    expect(await screen.findByRole("region", { name: "ISYS2101 · Software Engineering Project" })).toBeInTheDocument();
    expect(postedBody()).toMatchObject({ data_mode: "real" });
  });

  it("puts the server's field errors on the fields", async () => {
    backend({
      lists: [() => page([ISYS])],
      create: () =>
        jsonResponse(
          { error: { code: "validation_error", message: "x", fields: { code: "Use letters and digits only" } } },
          { status: 422 },
        ),
    });
    renderWithProviders(<CoursesView canCreate />);
    const user = await openPanel();

    await user.type(screen.getByLabelText("Name"), "Data Structures");
    await user.type(screen.getByLabelText("Code"), "COSC 2200!");
    await user.type(screen.getByLabelText("Term"), "2027A");
    await user.click(screen.getByRole("button", { name: "Create course" }));

    expect(await screen.findByText("Use letters and digits only")).toBeInTheDocument();
    expect(screen.getByLabelText("Code")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Code")).toHaveFocus();
    expect(screen.getByRole("region", { name: "New course" })).toBeInTheDocument();
  });

  it("shows the server's message when the course cannot be created", async () => {
    backend({
      lists: [() => page([ISYS])],
      create: () =>
        jsonResponse({ error: { code: "conflict", message: "ISYS2101 already exists for 2026C." } }, { status: 409 }),
    });
    renderWithProviders(<CoursesView canCreate />);
    const user = await openPanel();

    await user.type(screen.getByLabelText("Name"), ISYS.name);
    await user.type(screen.getByLabelText("Code"), ISYS.code);
    await user.type(screen.getByLabelText("Term"), ISYS.term);
    await user.click(screen.getByRole("button", { name: "Create course" }));

    const panel = screen.getByRole("region", { name: "New course" });
    expect(await within(panel).findByRole("alert")).toHaveTextContent("ISYS2101 already exists for 2026C.");
    expect(within(panel).getByRole("button", { name: "Create course" })).toBeEnabled();
  });
});
