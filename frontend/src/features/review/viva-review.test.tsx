import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VivaReviewView } from "@/features/review/viva-review";
import type { ReviewQuestion, VivaReview } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

vi.mock("@/lib/code/highlight-action", () => ({ highlightCode: () => new Promise(() => {}) }));

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const CODE = { path: "src/main/java/shop/Cart.java", first_line: 40, text: Array.from({ length: 12 }, (_, i) => `line ${40 + i}`).join("\n") };

const Q3: ReviewQuestion = {
  index: 1,
  type: "why",
  text: "Why do you cap the discount at the subtotal before you subtract it?",
  file_path: "src/main/java/shop/Cart.java",
  start_line: 46,
  end_line: 50,
  code: CODE,
  turns: [
    {
      id: "turn-1",
      kind: "answer",
      question: null,
      offset_seconds: 185,
      audio_seconds: 24,
      audio_url: "/api/v1/turns/turn-1/audio",
      transcript: "Um, so the discount can't be bigger than the subtotal, because then the total would be wrong.",
      not_accurate: false,
    },
    {
      id: "turn-2",
      kind: "follow_up",
      question: "What exactly would go wrong?",
      offset_seconds: 242,
      audio_seconds: 41,
      audio_url: "/api/v1/turns/turn-2/audio",
      transcript: "The total would be minus twenty thousand. We actually had that in sprint two.",
      not_accurate: false,
    },
  ],
  scores: [
    { criterion: "understanding", score: 3, ai_score: 3, level_text: "Correct and complete.", confidence: "high", quote: "The total would be minus twenty thousand", overridden: null },
    { criterion: "reasoning", score: 2, ai_score: 2, level_text: "Gives a reason.", confidence: "low", quote: "because then the total would be wrong", overridden: null },
    { criterion: "ownership", score: 3, ai_score: 3, level_text: "Names specific choices, bugs or history.", confidence: "high", quote: "We actually had that in sprint two", overridden: null },
  ],
};

const Q2: ReviewQuestion = {
  ...Q3,
  index: 2,
  type: "explain",
  text: "Explain what sumOfLines() returns.",
  turns: [{ ...Q3.turns[0]!, id: "turn-3", offset_seconds: 300, transcript: "It adds up every line." }],
};

