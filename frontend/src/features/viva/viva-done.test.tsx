import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VivaDone } from "@/features/viva/viva-done";
import type { StudentViva } from "@/lib/api/types";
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
  state: "submitted",
  mode: "voice",
  attempt: 1,
  assignment: { id: "a2", title: "Assignment 2" },
  course: { id: "c1", code: "ISYS2101", name: "Software Engineering Project", retention_until: "2027-05-31" },
  closes_at: "2026-11-21T16:59:00Z",
  reviewers: { lecturers: ["Lecturer 1"], tutors: true },
  vertex_ai: false,
  consent: { version: "2026-11-v1", given_at: "2026-11-17T03:20:00Z" },
  mic_check: { tries_left: 2, confirmed: true, last_transcript: null },
  mic_check_sentence: "I am ready to start my viva for Assignment 2.",
  submitted: { at: "2026-11-17T03:42:00Z", questions: 8, follow_ups: 2 }, // 17 Nov, 10:42
  survey_sent: false,
  timings: { questions: 8, follow_ups_per_viva: 6, thinking_seconds: 10, answer_seconds: 90, standard_minutes: 17, longest_minutes: 27 },
};

describe("VivaDone", () => {
  it("confirms the submission: when, how many answers, and what happens next", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(VIVA));
    renderWithProviders(<VivaDone vivaId="v2" />);

    expect(await screen.findByRole("heading", { level: 1, name: "Viva submitted" })).toBeInTheDocument();
    expect(screen.getByText("Viva finished")).toBeInTheDocument();
    expect(screen.getByText("Submitted").closest("div")).toHaveTextContent("Submitted10:4217 Nov 2026");
    expect(screen.getByText("Answers").closest("div")).toHaveTextContent("Answers108 questions, 2 follow-ups");
    expect(screen.getByText("Next").closest("div")).toHaveTextContent("NextReviewby your lecturer");
    expect(screen.getByText(/Your lecturer will review your viva/)).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/score|flag/i);
  });

  it("sends the survey with what was answered, then thanks the student", async () => {
    const user = userEvent.setup();
    fetchMock
      .mockResolvedValueOnce(jsonResponse(VIVA))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(jsonResponse({ ...VIVA, survey_sent: true }));
    renderWithProviders(<VivaDone vivaId="v2" />);

    const send = await screen.findByRole("button", { name: "Send" });
    expect(send).toBeDisabled();
    const fair = screen.getByRole("group", { name: "Overall, the viva was fair." });
    await user.click(within(fair).getByRole("radio", { name: "4" }));
    await user.click(within(screen.getByRole("group", { name: "I had enough time to answer." })).getByRole("radio", { name: "5" }));
    await user.type(screen.getByRole("textbox", { name: "Anything else?" }), "  Clear questions.  ");
    await user.click(send);

    expect(await screen.findByRole("status")).toHaveTextContent("Thank you. Your answers to the survey were sent.");
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[1]!;
    expect(url).toBe("/api/v1/vivas/v2/survey");
    // SurveyResponse.answers (design section 11): q1 to q5 in the order shown; unrated ones left out.
    expect(JSON.parse(String(init?.body))).toEqual({ answers: { q2: 5, q5: 4 }, comment: "Clear questions." });
    expect(screen.getByRole("link", { name: "Back to your vivas" })).toHaveAttribute("href", "/home");
  });

  it("sends no comment when it is left empty", async () => {
    const user = userEvent.setup();
    fetchMock
      .mockResolvedValueOnce(jsonResponse(VIVA))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(jsonResponse({ ...VIVA, survey_sent: true }));
    renderWithProviders(<VivaDone vivaId="v2" />);
    const own = await screen.findByRole("group", { name: "The questions were about code I wrote." });
    await user.click(within(own).getByRole("radio", { name: "2" }));
    await user.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByRole("status");
    expect(JSON.parse(String(fetchMock.mock.calls[1]![1]?.body))).toEqual({ answers: { q1: 2 }, comment: null });
  });

  it("does not offer the survey again once sent", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ...VIVA, state: "reviewed", survey_sent: true }));
    renderWithProviders(<VivaDone vivaId="v2" />);
    expect(await screen.findByText("Thank you. Your answers to the survey were sent.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Was it fair? (optional)" })).not.toBeInTheDocument();
    expect(screen.getByText("Next").closest("div")).toHaveTextContent("NextReviewedby your lecturer");
  });

  it("sends a viva still under way back to it", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ...VIVA, state: "recording", submitted: null }));
    renderWithProviders(<VivaDone vivaId="v2" />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/viva/v2"));
  });
});
