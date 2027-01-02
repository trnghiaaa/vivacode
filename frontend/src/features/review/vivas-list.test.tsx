import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VivasList } from "@/features/review/vivas-list";
import type { AssignmentDetail, VivaList, VivaRow } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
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
  students: [],
  generate_job: null,
} as unknown as AssignmentDetail;

const row = (over: Partial<VivaRow> & { name: string }): VivaRow => ({
  id: `v-${over.name}`,
  student: { id: `s-${over.name}`, name: `Student ${over.name}` },
  team: "Team 2",
  status: "submitted",
  attempt: 1,
  started_at: "2026-11-14T07:05:00Z",
  duration_seconds: 872,
  averages: { understanding: 2.4, reasoning: 1.9, ownership: 2.6 },
  flags: { review: 1, info: 2 },
  decision: null,
  appeal_waiting: false,
  paused: null,
  can_reset: true,
  can_continue: false,
  ...over,
});

// In the order the API sends: review flags first, then latest first, not started last.
const LIST: VivaList = {
  items: [
    row({ name: "A" }),
    row({
      name: "K",
      team: "Team 3",
      status: "paused",
      started_at: "2026-11-17T03:24:00Z",
      duration_seconds: 370,
      averages: null,
      flags: { review: 0, info: 1 },
      paused: { reason: "technical_problem", question: 4 },
      can_continue: true,
    }),
    row({ name: "E", team: "Team 1", status: "in_progress", started_at: "2026-11-17T03:12:00Z", duration_seconds: null, averages: null, flags: { review: 0, info: 0 }, can_reset: false }),
    row({ name: "B", status: "reviewed", decision: "accept", flags: { review: 0, info: 0 }, started_at: "2026-11-13T08:40:00Z" }),
    row({ name: "D", status: "not_started", id: null, started_at: null, duration_seconds: null, averages: null, flags: { review: 0, info: 0 }, can_reset: false }),
  ],
  live: { in_progress: 1, waiting: 0, paused: 1 },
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

/** The students shown, top to bottom, without "Student ". */
const names = () =>
  within(screen.getByRole("table", { name: "Vivas" }))
    .getAllByRole("row")
    .slice(1)
    .map((r) => within(r).getAllByRole("cell")[0]!.textContent!.replace("Student ", ""));
const choose = (user: ReturnType<typeof userEvent.setup>, filter: string, option: string) =>
  user.selectOptions(screen.getByRole("combobox", { name: filter }), option);

const COURSES = () => jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });

