import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AssignmentSettingsView } from "@/features/assignments/assignment-settings";
import type { AssignmentDetail, TimingEstimate } from "@/lib/api/types";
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

const A2: AssignmentDetail = {
  id: "a2",
  title: "Assignment 2",
  deadline: "2026-11-10T16:59:00Z", // 10 Nov, 23:59 in Vietnam
  viva_opens_at: "2026-11-12T01:00:00Z", // 12 Nov, 08:00
  viva_closes_at: "2026-11-21T16:59:00Z", // 21 Nov, 23:59
  vivas_opened_at: null,
  course: { id: "c1", code: "ISYS2101", name: "Software Engineering Project" },
  my_role: "owner",
  progress: {
    repos_imported: { done: 0, total: 0 },
    questions_approved: { done: 0, total: 0 },
    vivas_done: { done: 0, total: 0 },
    vivas_reviewed: { done: 0, total: 0 },
  },
  teams: [],
  students: [],
  generate_job: null,
  settings: assignmentSettings({ exclude_patterns: ["node_modules/", "build/"] }),
  settings_locked_at: null,
  vivas_started: 0,
};

const LOCKED: AssignmentDetail = { ...A2, settings_locked_at: "2026-11-12T02:00:00Z", vivas_started: 9 };

/**
 * The estimate this fake server gives for given timings, with the backend's
 * formulas (design section 6), so a change shows.
 */
function estimateFor(params: URLSearchParams): TimingEstimate {
  const n = (key: string) => Number(params.get(key));
  const turn = 10 + n("thinking_seconds") + n("answer_seconds") + 5;
  const followUps = Math.min(n("follow_ups_per_viva"), 8 * n("follow_ups_per_question"));
  const longest = (8 + followUps) * turn;
  return {
    standard_minutes: Math.round((longest * 5) / 8 / 60),
    longest_minutes: Math.ceil(longest / 60),
    slot_minutes: Math.ceil(longest / 300) * 5,
    grace_minutes: Math.ceil((longest + 15 * 60) / 300) * 5,
    suggested_cap: 4,
    turn_seconds: turn,
    follow_ups: followUps,
  };
}

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

function backend({ assignment = A2, patch }: { assignment?: AssignmentDetail; patch?: Handler }) {
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input).replace(/^\/api\/v1/, "");
    const method = init?.method ?? "GET";
    if (method === "GET" && url === "/assignments/a2") return jsonResponse(assignment);
    if (method === "GET" && url.startsWith("/assignments/a2/timing-estimate?")) {
      return jsonResponse(estimateFor(new URLSearchParams(url.split("?")[1])));
    }
    if (method === "PATCH" && url === "/assignments/a2" && patch) return patch(init);
    if (method === "GET" && url.startsWith("/courses")) return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
    throw new Error(`Unexpected request ${method} ${url}`);
  });
}

const patches = () => fetchMock.mock.calls.filter(([, init]) => init?.method === "PATCH");
const patchBody = () => JSON.parse(patches()[0]![1]!.body as string) as unknown;

async function setNumber(user: ReturnType<typeof userEvent.setup>, label: string, value: string) {
  const input = screen.getByLabelText(label);
  await user.clear(input);
  if (value) await user.type(input, value);
}

