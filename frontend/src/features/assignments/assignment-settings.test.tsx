import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AssignmentSettingsView } from "@/features/assignments/assignment-settings";
import type { AssignmentDetail, TimingEstimate } from "@/lib/api/types";
import { assignmentSettings } from "@/test/assignment-settings";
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

function backend({
  assignment = A2,
  patch,
  remove,
}: {
  /** What GET answers. A function is asked every time, so a test can change what the server holds. */
  assignment?: AssignmentDetail | (() => AssignmentDetail | null);
  patch?: Handler;
  remove?: Handler;
}) {
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input).replace(/^\/api\/v1/, "");
    const method = init?.method ?? "GET";
    if (method === "GET" && url === "/assignments/a2") {
      const now = typeof assignment === "function" ? assignment() : assignment;
      return now ? jsonResponse(now) : jsonResponse({ error: { code: "not_found", message: "Not found." } }, { status: 404 });
    }
    if (method === "DELETE" && url === "/assignments/a2" && remove) return remove(init);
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

  it("says why the timing is still locked once every started viva was deleted", async () => {
    backend({ assignment: { ...LOCKED, vivas_started: 0 } });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);

    expect(
      await screen.findByText(
        /Vivas were started and their data has since been deleted, but the timing stays as it was\. The viva window can still be extended\./,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/0 students/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Thinking time")).toHaveAttribute("readonly");
  });
});

describe("Delete assignment", () => {
  const deletes = () => fetchMock.mock.calls.filter(([, init]) => init?.method === "DELETE");
  const reads = () => fetchMock.mock.calls.filter(([url, init]) => url === "/api/v1/assignments/a2" && (init?.method ?? "GET") === "GET");

  async function openDialog(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole("button", { name: "Delete assignment" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete Assignment 2?" });
    return { dialog, confirm: within(dialog).getByRole("button", { name: "Delete assignment" }) };
  }

  it("asks a co-owner first, and deletes nothing when cancelled", async () => {
    backend({ assignment: { ...A2, my_role: "co_owner" } });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    const { dialog, confirm } = await openDialog(user);
    expect(dialog).toHaveAccessibleDescription(
      "This deletes the assignment with its teams, repositories, questions and unstarted vivas. The students stay in the course. It cannot be undone.",
    );
    expect(within(dialog).queryByRole("textbox")).not.toBeInTheDocument();
    expect(confirm).toBeEnabled();
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete assignment" })).toHaveFocus();
    expect(deletes()).toHaveLength(0);
  });

  it("deletes it once, goes to the course without it, and drops it from the cache", async () => {
    let answer: (response: Response) => void = () => {};
    backend({ remove: () => new Promise<Response>((resolve) => (answer = resolve)) });
    const { queryClient, unmount } = renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();
    queryClient.setQueryData(["courses", "c1"], { id: "c1", assignments: [{ id: "a1" }, { id: "a2" }] });
    queryClient.setQueryData(["courses", "c1", "people"], { students: [] });
    queryClient.setQueryData(["teams", "t1"], { id: "t1" });

    const { confirm } = await openDialog(user);
    await user.dblClick(confirm);
    const readsBefore = reads().length;
    await act(async () => answer(new Response(null, { status: 204 })));

    expect(await screen.findByText("Assignment 2 is deleted. Opening the course…")).toBeInTheDocument();
    expect(deletes()).toHaveLength(1);
    expect(router.replace).toHaveBeenCalledExactlyOnceWith("/courses/c1");
    expect(queryClient.getQueryData(["courses", "c1"])).toEqual({ id: "c1", assignments: [{ id: "a1" }] });
    expect(queryClient.getQueryState(["courses", "c1"])?.isInvalidated).toBe(true);
    expect(reads()).toHaveLength(readsBefore);

    unmount(); // The course opens.
    for (const key of [["assignments", "a2"], ["teams", "t1"], ["courses", "c1", "people"]]) {
      expect(queryClient.getQueryData(key)).toBeUndefined();
    }
    expect(queryClient.getQueryData(["courses", "c1"])).toBeDefined();
  });

  it("does not show the assignment as not found when a reload finds it gone before the delete answers", async () => {
    let held: AssignmentDetail | null = A2;
    let answer: (response: Response) => void = () => {};
    backend({ assignment: () => held, remove: () => new Promise<Response>((resolve) => (answer = resolve)) });
    const { queryClient } = renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    const { dialog, confirm } = await openDialog(user);
    await user.click(confirm);
    held = null;
    await act(() => queryClient.refetchQueries({ queryKey: ["assignments", "a2"], exact: true }));
    expect(queryClient.getQueryState(["assignments", "a2"])?.status).toBe("error");
    await act(() => new Promise((resolve) => setTimeout(resolve, 20))); // The page hears of it a moment later.
    expect(dialog).toBeInTheDocument();
    await act(async () => answer(new Response(null, { status: 204 })));

    expect(await screen.findByText("Assignment 2 is deleted. Opening the course…")).toBeInTheDocument();
  });

  it("shows the server's reason when it is refused, with the timing locked by now", async () => {
    const refused = "This assignment cannot be deleted because a student has already started a viva in it.";
    let held = A2;
    backend({
      assignment: () => held,
      remove: () => {
        held = LOCKED;
        return jsonResponse({ error: { code: "conflict", message: refused } }, { status: 409 });
      },
    });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    const { dialog, confirm } = await openDialog(user);
    await user.click(confirm);

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(refused);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByText("Timing is locked.")).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("says when VivaCode could not be reached, and can be tried again", async () => {
    let online = false;
    backend({
      remove: () => {
        if (!online) throw new TypeError("Failed to fetch");
        return new Response(null, { status: 204 });
      },
    });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);
    const user = userEvent.setup();

    const { dialog, confirm } = await openDialog(user);
    await user.click(confirm);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Could not reach VivaCode.");
    expect(router.replace).not.toHaveBeenCalled();

    online = true;
    await user.click(confirm);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/courses/c1"));
  });
});

describe("A lecturer who is a tutor in this course", () => {
  it("sees why there is nothing to change", async () => {
    backend({ assignment: { ...A2, my_role: "tutor" } });
    renderWithProviders(<AssignmentSettingsView assignmentId="a2" />);

    expect(await screen.findByRole("heading", { name: "Assignment settings are for the course's lecturers" })).toBeInTheDocument();
    expect(within(screen.getByRole("link", { name: "Back to the assignment" })).getByText("Back to the assignment")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete assignment" })).not.toBeInTheDocument();
  });
});
