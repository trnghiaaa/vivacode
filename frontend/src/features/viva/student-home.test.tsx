import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { StudentHome } from "@/features/viva/student-home";
import type { Me, MyViva } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

// 16 Nov 2026, 17:00 in Vietnam.
const NOW = new Date("2026-11-16T10:00:00Z");

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const ME: Me = { id: "u1", email: "f@example.edu", display_name: "Student F", role: "student" };
const COURSE = { id: "c1", code: "ISYS2101", name: "Software Engineering Project" };
const TIMINGS = { thinking_seconds: 10, answer_seconds: 90, standard_minutes: 17, longest_minutes: 27 };

const viva = (over: Partial<MyViva> & { title: string }): MyViva => ({
  id: `v-${over.title}`,
  assignment: { id: `a-${over.title}`, title: over.title },
  course: COURSE,
  status: "ready",
  opens_at: "2026-11-12T01:00:00Z", // 12 Nov, 08:00
  closes_at: "2026-11-21T16:59:00Z", // 21 Nov, 23:59
  timings: TIMINGS,
  submitted_at: null,
  reopened: null,
  ...over,
});

function load(vivas: MyViva[]) {
  fetchMock.mockResolvedValue(jsonResponse(vivas));
  return renderWithProviders(<StudentHome user={ME} />);
}

