import { act, screen, waitFor, within } from "@testing-library/react";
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
  paused: null,
  can_reset: true,
  can_continue: false,
  ...over,
});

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
    row({ name: "B", status: "reviewed", decision: "accept", flags: { review: 0, info: 0 }, started_at: "2026-11-13T08:40:00Z" }),
    row({ name: "E", team: "Team 1", status: "in_progress", started_at: "2026-11-17T03:12:00Z", duration_seconds: null, averages: null, flags: { review: 0, info: 0 }, can_reset: false }),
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

  it("shows the live counts and a row per student, latest first", async () => {
    backend({ "GET /assignments/a2": () => jsonResponse(ASSIGNMENT), "GET /assignments/a2/vivas": () => jsonResponse(LIST) });
    renderWithProviders(<VivasList assignmentId="a2" />);

    const table = await screen.findByRole("table", { name: "Vivas" });
    expect(screen.getByText(/in progress$/).closest("[role=status]")).toHaveTextContent(
      "1 in progress0 waiting for a place1 paused",
    );
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[0]!.textContent)).toEqual([
      "Student K",
      "Student E",
      "Student A",
      "Student B",
      "Student D",
    ]);
    const a = rows[2]!;
    expect(a).toHaveTextContent("14 Nov, 14:05");
    expect(a).toHaveTextContent("14 min 32 s");
    expect(a).toHaveTextContent("2.4 · 1.9 · 2.6");
    expect(within(a).getByLabelText("1 review flags, 2 info flags")).toBeInTheDocument();
    expect(a).toHaveTextContent("Not decided");
    expect(within(a).getByRole("link", { name: "Review" })).toHaveAttribute("href", "/vivas/v-A/review");
    expect(rows[0]).toHaveTextContent("Technical problem reported at Q4");
    expect(rows[3]).toHaveTextContent("Accept");
    expect(rows[3]).toHaveTextContent("None");
    expect(within(rows[4]!).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("Showing 5 of 5")).toBeInTheDocument();
  });

  it("filters by status, team and flags", async () => {
    const user = userEvent.setup();
    backend({ "GET /assignments/a2": () => jsonResponse(ASSIGNMENT), "GET /assignments/a2/vivas": () => jsonResponse(LIST) });
    renderWithProviders(<VivasList assignmentId="a2" />);
    const table = await screen.findByRole("table", { name: "Vivas" });

    await user.selectOptions(screen.getByRole("combobox", { name: "Flags" }), "Review flags");
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    expect(table).toHaveTextContent("Student A");
    await user.selectOptions(screen.getByRole("combobox", { name: "Flags" }), "Any flag");
    await user.selectOptions(screen.getByRole("combobox", { name: "Team" }), "Team 3");
    expect(within(screen.getByRole("table", { name: "Vivas" })).getAllByRole("row")).toHaveLength(2);
    await user.selectOptions(screen.getByRole("combobox", { name: "Status" }), "Reviewed");
    expect(await screen.findByRole("heading", { name: "No vivas match these filters" })).toBeInTheDocument();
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
    expect(await screen.findByText("Student K's viva is reset. They have been emailed and can take it again until 25 Nov, 23:59.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Reset Student K's viva" })).not.toBeInTheDocument();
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
    expect(await screen.findByText("Student K's viva can go on, with the time it had left. Their clock is running again, and they are not emailed, so let them know.")).toBeInTheDocument();
  });
});