const REVIEW: VivaReview = {
  id: "v-a",
  student: { id: "sA", name: "Student A" },
  team: "Team 2",
  assignment: { id: "a2", title: "Assignment 2" },
  course: { id: "c1", code: "ISYS2101" },
  status: "submitted",
  mode: "voice",
  started_at: "2026-11-14T07:05:00Z",
  duration_seconds: 872,
  averages: { understanding: 2.4, reasoning: 1.9, ownership: 2.6 },
  questions: [Q3, Q2],
  flags: [
    { id: "f1", kind: "info", title: "Left fullscreen", description: "For 3 seconds.", question: 1, at_seconds: 252 },
    { id: "f2", kind: "review", title: "Long pause", description: "12 seconds before answering.", question: 2, at_seconds: 300 },
  ],
  attempts: [
    { id: "v-a", number: 2, started_at: "2026-11-14T07:05:00Z", reset: null },
    { id: "v-a-1", number: 1, started_at: "2026-11-13T07:05:00Z", reset: { type: "technical", note: "Microphone stopped at question 4.", by: "Lecturer 1" } },
  ],
  decision: null,
  version: 7,
  paused: null,
  can_reset: true,
  can_continue: false,
  position: { index: 7, total: 24, previous_id: "v-prev", next_id: "v-next" },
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
const body = (key: string) => JSON.parse(String(calls(key)[0]![1]?.body));
const OK = () => new Response(null, { status: 204 });

describe("VivaReviewView", () => {
  it("shows the student, summary, attempts, timeline and the desk for the first question", async () => {
    backend({ "GET /vivas/v-a/review": () => jsonResponse(REVIEW) });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);

    expect(await screen.findByRole("heading", { level: 1, name: "Student A" })).toBeInTheDocument();
    expect(screen.getByText("Not decided yet")).toBeInTheDocument();
    expect(screen.getByText("Team 2 · 14 Nov 2026, 14:05 (Vietnam time) · 14 min 32 s · Voice")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Next viva →" })).toHaveAttribute("href", "/vivas/v-next/review");
    expect(screen.getByText("7 of 24")).toBeInTheDocument();

    const summary = screen.getByLabelText("Viva summary");
    expect(summary).toHaveTextContent("Understanding2.4/ 3");
    expect(summary).toHaveTextContent("Flags in this viva2◆ 1 review · ○ 1 infoOn Questions 1 and 2");

    const attempts = screen.getByRole("navigation", { name: "Attempts" });
    expect(within(attempts).getByRole("link", { name: "Attempt 2 · 14 Nov 2026" })).toHaveAttribute("aria-current", "page");
    expect(within(attempts).getByRole("link", { name: "Attempt 1 · 13 Nov 2026 · reset: Technical problem" })).toHaveAttribute(
      "href",
      "/vivas/v-a-1/review",
    );
    expect(screen.getByText('Reset by Lecturer 1: "Microphone stopped at question 4." The new attempt uses new questions.')).toBeInTheDocument();

    expect(screen.getByText("Question 1 · Why")).toBeInTheDocument();
    const transcript = screen.getByRole("region", { name: "Transcript" });
    expect(within(transcript).getByRole("button", { name: "Play answer audio, 24 seconds" })).toBeInTheDocument();
    expect(transcript).toHaveTextContent("○ Info flag here: Left fullscreen at 04:12.");
    // Evidence is marked while the scores are on the desk.
    expect(within(transcript).getByText("because then the total would be wrong").tagName).toBe("MARK");
    expect(screen.getByRole("region", { name: "Code" })).toHaveTextContent("Asked about: lines 46 to 50");
    const scores = screen.getByRole("region", { name: "AI scores" });
    expect(scores).toHaveTextContent("Reasoning2 / 3");
    expect(scores).toHaveTextContent("Low confidence, check first.");
  });

  it("opens another question from the timeline, and swaps a column for the flags", async () => {
    const user = userEvent.setup();
    backend({ "GET /vivas/v-a/review": () => jsonResponse(REVIEW) });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);

    await user.click(await screen.findByRole("button", { name: /^Question 2, not opened yet/ }));
    expect(screen.getByText("Explain what sumOfLines() returns.")).toBeInTheDocument();

    const shelf = screen.getByRole("group", { name: "Shelf" });
    expect(within(shelf).getByRole("button", { name: /Flags/ })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Put Code back on the shelf" }));
    await user.click(within(shelf).getByRole("button", { name: /Flags/ }));
    const flags = screen.getByRole("region", { name: "Flags" });
    expect(flags).toHaveTextContent("1 flag on Question 2");
    expect(flags).toHaveTextContent("Long pause");
    await user.click(within(flags).getByRole("button", { name: "Show all flags (1 more)" }));
    await user.click(within(flags).getByRole("button", { name: "Go to Question 1" }));
    expect(screen.getByText("Question 1 · Why")).toBeInTheDocument();
  });

  it("keeps the desk for every viva when asked", async () => {
    const user = userEvent.setup();
    backend({ "GET /vivas/v-a/review": () => jsonResponse(REVIEW) });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);
    await user.click(await screen.findByRole("checkbox", { name: "Use this desk for every viva" }));
    await user.click(screen.getByRole("button", { name: "Move Code left" }));
    expect(JSON.parse(window.localStorage.getItem("vivacode:review-desk")!)).toEqual(["code", "transcript", "scores"]);
  });

  it("overrides a score only with a note", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v-a/review": () => jsonResponse(REVIEW),
      "POST /vivas/v-a/scores": OK,
      "GET /assignments/a2": () => jsonResponse({}),
    });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);
    const scores = await screen.findByRole("region", { name: "AI scores" });
    await user.click(within(scores).getAllByRole("button", { name: "Override" })[1]!);

    const form = within(scores).getByRole("form", { name: "Override the Reasoning score" });
    await user.selectOptions(within(form).getByRole("combobox", { name: "Score" }), "3 of 3");
    await user.click(within(form).getByRole("button", { name: "Save score" }));
    expect(within(form).getByText("Write why you are changing the score.")).toBeInTheDocument();
    await user.type(within(form).getByRole("textbox", { name: /Why/ }), "The follow-up shows the reason clearly.");
    await user.click(within(form).getByRole("button", { name: "Save score" }));

    await waitFor(() => expect(calls("POST /vivas/v-a/scores")).toHaveLength(1));
    expect(body("POST /vivas/v-a/scores")).toEqual({
      question: 1,
      criterion: "reasoning",
      score: 3,
      note: "The follow-up shows the reason clearly.",
    });
    expect(await screen.findByText("The Reasoning score is changed. The AI's score stays in the audit log.")).toBeInTheDocument();
  });

  it("marks a transcript not accurate", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v-a/review": () => jsonResponse(REVIEW),
      "PATCH /turns/turn-2": OK,
      "GET /assignments/a2": () => jsonResponse({}),
    });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);
    const transcript = await screen.findByRole("region", { name: "Transcript" });
    await user.click(within(transcript).getAllByRole("checkbox", { name: "Mark transcript not accurate" })[1]!);
    await waitFor(() => expect(calls("PATCH /turns/turn-2")).toHaveLength(1));
    expect(body("PATCH /turns/turn-2")).toEqual({ not_accurate: true });
  });

  it("saves the decision with the version it was based on, and explains a conflict", async () => {
    const user = userEvent.setup();
    let conflict = false;
    backend({
      "GET /vivas/v-a/review": () => jsonResponse(REVIEW),
      "POST /vivas/v-a/decision": () =>
        conflict
          ? jsonResponse({ error: { code: "conflict", message: "Outdated." } }, { status: 409 })
          : new Response(null, { status: 204 }),
      "GET /assignments/a2": () => jsonResponse({}),
    });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);
    const form = await screen.findByRole("form", { name: "Decision" });
    const save = within(form).getByRole("button", { name: "Save decision" });
    expect(save).toBeDisabled();
    await user.click(within(form).getByRole("radio", { name: "Needs follow-up (meet in person)" }));
    await user.type(within(form).getByRole("textbox", { name: "Note, optional" }), "Meet to talk about Question 2.");
    expect(within(form).getByRole("status")).toHaveTextContent("Not saved");
    await user.click(save);
    await waitFor(() => expect(calls("POST /vivas/v-a/decision")).toHaveLength(1));
    expect(body("POST /vivas/v-a/decision")).toEqual({ decision: "needs_follow_up", note: "Meet to talk about Question 2.", version: 7 });

    conflict = true;
    await user.click(within(form).getByRole("radio", { name: "Concern" }));
    await user.click(save);
    expect(await within(form).findByText(/Someone else saved a decision/)).toBeInTheDocument();
  });

  it("says when the viva is not found", async () => {
    backend({ "GET /vivas/nope/review": () => jsonResponse({ error: { code: "not_found", message: "Not found." } }, { status: 404 }) });
    renderWithProviders(<VivaReviewView vivaId="nope" />);
    expect(await screen.findByRole("heading", { name: "This viva was not found" })).toBeInTheDocument();
  });
});
