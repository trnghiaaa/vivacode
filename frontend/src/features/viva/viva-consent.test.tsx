import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VivaConsent } from "@/features/viva/viva-consent";
import type { StudentViva, VivaConsentOut } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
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

const VIVA: StudentViva = {
  id: "v2",
  state: "ready",
  mode: "voice",
  attempt: 1,
  assignment: { id: "a2", title: "Assignment 2" },
  course: { id: "c1", code: "ISYS2101", name: "Software Engineering Project", retention_until: "2027-05-31" },
  closes_at: "2026-11-21T16:59:00Z",
  reviewers: { lecturers: ["Lecturer 1"], tutors: true },
  vertex_ai: false,
  consent: { version: "2026-11-v1", given_at: null },
  mic_check: { tries_left: 3, confirmed: false, last_transcript: null },
  mic_check_sentence: "I am ready to start my viva for Assignment 2.",
  submitted: null,
  survey_sent: false,
  timings: { questions: 8, follow_ups_per_viva: 6, thinking_seconds: 10, answer_seconds: 90, standard_minutes: 17, longest_minutes: 27 },
};

/** POST /vivas/{id}/consent and /decline-consent, exactly as the server answers (VivaConsentOut). */
const answer = (state: string, givenAt: string | null = null): VivaConsentOut => ({
  id: "v2",
  state,
  consent: { version: givenAt ? "2026-11-v1" : null, given_at: givenAt },
});
const refused = (code: string, message: string, status: number): [unknown, number] => [{ error: { code, message } }, status];

/** Answers each call in turn; records the requests. */
function serve(...bodies: [unknown, number?][]) {
  for (const [body, status] of bodies) fetchMock.mockResolvedValueOnce(jsonResponse(body, { status: status ?? 200 }));
}
const call = (i: number) => {
  const [url, init] = fetchMock.mock.calls[i]!;
  return { url: String(url), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined };
};

