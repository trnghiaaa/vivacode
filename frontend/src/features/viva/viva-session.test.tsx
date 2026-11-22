import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VivaSession } from "@/features/viva/viva-session";
import type { StudentViva, VivaNext, VivaTurn } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

// The browser's microphone, speech and storage are faked.
let finishClip: (clip: Blob) => void = () => {};
vi.mock("@/lib/audio/microphone", () => ({
  useMicrophone: () => ({ status: "ready", stream: {}, devices: [], deviceId: null, choose: vi.fn(), retry: vi.fn() }),
  useClipRecorder: (_stream: unknown, _max: number, onDone: (clip: Blob) => void) => {
    finishClip = onDone;
    return { recording: false, start: () => {}, stop: () => finishClip(new Blob(["voice"], { type: "audio/webm" })) };
  },
}));
vi.mock("@/lib/audio/level-meter", async (original) => ({
  ...(await original<typeof import("@/lib/audio/level-meter")>()),
  useAudioLevel: () => 0,
}));
const speak = vi.fn(() => Promise.resolve());
vi.mock("@/lib/viva/speech", () => ({ speak: () => speak(), unlockSpeech: vi.fn(), stopSpeaking: vi.fn() }));
vi.mock("@/features/viva/highlight-code", () => ({ highlightCode: () => new Promise(() => {}) }));
const stored = new Map<string, unknown>();
vi.mock("@/lib/viva/saved-answer", () => ({
  keepAnswer: async (id: string, answer: unknown) => void stored.set(id, answer),
  savedAnswer: async (id: string) => stored.get(id) ?? null,
  forgetAnswer: async (id: string) => void stored.delete(id),
}));

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
  router.replace.mockReset();
  speak.mockClear();
  stored.clear();
});

const VIVA: StudentViva = {
  id: "v2",
  state: "mic_check",
  attempt: 1,
  assignment: { id: "a2", title: "Assignment 2" },
  course: { id: "c1", code: "ISYS2101", name: "Software Engineering Project", retention_until: "2027-05-31" },
  closes_at: "2026-11-21T16:59:00Z",
  reviewers: { lecturers: ["Lecturer 1"], tutors: true },
  vertex_ai: false,
  consent: { version: "2026-11-v1", given_at: "2026-11-16T10:00:00Z" },
  mic_check: { tries_left: 2, confirmed: true, last: { clip_id: "clip-2", transcript: "I am ready." } },
  mic_check_sentence: "I am ready to start my viva for Assignment 2.",
  submitted: null,
  survey_sent: false,
  timings: { questions: 8, follow_ups_per_viva: 6, thinking_seconds: 10, answer_seconds: 90, standard_minutes: 17, longest_minutes: 27 },
};

const turn = (over: Partial<VivaTurn> = {}): VivaTurn => ({
  id: "turn-1",
  kind: "question",
  index: 1,
  total: 8,
  text: "Why do you cap the discount at the subtotal?",
  code: {
    path: "src/main/java/shop/Cart.java",
    first_line: 45,
    text: "  public Money total() {\n    discount = subtotal;\n  }\n",
    asked: { start: 46, end: 46 },
  },
  thinking_seconds: 10,
  answer_seconds: 90,
  answer_deadline: new Date(Date.now() + 120_000).toISOString(),
  resumed: false,
  replays_left: 1,
  ...over,
});

type Route = (init: RequestInit | undefined) => Response | Promise<Response>;

/** Answers each API path with its handler; records the calls. */
function backend(routes: Record<string, Route>) {
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input).replace("/api/v1", "");
    const key = `${init?.method ?? "GET"} ${url}`;
    const route = routes[key];
    if (!route) throw new Error(`No fake for ${key}`);
    return route(init);
  });
}
const calls = (key: string) =>
  fetchMock.mock.calls.filter(([input, init]) => `${init?.method ?? "GET"} ${String(input).replace("/api/v1", "")}` === key);

