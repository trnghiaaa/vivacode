import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MicCheck } from "@/features/viva/mic-check";
import type { MicStatus } from "@/lib/audio/microphone";
import type { MicCheckConfirmOut, MicCheckOut, StudentViva } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

// The browser's microphone is faked: allowed or not, and a recording that ends at once.
const mic = {
  status: "ready" as MicStatus,
  stream: {} as MediaStream,
  devices: [] as { id: string; label: string }[],
  deviceId: null as string | null,
  choose: vi.fn(),
  retry: vi.fn(),
};
let finishClip: (clip: Blob) => void = () => {};
vi.mock("@/lib/audio/microphone", () => ({
  useMicrophone: () => mic,
  useClipRecorder: (_stream: unknown, _max: number, onDone: (clip: Blob) => void) => {
    finishClip = onDone;
    return { recording: false, start: () => finishClip(new Blob(["voice"], { type: "audio/webm" })), stop: vi.fn() };
  },
}));
vi.mock("@/lib/audio/level-meter", async (original) => ({
  ...(await original<typeof import("@/lib/audio/level-meter")>()),
  useAudioLevel: () => 0.5,
}));

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  mic.status = "ready";
  mic.devices = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
  router.replace.mockReset();
  mic.retry.mockReset();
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
  mic_check: { tries_left: 3, confirmed: false, last_transcript: null },
  mic_check_sentence: "I am ready to start my viva for Assignment 2.",
  submitted: null,
  survey_sent: false,
  timings: { questions: 8, follow_ups_per_viva: 6, thinking_seconds: 10, answer_seconds: 90, standard_minutes: 17, longest_minutes: 27 },
};

function serve(...bodies: [unknown, number?][]) {
  for (const [body, status] of bodies) fetchMock.mockResolvedValueOnce(jsonResponse(body, { status: status ?? 200 }));
}
const step = (n: number) => screen.getByRole("region", { name: new RegExp(`^Step ${n}:`) });
const calls = (path: string) => fetchMock.mock.calls.filter(([u]) => String(u) === `/api/v1/vivas/v2${path}`);

/** POST /vivas/{id}/mic-check, exactly as the server answers (MicCheckOut): no clip id. */
const heard = (transcript: string, triesLeft: number): MicCheckOut => ({
  id: "v2",
  transcript,
  segments: transcript ? [{ start: 0, end: 2.4, text: transcript }] : [],
  tries_left: triesLeft,
});
/** The viva as GET /vivas/{id} returns it after a try. */
const after = (transcript: string, triesLeft: number, confirmed = false): StudentViva => ({
  ...VIVA,
  mic_check: { tries_left: triesLeft, confirmed, last_transcript: transcript },
});
const CONFIRMED: MicCheckConfirmOut = { id: "v2", confirmed_at: "2026-11-16T10:05:00Z" };
const refused = (code: string, message: string, status: number): [unknown, number] => [{ error: { code, message } }, status];

const RIGHT = "I am ready to start my viva for assignment two.";
const WRONG = "I am ready to start my fever.";

