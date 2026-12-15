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
  attempt: 1,
  assignment: { id: "a2", title: "Assignment 2" },
  course: { id: "c1", code: "ISYS2101", name: "Software Engineering Project", retention_until: "2027-05-31" },
  closes_at: "2026-11-21T16:59:00Z",
  reviewers: { lecturers: ["Lecturer 1"], tutors: true },
  vertex_ai: false,
  consent: { version: "2026-11-v1", given_at: "2026-11-16T10:00:00Z" },
  mic_check: { tries_left: 3, confirmed: false, last: null },
  mic_check_sentence: "I am ready to start my viva for Assignment 2.",
  submitted: null,
  survey_sent: false,
  timings: { questions: 8, follow_ups_per_viva: 6, thinking_seconds: 10, answer_seconds: 90, standard_minutes: 17, longest_minutes: 27 },
};

function serve(...bodies: [unknown, number?][]) {
  for (const [body, status] of bodies) fetchMock.mockResolvedValueOnce(jsonResponse(body, { status: status ?? 200 }));
}
const step = (n: number) => screen.getByRole("region", { name: new RegExp(`^Step ${n}:`) });

describe("MicCheck", () => {
  it("records the sentence, shows the transcript, and continues once it looks right", async () => {
    const user = userEvent.setup();
    const transcript = "I am ready to start my viva for assignment two.";
    const heard: MicCheckOut = { id: "v2", transcript, segments: [{ start: 0, end: 2.4, text: transcript }], tries_left: 2 };
    const done: MicCheckConfirmOut = { id: "v2", confirmed_at: "2026-11-16T10:05:00Z" };
    const confirmed = { ...VIVA, mic_check: { tries_left: 2, confirmed: true, last: { transcript } } };
    serve([VIVA], [heard], [VIVA], [done], [confirmed]);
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
    expect(await within(step(3)).findByText("I am ready to start my viva for assignment two.")).toBeInTheDocument();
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
    const confirmCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/mic-check/confirm"))!;
    expect(confirmCall[1]?.body).toBeUndefined();
  });

  it("asks for another try when nothing was heard", async () => {
    const user = userEvent.setup();
    serve([VIVA], [{ id: "v2", transcript: "", segments: [], tries_left: 2 }], [VIVA]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "Start recording" }));
    expect(await screen.findByText(/We did not hear anything/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Looks right" })).not.toBeInTheDocument();
    expect(within(step(3)).getByRole("button", { name: "Try again" })).toBeEnabled();
  });

  it("keeps the last transcript over a reload, and after the last try only suggests what to change", async () => {
    serve([{ ...VIVA, mic_check: { tries_left: 0, confirmed: false, last: { transcript: "I am ready to start my fever." } } }]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    expect(await screen.findByText("I am ready to start my fever.")).toBeInTheDocument();
    expect(within(step(3)).getByRole("button", { name: "Try again" })).toBeDisabled();
    expect(step(3)).toHaveTextContent("No tries left");
    expect(step(3)).toHaveTextContent("try another microphone or browser (Chrome, Edge or Firefox)");
    expect(screen.getByRole("button", { name: "Looks right" })).toBeEnabled();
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
    serve([{ ...VIVA, mic_check: { tries_left: 2, confirmed: true, last: null } }]);
    renderWithProviders(<MicCheck vivaId="v2" />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2"));
  });
});