describe("AssignmentSettingsView", () => {
  it("starts from the assignment's values, in Vietnam time, with the live estimate", async () => {
    backend({});
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);

    expect(await screen.findByLabelText("Title")).toHaveValue("Assignment 2");
    expect(screen.getByLabelText("Deadline")).toHaveValue("2026-11-10T23:59");
    expect(screen.getByLabelText("Viva opens")).toHaveValue("2026-11-12T08:00");
    expect(screen.getByLabelText("Viva closes")).toHaveValue("2026-11-21T23:59");
    expect(screen.getByLabelText("Thinking time")).toHaveValue(10);
    expect(screen.getByLabelText("Answer limit")).toHaveValue(90);
    expect(screen.getByLabelText("Why")).toHaveValue(3);
    expect(screen.getByLabelText("Vivas at the same time")).toHaveValue(4);
    expect(screen.getByLabelText("Skipped for every team")).toHaveValue("node_modules/\nbuild/");

    const estimate = screen.getByRole("complementary", { name: "Live estimate" });
    await waitFor(() => expect(estimate).toHaveTextContent("Longest viva27min"));
    expect(estimate).toHaveTextContent("Standard viva17min");
    expect(estimate).toHaveTextContent("Slot length30min");
    expect(estimate).toHaveTextContent("Grace period45min");
    expect(estimate).toHaveTextContent("Suggested cap4vivas");
    expect(estimate).toHaveTextContent("Longest: 8 questions and 6 follow-ups, about 115 s each.");
    expect(screen.getByText("Suggested: 4, from the AI provider limits. Others wait in a short queue.")).toBeInTheDocument();
  });

  it("updates the estimate as the timings change", async () => {
    backend({});
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    const estimate = await screen.findByRole("complementary", { name: "Live estimate" });
    await waitFor(() => expect(estimate).toHaveTextContent("Longest viva27min"));
    await setNumber(user, "Answer limit", "120");
    await waitFor(() => expect(estimate).toHaveTextContent("Longest viva34min"));
    expect(estimate).toHaveTextContent("Slot length35min");
    expect(estimate).toHaveTextContent("Grace period50min");

    await setNumber(user, "Answer limit", "200");
    await waitFor(() => expect(estimate).toHaveTextContent("Shown once every timing is in range."));
  });

  it("counts the follow-ups the server says, which the per-question limit can lower", async () => {
    backend({});
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    const estimate = await screen.findByRole("complementary", { name: "Live estimate" });
    await waitFor(() => expect(estimate).toHaveTextContent("Longest: 8 questions and 6 follow-ups"));
    await setNumber(user, "Follow-ups per question", "0");

    // Six follow-ups per viva are allowed, but none per question: 8 turns of 115 s.
    await waitFor(() => expect(estimate).toHaveTextContent("Longest: 8 questions and 0 follow-ups, about 115 s each."));
    expect(estimate).toHaveTextContent("Longest viva16min");
    expect(estimate).toHaveTextContent("Slot length20min");
  });

  it("saves every field, with times sent as UTC", async () => {
    backend({ patch: () => jsonResponse(A2) });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    await screen.findByLabelText("Title");
    fireEvent.input(screen.getByLabelText("Viva closes"), { target: { value: "2026-11-23T23:59" } });
    await setNumber(user, "Thinking time", "15");
    await setNumber(user, "Why", "2");
    await setNumber(user, "Explain", "3");
    await user.type(screen.getByLabelText("Skipped for every team"), "\n  dist/  \n\nbuild/");
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    expect(patchBody()).toEqual({
      title: "Assignment 2",
      deadline: "2026-11-10T16:59:00.000Z",
      viva_opens_at: "2026-11-12T01:00:00.000Z",
      viva_closes_at: "2026-11-23T16:59:00.000Z",
      settings: {
        thinking_seconds: 15,
        answer_seconds: 90,
        follow_ups_per_question: 2,
        follow_ups_per_viva: 6,
        question_mix: { explain: 3, why: 2, what_if: 2, trace: 1 },
        concurrency_cap: 4,
        exclude_patterns: ["node_modules/", "build/", "dist/"],
      },
    });
  });

  it("checks the ranges, the window and the mix before calling the server", async () => {
    backend({});
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    await screen.findByLabelText("Title");
    await setNumber(user, "Thinking time", "40");
    await setNumber(user, "Vivas at the same time", "");
    fireEvent.input(screen.getByLabelText("Viva closes"), { target: { value: "2026-11-11T08:00" } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Enter a whole number from 0 to 30.")).toBeInTheDocument();
    expect(screen.getByText("Enter a whole number from 1 to 20.")).toBeInTheDocument();
    expect(screen.getByText("The viva window must close after it opens.")).toBeInTheDocument();

    await setNumber(user, "Thinking time", "10");
    await setNumber(user, "Vivas at the same time", "4");
    fireEvent.input(screen.getByLabelText("Viva closes"), { target: { value: "2026-11-21T23:59" } });
    await setNumber(user, "Trace the output", "0");
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The mix must add up to 8 questions; it adds up to 7 now.");
    expect(screen.getByLabelText("Explain")).toHaveFocus();
    expect(patches()).toHaveLength(0);
  });

  it("puts the server's field errors on the fields", async () => {
    backend({
      patch: () =>
        jsonResponse(
          { error: { code: "validation_error", message: "x", fields: { "settings.answer_seconds": "Too long for this course." } } },
          { status: 422 },
        ),
    });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    await screen.findByLabelText("Title");
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Too long for this course.")).toBeInTheDocument();
    expect(screen.getByLabelText("Answer limit")).toHaveFocus();
  });
});

describe("The server's checks", () => {
  const rejecting = (fields: Record<string, string>) =>
    backend({
      patch: () => jsonResponse({ error: { code: "validation_error", message: "Invalid request.", fields } }, { status: 422 }),
    });

  it("shows a mix that does not add up to 8 under the mix", async () => {
    rejecting({ "settings.question_mix": "The question mix must add up to 8; it adds up to 9." });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    await screen.findByLabelText("Title");
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The question mix must add up to 8; it adds up to 9.");
    expect(screen.getByLabelText("Explain")).toHaveFocus();
  });

  it("puts a count's range error on that count", async () => {
    rejecting({ "settings.question_mix.trace": "Must be between 0 and 8." });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    await screen.findByLabelText("Title");
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Must be between 0 and 8.")).toBeInTheDocument();
    expect(screen.getByLabelText("Trace the output")).toHaveFocus();
  });

  it("shows the message for a setting this page does not edit", async () => {
    rejecting({
      "settings.slots.slot_minutes": "Must be at least 40 minutes, the longest viva with these timings.",
    });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    await screen.findByLabelText("Title");
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(
      await screen.findByText("Must be at least 40 minutes, the longest viva with these timings."),
    ).toBeInTheDocument();
  });
});

describe("Once a viva has started", () => {
  it("locks the timings and the opening time, and sends only what can change", async () => {
    backend({ assignment: LOCKED, patch: () => jsonResponse(LOCKED) });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    expect(await screen.findByText(/9 students have started a viva, so everyone keeps the same rules\./)).toBeInTheDocument();
    for (const label of ["Thinking time", "Answer limit", "Follow-ups per question", "Follow-ups per viva", "Explain", "Viva opens"]) {
      expect(screen.getByLabelText(label)).toHaveAttribute("readonly");
    }
    expect(screen.getByText("Locked once a viva has started.")).toBeInTheDocument();
    expect(screen.getByLabelText("Viva closes")).not.toHaveAttribute("readonly");

    await setNumber(user, "Vivas at the same time", "6");
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    expect(patchBody()).toEqual({
      title: "Assignment 2",
      deadline: "2026-11-10T16:59:00.000Z",
      viva_opens_at: "2026-11-12T01:00:00Z",
      viva_closes_at: "2026-11-21T16:59:00.000Z",
      settings: { concurrency_cap: 6, exclude_patterns: ["node_modules/", "build/"] },
    });
  });

  it("lets the window be extended but not shortened", async () => {
    backend({ assignment: LOCKED });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    await screen.findByLabelText("Title");
    fireEvent.input(screen.getByLabelText("Viva closes"), { target: { value: "2026-11-20T23:59" } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(
      await screen.findByText("A viva has started, so the window can only be extended: choose 21 Nov, 23:59 or later."),
    ).toBeInTheDocument();
    expect(patches()).toHaveLength(0);
  });
});

describe("A lecturer who is a tutor in this course", () => {
  it("sees why there is nothing to change", async () => {
    backend({ assignment: { ...A2, my_role: "tutor" } });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);

    expect(await screen.findByRole("heading", { name: "Assignment settings are for the course's lecturers" })).toBeInTheDocument();
    expect(within(screen.getByRole("link", { name: "Back to the assignment" })).getByText("Back to the assignment")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
  });
});