describe("StudentHome", () => {
  it("loads the vivas again when the student comes back to the tab", async () => {
    const answers = [
      [viva({ title: "Assignment 2", status: "submitted", submitted_at: "2026-11-14T03:22:00Z" })],
      // The lecturer deleted this student's data meanwhile (L4).
      [viva({ title: "Assignment 2", status: "not_open", id: null })],
    ];
    fetchMock.mockImplementation(async () => jsonResponse(answers.shift()));
    // The app's own query settings: other pages are not loaded again on focus.
    renderWithProviders(
      <Providers>
        <StudentHome user={ME} />
      </Providers>,
    );
    expect(await screen.findByText("Submitted")).toBeInTheDocument();

    window.dispatchEvent(new Event("visibilitychange"));

    expect(await screen.findByText("Not open yet")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("shows a card per viva, the ones to take first, with the window, countdown and timings", async () => {
    load([
      viva({ title: "Assignment 1", status: "submitted", submitted_at: "2026-10-14T03:22:00Z" }),
      viva({ title: "Assignment 3", status: "not_open", opens_at: "2026-12-08T01:00:00Z", closes_at: "2026-12-14T16:59:00Z" }),
      viva({ title: "Assignment 2" }),
    ]);

    const cards = await screen.findAllByRole("region", { name: /viva$/ });
    expect(cards.map((c) => c.getAttribute("aria-label"))).toEqual([
      "Assignment 2 viva",
      "Assignment 3 viva",
      "Assignment 1 viva",
    ]);
    expect(screen.getByText("ISYS2101 Software Engineering Project")).toBeInTheDocument();

    const ready = cards[0]!;
    expect(within(ready).getByText("Ready")).toBeInTheDocument();
    const stats = within(ready).getByLabelText("Assignment 2 viva details");
    expect(stats).toHaveTextContent("Window12 – 21 NovOpens 08:00, closes 23:59");
    expect(stats).toHaveTextContent("Closes in5days 6 hours");
    expect(stats).toHaveTextContent("Length17minutesUp to about 27 minutes");
    expect(stats).toHaveTextContent("Answer limit90seconds10 seconds to think first");
    expect(within(ready).getByRole("link", { name: "Start viva" })).toHaveAttribute("href", "/viva/v-Assignment 2/consent");

    expect(cards[1]).toHaveTextContent("Not open yet");
    expect(cards[1]).toHaveTextContent("Opens 8 Dec 2026, 08:00. You will get an email.");
    expect(within(cards[1]!).queryByRole("link")).not.toBeInTheDocument();
    expect(cards[2]).toHaveTextContent("Submitted 14 Oct 2026, 10:22. Your lecturer will review your viva.");

    const how = screen.getByRole("complementary", { name: "How the viva works" });
    expect(how).toHaveTextContent("You then have 10 seconds to think.");
    expect(how).toHaveTextContent("Answer out loud, for up to 90 seconds.");
    // Never scores or flags.
    expect(document.body).not.toHaveTextContent(/score|flag/i);
  });

  it("offers Resume viva for an interrupted viva, ahead of the rest", async () => {
    load([viva({ title: "Assignment 2" }), viva({ title: "Assignment 4", status: "interrupted" })]);
    const cards = await screen.findAllByRole("region", { name: /viva$/ });
    expect(cards[0]).toHaveAccessibleName("Assignment 4 viva");
    expect(within(cards[0]!).getByRole("link", { name: "Resume viva" })).toHaveAttribute("href", "/viva/v-Assignment 4");
    expect(cards[0]).toHaveTextContent("You get the same question back, with only the time that is left.");
  });

  it("tells a student waiting for a place that it is kept, ahead of the rest (M19)", async () => {
    load([viva({ title: "Assignment 2" }), viva({ title: "Assignment 4", status: "waiting" })]);
    const cards = await screen.findAllByRole("region", { name: /viva$/ });
    expect(cards[0]).toHaveAccessibleName("Assignment 4 viva");
    expect(within(cards[0]!).getByText("Waiting for a place")).toBeInTheDocument();
    expect(cards[0]).toHaveTextContent("You are in the queue and your place is kept.");
    expect(cards[0]).not.toHaveTextContent(/another tab/);
    expect(within(cards[0]!).getByRole("link", { name: "Go to the waiting room" })).toHaveAttribute("href", "/viva/v-Assignment 4");
  });

  it("lets a viva under way go on after the window closed, but not one that never started", async () => {
    const closes_at = "2026-11-16T09:50:00Z"; // Ten minutes ago: inside the grace period.
    load([
      viva({ title: "A ready", status: "ready", closes_at }),
      viva({ title: "A declined", status: "declined", closes_at }),
      viva({ title: "A waiting", status: "waiting", closes_at }),
      viva({ title: "A started", status: "started", closes_at }),
      viva({ title: "A interrupted", status: "interrupted", closes_at, reopened: { attempt: 2, at: "2026-11-15T02:00:00Z" } }),
    ]);
    const card = (title: string) => screen.getByRole("region", { name: `${title} viva` });
    await screen.findByRole("region", { name: "A waiting viva" });
    for (const [title, button] of [
      ["A waiting", "Go to the waiting room"],
      ["A started", "Resume viva"],
      ["A interrupted", "Resume viva"],
    ] as const) {
      expect(card(title)).toHaveTextContent("The viva window closed on 16 Nov 2026, 16:50. You started in time, so you can still finish");
      expect(within(card(title)).getByRole("link", { name: button })).toHaveAttribute("href", `/viva/v-${title}`);
    }
    for (const title of ["A ready", "A declined"]) expect(within(card(title)).queryByRole("link")).not.toBeInTheDocument();
    // The reopened notice gives a deadline that has passed.
    expect(screen.queryByText(/has been reopened/)).not.toBeInTheDocument();
  });

  it("counts down to the opening when a viva is open for the student but its window has not started", async () => {
    load([viva({ title: "Assignment 2", opens_at: "2026-11-16T15:30:00Z" })]);
    const card = await screen.findByRole("region", { name: "Assignment 2 viva" });
    expect(card).toHaveTextContent("Not open yet");
    expect(card).toHaveTextContent("Opens in5hours 30 minutes");
    expect(within(card).queryByRole("link", { name: "Start viva" })).not.toBeInTheDocument();
  });

  it("says when a viva has been reopened, with its new deadline (M20)", async () => {
    load([viva({ title: "Assignment 2", reopened: { attempt: 2, at: "2026-11-15T02:00:00Z" }, closes_at: "2026-11-25T16:59:00Z" })]);
    expect(
      await screen.findByText("You can take the Assignment 2 viva again until 25 Nov 2026, 23:59. It uses new questions."),
    ).toHaveTextContent("Your viva has been reopened.");
  });

  it("lets a student who did not consent start again while the window is open", async () => {
    load([viva({ title: "Assignment 2", status: "declined" })]);
    const card = await screen.findByRole("region", { name: "Assignment 2 viva" });
    expect(card).toHaveTextContent("Not consented");
    expect(within(card).getByRole("link", { name: "Start viva" })).toHaveAttribute("href", "/viva/v-Assignment 2/consent");
  });

  it("explains a paused viva and a missed window, without actions", async () => {
    load([
      viva({ title: "Assignment 2", status: "paused" }),
      viva({ title: "Assignment 1", status: "expired", closes_at: "2026-10-20T16:59:00Z" }),
    ]);
    const [paused, missed] = await screen.findAllByRole("region", { name: /viva$/ });
    expect(paused).toHaveTextContent("Your viva is paused. Your lecturer will continue it or reset it");
    expect(missed).toHaveTextContent("Window closed");
    expect(missed).toHaveTextContent("The viva window closed on 20 Oct 2026, 23:59.");
    expect(screen.queryByRole("link", { name: /viva$/ })).not.toBeInTheDocument();
  });

  it("shows the empty state with no vivas", async () => {
    load([]);
    expect(await screen.findByRole("heading", { name: "No vivas yet" })).toBeInTheDocument();
    expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
  });

  it("shows an error with Try again when the vivas do not load", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ error: { code: "internal_error", message: "Something went wrong." } }, { status: 500, headers: { "X-Request-ID": "req-9" } }),
    );
    renderWithProviders(<StudentHome user={ME} />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Your vivas could not be loaded");
    expect(alert).toHaveTextContent("req-9");

    fetchMock.mockResolvedValueOnce(jsonResponse([viva({ title: "Assignment 2" })]));
    await userEvent.setup().click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("region", { name: "Assignment 2 viva" })).toBeInTheDocument();
  });
});