describe("VivasList", () => {
  it("shows a viva that starts after the list was opened, and stops checking once every viva is over", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const none = { averages: null, flags: { review: 0, info: 0 }, can_reset: false };
    const lists: VivaList[] = [
      { items: [row({ name: "A", ...none, status: "not_started", id: null })], live: { in_progress: 0, waiting: 0, paused: 0 } },
      { items: [row({ name: "A", ...none, status: "waiting" })], live: { in_progress: 0, waiting: 1, paused: 0 } },
      { items: [row({ name: "A" })], live: { in_progress: 0, waiting: 0, paused: 0 } },
    ];
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /assignments/a2/vivas": () => jsonResponse(lists.length > 1 ? lists.shift() : lists[0]),
    });
    renderWithProviders(<VivasList assignmentId="a2" />);
    const table = await screen.findByRole("table", { name: "Vivas" });
    await waitFor(() => expect(table).toHaveTextContent("Not started"));
    expect(screen.getByText("Live, updated every 10 seconds")).toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(10_100));
    expect(table).toHaveTextContent("Waiting");
    expect(screen.getByText(/waiting for a place$/)).toHaveTextContent("1 waiting for a place");

    await act(() => vi.advanceTimersByTimeAsync(10_100));
    expect(table).toHaveTextContent("Submitted");
    expect(screen.queryByText("Live, updated every 10 seconds")).not.toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(calls("GET /assignments/a2/vivas")).toHaveLength(3);
  });

  it("shows the live counts and a row per student, flagged first", async () => {
    backend({ "GET /assignments/a2": () => jsonResponse(ASSIGNMENT), "GET /assignments/a2/vivas": () => jsonResponse(LIST) });
    renderWithProviders(<VivasList assignmentId="a2" />);

    const table = await screen.findByRole("table", { name: "Vivas" });
    expect(screen.getByText(/in progress$/).closest("[role=status]")).toHaveTextContent(
      "1 in progress0 waiting for a place1 paused",
    );
    const rows = within(table).getAllByRole("row").slice(1);
    expect(names()).toEqual(["A", "K", "E", "B", "D"]);
    const a = rows[0]!;
    expect(a).toHaveTextContent("14 Nov, 14:05");
    expect(a).toHaveTextContent("14 min 32 s");
    expect(a).toHaveTextContent("2.4 · 1.9 · 2.6");
    expect(within(a).getByLabelText("1 review flags, 2 info flags")).toBeInTheDocument();
    expect(a).toHaveTextContent("Not decided");
    expect(within(a).getByRole("link", { name: "Review" })).toHaveAttribute("href", "/vivas/v-A/review");
    expect(rows[1]).toHaveTextContent("Technical problem reported at Q4");
    expect(rows[3]).toHaveTextContent("Accept");
    expect(rows[3]).toHaveTextContent("None");
    expect(within(rows[4]!).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("Showing 5 of 5")).toBeInTheDocument();
  });

  it("marks an appeal nobody has answered yet (S19)", async () => {
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /assignments/a2/vivas": () =>
        jsonResponse({
          ...LIST,
          items: [
            row({ name: "A", status: "reviewed", decision: "concern", appeal_waiting: true }),
            row({ name: "B", status: "reviewed", decision: "accept" }),
          ],
        }),
    });
    renderWithProviders(<VivasList assignmentId="a2" />);

    const table = await screen.findByRole("table", { name: "Vivas" });
    const waiting = await within(table).findByRole("row", { name: /Student A/ });
    expect(within(waiting).getByText("Appeal waiting").closest("td")).toHaveTextContent("Concern");
    expect(within(table).getByRole("row", { name: /Student B/ })).not.toHaveTextContent("Appeal waiting");
  });

  it("filters by status, team and flags", async () => {
    const user = userEvent.setup();
    backend({ "GET /assignments/a2": () => jsonResponse(ASSIGNMENT), "GET /assignments/a2/vivas": () => jsonResponse(LIST) });
    renderWithProviders(<VivasList assignmentId="a2" />);
    const table = await screen.findByRole("table", { name: "Vivas" });

    await user.selectOptions(screen.getByRole("combobox", { name: "Flags" }), "Review flags");
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    expect(table).toHaveTextContent("Student A");
    await user.selectOptions(screen.getByRole("combobox", { name: "Flags" }), "With or without flags");
    await user.selectOptions(screen.getByRole("combobox", { name: "Team" }), "Team 3");
    expect(within(screen.getByRole("table", { name: "Vivas" })).getAllByRole("row")).toHaveLength(2);
    await user.selectOptions(screen.getByRole("combobox", { name: "Status" }), "Reviewed");
    expect(await screen.findByRole("heading", { name: "No vivas match these filters" })).toBeInTheDocument();
  });

  it("sorts by flagged first unless date or student is chosen, with ties by student", async () => {
    const user = userEvent.setup();
    const none = { review: 0, info: 0 };
    const unstarted = { status: "not_started", id: null, started_at: null, flags: none } as const;
    const items = [
      row({ name: "C", started_at: "2026-11-14T03:00:00Z" }),
      row({ name: "G", started_at: "2026-11-12T03:00:00Z" }),
      // Opened but not started, with a commit mismatch: last of the flagged ones.
      row({ name: "H", ...unstarted, id: "v-H", flags: { review: 1, info: 0 } }),
      row({ name: "F", started_at: "2026-11-15T03:00:00Z", flags: { review: 0, info: 4 } }),
      row({ name: "B", started_at: "2026-11-14T03:00:00Z", flags: none }),
      row({ name: "A", ...unstarted }),
      row({ name: "E", ...unstarted }),
    ];
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /assignments/a2/vivas": () => jsonResponse({ ...LIST, items }),
    });
    renderWithProviders(<VivasList assignmentId="a2" />);
    await screen.findByRole("table", { name: "Vivas" });

    expect(screen.getByRole("combobox", { name: "Sort" })).toHaveDisplayValue("Flagged first");
    expect(names()).toEqual(["C", "G", "H", "F", "B", "A", "E"]);
    await choose(user, "Sort", "Date, latest first");
    expect(names()).toEqual(["F", "B", "C", "G", "A", "E", "H"]);
    await choose(user, "Sort", "Student");
    expect(names()).toEqual(["A", "B", "C", "E", "F", "G", "H"]);
    await choose(user, "Sort", "Flagged first");
    expect(names()).toEqual(["C", "G", "H", "F", "B", "A", "E"]);
  });

  describe("with every combination of status, team and flags", () => {
    const FLAGS = { review: { review: 1, info: 0 }, both: { review: 1, info: 1 }, info: { review: 0, info: 1 }, none: { review: 0, info: 0 } };
    const items = (["review", "both", "info", "none"] as const).flatMap((flags) =>
      (["submitted", "reviewed"] as const).flatMap((status) =>
        ["Team 1", "Team 2"].map((team) =>
          row({ name: `${flags} ${status} ${team}`, status, team, flags: FLAGS[flags] }),
        ),
      ),
    );
    const open = async () => {
      backend({
        "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
        "GET /assignments/a2/vivas": () => jsonResponse({ ...LIST, items }),
      });
      renderWithProviders(<VivasList assignmentId="a2" />);
      await screen.findByRole("table", { name: "Vivas" });
    };

    it.each([
      ["Review flags", ["review", "both"]],
      ["Info flags", ["both", "info"]],
      ["No flags", ["none"]],
      ["With or without flags", ["review", "both", "info", "none"]],
    ])("shows only the vivas that match all three: %s", async (option, kinds) => {
      const user = userEvent.setup();
      await open();
      await choose(user, "Status", "Submitted");
      await choose(user, "Team", "Team 2");
      await choose(user, "Flags", option);
      expect(names()).toEqual(kinds.map((kind) => `${kind} submitted Team 2`));
      expect(screen.getByText(`Showing ${kinds.length} of 16`)).toBeInTheDocument();
    });

    it("says so when none match, and shows them again once a filter is cleared", async () => {
      const user = userEvent.setup();
      await open();
      await choose(user, "Flags", "Review flags");
      await choose(user, "Team", "Team 1");
      await choose(user, "Status", "Paused");
      expect(screen.getByRole("heading", { name: "No vivas match these filters" })).toBeInTheDocument();
      expect(screen.queryByText(/^Showing/)).not.toBeInTheDocument();
      // The live counts are the whole class's, whatever is filtered.
      expect(screen.getByText(/paused$/)).toHaveTextContent("1 paused");
      await choose(user, "Status", "All statuses");
      expect(names()).toEqual(["review submitted Team 1", "review reviewed Team 1", "both submitted Team 1", "both reviewed Team 1"]);
    });
  });

  it("keeps the filters and the sort when the list updates itself", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const running = row({ name: "Z", status: "in_progress" });
    const early = row({ name: "A", started_at: "2026-11-13T03:00:00Z" });
    const late = row({ name: "C", started_at: "2026-11-15T03:00:00Z" });
    const plain = row({ name: "B", flags: { review: 0, info: 0 } });
    const other = row({ name: "D", team: "Team 3" });
    let now = [late, other, running, early, plain];
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /assignments/a2/vivas": () => jsonResponse({ ...LIST, items: now }),
    });
    renderWithProviders(<VivasList assignmentId="a2" />);
    await screen.findByRole("table", { name: "Vivas" });
    await choose(user, "Status", "Submitted");
    await choose(user, "Team", "Team 2");
    await choose(user, "Flags", "Review flags");
    await choose(user, "Sort", "Student");
    expect(names()).toEqual(["A", "C"]);

    // B gets a review flag, so the API now sends it among the flagged ones.
    now = [late, { ...plain, flags: { review: 1, info: 0 } }, other, running, early];
    await act(() => vi.advanceTimersByTimeAsync(10_100));
    expect(names()).toEqual(["A", "B", "C"]);
    expect(screen.getByRole("combobox", { name: "Status" })).toHaveDisplayValue("Submitted");
    expect(screen.getByRole("combobox", { name: "Team" })).toHaveDisplayValue("Team 2");
    expect(screen.getByRole("combobox", { name: "Flags" })).toHaveDisplayValue("Review flags");
    expect(screen.getByRole("combobox", { name: "Sort" })).toHaveDisplayValue("Student");

    // Back on flagged first, the next update shows in the API's order.
    await choose(user, "Sort", "Flagged first");
    expect(names()).toEqual(["C", "B", "A"]);
    now = [{ ...plain, flags: { review: 1, info: 0 }, started_at: "2026-11-16T03:00:00Z" }, late, other, running, early];
    await act(() => vi.advanceTimersByTimeAsync(10_100));
    expect(names()).toEqual(["B", "C", "A"]);
  });

  it("resets a viva with a reason and a required note (M20)", async () => {
    const user = userEvent.setup();
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /assignments/a2/vivas": () => jsonResponse(LIST),
      "POST /vivas/v-K/reset": () => jsonResponse({ attempt: 2, closes_at: "2026-11-25T16:59:00Z", needs_questions: false }),
      "GET /courses": COURSES,
    });
    renderWithProviders(<VivasList assignmentId="a2" />);
    const actions = await screen.findByRole("group", { name: "Actions for Student K" });
    await user.click(within(actions).getByRole("button", { name: "Reset" }));

    const panel = screen.getByRole("region", { name: "Reset Student K's viva" });
    expect(within(panel).getByRole("radio", { name: "Technical problem" })).toBeChecked();
    await user.click(within(panel).getByRole("button", { name: "Reset viva" }));
    expect(within(panel).getByText("Write why the viva is reset.")).toBeInTheDocument();
    expect(calls("POST /vivas/v-K/reset")).toHaveLength(0);

    await user.type(within(panel).getByRole("textbox", { name: "Note (required)" }), "Microphone stopped at question 4.");
    await user.click(within(panel).getByRole("button", { name: "Reset viva" }));
    await waitFor(() => expect(calls("POST /vivas/v-K/reset")).toHaveLength(1));
    expect(JSON.parse(String(calls("POST /vivas/v-K/reset")[0]![1]?.body))).toEqual({
      type: "technical",
      note: "Microphone stopped at question 4.",
    });
    // The row's Reset button is gone, so the focus moves to the message.
    expect(await screen.findByText("Student K's viva is reset. They have been emailed and can take it again until 25 Nov, 23:59.")).toHaveFocus();
    expect(screen.queryByRole("region", { name: "Reset Student K's viva" })).not.toBeInTheDocument();
  });

  it("opens the earlier attempts from a row whose viva was reset", async () => {
    const none = { started_at: null, duration_seconds: null, averages: null, flags: { review: 0, info: 0 }, can_reset: false };
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /assignments/a2/vivas": () =>
        jsonResponse({
          items: [row({ name: "A", ...none, status: "not_started", attempt: 2 }), row({ name: "B", ...none, status: "not_started" })],
          live: { in_progress: 0, waiting: 0, paused: 0 },
        }),
    });
    renderWithProviders(<VivasList assignmentId="a2" />);
    expect(await screen.findByRole("link", { name: "Earlier attempts of Student A" })).toHaveAttribute("href", "/vivas/v-A/review");
    expect(screen.queryByRole("link", { name: "Earlier attempts of Student B" })).not.toBeInTheDocument();
  });

  describe("the reset form's closing date (M20)", () => {
    async function openForm(reset: Route = () => jsonResponse({ id: "v-new", attempt: 2, closes_at: "2026-11-25T16:59:00Z", needs_questions: false })) {
      const user = userEvent.setup();
      let list = LIST;
      backend({
        "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
        "GET /assignments/a2/vivas": () => jsonResponse(list),
        "POST /vivas/v-K/reset": reset,
        "GET /courses": COURSES,
      });
      renderWithProviders(<VivasList assignmentId="a2" />);
      const actions = await screen.findByRole("group", { name: "Actions for Student K" });
      await user.click(within(actions).getByRole("button", { name: "Reset" }));
      const panel = screen.getByRole("region", { name: "Reset Student K's viva" });
      await user.type(within(panel).getByRole("textbox", { name: "Note (required)" }), "Mic");
      const date = within(panel).getByLabelText<HTMLInputElement>("New closing date (optional)");
      return {
        user,
        panel,
        date,
        send: () => user.click(within(panel).getByRole("button", { name: "Reset viva" })),
        setList: (next: VivaList) => void (list = next),
      };
    }
    const sent = () => JSON.parse(String(calls("POST /vivas/v-K/reset")[0]![1]?.body));

    it("starts empty and says what happens then", async () => {
      const { panel, date } = await openForm();
      expect(date).toHaveValue("");
      expect(date).toHaveAccessibleDescription(
        "Vietnam time. Leave it empty to use the assignment's closing date, or 48 hours after the new attempt opens if that is later.",
      );
      expect(panel).toHaveTextContent("Staff see this on the review page. The student does not see it.");
    });

    it("sends the chosen date, read as Vietnam time", async () => {
      const { date, send } = await openForm();
      fireEvent.change(date, { target: { value: "2026-12-01T18:30" } });
      await send();
      await waitFor(() => expect(calls("POST /vivas/v-K/reset")).toHaveLength(1));
      expect(sent()).toEqual({ type: "technical", note: "Mic", closes_at: "2026-12-01T11:30:00.000Z" });
    });

    it("does not send a half-filled date as no date", async () => {
      const { date, send } = await openForm();
      // The browser reports the typed part only here; the value reads as empty.
      Object.defineProperty(date, "validity", { value: { badInput: true }, configurable: true });
      await send();
      expect(date).toHaveAccessibleDescription(/^Enter the full date and time, or clear the field\./);
      expect(date).toHaveFocus();
      expect(calls("POST /vivas/v-K/reset")).toHaveLength(0);
    });

    it("shows the server's error on the field", async () => {
      const { date, send } = await openForm(() =>
        jsonResponse(
          { error: { code: "validation_error", message: "Invalid request.", fields: { closes_at: "Must be in the future." } } },
          { status: 422 },
        ),
      );
      fireEvent.change(date, { target: { value: "2020-01-01T10:00" } });
      await send();
      await waitFor(() => expect(date).toHaveAccessibleDescription(/^Must be in the future\./));
      expect(date).toBeInvalid();
      expect(date).toHaveFocus();
    });

    it("reloads the list when a colleague reset the viva first", async () => {
      const message = "A newer attempt already exists for this student.";
      const { user, panel, send, setList } = await openForm(() => jsonResponse({ error: { code: "conflict", message } }, { status: 409 }));
      setList({
        ...LIST,
        items: LIST.items.map((r) => (r.id === "v-K" ? { ...r, id: "v-K2", attempt: 2, status: "not_started", paused: null, can_reset: false, can_continue: false } : r)),
      });
      await send();
      expect(await within(panel).findByText(message)).toBeInTheDocument();
      expect(await screen.findByText("Attempt 2")).toBeInTheDocument();
      // That row has no Reset button any more: Cancel moves the focus to the first filter.
      await user.click(within(panel).getByRole("button", { name: "Cancel" }));
      expect(screen.getByRole("combobox", { name: "Status" })).toHaveFocus();
    });
  });

  it("continues a paused viva with its remaining time", async () => {
    const user = userEvent.setup();
    backend({
      "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
      "GET /assignments/a2/vivas": () => jsonResponse(LIST),
      "POST /vivas/v-K/continue": () => new Response(null, { status: 204 }),
      "GET /courses": COURSES,
    });
    renderWithProviders(<VivasList assignmentId="a2" />);
    const actions = await screen.findByRole("group", { name: "Actions for Student K" });
    await user.click(within(actions).getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Student K's viva can go on, with the time it had left. Their clock starts again when they are back on the viva page, and they are not emailed, so let them know.")).toHaveFocus();
  });

  describe("Download CSV (S7)", () => {
    const PATH = "GET /assignments/a2/export.csv";
    const FILE = "assignment-2-vivas-2026-12-27.csv";
    const csv = () =>
      new Response("student_id\r\n", {
        headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": `attachment; filename="${FILE}"` },
      });
    /** The names of the files handed to the browser. */
    let saved: string[];

    beforeEach(() => {
      saved = [];
      URL.createObjectURL = vi.fn(() => "blob:file");
      URL.revokeObjectURL = vi.fn();
      vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
        saved.push(this.download);
      });
    });
    afterEach(() => {
      vi.restoreAllMocks();
    });

    const open = async (route: Route, list: VivaList = LIST) => {
      backend({
        "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
        "GET /assignments/a2/vivas": () => jsonResponse(list),
        [PATH]: route,
      });
      renderWithProviders(<VivasList assignmentId="a2" />);
      return screen.findByRole("button", { name: "Download CSV" });
    };

    it("saves the file by keyboard, is busy meanwhile, and asks for it only once", async () => {
      const user = userEvent.setup();
      let answer: (response: Response) => void = () => {};
      const button = await open(() => new Promise<Response>((resolve) => (answer = resolve)));
      expect(button).toHaveAccessibleDescription(
        "The CSV file has the whole class and every attempt, whatever the filters.",
      );

      button.focus();
      await user.keyboard("{Enter}");
      expect(button).toHaveTextContent("Preparing the file…");
      expect(button).toHaveAttribute("aria-disabled", "true");
      expect(button).toHaveFocus();
      await user.keyboard("{Enter}");
      expect(calls(PATH)).toHaveLength(1);
      expect(saved).toEqual([]);

      answer(csv());
      expect(await screen.findByText(`${FILE} is ready. Look in your browser's downloads.`)).toHaveRole("status");
      expect(saved).toEqual([FILE]);
      expect(button).toHaveTextContent("Download CSV");
      expect(button).toHaveFocus();
    });

    it("says the session has ended, with a way to sign in and come back, and saves nothing", async () => {
      const user = userEvent.setup();
      const button = await open(() =>
        jsonResponse({ error: { code: "unauthenticated", message: "Sign in." } }, { status: 401 }),
      );
      await user.click(button);

      expect(await screen.findByRole("alert")).toHaveTextContent("You have been signed out, so nothing was downloaded.");
      expect(screen.getByRole("link", { name: "Sign in again" })).toHaveAttribute(
        "href",
        "/login?next=%2Fassignments%2Fa2%2Fvivas",
      );
      expect(saved).toEqual([]);
    });

    it.each([
      ["the connection is lost", () => Promise.reject(new TypeError("Failed to fetch")), "Could not reach VivaCode."],
      [
        "the server fails",
        () =>
          jsonResponse(
            { error: { code: "internal_error", message: "Something went wrong." } },
            { status: 500, headers: { "X-Request-ID": "req-7" } },
          ),
        "req-7",
      ],
      ["a page comes back instead", () => new Response("<html></html>", { headers: { "Content-Type": "text/html" } }), "Could not reach VivaCode."],
    ])("shows an error and saves nothing when %s, then works again", async (_, failure, message) => {
      const user = userEvent.setup();
      const answers: Route[] = [failure, csv];
      const button = await open((init) => answers.shift()!(init));
      await user.click(button);
      expect(await screen.findByRole("alert")).toHaveTextContent(message);
      expect(saved).toEqual([]);

      await user.click(button);
      await waitFor(() => expect(saved).toEqual([FILE]));
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("is still there when the filters match nobody", async () => {
      const user = userEvent.setup();
      await open(csv);
      await choose(user, "Status", "Expired");
      expect(screen.getByRole("heading", { name: "No vivas match these filters" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Download CSV" })).toBeInTheDocument();
    });

    it("is not shown for an empty class", async () => {
      backend({
        "GET /assignments/a2": () => jsonResponse(ASSIGNMENT),
        "GET /assignments/a2/vivas": () => jsonResponse({ ...LIST, items: [] }),
      });
      renderWithProviders(<VivasList assignmentId="a2" />);
      expect(await screen.findByRole("heading", { name: "No vivas yet" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Download CSV" })).not.toBeInTheDocument();
    });
  });
});