describe("VivaConsent", () => {
  it("explains what is recorded, who processes and reviews it, and when it is deleted", async () => {
    serve([VIVA]);
    renderWithProviders(<VivaConsent vivaId="v2" />);

    expect(await screen.findByRole("heading", { level: 1, name: "What happens to your answers" })).toBeInTheDocument();
    expect(screen.getByText("Assignment 2 viva · before you start")).toBeInTheDocument();
    expect(screen.getByText("Before you start")).toBeInTheDocument();
    const terms = screen.getAllByRole("term").map((dt) => dt.textContent);
    expect(terms).toEqual(["What is recorded", "Who processes it", "Who reviews it", "When it is deleted", "If you do not consent"]);
    expect(screen.getByText("Lecturer 1 and the ISYS2101 tutors. They decide; the AI only suggests.")).toBeInTheDocument();
    expect(screen.getByText("On 31 May 2027, the course retention date.")).toBeInTheDocument();
    expect(screen.getByText(/^Groq turns your voice into text/)).not.toHaveTextContent("Vertex");
    expect(screen.getByRole("link", { name: "Read the full privacy notice" })).toHaveAttribute("target", "_blank");
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/v1/vivas/v2");
  });

  it("names Vertex AI when the course uses it, and every lecturer", async () => {
    serve([{ ...VIVA, vertex_ai: true, reviewers: { lecturers: ["Lecturer 1", "Lecturer 2"], tutors: false } }]);
    renderWithProviders(<VivaConsent vivaId="v2" />);
    expect(await screen.findByText(/Your course also uses Google Vertex AI/)).toBeInTheDocument();
    expect(screen.getByText("Lecturer 1 and Lecturer 2. They decide; the AI only suggests.")).toBeInTheDocument();
  });

  it("records consent to the version shown once the box is ticked, then goes to the mic check", async () => {
    const user = userEvent.setup();
    serve([VIVA], [answer("mic_check", "2026-11-16T10:00:00Z")], [{ ...VIVA, state: "mic_check" }]);
    renderWithProviders(<VivaConsent vivaId="v2" />);

    const proceed = await screen.findByRole("button", { name: "Continue" });
    expect(proceed).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: "I understand what is recorded and I consent." }));
    await user.click(proceed);

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2/mic-check"));
    expect(call(1)).toEqual({ url: "/api/v1/vivas/v2/consent", method: "POST", body: { consent_version: "2026-11-v1" } });
  });

  it("tells the lecturer when the student does not consent, and says what happens next", async () => {
    const user = userEvent.setup();
    serve([VIVA], [answer("declined")], [{ ...VIVA, state: "declined" }]);
    renderWithProviders(<VivaConsent vivaId="v2" />);

    await user.click(await screen.findByRole("button", { name: "I do not consent" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Your lecturer has been told" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Your lecturer will arrange an in-person viva. If you change your mind, you can still consent here until 21 Nov 2026, 23:59.",
    );
    expect(screen.getByRole("link", { name: "Back to your vivas" })).toHaveAttribute("href", "/home");
    expect(call(1)).toMatchObject({ url: "/api/v1/vivas/v2/decline-consent", method: "POST" });
  });

  it("lets a student who declined earlier consent after all", async () => {
    serve([{ ...VIVA, state: "declined" }]);
    renderWithProviders(<VivaConsent vivaId="v2" />);
    expect(await screen.findByText("You chose not to consent earlier.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeInTheDocument();
  });

  it("shows the server's reason when the consent text changed, and reloads the viva", async () => {
    const user = userEvent.setup();
    serve(
      [{ ...VIVA, consent: { version: "2026-11-v0", given_at: null } }],
      refused("conflict", "The consent text has changed. Reload the page and read it again.", 409),
      [VIVA],
    );
    renderWithProviders(<VivaConsent vivaId="v2" />);
    await user.click(await screen.findByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The consent text has changed. Reload the page and read it again.");
    expect(call(1).body).toEqual({ consent_version: "2026-11-v0" });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(call(2)).toMatchObject({ url: "/api/v1/vivas/v2", method: "GET" });
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("says the window has closed when consent comes too late, and shows the closed viva", async () => {
    const user = userEvent.setup();
    serve([VIVA], refused("viva_window_closed", "This viva's window has closed.", 409), [{ ...VIVA, state: "expired" }]);
    renderWithProviders(<VivaConsent vivaId="v2" />);
    await user.click(await screen.findByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { name: "The viva window has closed" })).toBeInTheDocument();
  });

  it("follows the viva when declining is refused because another tab already consented", async () => {
    const user = userEvent.setup();
    serve([VIVA], refused("conflict", "This viva is past the consent step. Reload the page.", 409), [{ ...VIVA, state: "mic_check" }]);
    renderWithProviders(<VivaConsent vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "I do not consent" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2/mic-check"));
    expect(screen.queryByRole("heading", { name: "Your lecturer has been told" })).not.toBeInTheDocument();
  });

  it("says the viva has been removed when it is gone", async () => {
    const user = userEvent.setup();
    serve([VIVA], refused("not_found", "Not found.", 404), refused("not_found", "Not found.", 404));
    renderWithProviders(<VivaConsent vivaId="v2" />);
    await user.click(await screen.findByRole("button", { name: "I do not consent" }));
    expect(await screen.findByRole("heading", { name: "This viva has been removed" })).toBeInTheDocument();
  });
});

describe("VivaStepFrame", () => {
  it("sends a viva already past consent to its step", async () => {
    serve([{ ...VIVA, state: "recording" }]);
    renderWithProviders(<VivaConsent vivaId="v2" />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2"));
    expect(screen.queryByRole("heading", { name: "What happens to your answers" })).not.toBeInTheDocument();
  });

  it("explains a viva no step can show, with the way back home", async () => {
    serve([{ ...VIVA, state: "paused" }]);
    renderWithProviders(<VivaConsent vivaId="v2" />);
    expect(await screen.findByRole("heading", { name: "Your viva is paused" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to your vivas" })).toHaveAttribute("href", "/home");
  });

  it("says not found for a viva that is not the student's", async () => {
    serve([{ error: { code: "not_found", message: "Not found." } }, 404]);
    renderWithProviders(<VivaConsent vivaId="nope" />);
    const empty = await screen.findByRole("heading", { name: "This viva was not found" });
    expect(within(empty.closest("section")!).getByRole("link", { name: "Back to your vivas" })).toBeInTheDocument();
  });
});
