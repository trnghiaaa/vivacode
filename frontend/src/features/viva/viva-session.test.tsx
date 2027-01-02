import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VivaSession } from "@/features/viva/viva-session";
import type { StudentViva, VivaNext, VivaTurn, VivaTurnTiming } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

// The browser's microphone, speech and storage are faked.
let finishClip: (clip: Blob) => void = () => {};
const STREAM = {};
let clipRuns = false;
const startClip = () => {
  clipRuns = true;
};
/** Like the real recorder: a clip that is not running gives nothing. */
const stopClip = () => {
  if (!clipRuns) return;
  clipRuns = false;
  finishClip(new Blob(["voice"], { type: "audio/webm" }));
};
const release = vi.fn();
type Mic = "ready" | "missing" | "blocked";
let setMicrophone: (status: Mic) => void = () => {};
/** What asking for the microphone again gives. */
let micCheckGives: Mic = "ready";
vi.mock("@/lib/audio/microphone", async () => {
  const { useState } = await import("react");
  return {
    useMicrophone: () => {
      const [status, setStatus] = useState("ready");
      setMicrophone = setStatus;
      return { status, stream: STREAM, devices: [], deviceId: null, choose: vi.fn(), retry: () => setStatus(micCheckGives), release };
    },
    useClipRecorder: (_stream: unknown, _max: number, onDone: (clip: Blob) => void) => {
      finishClip = onDone;
      return { recording: false, start: startClip, stop: stopClip };
    },
  };
});
let micLevel = 0;
let setLevel: (level: number) => void = () => {};
vi.mock("@/lib/audio/level-meter", async (original) => {
  const { useState } = await import("react");
  return {
    ...(await original<typeof import("@/lib/audio/level-meter")>()),
    useAudioLevel: () => {
      const [level, set] = useState(micLevel);
      setLevel = set;
      return level;
    },
  };
});
const speak = vi.fn(() => Promise.resolve());
vi.mock("@/lib/viva/speech", () => ({ speak: () => speak(), unlockSpeech: vi.fn(), stopSpeaking: vi.fn() }));
const playPlaceOpened = vi.fn(() => Promise.resolve());
vi.mock("@/features/viva/place-opened", async (original) => ({
  ...(await original<typeof import("@/features/viva/place-opened")>()),
  playPlaceOpened: () => playPlaceOpened(),
}));
vi.mock("@/lib/code/highlight-action", () => ({ highlightCode: () => new Promise(() => {}) }));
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
  vi.useRealTimers();
  vi.unstubAllGlobals();
  clipRuns = false;
  micCheckGives = "ready";
  micLevel = 0;
  release.mockReset();
  fetchMock.mockReset();
  router.replace.mockReset();
  speak.mockClear();
  playPlaceOpened.mockClear();
  stored.clear();
});

const VIVA: StudentViva = {
  id: "v2",
  state: "mic_check",
  mode: "voice",
  attempt: 1,
  assignment: { id: "a2", title: "Assignment 2" },
  course: { id: "c1", code: "ISYS2101", name: "Software Engineering Project", retention_until: "2027-05-31" },
  closes_at: "2026-11-21T16:59:00Z",
  reviewers: { lecturers: ["Lecturer 1"], tutors: true },
  vertex_ai: false,
  consent: { version: "2026-11-v1", given_at: "2026-11-16T10:00:00Z" },
  mic_check: { tries_left: 2, confirmed: true, last_transcript: "I am ready." },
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
  code: { file_path: "src/main/java/shop/Cart.java", start_line: 46, end_line: 46, snippet: "    discount = subtotal;\n" },
  ...over,
});

/** A turn's timing as the server sends it: just shown unless `seconds_left` says otherwise. */
const timing = (over: Partial<VivaTurnTiming> = {}): VivaTurnTiming => {
  const t = { thinking_seconds: 10, answer_seconds: 90, read_aloud_seconds: 4, ...over };
  const full = t.read_aloud_seconds + t.thinking_seconds + t.answer_seconds;
  const secondsLeft = over.seconds_left ?? full;
  return {
    shown_at: new Date(Date.now() - (full - secondsLeft) * 1000).toISOString(),
    answer_deadline: new Date(Date.now() + secondsLeft * 1000).toISOString(),
    seconds_left: secondsLeft,
    ...t,
  };
};

/** GET /next with a turn to answer. */
const next = (t: VivaTurn = turn(), tm: VivaTurnTiming = timing()): VivaNext => ({
  session_id: "v2",
  state: "question_shown",
  turn: t,
  timing: tm,
  replays_left: 1,
  queue: null,
});

/** GET /next with nothing to answer; `state` says why. */
const noTurn = (state: string): VivaNext => ({ session_id: "v2", state, turn: null, timing: null, replays_left: 0, queue: null });

const started = { id: "v2", state: "question_shown", mode: "voice", started_at: "2026-11-20T02:13:00Z" };
const heard = (transcript: string, turnId = "turn-1") => jsonResponse({ turn_id: turnId, transcript });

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

const conflict = (message: string) => jsonResponse({ error: { code: "conflict", message } }, { status: 409 });
const notFound = () => jsonResponse({ error: { code: "not_found", message: "Not found." } }, { status: 404 });
/** `saved_before_reload` of each answer upload, in order. */
const savedFlags = () =>
  calls("POST /vivas/v2/answers").map(([, init]) => (init?.body as FormData).get("saved_before_reload"));