describe("MicCheck", () => {
  it("records the sentence, shows the transcript, and continues once it looks right", async () => {
    const user = userEvent.setup();
    serve([VIVA], [heard(RIGHT, 2)], [after(RIGHT, 2)], [CONFIRMED], [after(RIGHT, 2, true)]);
    renderWithProviders(<MicCheck vivaId="v2" />);

    expect(await screen.findByRole("heading", { level: 1, name: "Check your microphone" })).toBeInTheDocument();
    expect(step(1)).toHaveTextContent("Allowed in this browser.");
    expect(step(1)).toHaveTextContent("Done");
    expect(step(2)).toHaveTextContent("“I am ready to start my viva for Assignment 2.”");
    expect(within(step(2)).getByRole("img", { name: "Microphone level: medium" })).toBeInTheDocument();
    expect(step(3)).toHaveTextContent("Next");
    const proceed = screen.getByRole("button", { name: "Continue to the viva" });
    expect(proceed).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Start recording" }));
    expect(await within(step(3)).findByText(RIGHT)).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[1]!;
    expect(url).toBe("/api/v1/vivas/v2/mic-check");
    expect(init?.method).toBe("POST");
    expect((init?.body as FormData).get("file")).toBeInstanceOf(File);
    expect(step(3)).toHaveTextContent("2 tries left");
    expect(proceed).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Looks right" }));
    expect(screen.getByRole("button", { name: "Confirmed" })).toHaveAttribute("aria-pressed", "true");
    await user.click(proceed);

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2"));
    // Confirm takes no body: the server confirms the latest transcript.
    const [confirmCall] = calls("/mic-check/confirm");
    expect(confirmCall![1]?.method).toBe("POST");
    expect(confirmCall![1]?.body).toBeUndefined();
  });

  it("records again after a bad transcript, and confirms the new one", async () => {
    const user = userEvent.setup();
    serve([VIVA], [heard(WRONG, 2)], [after(WRONG, 2)], [heard(RIGHT, 1)], [after(RIGHT, 1)], [CONFIRMED], [after(RIGHT, 1, true)]);
    renderWithProviders(<MicCheck vivaId="v2" />);

    await user.click(await screen.findByRole("button", { name: "Start recording" }));
    expect(await within(step(3)).findByText(WRONG)).toBeInTheDocument();
    await user.click(within(step(3)).getByRole("button", { name: "Try again" }));

    expect(await within(step(3)).findByText(RIGHT)).toBeInTheDocument();
    expect(within(step(3)).queryByText(WRONG)).not.toBeInTheDocument();
    expect(step(3)).toHaveTextContent("1 try left");
    expect(calls("/mic-check")).toHaveLength(2);

    await user.click(screen.getByRole("button", { name: "Looks right" }));
    await user.click(screen.getByRole("button", { name: "Continue to the viva" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2"));
    expect(calls("/mic-check/confirm")[0]![1]?.body).toBeUndefined();
  });

  it("stops offering a new recording once tries_left reaches 0, and still lets the last transcript be confirmed", async () => {
    const user = userEvent.setup();
    serve([after(WRONG, 1)], [heard(WRONG, 0)], [after(WRONG, 0)]);
    renderWithProviders(<MicCheck vivaId="v2" />);

    await user.click(within(await screen.findByRole("region", { name: /^Step 3:/ })).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(step(3)).toHaveTextContent("No tries left"));
    expect(within(step(3)).getByRole("button", { name: "Try again" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Start recording" })).not.toBeInTheDocument();
    expect(step(3)).toHaveTextContent("That was the last try.");
    expect(screen.getByRole("button", { name: "Looks right" })).toBeEnabled();
  });

  it("asks for another try when nothing was heard", async () => {
    const user = userEvent.setup();
    serve([VIVA], [heard("", 2)], [after("", 2)]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start recording" }));
    expect(await screen.findByText(/We did not hear anything/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Looks right" })).not.toBeInTheDocument();
    expect(within(step(3)).getByRole("button", { name: "Try again" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Continue to the viva" })).toBeDisabled();
  });

  it("treats a transcript of only punctuation as nothing heard", async () => {
    const user = userEvent.setup();
    serve([VIVA], [heard(" .", 2)], [after(" .", 2)]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start recording" }));
    expect(await screen.findByText(/We did not hear anything/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Looks right" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue to the viva" })).toBeDisabled();
  });

  it("keeps the last transcript over a reload, and after the last try only suggests what to change", async () => {
    serve([after(WRONG, 0)]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    expect(await screen.findByText(WRONG)).toBeInTheDocument();
    expect(within(step(3)).getByRole("button", { name: "Try again" })).toBeDisabled();
    expect(step(3)).toHaveTextContent("No tries left");
    expect(step(3)).toHaveTextContent("try another microphone or browser (Chrome, Edge or Firefox)");
    expect(screen.getByRole("button", { name: "Looks right" })).toBeEnabled();
  });

  it("does not count a try the AI service could not transcribe, and shows the transcript before it again", async () => {
    const user = userEvent.setup();
    serve([after(WRONG, 2)], refused("ai_unavailable", "AI services are temporarily unavailable.", 503));
    renderWithProviders(<MicCheck vivaId="v2" />);

    await user.click(within(await screen.findByRole("region", { name: /^Step 3:/ })).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "We could not check your recording just now. That try was not counted. Try again in a minute.",
    );
    expect(within(step(3)).getByText(WRONG)).toBeInTheDocument();
    expect(step(3)).toHaveTextContent("2 tries left");
    expect(within(step(3)).getByRole("button", { name: "Try again" })).toBeEnabled();
    // Not a stale viva: nothing to reload.
    expect(calls("")).toHaveLength(1);
  });

  it("says a clip that is too large was not counted, and lets the student record again", async () => {
    const user = userEvent.setup();
    serve([VIVA], refused("file_too_large", "Audio files must be 5 MB or smaller.", 413));
    renderWithProviders(<MicCheck vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start recording" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That recording was too large to send. That try was not counted.");
    expect(screen.getByRole("button", { name: "Start recording" })).toBeEnabled();
    expect(step(3)).toHaveTextContent("The transcript of your recording appears here.");
  });

  it("says a clip the server could not read was not counted", async () => {
    const user = userEvent.setup();
    serve([VIVA], refused("validation_error", "The audio file is empty.", 422));
    renderWithProviders(<MicCheck vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start recording" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not read that recording. That try was not counted.");
  });

  it("shows the server's reason on a conflict and reloads the viva, which knows no tries are left", async () => {
    const user = userEvent.setup();
    serve([after(WRONG, 1)], refused("conflict", "No microphone check attempts remain.", 409), [after(WRONG, 0)]);
    renderWithProviders(<MicCheck vivaId="v2" />);

    await user.click(within(await screen.findByRole("region", { name: /^Step 3:/ })).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No microphone check attempts remain.");
    await waitFor(() => expect(step(3)).toHaveTextContent("No tries left"));
    expect(within(step(3)).getByRole("button", { name: "Try again" })).toBeDisabled();
    expect(within(step(3)).getByText(WRONG)).toBeInTheDocument();
    expect(calls("")).toHaveLength(2);
  });

  it("reloads the viva when confirming is refused, and follows it when another tab already confirmed", async () => {
    const user = userEvent.setup();
    serve(
      [after(RIGHT, 2)],
      refused("conflict", "Consent is required before confirming the microphone check.", 409),
      [after(RIGHT, 2, true)],
    );
    renderWithProviders(<MicCheck vivaId="v2" />);

    await user.click(await screen.findByRole("button", { name: "Looks right" }));
    await user.click(screen.getByRole("button", { name: "Continue to the viva" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2"));
  });

  it("says the window has closed when a try comes too late, and shows the closed viva", async () => {
    const user = userEvent.setup();
    serve([VIVA], refused("viva_window_closed", "This viva's window has closed.", 409), [{ ...VIVA, state: "expired" }]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start recording" }));
    expect(await screen.findByRole("heading", { name: "The viva window has closed" })).toBeInTheDocument();
  });

  it("says the viva has been removed when it is gone during a try", async () => {
    const user = userEvent.setup();
    serve([VIVA], refused("not_found", "Not found.", 404), refused("not_found", "Not found.", 404));
    renderWithProviders(<MicCheck vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start recording" }));
    expect(await screen.findByRole("heading", { name: "This viva has been removed" })).toBeInTheDocument();
  });

  it("keeps Try again off until the microphone is ready, so a try never clears the transcript for nothing", async () => {
    mic.status = "asking";
    serve([after(WRONG, 2)]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    expect(await within(await screen.findByRole("region", { name: /^Step 3:/ })).findByText(WRONG)).toBeInTheDocument();
    expect(within(step(3)).getByRole("button", { name: "Try again" })).toBeDisabled();
    expect(step(1)).toHaveTextContent("Your browser is asking to use the microphone.");
  });

  it("explains how to allow a blocked microphone, and asks again", async () => {
    mic.status = "blocked";
    serve([VIVA]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    expect(await screen.findByText(/The microphone is blocked for this site/)).toBeInTheDocument();
    expect(step(1)).toHaveTextContent("Chrome or Edge: click the icon at the left of the address bar");
    expect(step(1)).toHaveTextContent("Blocked");
    expect(screen.queryByRole("button", { name: "Start recording" })).not.toBeInTheDocument();
    await userEvent.setup().click(within(step(1)).getByRole("button", { name: "Try again" }));
    expect(mic.retry).toHaveBeenCalled();
  });

  it("lists the microphones when there are several", async () => {
    mic.devices = [
      { id: "usb", label: "Headset microphone (USB)" },
      { id: "built-in", label: "Built-in microphone" },
    ];
    mic.deviceId = "usb";
    serve([VIVA]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    await userEvent.setup().selectOptions(await screen.findByRole("combobox", { name: "Microphone" }), "Built-in microphone");
    expect(mic.choose).toHaveBeenCalledWith("built-in");
  });

  it("sends a viva whose mic check is already confirmed on to the viva", async () => {
    serve([after(RIGHT, 2, true)]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2"));
  });
});
