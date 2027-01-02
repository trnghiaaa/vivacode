import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VivaReviewView } from "@/features/review/viva-review";
import type { ReviewFlag, ReviewQuestion, ReviewScore, VivaReview } from "@/lib/api/types";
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
    { id: "s1", criterion: "understanding", score: 3, ai_score: 3, level_text: "Correct and complete.", confidence: "high", quote: "The total would be minus twenty thousand", overridden: null },
    { id: "s2", criterion: "reasoning", score: 2, ai_score: 2, level_text: "Gives a reason.", confidence: "low", quote: "because then the total would be wrong", overridden: null },
    { id: "s3", criterion: "ownership", score: 3, ai_score: 3, level_text: "Names specific choices, bugs or history.", confidence: "high", quote: "We actually had that in sprint two", overridden: null },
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
    { id: "f1", kind: "info", title: "Left fullscreen", description: "For 3 seconds.", question: 1, at_seconds: 252, not_useful: false },
    { id: "f2", kind: "review", title: "Long pause", description: "12 seconds before answering.", question: 2, at_seconds: 300, not_useful: false },
  ],
  attempts: [
    { id: "v-a", number: 2, started_at: "2026-11-14T07:05:00Z", reset: null },
    { id: "v-a-1", number: 1, started_at: "2026-11-13T07:05:00Z", reset: { type: "technical", note: "Microphone stopped at question 4.", by: "Lecturer 1" } },
  ],
  decision: null,
  version: 7,
  appeal: null,
  paused: null,
  technical_problems: [],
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
  it("lists every technical problem the student reported, apart from the flags", async () => {
    const technical_problems = [
      { question: 4, at_seconds: 751, seconds_left: 85, paused_seconds: 1500 },
      { question: 6, at_seconds: 2400, seconds_left: null, paused_seconds: null },
    ];
    backend({ "GET /vivas/v-a/review": () => jsonResponse({ ...REVIEW, technical_problems }) });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);

    const reports = await screen.findByRole("region", { name: "Technical problem reported" });
    expect(within(reports).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Question 4, 12:31 into the viva · 85 s left to answer · paused for 25 min 0 s",
      "Question 6, 40:00 into the viva · between two questions",
    ]);
    expect(reports).toHaveTextContent("it is not a flag and does not count against the student");
    // The count is still the viva's own two flags.
    expect(screen.getByLabelText("Viva summary")).toHaveTextContent("Flags in this viva2");
  });

  it("shows no technical problems when none was reported", async () => {
    backend({ "GET /vivas/v-a/review": () => jsonResponse(REVIEW) });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);
    await screen.findByRole("heading", { level: 1, name: "Student A" });
    expect(screen.queryByText("Technical problem reported")).not.toBeInTheDocument();
  });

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
    // A description list's groups may hold only dt and dd (axe: definition-list).
    expect(summary.querySelectorAll(":scope > div > :not(dt):not(dd)")).toHaveLength(0);

    const attempts = screen.getByRole("navigation", { name: "Attempts" });
    expect(within(attempts).getByRole("link", { name: "Attempt 2 · 14 Nov 2026" })).toHaveAttribute("aria-current", "page");
    expect(within(attempts).getByRole("link", { name: "Attempt 1 · 13 Nov 2026 · reset: Technical problem" })).toHaveAttribute(
      "href",
      "/vivas/v-a-1/review",
    );
    // This attempt was not reset, so it has no reset note of its own.
    expect(screen.queryByText(/^Reset by/)).not.toBeInTheDocument();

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
    await user.click(screen.getByRole("button", { name: "Remove Code from the desk" }));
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
      based_on_id: "s2",
    });
    expect(await screen.findByText("The Reasoning score is changed. The AI's score stays in the audit log.")).toBeInTheDocument();
  });

  it("shows a colleague's newer score on a conflict, keeps the note, and saves over it when asked again", async () => {
    const user = userEvent.setup();
    const [understanding, reasoning, ownership] = Q3.scores as [ReviewScore, ReviewScore, ReviewScore];
    const theirs: ReviewScore = {
      ...reasoning,
      id: "s2-tutor",
      score: 3,
      overridden: { by: "Tutor Lan", note: "Explained it in the follow-up.", at: "2026-11-15T02:00:00Z" },
    };
    let changed = false;
    backend({
      "GET /vivas/v-a/review": () =>
        jsonResponse(changed ? { ...REVIEW, questions: [{ ...Q3, scores: [understanding, theirs, ownership] }, Q2] } : REVIEW),
      "POST /vivas/v-a/scores": () => {
        if (changed) return OK();
        changed = true;
        return jsonResponse({ error: { code: "conflict", message: "Someone else changed this score." } }, { status: 409 });
      },
      "GET /assignments/a2": () => jsonResponse({}),
    });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);
    const scores = await screen.findByRole("region", { name: "AI scores" });
    await user.click(within(scores).getAllByRole("button", { name: "Override" })[1]!);
    const form = within(scores).getByRole("form", { name: "Override the Reasoning score" });
    await user.type(within(form).getByRole("textbox", { name: /Why/ }), "Only restates the code.");
    await user.click(within(form).getByRole("button", { name: "Save score" }));

    expect(await screen.findByText("Someone else changed this score.")).toBeInTheDocument();
    expect(form).toHaveTextContent('Now 3 of 3, changed by Tutor Lan: "Explained it in the follow-up."');
    expect(within(form).getByRole("textbox", { name: /Why/ })).toHaveValue("Only restates the code.");

    await user.click(within(form).getByRole("button", { name: "Save score" }));
    await waitFor(() => expect(calls("POST /vivas/v-a/scores")).toHaveLength(2));
    const sent = calls("POST /vivas/v-a/scores").map(([, init]) => JSON.parse(String(init?.body)).based_on_id);
    expect(sent).toEqual(["s2", "s2-tutor"]);
  });

  describe("a question the AI didn't score", () => {
    const LISTEN = "Not scored: the answer could not be turned into text. Listen to the recording.";
    const unscored = Q3.scores.map((s): ReviewScore => ({ ...s, score: 0, ai_score: 0, level_text: LISTEN, confidence: null, quote: null }));
    const WAITING: VivaReview = { ...REVIEW, questions: [{ ...Q3, scores: unscored }, Q2] };

    it("shows no score and no quote warning, and leaves the question out of the averages note", async () => {
      backend({ "GET /vivas/v-a/review": () => jsonResponse(WAITING) });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      const scores = await screen.findByRole("region", { name: "AI scores" });
      expect(scores).toHaveTextContent(`Understanding– / 3Give a score${LISTEN}`);
      expect(scores).not.toHaveTextContent("0 / 3");
      expect(scores).not.toHaveTextContent("No quote from the transcript");
      expect(within(scores).queryByRole("button", { name: "Override" })).not.toBeInTheDocument();
      expect(
        screen.getByText(/^Averages of 1 question, each scored 0 to 3\. Scores still missing on 1 question are left out\./),
      ).toBeInTheDocument();
    });

    it("says so when no question has a score", async () => {
      backend({ "GET /vivas/v-a/review": () => jsonResponse({ ...WAITING, averages: null, questions: [{ ...Q3, scores: unscored }] }) });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      expect(await screen.findByText(/^No averages yet\. Scores still missing on 1 question are left out\./)).toBeInTheDocument();
    });

    it("asks for a score instead of starting at 0, then shows who gave it", async () => {
      const user = userEvent.setup();
      const [understanding, reasoning, ownership] = unscored as [ReviewScore, ReviewScore, ReviewScore];
      const given: ReviewScore = {
        ...reasoning,
        id: "s2-human",
        score: 2,
        level_text: "Gives a reason.",
        overridden: { by: "Lecturer 1", note: "Heard it in the recording.", at: "2026-11-15T02:00:00Z" },
      };
      let saved = false;
      backend({
        "GET /vivas/v-a/review": () =>
          jsonResponse(saved ? { ...WAITING, questions: [{ ...Q3, scores: [understanding, given, ownership] }, Q2] } : WAITING),
        "POST /vivas/v-a/scores": () => {
          saved = true;
          return OK();
        },
        "GET /assignments/a2": () => jsonResponse({}),
      });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      const scores = await screen.findByRole("region", { name: "AI scores" });
      await user.click(within(scores).getAllByRole("button", { name: "Give a score" })[1]!);

      const form = within(scores).getByRole("form", { name: "Score Reasoning" });
      expect(form).toHaveTextContent("Reasoning: the AI gave no score");
      const select = within(form).getByRole("combobox", { name: "Score" });
      expect(select).toHaveDisplayValue("Choose a score");
      await user.type(within(form).getByRole("textbox", { name: /Why/ }), "Heard it in the recording.");
      await user.click(within(form).getByRole("button", { name: "Save score" }));
      expect(select).toHaveAccessibleDescription("Choose a score.");
      expect(select).toBeInvalid();
      expect(select).toHaveFocus();
      expect(calls("POST /vivas/v-a/scores")).toHaveLength(0);

      await user.selectOptions(select, "2 of 3");
      await user.click(within(form).getByRole("button", { name: "Save score" }));
      await waitFor(() => expect(calls("POST /vivas/v-a/scores")).toHaveLength(1));
      expect(body("POST /vivas/v-a/scores")).toEqual({
        question: 1,
        criterion: "reasoning",
        score: 2,
        note: "Heard it in the recording.",
        based_on_id: "s2",
      });
      expect(await screen.findByText("The Reasoning score is saved.")).toBeInTheDocument();
      expect(await within(scores).findByText('Scored by Lecturer 1: "Heard it in the recording."')).toBeInTheDocument();
      expect(scores).toHaveTextContent("Reasoning2 / 3OverrideGives a reason.");
    });
  });

  it("closes the override form when another question is opened", async () => {
    const user = userEvent.setup();
    backend({ "GET /vivas/v-a/review": () => jsonResponse(REVIEW) });
    renderWithProviders(<VivaReviewView vivaId="v-a" />);
    const scores = await screen.findByRole("region", { name: "AI scores" });
    await user.click(within(scores).getAllByRole("button", { name: "Override" })[1]!);
    await user.click(screen.getByRole("button", { name: /^Question 2, not opened yet/ }));
    expect(screen.queryByRole("form", { name: "Override the Reasoning score" })).not.toBeInTheDocument();
  });

  it("keeps a reset attempt read-only", async () => {
    const old: VivaReview = {
      ...REVIEW,
      id: "v-a-1",
      status: "cancelled",
      questions: [{ ...Q3, turns: [{ ...Q3.turns[0]!, not_accurate: true }] }],
    };
    backend({ "GET /vivas/v-a-1/review": () => jsonResponse(old) });
    renderWithProviders(<VivaReviewView vivaId="v-a-1" />);

    const mark = await screen.findByRole("checkbox", { name: "Mark transcript not accurate" });
    expect(mark).toBeChecked();
    expect(mark).toBeDisabled();
    expect(screen.getByRole("region", { name: "AI scores" })).toHaveTextContent("Reasoning2 / 3");
    expect(screen.queryByRole("button", { name: "Override" })).not.toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Decision" })).not.toBeInTheDocument();
  });

  describe("attempts after a reset (M20)", () => {
    /** Attempt 1 and 2 were reset, 3 is the newest. */
    const ATTEMPTS: VivaReview["attempts"] = [
      { id: "v-a-3", number: 3, started_at: null, reset: null },
      { id: "v-a-2", number: 2, started_at: "2026-11-14T07:05:00Z", reset: { type: "second_chance", note: "Second note.", by: "Tutor 1" } },
      { id: "v-a-1", number: 1, started_at: "2026-11-13T07:05:00Z", reset: { type: "technical", note: "First note.", by: "Lecturer 1" } },
    ];
    const old = (id: string, over: Partial<VivaReview> = {}): VivaReview => ({
      ...REVIEW,
      id,
      status: "cancelled",
      attempts: ATTEMPTS,
      can_reset: false,
      position: { index: 0, total: 24, previous_id: null, next_id: null },
      ...over,
    });
    const show = async (review: VivaReview) => {
      backend({ [`GET /vivas/${review.id}/review`]: () => jsonResponse(review) });
      renderWithProviders(<VivaReviewView vivaId={review.id} />);
      await screen.findByRole("heading", { level: 1, name: "Student A" });
    };

    it.each([
      ["v-a-1", 'Reset by Lecturer 1: "First note."'],
      ["v-a-2", 'Reset by Tutor 1: "Second note."'],
    ])("shows the open attempt's own note (%s), Reset as its status, and no place in the list", async (id, note) => {
      await show(old(id));
      expect(screen.getByText(/^Reset by/)).toHaveTextContent(note);
      expect(screen.getByText("Reset")).toBeInTheDocument();
      expect(screen.queryByText("Cancelled")).not.toBeInTheDocument();
      expect(screen.queryByText(/of 24$/)).not.toBeInTheDocument();
      expect(screen.queryByRole("navigation", { name: "Other vivas in this list" })).not.toBeInTheDocument();
    });

    it("keeps the decision of a reset attempt beside its status", async () => {
      await show(old("v-a-1", { decision: { value: "accept", note: "", by: "Lecturer 1", at: "2026-11-13T09:00:00Z" } }));
      expect(screen.getByText("Reset · Decided: Accept, 13 Nov 2026")).toBeInTheDocument();
    });

    it("claims no averages for an attempt reset before it was scored", async () => {
      const noScores = REVIEW.questions.map((x) => ({ ...x, scores: [] }));
      await show(old("v-a-1", { averages: null, questions: noScores }));
      expect(screen.getByText(/^No averages yet\./)).toBeInTheDocument();
      expect(screen.queryByText(/^Averages of/)).not.toBeInTheDocument();
    });

    const openPanel = async (user: ReturnType<typeof userEvent.setup>) => {
      await user.click(await screen.findByRole("button", { name: "Reset" }));
      return screen.getByRole("region", { name: "Reset Student A's viva" });
    };

    it("moves the focus to the message after a reset, whose links lead to the next steps", async () => {
      const user = userEvent.setup();
      let review = REVIEW;
      backend({
        "GET /vivas/v-a/review": () => jsonResponse(review),
        "POST /vivas/v-a/reset": () => {
          review = {
            ...old("v-a"),
            attempts: [
              { id: "v-a-3", number: 3, started_at: null, reset: null },
              { id: "v-a", number: 2, started_at: REVIEW.started_at, reset: { type: "second_chance", note: "Try again", by: "Tutor 1" } },
              REVIEW.attempts[1]!,
            ],
          };
          return jsonResponse({ id: "v-a-3", attempt: 3, closes_at: "2026-11-25T16:59:00Z", needs_questions: true });
        },
      });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      const panel = await openPanel(user);
      // Attempt 2 can have a date of its own from the first reset.
      expect(panel).toHaveTextContent("A later date this student already has is kept.");
      await user.type(within(panel).getByRole("textbox", { name: "Note (required)" }), "Try again");
      await user.click(within(panel).getByRole("button", { name: "Reset viva" }));

      const message = await screen.findByText(/Student A's viva is reset, but the new attempt is not open yet/);
      expect(message).toHaveFocus();
      await user.tab();
      const questions = screen.getByRole("link", { name: "Choose and approve questions Student A has not seen" });
      expect(questions).toHaveFocus();
      expect(questions).toHaveAttribute("href", "/assignments/a2/questions?student=sA");
      expect(within(message).getByRole("link", { name: "Teams" })).toHaveAttribute("href", "/assignments/a2");
      expect(await screen.findByText('Reset by Tutor 1: "Try again"')).toBeInTheDocument();
      expect(screen.queryByText("7 of 24")).not.toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Next viva →" })).toBeInTheDocument();
    });

    it("gives the focus back to Reset after Cancel", async () => {
      const user = userEvent.setup();
      backend({ "GET /vivas/v-a/review": () => jsonResponse(REVIEW) });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      const panel = await openPanel(user);
      await user.click(within(panel).getByRole("button", { name: "Cancel" }));
      expect(screen.getByRole("button", { name: "Reset" })).toHaveFocus();
    });

    it("shows the new state when a colleague reset the viva first", async () => {
      const user = userEvent.setup();
      let review = REVIEW;
      backend({
        "GET /vivas/v-a/review": () => jsonResponse(review),
        "POST /vivas/v-a/reset": () => {
          review = old("v-a", { attempts: [ATTEMPTS[0]!, { ...ATTEMPTS[1]!, id: "v-a" }] });
          return jsonResponse(
            { error: { code: "conflict", message: "A newer attempt already exists for this student." } },
            { status: 409 },
          );
        },
      });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      const panel = await openPanel(user);
      await user.type(within(panel).getByRole("textbox", { name: "Note (required)" }), "Late");
      await user.click(within(panel).getByRole("button", { name: "Reset viva" }));
      expect(await within(panel).findByRole("alert")).toHaveTextContent("A newer attempt already exists for this student.");
      expect(screen.getByText("Reset")).toBeInTheDocument();
      // Reset is gone, so Cancel leaves the focus on the student's name.
      await user.click(within(panel).getByRole("button", { name: "Cancel" }));
      expect(screen.getByRole("heading", { level: 1, name: "Student A" })).toHaveFocus();
    });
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

  describe("flags marked not useful", () => {
    const ANALYSIS: ReviewFlag = {
      id: "f3", kind: "info", title: "Pushed after the deadline", description: "2 hours late.", question: null, at_seconds: null, not_useful: null,
    };
    const withFlags = (flags: ReviewFlag[]): VivaReview => ({ ...REVIEW, flags });
    const [fullscreen, pause] = REVIEW.flags as [ReviewFlag, ReviewFlag];

    /** Opens the review with only the Flags column on the desk. */
    async function openFlags(vivaId = "v-a") {
      window.localStorage.setItem("vivacode:review-desk", JSON.stringify(["flags"]));
      renderWithProviders(<VivaReviewView vivaId={vivaId} />);
      return screen.findByRole("region", { name: "Flags" });
    }

    it("marks a flag with the keyboard, stops counting it, and clears the mark again", async () => {
      const user = userEvent.setup();
      let marked = false;
      backend({
        "GET /vivas/v-a/review": () => jsonResponse(withFlags([{ ...fullscreen, not_useful: marked }, pause, ANALYSIS])),
        "PATCH /flags/f1": (init) => {
          marked = (JSON.parse(String(init?.body)) as { not_useful: boolean }).not_useful;
          return jsonResponse({ id: "f1", not_useful: marked });
        },
        "GET /assignments/a2": () => jsonResponse({}),
      });
      const flags = await openFlags();
      const summary = screen.getByLabelText("Viva summary");
      expect(summary).toHaveTextContent("Flags in this viva3◆ 1 review · ○ 2 infoOn Questions 1 and 2");
      expect(screen.getByRole("button", { name: "Question 1, open now, has an info flag" })).toBeInTheDocument();

      const button = within(flags).getByRole("button", { name: "Mark not useful: Left fullscreen" });
      button.focus();
      await user.keyboard("{Enter}");

      expect(await within(flags).findByText("Marked not useful, so it no longer counts.")).toBeInTheDocument();
      expect(within(flags).getByText("Left fullscreen")).toBeInTheDocument();
      expect(summary).toHaveTextContent("Flags in this viva2◆ 1 review · ○ 1 infoOn Question 2");
      expect(screen.getByRole("button", { name: "Question 1, open now" })).toBeInTheDocument();
      // The same button now clears the mark, and keeps the focus.
      const clear = within(flags).getByRole("button", { name: "Clear the not useful mark: Left fullscreen" });
      expect(clear).toHaveFocus();

      await user.keyboard("{Enter}");
      await waitFor(() => expect(summary).toHaveTextContent("Flags in this viva3◆ 1 review · ○ 2 infoOn Questions 1 and 2"));
      expect(within(flags).queryByText("Marked not useful, so it no longer counts.")).not.toBeInTheDocument();
      expect(calls("PATCH /flags/f1").map(([, init]) => JSON.parse(String(init?.body)))).toEqual([{ not_useful: true }, { not_useful: false }]);
    });

    it("keeps Previous and Next when marking a flag moves the viva down the list", async () => {
      const user = userEvent.setup();
      let marked = false;
      backend({
        "GET /vivas/v-a/review": () =>
          jsonResponse({
            ...withFlags([{ ...pause, not_useful: marked }]),
            position: marked ? { index: 20, total: 24, previous_id: "v-y", next_id: "v-z" } : REVIEW.position,
          }),
        "PATCH /flags/f2": () => {
          marked = true;
          return jsonResponse({ id: "f2", not_useful: true });
        },
        "GET /assignments/a2": () => jsonResponse({}),
      });
      const flags = await openFlags();
      await user.click(within(flags).getByRole("button", { name: "Show all flags (1 more)" }));
      await user.click(within(flags).getByRole("button", { name: "Mark not useful: Long pause" }));
      expect(await within(flags).findByText("Marked not useful, so it no longer counts.")).toBeInTheDocument();

      expect(screen.getByText("7 of 24")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "← Previous viva" })).toHaveAttribute("href", "/vivas/v-prev/review");
      expect(screen.getByRole("link", { name: "Next viva →" })).toHaveAttribute("href", "/vivas/v-next/review");
    });

    it("leaves a marked flag out of the line above the transcript", async () => {
      backend({
        "GET /vivas/v-a/review": () =>
          jsonResponse(withFlags([{ ...fullscreen, not_useful: true }, { ...fullscreen, id: "f4", title: "Slow start" }])),
      });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      const transcript = await screen.findByRole("region", { name: "Transcript" });
      expect(transcript).toHaveTextContent("○ Info flag here: Slow start at 04:12.");
      expect(transcript).not.toHaveTextContent("Left fullscreen");
    });

    it("shows no flags in the summary when every flag is marked", async () => {
      backend({ "GET /vivas/v-a/review": () => jsonResponse(withFlags([{ ...pause, not_useful: true }])) });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      const summary = await screen.findByLabelText("Viva summary");
      expect(summary).toHaveTextContent(/Flags in this viva0$/);
      expect(screen.getByRole("button", { name: "Question 2, not opened yet" })).toBeInTheDocument();
    });

    it("offers no button on an analysis flag, which always counts", async () => {
      backend({ "GET /vivas/v-a/review": () => jsonResponse(withFlags([ANALYSIS])) });
      const flags = await openFlags();
      await userEvent.click(within(flags).getByRole("button", { name: "Show all flags (1 more)" }));
      expect(flags).toHaveTextContent("Pushed after the deadline");
      expect(within(flags).queryByRole("button", { name: /not useful/ })).not.toBeInTheDocument();
      expect(screen.getByLabelText("Viva summary")).toHaveTextContent("Flags in this viva1");
    });

    it("shows a reset attempt's mark without a button", async () => {
      const old: VivaReview = { ...withFlags([{ ...fullscreen, not_useful: true }]), id: "v-a-1", status: "cancelled" };
      backend({ "GET /vivas/v-a-1/review": () => jsonResponse(old) });
      const flags = await openFlags("v-a-1");
      expect(flags).toHaveTextContent("Marked not useful, so it no longer counts.");
      expect(within(flags).queryByRole("button", { name: /not useful/ })).not.toBeInTheDocument();
    });

    it("says why when the mark can't be saved, and leaves the flag as it was", async () => {
      const user = userEvent.setup();
      backend({
        "GET /vivas/v-a/review": () => jsonResponse(REVIEW),
        "PATCH /flags/f1": () =>
          jsonResponse({ error: { code: "conflict", message: "This attempt was reset, so it can't be changed." } }, { status: 409 }),
      });
      const flags = await openFlags();
      await user.click(within(flags).getByRole("button", { name: "Mark not useful: Left fullscreen" }));
      expect(await screen.findByText("This attempt was reset, so it can't be changed.")).toBeInTheDocument();
      expect(within(flags).getByRole("button", { name: "Mark not useful: Left fullscreen" })).toBeInTheDocument();
      expect(screen.getByLabelText("Viva summary")).toHaveTextContent("Flags in this viva2");
    });
  });

  describe("when a colleague decides while the page is open", () => {
    const THEIRS: VivaReview = {
      ...REVIEW,
      status: "reviewed",
      decision: { value: "accept", note: "Clear answers.", by: "Tutor Lan", at: "2026-11-15T02:00:00Z" },
      version: 8,
    };

    /** Marking a transcript refreshes the review, which by then has the colleague's decision. */
    function decidedMeanwhile() {
      let decided = false;
      backend({
        "GET /vivas/v-a/review": () => jsonResponse(decided ? THEIRS : REVIEW),
        "PATCH /turns/turn-1": () => {
          decided = true;
          return OK();
        },
        "POST /vivas/v-a/decision": () => jsonResponse({ error: { code: "conflict", message: "Outdated." } }, { status: 409 }),
        "GET /assignments/a2": () => jsonResponse({}),
      });
      renderWithProviders(<VivaReviewView vivaId="v-a" />);
      return screen.findByRole("form", { name: "Decision" });
    }

    it("still sends the version a started decision was based on", async () => {
      const user = userEvent.setup();
      const form = await decidedMeanwhile();
      await user.click(within(form).getByRole("radio", { name: "Concern" }));
      await user.click(screen.getAllByRole("checkbox", { name: "Mark transcript not accurate" })[0]!);
      expect(await screen.findByText(/^Decided: Accept/)).toBeInTheDocument();
      expect(within(form).getByRole("radio", { name: "Concern" })).toBeChecked();
      await user.click(within(form).getByRole("button", { name: "Save decision" }));
      expect(await within(form).findByText(/Someone else saved a decision/)).toBeInTheDocument();
      expect(body("POST /vivas/v-a/decision")).toEqual({ decision: "concern", note: "", version: 7 });
    });

    it("shows the colleague's decision when nothing was started", async () => {
      const user = userEvent.setup();
      const form = await decidedMeanwhile();
      await user.click(screen.getAllByRole("checkbox", { name: "Mark transcript not accurate" })[0]!);
      expect(await within(form).findByText(/^Saved by Tutor Lan/)).toBeInTheDocument();
      expect(within(form).getByRole("radio", { name: "Accept" })).toBeChecked();
      expect(within(form).getByRole("textbox", { name: "Note, optional" })).toHaveValue("Clear answers.");
      expect(within(form).getByRole("button", { name: "Save decision" })).toBeDisabled();
    });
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