describe("VivaSession", () => {
  it("starts, reads, thinks, records, saves and moves on until the viva is submitted", async () => {
    const user = userEvent.setup();
    const nexts: VivaNext[] = [next(), noTurn("deciding")];
    let submitted = false;
    backend({
      "GET /vivas/v2": () => jsonResponse(submitted ? { ...VIVA, state: "scoring" } : VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "POST /vivas/v2/start": () => jsonResponse(started),
      "GET /vivas/v2/next": () => jsonResponse(nexts.shift()),
      "POST /vivas/v2/answers": () => heard("So the total never goes below zero."),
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
    // Only the cited lines come with the turn: nothing around them to show or hide.
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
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
    expect(form.get("audio")).toBeInstanceOf(File);
    expect(form.get("pauses_ms")).toBe("[]");
    expect(form.get("speech_start_ms")).toBeNull();
    expect(form.get("saved_before_reload")).toBe("false");
    expect(Date.parse(String(form.get("recorded_at")))).not.toBeNaN();
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2/done"), { timeout: 5000 });
    expect(calls("POST /vivas/v2/finish")).toHaveLength(1);
    // The transcript shows for a real 3 seconds.
  }, 12_000);

  it("after a reload, continues the same question with only the time left, without reading it again", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "interrupted" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-2" }),
      // Shown before the reload: only 40 seconds of its 104 are left.
      "GET /vivas/v2/next": () => jsonResponse(next(turn(), timing({ seconds_left: 40 }))),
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
    stored.set("v2", {
      audio: new Blob(["old"]),
      meta: { turn_id: "turn-0", duration_ms: 5000, speech_start_ms: 900, pauses_ms: [2400], recorded_at: "2026-11-20T02:14:00.000Z" },
    });
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "interrupted" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-3" }),
      "POST /vivas/v2/answers": () => heard("old answer", "turn-0"),
      "GET /vivas/v2/next": () => jsonResponse(next()),
      "POST /vivas/v2/events": () => jsonResponse({}),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    expect(await screen.findByRole("heading", { level: 1, name: /cap the discount/ })).toBeInTheDocument();
    const form = calls("POST /vivas/v2/answers")[0]![1]?.body as FormData;
    expect(form.get("turn_id")).toBe("turn-0");
    expect(form.get("speech_start_ms")).toBe("900");
    expect(form.get("pauses_ms")).toBe("[2400]");
    expect(form.get("recorded_at")).toBe("2026-11-20T02:14:00.000Z");
    // Kept in the browser: the server still takes it after the deadline if it was recorded before.
    expect(form.get("saved_before_reload")).toBe("true");
    expect(stored.has("v2")).toBe(false);
  });

  const queued = (position: number, estimated_wait_seconds: number) => () => jsonResponse({ position, estimated_wait_seconds });

  /**
   * In the waiting room, on fake timers. The place is asked for every 5 seconds: `queue`
   * answers in order, and its last answer again after that.
   */
  async function waitingRoom(queue: (() => Response | Promise<Response>)[], routes: Record<string, Route> = {}) {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-4" }),
      "POST /vivas/v2/start": () => jsonResponse({ ...started, state: "waiting" }),
      "GET /vivas/v2/queue": () => (queue.length > 1 ? queue.shift()! : queue[0]!)(),
      "GET /vivas/v2/next": () => jsonResponse(next()),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
      ...routes,
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start viva" }));
    await screen.findByRole("heading", { level: 1, name: "Waiting for a place" });
    return { user, nextCheck: () => act(() => vi.advanceTimersByTimeAsync(5_100)) };
  }
  const stat = (label: string) => screen.getByText(label).closest("div");

  it("waits for a place when the cap is full, moves up, then starts by itself", async () => {
    const { nextCheck } = await waitingRoom([queued(2, 610), queued(1, 300), queued(0, 0)]);

    await waitFor(() => expect(stat("Your place")).toHaveTextContent("2in the queue"));
    // 10 minutes and 10 seconds: rounded up.
    expect(stat("Estimated wait")).toHaveTextContent("11minutes");
    expect(screen.getByText(/Only a limited number of vivas run at the same time.*question 1 starts straight away/)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("You are number 2 in the queue. Estimated wait: about 11 minutes.");

    await nextCheck();
    expect(stat("Your place")).toHaveTextContent("1in the queue");
    expect(screen.getByRole("status")).toHaveTextContent("You are next in the queue. Estimated wait: about 5 minutes.");

    await nextCheck();
    expect(screen.getByRole("heading", { level: 1, name: /cap the discount/ })).toBeInTheDocument();
    expect(screen.getByText("A place opened. Your viva has started: question 1 of 8.")).toBeInTheDocument();
    expect(calls("GET /vivas/v2/queue")[0]![1]?.headers).toMatchObject({ "X-Viva-Tab": "tab-4" });
    expect(calls("GET /vivas/v2/queue")).toHaveLength(3);
  });

  it("calls a student in another tab back when a place opens: a sound before question 1, and the tab's title", async () => {
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    document.title = "Viva · VivaCode";
    let soundOver = () => {};
    playPlaceOpened.mockImplementationOnce(() => new Promise<void>((resolve) => (soundOver = resolve)));
    const { nextCheck } = await waitingRoom([queued(1, 300), queued(0, 0)]);
    await waitFor(() => expect(stat("Your place")).toHaveTextContent("1in the queue"));
    expect(document.title).toBe("Viva · VivaCode");

    await nextCheck();
    expect(playPlaceOpened).toHaveBeenCalledTimes(1);
    expect(document.title).toBe("Your viva has started · VivaCode");
    // Question 1's clock starts when it is asked for: not while the sound plays.
    expect(calls("GET /vivas/v2/next")).toHaveLength(0);
    await act(async () => soundOver());
    expect(await screen.findByRole("heading", { level: 1, name: /cap the discount/ })).toBeInTheDocument();
    expect(document.title).toBe("Your viva has started · VivaCode");

    hidden.mockReturnValue(false);
    vi.spyOn(document, "hasFocus").mockReturnValue(true);
    act(() => void document.dispatchEvent(new Event("visibilitychange")));
    expect(document.title).toBe("Viva · VivaCode");
    vi.restoreAllMocks();
  });

  it("says about 1 minute for a wait of a minute or less", async () => {
    await waitingRoom([queued(1, 51)]);
    await waitFor(() => expect(stat("Estimated wait")).toHaveTextContent("About 1minute"));
    expect(stat("Estimated wait")).not.toHaveTextContent("minutes");
  });

  it("keeps the place and keeps checking when the connection drops or the server has an error", async () => {
    const down = () => jsonResponse({ error: { code: "internal_error", message: "Something went wrong." } }, { status: 500 });
    const nexts = [down, () => jsonResponse(next())];
    const { nextCheck } = await waitingRoom(
      [queued(1, 300), () => Promise.reject(new TypeError("Failed to fetch")), down, queued(1, 300), queued(0, 0)],
      { "GET /vivas/v2/next": () => nexts.shift()!() },
    );
    await waitFor(() => expect(stat("Your place")).toHaveTextContent("1in the queue"));

    for (const problem of ["the connection dropped", "an error on the server"]) {
      await nextCheck();
      expect(screen.getByRole("status"), problem).toHaveTextContent("VivaCode cannot be reached right now. You keep your place");
      expect(stat("Your place"), problem).toHaveTextContent("1in the queue");
    }
    await nextCheck();
    expect(screen.queryByText(/cannot be reached/)).not.toBeInTheDocument();
    // A place opens, but question 1 can't be fetched: still not an end, the next check gets it.
    await nextCheck();
    expect(screen.getByRole("heading", { level: 1, name: "Waiting for a place" })).toBeInTheDocument();
    await nextCheck();
    expect(screen.getByRole("heading", { level: 1, name: /cap the discount/ })).toBeInTheDocument();
    expect(playPlaceOpened).toHaveBeenCalledTimes(1);
  });

  it("says the window has closed, and stops checking, when the grace period ends in the waiting room", async () => {
    let over = false;
    const { nextCheck } = await waitingRoom([
      queued(1, 300),
      () => {
        over = true;
        return jsonResponse({ error: { code: "viva_window_closed", message: "This viva's grace period has ended." } }, { status: 409 });
      },
    ], {
      // The scheduled task has not saved it as expired yet.
      "GET /vivas/v2": () => jsonResponse(over ? { ...VIVA, state: "waiting" } : VIVA),
      "GET /me/vivas": () => jsonResponse([]),
    });
    await waitFor(() => expect(stat("Your place")).toHaveTextContent("1in the queue"));
    await nextCheck();
    expect(screen.getByRole("heading", { name: "The viva window has closed" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
    const checks = calls("GET /vivas/v2/queue").length;
    await nextCheck();
    expect(calls("GET /vivas/v2/queue")).toHaveLength(checks);
  });

  it("shows a stopped microphone in the waiting room, before question 1's clock starts", async () => {
    const { user } = await waitingRoom([queued(1, 300)]);
    act(() => setMicrophone("missing"));
    expect(screen.getByRole("heading", { level: 1, name: "Waiting for a place" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/microphone/i);
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("after a reload in the waiting room, says the place is kept and goes back to it", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "waiting" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "GET /vivas/v2/queue": queued(1, 300),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);

    expect(await screen.findByRole("heading", { level: 1, name: "You are still in the queue" })).toBeInTheDocument();
    expect(screen.getByText("Before question 1")).toBeInTheDocument();
    expect(screen.queryByText(/clock kept running/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Go to the waiting room" }));
    await waitFor(() => expect(stat("Your place")).toHaveTextContent("1in the queue"));
    expect(calls("POST /vivas/v2/start")).toHaveLength(0);
  });

  it("starts again with Try again when Start viva did not reach the server", async () => {
    const user = userEvent.setup();
    const starts = [() => Promise.reject(new TypeError("Failed to fetch")), () => jsonResponse(started)];
    let begun = false;
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "POST /vivas/v2/start": () => {
        begun = starts.length === 1;
        return starts.shift()!();
      },
      "GET /vivas/v2/next": () => (begun ? jsonResponse(next()) : conflict("This viva is not currently running.")),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start viva" }));
    await user.click(await screen.findByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("heading", { level: 1, name: /cap the discount/ })).toBeInTheDocument();
    expect(screen.queryByText("This viva is open elsewhere")).not.toBeInTheDocument();
    expect(calls("POST /vivas/v2/start")).toHaveLength(2);
  });

  it("keeps the answer and retries when the connection drops", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-5" }),
      "POST /vivas/v2/start": () => jsonResponse(started),
      "GET /vivas/v2/next": () => jsonResponse(next(turn(), timing({ thinking_seconds: 0 }))),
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

  it("sends a slow first upload again as recorded in time when it is refused as late", async () => {
    const user = userEvent.setup();
    const answers = [() => conflict("The deadline for this answer has passed."), () => heard("in time")];
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "POST /vivas/v2/start": () => jsonResponse(started),
      "GET /vivas/v2/next": () => jsonResponse(next(turn(), timing({ thinking_seconds: 0 }))),
      "POST /vivas/v2/answers": () => answers.shift()!(),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start viva" }));
    await user.click(await screen.findByRole("button", { name: "Done" }));

    expect(await screen.findByText("in time")).toBeInTheDocument();
    expect(savedFlags()).toEqual(["false", "true"]);
    expect(stored.has("v2")).toBe(false);
  });

  it("keeps trying every 10 seconds after 3 tries, never as a first upload again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    let online = false;
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "POST /vivas/v2/start": () => jsonResponse(started),
      "GET /vivas/v2/next": () => jsonResponse(next(turn(), timing({ thinking_seconds: 0 }))),
      "POST /vivas/v2/answers": () => (online ? heard("saved in the end") : Promise.reject(new TypeError("Failed to fetch"))),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start viva" }));
    await user.click(await screen.findByRole("button", { name: "Done" }));
    await screen.findByText("Try 2 of 3");
    await act(() => vi.advanceTimersByTimeAsync(20_500));
    expect(screen.getByText("Not saved yet")).toBeInTheDocument();
    expect(savedFlags()).toEqual(["false", "true", "true"]);

    // By itself, then at once with Try again.
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(savedFlags()).toHaveLength(4);
    online = true;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("saved in the end")).toBeInTheDocument();
    expect(savedFlags()).toEqual(["false", "true", "true", "true", "true"]);
    expect(stored.has("v2")).toBe(false);
  });

  it("says when recording started by the server's clock, so a wrong computer clock does not make it late", async () => {
    const user = userEvent.setup();
    // The server is 3 minutes behind this computer.
    const server = (ms: number) => new Date(Date.now() - 180_000 + ms).toISOString();
    const t = { ...timing({ thinking_seconds: 0, seconds_left: 60 }), shown_at: server(-34_000), answer_deadline: server(60_000) };
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "interrupted" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "GET /vivas/v2/next": () => jsonResponse(next(turn(), t)),
      "POST /vivas/v2/answers": () => heard("ok"),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    await user.click(await screen.findByRole("button", { name: "Done" }));
    await screen.findByText("ok");
    const recordedAt = Date.parse(String((calls("POST /vivas/v2/answers")[0]![1]?.body as FormData).get("recorded_at")));
    expect(Math.abs(recordedAt - (Date.now() - 180_000))).toBeLessThan(5_000);
  });

  it("drops an answer refused as late twice and goes on, rather than saying the viva is open elsewhere", async () => {
    const user = userEvent.setup();
    const nexts: VivaNext[] = [
      next(turn(), timing({ thinking_seconds: 0, seconds_left: 60 })),
      next(turn({ id: "turn-2", index: 2, text: "What does addItem() do with a repeated product?" })),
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
    expect(savedFlags()).toEqual(["false", "true"]);
    expect(stored.has("v2")).toBe(false);
  });

  it("asks once a second, not in a loop, while the server closes a turn whose time is up", async () => {
    const user = userEvent.setup();
    const over = () => jsonResponse(next(turn(), timing({ seconds_left: 0 })));
    const nexts = [over, over, () => jsonResponse(next(turn({ id: "turn-2", index: 2, text: "The next question?" })))];
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "interrupted" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "GET /vivas/v2/next": () => nexts.shift()!(),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    await waitFor(() => expect(calls("GET /vivas/v2/next")).toHaveLength(1));
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(calls("GET /vivas/v2/next")).toHaveLength(1);
    expect(await screen.findByRole("heading", { level: 1, name: "The next question?" }, { timeout: 4000 })).toBeInTheDocument();
  });

  /** A viva on its question, recording, whose tab the server refuses once `taken` is set. */
  async function recordingTab() {
    const user = userEvent.setup();
    const tab = { taken: false };
    const refused = () => conflict("This viva is open in another tab or window.");
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "question_shown" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "old-tab" }),
      "GET /vivas/v2/next": () => (tab.taken ? refused() : jsonResponse(next(turn(), timing({ seconds_left: 40 })))),
      "POST /vivas/v2/events": () => (tab.taken ? refused() : new Response(null, { status: 204 })),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    await screen.findByText("Recording");
    return { user, tab };
  }

  // ---- Report a technical problem (S18).
  const REPORT = "Report a technical problem";
  /** A tab that is recording, on a server that takes the report and pauses the viva. */
  async function reportingTab(answer: Route = () => new Response(null, { status: 204 })) {
    const { user } = await recordingTab();
    const rest = fetchMock.getMockImplementation()!;
    const server = { paused: false };
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/technical-problem")) {
        const response = await answer(init);
        server.paused = response.ok;
        return response;
      }
      if (url.endsWith("/vivas/v2") && server.paused) return jsonResponse({ ...VIVA, state: "paused" });
      return rest(input, init);
    });
    return { user };
  }

  it("asks before reporting a technical problem, and goes on recording when the student changes their mind", async () => {
    const { user } = await reportingTab();
    await user.click(screen.getByRole("button", { name: REPORT }));
    const dialog = await screen.findByRole("alertdialog", { name: "Pause your viva?" });
    expect(dialog).toHaveTextContent("The clock runs until you confirm");

    await user.click(within(dialog).getByRole("button", { name: "Go on with my viva" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByText("Recording")).toBeInTheDocument();
    expect(clipRuns).toBe(true);
    expect(calls("POST /vivas/v2/technical-problem")).toHaveLength(0);
  });

  it("pauses the viva on a report, drops the answer being recorded and leaves fullscreen without logging it", async () => {
    const { user } = await reportingTab();
    const exitFullscreen = vi.fn(async () => {
      document.dispatchEvent(new Event("fullscreenchange"));
    });
    Object.defineProperty(document, "fullscreenElement", { value: document.documentElement, configurable: true });
    Object.defineProperty(document, "exitFullscreen", { value: exitFullscreen, configurable: true });
    try {
      await user.click(screen.getByRole("button", { name: REPORT }));
      await user.click(await screen.findByRole("button", { name: "Report and pause" }));

      const paused = await screen.findByRole("heading", { name: "Your viva is paused" });
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
      await waitFor(() => expect(document.activeElement).toContainElement(paused));
      const [, init] = calls("POST /vivas/v2/technical-problem")[0]!;
      expect(new Headers(init?.headers).get("X-Viva-Tab")).toBe("old-tab");
      expect(calls("POST /vivas/v2/technical-problem")).toHaveLength(1);
      expect(clipRuns).toBe(false);
      expect(stored.size).toBe(0);
      expect(calls("POST /vivas/v2/answers")).toHaveLength(0);
      await waitFor(() => expect(exitFullscreen).toHaveBeenCalled());
      const logged = calls("POST /vivas/v2/events").map(([, sent]) => String(sent?.body));
      expect(logged.join()).not.toContain("fullscreen_exit");
    } finally {
      Reflect.deleteProperty(document, "fullscreenElement");
      Reflect.deleteProperty(document, "exitFullscreen");
    }
  });

  it.each([
    ["the connection drops", () => Promise.reject(new TypeError("offline"))],
    ["the server has an error", () => jsonResponse({}, { status: 502 })],
  ])("says the report was not sent when %s, keeps the viva running, and can send it again", async (_why, fails) => {
    let tries = 0;
    const { user } = await reportingTab(() => (++tries === 1 ? fails() : new Response(null, { status: 204 })));
    await user.click(screen.getByRole("button", { name: REPORT }));
    await user.click(await screen.findByRole("button", { name: "Report and pause" }));

    expect(await screen.findByText(/Your report was not sent, so your viva is still running/)).toBeInTheDocument();
    expect(clipRuns).toBe(true);
    await user.click(screen.getByRole("button", { name: "Report and pause" }));
    expect(await screen.findByText("Your viva is paused")).toBeInTheDocument();
  });

  it("shows where the viva stands when the report is refused", async () => {
    const { user } = await reportingTab(() => conflict("This viva is open in another tab or window."));
    const rest = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) =>
      String(input).endsWith("/next") ? conflict("This viva is open in another tab or window.") : rest(input, init),
    );
    await user.click(screen.getByRole("button", { name: REPORT }));
    await user.click(await screen.findByRole("button", { name: "Report and pause" }));
    expect(await screen.findByRole("heading", { level: 1, name: "This viva is open elsewhere" })).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: REPORT })).not.toBeInTheDocument();
  });

  it("does not end the answer with Space while the report is being confirmed", async () => {
    const { user } = await reportingTab();
    await user.click(screen.getByRole("button", { name: REPORT }));
    const dialog = await screen.findByRole("alertdialog");
    act(() => dialog.focus());
    await user.keyboard(" ");
    expect(clipRuns).toBe(true);
  });

  it("offers the report where the microphone stopped", async () => {
    await recordingTab();
    const rest = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => (String(input).endsWith("/answers") ? heard("half an ans") : rest(input, init)));
    act(() => setMicrophone("missing"));
    await screen.findByRole("heading", { level: 1, name: "Your microphone stopped" }, { timeout: 5000 });
    expect(screen.getByText(/If it does not come back, report it/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: REPORT })).toHaveLength(1);
  }, 10_000);

  it("offers the report after a reload with a broken microphone, when Continue viva can't be pressed", async () => {
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "interrupted" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await screen.findByRole("button", { name: "Continue viva" });
    act(() => setMicrophone("blocked"));
    expect(screen.getByRole("button", { name: "Continue viva" })).toBeDisabled();
    expect(screen.getByRole("button", { name: REPORT })).toBeEnabled();
  });

  it.each(["mic_check", "waiting"] as const)("has nothing to report before question 1 (%s)", async (state) => {
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await screen.findByRole("button", { name: state === "waiting" ? "Go to the waiting room" : "Start viva" });
    expect(screen.queryByRole("button", { name: REPORT })).not.toBeInTheDocument();
  });

  it("stops the older tab when its events are refused, without waiting for the answer", async () => {
    const { tab } = await recordingTab();
    tab.taken = true;
    // Coming back to this tab.
    document.dispatchEvent(new Event("visibilitychange"));
    expect(await screen.findByRole("heading", { level: 1, name: "This viva is open elsewhere" })).toBeInTheDocument();
    expect(release).toHaveBeenCalled();
    expect(calls("POST /vivas/v2/answers")).toHaveLength(0);
  });

  it("stops the older tab as soon as another tab of this browser attaches", async () => {
    const { tab } = await recordingTab();
    tab.taken = true;
    const other = new BroadcastChannel("vivacode:viva:v2");
    other.postMessage("attached");
    expect(await screen.findByRole("heading", { level: 1, name: "This viva is open elsewhere" })).toBeInTheDocument();
    // It asked the server, which logs the second tab.
    expect(calls("GET /vivas/v2/next")).toHaveLength(2);
    other.close();
  });

  it("does not end the answer when Space presses another control", async () => {
    const { user } = await recordingTab();
    Object.defineProperty(document, "fullscreenElement", { value: null, configurable: true });
    act(() => void document.dispatchEvent(new Event("fullscreenchange")));
    Reflect.deleteProperty(document, "fullscreenElement");
    screen.getByRole("button", { name: "Go back to fullscreen" }).focus();
    await user.keyboard(" ");
    expect(screen.getByText("Recording")).toBeInTheDocument();
    expect(calls("POST /vivas/v2/answers")).toHaveLength(0);
  });

  it("warns after 10 seconds without speech, keeps recording, and stops warning once it hears the student", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await recordingTab();
    const bar = screen.getByRole("contentinfo", { name: "Your answer" });
    const warning = "We can't hear you. Check that your microphone isn't muted.";
    await act(() => vi.advanceTimersByTimeAsync(8_000));
    expect(within(bar).queryByText(warning)).not.toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(within(bar).getByRole("status")).toHaveTextContent(warning);

    // Past 30 seconds the answer still runs, on the same clock.
    await act(() => vi.advanceTimersByTimeAsync(21_000));
    expect(within(bar).getByText("Recording")).toBeInTheDocument();
    expect(calls("POST /vivas/v2/answers")).toHaveLength(0);

    act(() => setLevel(0.5));
    expect(within(bar).queryByText(warning)).not.toBeInTheDocument();
    // A silence later in the answer is thinking, not a muted microphone.
    act(() => setLevel(0));
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    expect(within(bar).queryByText(warning)).not.toBeInTheDocument();
  });

  it("says at once when the microphone stops before the answer, and carries on when it is back", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "POST /vivas/v2/start": () => jsonResponse(started),
      "GET /vivas/v2/next": () => jsonResponse(next()),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start viva" }));
    await screen.findByText("Thinking time");
    act(() => setMicrophone("missing"));

    expect(await screen.findByRole("heading", { level: 1, name: "Your microphone stopped" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The clock is running");
    expect(screen.getByRole("button", { name: "Carry on" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Check the microphone" }));
    await user.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByText("Thinking time")).toBeInTheDocument();
    expect(speak).toHaveBeenCalledTimes(1);
  });

  it("saves the answer up to where the microphone stopped, then holds the next question", async () => {
    const { user } = await recordingTab();
    const events = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => (String(input).endsWith("/answers") ? heard("half an ans") : events(input, init)));
    act(() => setMicrophone("missing"));

    expect(await screen.findByText("half an ans")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { level: 1, name: "Your microphone stopped" }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("its clock has not started");
    // The next question, and its clock, wait until the student carries on.
    expect(calls("GET /vivas/v2/next")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Check the microphone" }));
    await user.click(screen.getByRole("button", { name: "Carry on" }));
    await waitFor(() => expect(calls("GET /vivas/v2/next")).toHaveLength(2));
  }, 10_000);

  it("leaves the paused screen by itself once the lecturer continues the viva", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const answers = [
      () => jsonResponse({ ...VIVA, state: "paused" }),
      () => jsonResponse({ error: { code: "conflict", message: "One failed check." } }, { status: 409 }),
      () => jsonResponse({ ...VIVA, state: "interrupted" }),
    ];
    backend({
      "GET /vivas/v2": () => (answers.length > 1 ? answers.shift()! : answers[0]!)(),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    expect(await screen.findByText("Your viva is paused")).toBeInTheDocument();
    expect(calls("POST /vivas/v2/attach")).toHaveLength(0);

    await act(() => vi.advanceTimersByTimeAsync(5_100));
    expect(calls("GET /vivas/v2")).toHaveLength(2);
    expect(screen.getByText("Your viva is paused")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(5_100));
    expect(await screen.findByRole("button", { name: "Continue viva" })).toBeInTheDocument();
  });

  it("says a paused viva has been removed once its data is deleted, stops checking and drops the kept answer", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    stored.set("v2", { audio: new Blob(["voice"]), meta: {} });
    const answers = [() => jsonResponse({ ...VIVA, state: "paused" }), notFound];
    backend({ "GET /vivas/v2": () => (answers.length > 1 ? answers.shift()! : answers[0]!)() });
    renderWithProviders(<VivaSession vivaId="v2" />);
    expect(await screen.findByText("Your viva is paused")).toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(5_100));
    expect(await screen.findByRole("heading", { name: "This viva has been removed" })).toBeInTheDocument();
    // A student removed from the course gets the same 404, and their data is kept.
    expect(screen.getByText(/^You may no longer be in this course, or your viva data was deleted\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to your vivas" })).toHaveAttribute("href", "/home");
    expect(stored.has("v2")).toBe(false);
    await act(() => vi.advanceTimersByTimeAsync(20_000));
    expect(calls("GET /vivas/v2")).toHaveLength(2);
  });

  /** A viva on question 1 whose data the lecturer then deletes: from `deleted()` on, every call is a 404. */
  async function onQuestionOne() {
    const user = userEvent.setup();
    let gone = false;
    const or404 = (route: Route): Route => (init) => (gone ? notFound() : route(init));
    backend({
      "GET /vivas/v2": or404(() => jsonResponse({ ...VIVA, state: "question_shown" })),
      "POST /vivas/v2/attach": or404(() => jsonResponse({ tab_token: "tab-1" })),
      "GET /vivas/v2/next": or404(() => jsonResponse(next())),
      "POST /vivas/v2/answers": or404(() => heard("x")),
      "POST /vivas/v2/events": or404(() => new Response(null, { status: 204 })),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    await user.click(await screen.findByRole("button", { name: "Start answering now" }));
    return { user, deleted: () => void (gone = true) };
  }

  it("says the viva has been removed when it is deleted before the answer is sent, and keeps no recording", async () => {
    const { user, deleted } = await onQuestionOne();
    deleted();
    await user.click(screen.getByRole("button", { name: "Done" }));

    expect(await screen.findByRole("heading", { name: "This viva has been removed" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
    expect(calls("POST /vivas/v2/answers")).toHaveLength(1);
    await waitFor(() => expect(stored.has("v2")).toBe(false));
  });

  it("notices during a question that the viva was deleted, from its refused events", async () => {
    const { deleted } = await onQuestionOne();
    deleted();
    act(() => {
      window.dispatchEvent(new Event("blur"));
      document.dispatchEvent(new Event("visibilitychange"));
    });

    expect(await screen.findByRole("heading", { name: "This viva has been removed" })).toBeInTheDocument();
    expect(calls("POST /vivas/v2/answers")).toHaveLength(0);
  });

  it("ends an attempt that was reset meanwhile: leaves fullscreen, keeps no recording, and says where to go", async () => {
    const user = userEvent.setup();
    let reset = false;
    const orConflict = (route: Route): Route => (init) => (reset ? conflict("This viva is open in another tab.") : route(init));
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: reset ? "reset" : "question_shown" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-1" }),
      "GET /vivas/v2/next": orConflict(() => jsonResponse(next())),
      "POST /vivas/v2/answers": orConflict(() => heard("x")),
      "POST /vivas/v2/events": orConflict(() => new Response(null, { status: 204 })),
      "GET /me/vivas": () => jsonResponse([]),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    await user.click(await screen.findByRole("button", { name: "Start answering now" }));

    const exitFullscreen = vi.fn(() => Promise.resolve());
    Object.defineProperty(document, "fullscreenElement", { value: document.body, configurable: true });
    Object.defineProperty(document, "exitFullscreen", { value: exitFullscreen, configurable: true });
    try {
      reset = true;
      await user.click(screen.getByRole("button", { name: "Done" }));
      expect(await screen.findByRole("heading", { name: "This attempt has ended" })).toBeInTheDocument();
      expect(
        screen.getByText(
          "Your viva was reset, so you will take it again in a new attempt. Your home page shows when you can start it, and you get an email when it opens.",
        ),
      ).toBeInTheDocument();
      await waitFor(() => expect(stored.has("v2")).toBe(false));
      expect(exitFullscreen).toHaveBeenCalled();
    } finally {
      Reflect.deleteProperty(document, "fullscreenElement");
      Reflect.deleteProperty(document, "exitFullscreen");
    }
  });

  it("stops this tab when the viva is opened in another one", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "question_shown" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "old-tab" }),
      "POST /vivas/v2/events": () => jsonResponse({ error: { code: "conflict", message: "Open in another tab." } }, { status: 409 }),
      "GET /vivas/v2/next": () => jsonResponse({ error: { code: "conflict", message: "Open in another tab." } }, { status: 409 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    expect(await screen.findByRole("heading", { level: 1, name: "This viva is open elsewhere" })).toBeInTheDocument();
    expect(screen.getByText("Stopped in this tab")).toBeInTheDocument();
  });

  it("shows a problem when this tab gets no token, and starts nothing", async () => {
    const user = userEvent.setup();
    let attached = false;
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () =>
        attached
          ? jsonResponse({ tab_token: "tab-1" })
          : jsonResponse({ error: { code: "not_found", message: "Not found." } }, { status: 404 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    expect(await screen.findByText("Your viva could not go on")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start viva" })).not.toBeInTheDocument();
    expect(calls("GET /vivas/v2/next")).toHaveLength(0);

    attached = true;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Start viva" })).toBeInTheDocument();
  });

  it("shows the server's reason when attaching is refused, not that the viva is open elsewhere", async () => {
    backend({
      "GET /vivas/v2": () => jsonResponse(VIVA),
      "POST /vivas/v2/attach": () =>
        jsonResponse({ error: { code: "conflict", message: "This viva cannot be attached in its current state." } }, { status: 409 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    expect(await screen.findByText("This viva cannot be attached in its current state.")).toBeInTheDocument();
    expect(screen.queryByText("This viva is open elsewhere")).not.toBeInTheDocument();
  });

  it("sends leaving the tab and the window with the guide's event types", async () => {
    const user = userEvent.setup();
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "interrupted" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-7" }),
      "GET /vivas/v2/next": () => jsonResponse(next(turn(), timing({ seconds_left: 40 }))),
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    await screen.findByRole("heading", { level: 1, name: /cap the discount/ });

    window.dispatchEvent(new Event("blur"));
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    document.dispatchEvent(new Event("visibilitychange"));
    hidden.mockRestore();

    // Only these: the server counts the reload itself, when the tab attaches.
    await waitFor(() => expect(calls("POST /vivas/v2/events")).toHaveLength(1));
    const batch = JSON.parse(String(calls("POST /vivas/v2/events")[0]![1]?.body)) as {
      events: { type: string; turn_id?: string | null }[];
    };
    expect(batch.events.map((event) => event.type)).toEqual(["blur", "tab_hidden"]);
    expect(batch.events[0]!.turn_id).toBe("turn-1");
  });

  it("shows Submitted when the server has no turn because the viva was finished elsewhere", async () => {
    const user = userEvent.setup();
    let finished = false;
    backend({
      "GET /vivas/v2": () => jsonResponse(finished ? { ...VIVA, state: "scoring" } : { ...VIVA, state: "deciding" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-8" }),
      "POST /vivas/v2/events": () => jsonResponse({ error: { code: "conflict", message: "Events can only be recorded while the viva is running." } }, { status: 409 }),
      "GET /vivas/v2/next": () => {
        finished = true;
        return jsonResponse(noTurn("scoring"));
      },
      "GET /me/vivas": () => jsonResponse([]),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2/done"));
    expect(calls("POST /vivas/v2/finish")).toHaveLength(0);
  });

  it("shows the AI-down pause message and resumes on Try again", async () => {
    const user = userEvent.setup();
    let available = false;
    backend({
      "GET /vivas/v2": () => jsonResponse({ ...VIVA, state: "deciding" }),
      "POST /vivas/v2/attach": () => jsonResponse({ tab_token: "tab-9" }),
      "GET /vivas/v2/next": () => {
        if (!available) {
          return jsonResponse(
            {
              error: {
                code: "ai_unavailable",
                message: "The viva is paused for a moment while the AI reconnects. Your time is not running. Press Try again to continue.",
              },
            },
            { status: 503 },
          );
        }
        return jsonResponse(next());
      },
      "POST /vivas/v2/events": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<VivaSession vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Continue viva" }));
    expect(
      await screen.findByText(/paused for a moment while the AI reconnects/i),
    ).toBeInTheDocument();
    // A short pause, not the end of the viva; and the keyboard is on Try again.
    expect(screen.getByRole("heading", { name: /A short pause/ })).toBeInTheDocument();
    expect(screen.queryByText("Your viva could not go on")).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Your answers so far are saved");
    expect(screen.getByRole("button", { name: "Try again" })).toHaveFocus();

    available = true;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { level: 1, name: /cap the discount/ })).toBeInTheDocument();
    expect(calls("GET /vivas/v2/next")).toHaveLength(2);
  });

  const aiDown = () =>
    jsonResponse(
      { error: { code: "ai_unavailable", message: "The viva is paused for a moment while the AI reconnects." } },
      { status: 503 },
    );

  /** Answers question 1 of 8 in a tab whose later GET /next calls get `nexts`, in order (then the last one again). */
  async function answered(nexts: Route[], transcript = "my answer") {
    const { user } = await recordingTab();
    const before = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/answers")) return heard(transcript);
      if (url.endsWith("/next")) return (nexts.length > 1 ? nexts.shift()! : nexts[0]!)(init);
      return before(input, init);
    });
    await user.click(screen.getByRole("button", { name: "Done" }));
    return user;
  }

  it("says the next question is on its way when the server takes longer than the 3 seconds", async () => {
    await answered([() => new Promise<Response>(() => {})]);
    expect(await screen.findByText(/^Next question in/)).toBeInTheDocument();
    expect(await screen.findByText("Getting the next question…", {}, { timeout: 6000 })).toBeInTheDocument();
    expect(screen.queryByText(/^Next question in/)).not.toBeInTheDocument();
    // The student can still read what was heard.
    expect(screen.getByText("my answer")).toBeInTheDocument();
  }, 10_000);

  it("does not blame the student's connection when the server answers with an error of its own", async () => {
    // What a proxy gives when the server takes too long: a 500 with no JSON.
    await answered([() => new Response("Internal Server Error", { status: 500 })]);
    expect(await screen.findByText(/Something went wrong on our side/, {}, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByText(/Check your connection/)).not.toBeInTheDocument();
  }, 10_000);

  it("after an AI outage, does not start the next question's clock while the microphone is gone", async () => {
    const user = await answered([aiDown, () => jsonResponse(next(turn({ id: "turn-2", index: 2, text: "The next question?" })))]);
    await screen.findByRole("heading", { name: /A short pause/ }, { timeout: 5000 });
    const asked = calls("GET /vivas/v2/next").length;
    act(() => setMicrophone("missing"));
    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Your microphone stopped" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("its clock has not started");
    expect(calls("GET /vivas/v2/next")).toHaveLength(asked);
    await user.click(screen.getByRole("button", { name: "Check the microphone" }));
    await user.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByRole("heading", { level: 1, name: "The next question?" })).toBeInTheDocument();
  }, 10_000);

  it("says the time is over and the saved answers are submitted when the grace period ends mid-viva", async () => {
    await answered([
      () => jsonResponse({ error: { code: "viva_window_closed", message: "This viva's grace period has ended." } }, { status: 409 }),
    ]);
    expect(await screen.findByRole("heading", { name: /The time for this viva is over/ }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("submitted for you");
  }, 10_000);

  it("says whether the microphone is back after each check, and keeps the keyboard on the next step", async () => {
    const { user } = await recordingTab();
    const events = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => (String(input).endsWith("/answers") ? heard("half an ans") : events(input, init)));
    act(() => setMicrophone("missing"));
    const check = await screen.findByRole("button", { name: "Check the microphone" }, { timeout: 5000 });
    expect(check).toHaveFocus();

    const said = () => screen.getAllByRole("status").map((el) => el.textContent).join(" ");
    micCheckGives = "missing";
    await user.click(check);
    expect(said()).toContain("No microphone was found");
    micCheckGives = "blocked";
    await user.click(check);
    expect(said()).toContain("still blocked");
    expect(screen.getByRole("button", { name: "Carry on" })).toBeDisabled();

    micCheckGives = "ready";
    await user.click(check);
    expect(said()).toContain("Your microphone works again");
    expect(screen.getByRole("button", { name: "Carry on" })).toHaveFocus();
  }, 10_000);

  it("says a spoken answer is saved, not that nothing was heard, when it could not be turned into text", async () => {
    micLevel = 1;
    await answered([() => new Promise<Response>(() => {})], "");
    expect(await screen.findByText(/Your answer is saved, but it could not be turned into text/)).toBeInTheDocument();
    expect(screen.queryByText("Nothing was heard.")).not.toBeInTheDocument();
  });

  it("says nothing was heard for a silent answer", async () => {
    await answered([() => new Promise<Response>(() => {})], "");
    expect(await screen.findByText("Nothing was heard.")).toBeInTheDocument();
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