describe("VivaSession", () => {
  it("starts, reads, thinks, records, saves and moves on until the viva is submitted", async () => {
    const user = userEvent.setup();
    const nexts: VivaNext[] = [{ done: false, turn: turn() }, { done: true }];
    let submitted = false;
    backend({
      "GET /vivas/v2": () => jsonResponse(submitted ? { ...VIVA, state: "scoring" } : VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "POST /vivas/v2/start": () => jsonResponse({ state: "question_shown" }),
      "GET /vivas/v2/next": () => jsonResponse(nexts.shift()),
      "POST /vivas/v2/answers": () => jsonResponse({ transcript: "So the total never goes below zero." }),
      "POST /vivas/v2/events": () => jsonResponse({}),
      "POST /vivas/v2/finish": () => {
        submitted = true;
        return new Response(null, { status: 204 });
      },
      "GET /me/vivas": () => jsonResponse([]),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);

    // The start screen: what to expect.
    expect(await screen.findByRole("heading", { level: 1, name: "Ready when you are" })).toBeInTheDocument();
    expect(screen.getByText("Before question 1")).toBeInTheDocument();
    expect(screen.getByText("and up to 6 follow-ups")).toBeInTheDocument();
    expect(screen.getByText(/you have 10 seconds to think/)).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Start viva" }));

    // The question is read aloud, then thinking time.
    expect(await screen.findByRole("heading", { level: 1, name: "Why do you cap the discount at the subtotal?" })).toBeInTheDocument();
    expect(speak).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Question 1 of 8")).toBeInTheDocument();
    const code = screen.getByRole("region", { name: "Code the question is about" });
    expect(code).toHaveTextContent("Cart.java");
    expect(code).toHaveTextContent("Asked about: line 46");
    const bar = screen.getByRole("contentinfo", { name: "Your answer" });
    expect(await within(bar).findByText("Thinking time")).toBeInTheDocument();
    expect(calls("POST /vivas/v2/start")[0]![1]?.headers).toMatchObject({ "X-Viva-Tab": "tab-1" });

    // Answering, then Done.
    await user.click(within(bar).getByRole("button", { name: "Start answering now" }));
    expect(within(bar).getByText("Recording")).toBeInTheDocument();
    expect(within(bar).getByRole("timer")).toHaveTextContent(/1:(30|29)/);
    await user.click(within(bar).getByRole("button", { name: "Done" }));

    // What we heard, then the viva is over: submitted, and the page moves on.
    expect(await within(bar).findByText("So the total never goes below zero.")).toBeInTheDocument();
    const form = calls("POST /vivas/v2/answers")[0]![1]?.body as FormData;
    expect(form.get("turn_id")).toBe("turn-1");
    expect(form.get("file")).toBeInstanceOf(File);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2/done"), { timeout: 5000 });
    expect(calls("POST /vivas/v2/finish")).toHaveLength(1);
    // The transcript shows for a real 3 seconds.
  }, 12_000);

  it("after a reload, continues the same question with only the time left, without reading it again", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "interrupted" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-2" }),
      "GET /vivas/v2/next": () =>
        jsonResponse({ done: false, turn: turn({ resumed: true, answer_deadline: new Date(Date.now() + 40_000).toISOString() }) }),
      "POST /vivas/v2/events": () => jsonResponse({}),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);

    expect(await screen.findByRole("heading", { level: 1, name: "Continue your viva" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Continue viva" }));
    const bar = await screen.findByRole("contentinfo", { name: "Your answer" });
    expect(await within(bar).findByText("Recording")).toBeInTheDocument();
    expect(within(bar).getByRole("timer")).toHaveTextContent(/0:(40|39)/);
    expect(speak).not.toHaveBeenCalled();
    expect(calls("POST /vivas/v2/start")).toHaveLength(0);
  });

  it("uploads an answer kept in the browser before going on", async () => {
    const user = userEvent.setup();
    stored.set("v2", { audio: new Blob(["old"]), meta: { turn_id: "turn-0", duration_ms: 5000, speech_start_ms: 900, longest_pause_ms: 0 } });
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "interrupted" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-3" }),
      "POST /vivas/v2/answers": () => jsonResponse({ transcript: "old answer" }),
      "GET /vivas/v2/next": () => jsonResponse({ done: false, turn: turn({ id: "turn-1" }) }),
      "POST /vivas/v2/events": () => jsonResponse({}),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    expect(await screen.findByRole("heading", { level: 1, name: /cap the discount/ })).toBeInTheDocument();
    expect((calls("POST /vivas/v2/answers")[0]![1]?.body as FormData).get("turn_id")).toBe("turn-0");
    expect(stored.has("v2")).toBe(false);
  });

  it("waits for a place when the cap is full, then starts by itself", async () => {
    const user = userEvent.setup();
    const queue = [
      { started: false, position: 3, estimated_minutes: 6, cap: 4 },
      { started: true, position: 0, estimated_minutes: 0, cap: 4 },
    ];
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-4" }),
      "POST /vivas/v2/start": () => jsonResponse({ state: "waiting" }),
      "GET /vivas/v2/queue": () => jsonResponse(queue.shift()),
      "GET /vivas/v2/next": () => jsonResponse({ done: false, turn: turn() }),
      "POST /vivas/v2/events": () => jsonResponse({}),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start viva" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Waiting for a place" })).toBeInTheDocument();
    expect(await screen.findByText(/Only 4 vivas run at the same time/)).toBeInTheDocument();
    expect(screen.getByText("Your place").closest("div")).toHaveTextContent("3in the queue");
    expect(await screen.findByRole("heading", { level: 1, name: /cap the discount/ }, { timeout: 7000 })).toBeInTheDocument();
  }, 10_000);

  it("keeps the answer and retries when the connection drops", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-5" }),
      "POST /vivas/v2/start": () => jsonResponse({ state: "question_shown" }),
      "GET /vivas/v2/next": () => jsonResponse({ done: false, turn: turn({ thinking_seconds: 0 }) }),
      "POST /vivas/v2/answers": () => Promise.reject(new TypeError("Failed to fetch")),
      "POST /vivas/v2/events": () => jsonResponse({}),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start viva" }));
    const bar = await screen.findByRole("contentinfo", { name: "Your answer" });
    await user.click(await within(bar).findByRole("button", { name: "Done" }));

    expect(await within(bar).findByText("Retrying…")).toBeInTheDocument();
    expect(within(bar).getByText("Try 2 of 3")).toBeInTheDocument();
    expect(stored.get("v2")).toMatchObject({ meta: { turn_id: "turn-1" } });
  });

  it("drops an answer refused as late and goes on, rather than saying the viva is open elsewhere", async () => {
    const user = userEvent.setup();
    const nexts: VivaNext[] = [
      { done: false, turn: turn({ thinking_seconds: 0 }) },
      { done: false, turn: turn({ id: "turn-2", index: 2, text: "What does addItem() do with a repeated product?" }) },
    ];
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "recording" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-6" }),
      "GET /vivas/v2/next": () => jsonResponse(nexts.shift()),
      "POST /vivas/v2/answers": () => jsonResponse({ error: { code: "conflict", message: "That turn has closed." } }, { status: 409 }),
      "POST /vivas/v2/events": () => jsonResponse({}),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    const bar = await screen.findByRole("contentinfo", { name: "Your answer" });
    await user.click(await within(bar).findByRole("button", { name: "Done" }));

    expect(await screen.findByRole("heading", { level: 1, name: "What does addItem() do with a repeated product?" })).toBeInTheDocument();
    expect(screen.queryByText("This viva is open elsewhere")).not.toBeInTheDocument();
    expect(stored.has("v2")).toBe(false);
  });

  it("stops this tab when the viva is opened in another one", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "question_shown" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "old-tab" }),
      "GET /vivas/v2/next": () => jsonResponse({ error: { code: "conflict", message: "Open in another tab." } }, { status: 409 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    expect(await screen.findByRole("heading", { level: 1, name: "This viva is open elsewhere" })).toBeInTheDocument();
    expect(screen.getByText("Stopped in this tab")).toBeInTheDocument();
  });

  it("blocks phones and tablets", async () => {
    const agent = vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)");
    backend({ "GET /vivas/v2": () => jsonResponse(VIVA) });
    renderWithProviders(<VivaSession vivaId="v2" />);
    expect(await screen.findByRole("heading", { level: 1, name: "Use a computer for your viva" })).toBeInTheDocument();
    expect(calls("POST /vivas/v2/attach")).toHaveLength(0);
    agent.mockRestore();
  });
});
