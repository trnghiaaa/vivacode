import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VivaReviewView } from "@/features/review/viva-review";
import type { ReviewAppeal, VivaReview } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => vi.stubGlobal("fetch", fetchMock));

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const WAITING: ReviewAppeal = {
  id: "ap1",
  text: "I did explain the rounding.\n<b>Question 2</b>",
  sent_at: "2026-11-16T02:00:00Z",
  reply: null,
};
const answered = (by: string, text: string): ReviewAppeal => ({ ...WAITING, reply: { text, by, at: "2026-11-17T02:00:00Z" } });

const REVIEW: VivaReview = {
  id: "v1",
  student: { id: "sA", name: "Student A" },
  team: "Team 2",
  assignment: { id: "a2", title: "Assignment 2" },
  course: { id: "c1", code: "ISYS2101" },
  status: "reviewed",
  mode: "voice",
  started_at: "2026-11-14T07:05:00Z",
  duration_seconds: 872,
  averages: null,
  questions: [],
  flags: [],
  attempts: [{ id: "v1", number: 1, started_at: "2026-11-14T07:05:00Z", reset: null }],
  decision: { value: "concern", note: "", by: "Dr Ha", at: "2026-11-15T02:00:00Z" },
  version: 1,
  appeal: WAITING,
  paused: null,
  technical_problems: [],
  can_reset: true,
  can_continue: false,
  position: { index: 1, total: 1, previous_id: null, next_id: null },
};

const REPLY = "POST /appeals/ap1/reply";

/** `server.review` is what the next load answers. */
function load(review: VivaReview, post: Record<string, (server: { review: VivaReview }) => Response> = {}) {
  const server = { review };
  fetchMock.mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input).replace("/api/v1", "")}`;
    if (key === "GET /vivas/v1/review") return jsonResponse(server.review);
    const route = post[key];
    if (!route) throw new Error(`No fake for ${key}`);
    return route(server);
  });
  renderWithProviders(<VivaReviewView vivaId="v1" />);
}
const panel = () => screen.findByRole("region", { name: "Appeal" });

describe("The appeal on Viva review (S19)", () => {
  it("shows nothing without an appeal", async () => {
    load({ ...REVIEW, appeal: null });
    expect(await screen.findByRole("heading", { level: 1, name: "Student A" })).toBeInTheDocument();
    expect(screen.queryByText(/appeal/i)).not.toBeInTheDocument();
  });

  it("shows the note as plain text, and sends one reply", async () => {
    const user = userEvent.setup();
    load(REVIEW, {
      [REPLY]: (server) => {
        const appeal = answered("Dr Ha", "Let us talk on Friday.");
        server.review = { ...REVIEW, appeal };
        return jsonResponse(appeal);
      },
    });
    const region = await panel();
    expect(screen.getByRole("link", { name: "Appeal waiting for a reply" })).toHaveAttribute("href", "#appeal");
    expect(region).toHaveTextContent("<b>Question 2</b>");
    expect(region).toHaveTextContent("Sent by Student A, 16 Nov 2026, 09:00");

    const box = within(region).getByRole("textbox", { name: "Your reply" });
    await user.click(within(region).getByRole("button", { name: "Send reply" }));
    expect(within(region).getByText("Write a reply.")).toBeInTheDocument();
    expect(box).toHaveFocus();

    await user.keyboard("Let us talk on Friday.");
    await user.tab();
    await user.keyboard("{Enter}");

    expect(await within(region).findByText("Replied by Dr Ha, 17 Nov 2026, 09:00")).toHaveFocus();
    expect(within(region).queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Appeal answered" })).toBeInTheDocument();
    const sent = fetchMock.mock.calls.filter(([input]) => String(input).endsWith("/appeals/ap1/reply"));
    expect(sent.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([{ reply: "Let us talk on Friday." }]);
  });

  it("keeps a half-typed reply when saving the decision refreshes the page", async () => {
    const user = userEvent.setup();
    load(REVIEW, {
      "POST /vivas/v1/decision": (server) => {
        const decision = { value: "accept" as const, note: "", by: "Dr Ha", at: "2026-11-17T03:00:00Z" };
        server.review = { ...REVIEW, decision, version: 2 };
        return jsonResponse({ decision, version: 2 });
      },
    });
    const box = within(await panel()).getByRole("textbox", { name: "Your reply" });
    await user.type(box, "Half a rep");
    await user.click(screen.getByRole("radio", { name: "Accept" }));
    await user.click(screen.getByRole("button", { name: "Save decision" }));

    expect(await screen.findByText("Decided: Accept, 17 Nov 2026")).toBeInTheDocument();
    expect(box).toHaveValue("Half a rep");
    await user.type(box, "ly");
    expect(box).toHaveValue("Half a reply");
  });

  it("shows a colleague's reply when they were first, and keeps the one typed here", async () => {
    const user = userEvent.setup();
    load(REVIEW, {
      [REPLY]: (server) => {
        server.review = { ...REVIEW, appeal: answered("Tutor Lan", "I have answered this.") };
        return jsonResponse({ error: { code: "conflict", message: "This appeal already has a reply." } }, { status: 409 });
      },
    });
    const region = await panel();
    const box = within(region).getByRole("textbox", { name: "Your reply" });
    await user.type(box, "My own reply.");
    await user.click(within(region).getByRole("button", { name: "Send reply" }));

    expect(await within(region).findByRole("alert")).toHaveTextContent("This appeal already has a reply.");
    expect(region).toHaveTextContent("I have answered this.Replied by Tutor Lan");
    expect(box).toHaveValue("My own reply.");
    expect(box).toHaveAttribute("readonly");
    expect(region).toHaveTextContent("Someone replied first, so your reply was not sent.");
    expect(within(region).queryByRole("button", { name: "Send reply" })).not.toBeInTheDocument();

    await user.click(within(region).getByRole("button", { name: "Discard this note" }));
    await waitFor(() => expect(within(region).queryByRole("textbox")).not.toBeInTheDocument());
  });

  it.each([
    ["before anyone replied", WAITING, "Appeal not answered", /was reset before anyone replied/],
    ["after a reply", answered("Dr Ha", "See you soon."), "Appeal answered", /See you soon\./],
  ] as const)("is read-only on an attempt reset %s", async (_when, appeal, link, text) => {
    const reset = { type: "second_chance" as const, note: "Fair point.", by: "Dr Ha" };
    load({
      ...REVIEW,
      status: "cancelled",
      attempts: [{ id: "v1", number: 1, started_at: REVIEW.started_at, reset }],
      can_reset: false,
      appeal,
    });
    const region = await panel();
    expect(region).toHaveTextContent(text);
    expect(screen.getByRole("link", { name: link })).toBeInTheDocument();
    expect(within(region).queryByRole("textbox")).not.toBeInTheDocument();
  });
});
