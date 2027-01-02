import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { StudentHome } from "@/features/viva/student-home";
import type { Me, MyViva, VivaResult } from "@/lib/api/types";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => vi.stubGlobal("fetch", fetchMock));

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const ME: Me = { id: "u1", email: "f@example.edu", display_name: "Student F", role: "student" };
const VIVA: MyViva = {
  id: "v1",
  assignment: { id: "a2", title: "Assignment 2" },
  course: { id: "c1", code: "ISYS2101", name: "Software Engineering Project" },
  status: "reviewed",
  opens_at: "2026-11-12T01:00:00Z",
  closes_at: "2026-11-21T16:59:00Z",
  timings: { thinking_seconds: 10, answer_seconds: 90, standard_minutes: 17, longest_minutes: 27 },
  submitted_at: "2026-11-14T03:22:00Z",
  reopened: null,
};
const DECIDED: VivaResult = { decision: "concern", decided_at: "2026-11-15T02:00:00Z", appeal: null };
const TEXT = "I did explain the rounding in question 2.";
const SENT = { text: TEXT, sent_at: "2026-11-16T02:00:00Z", reply: null, replied_at: null };
const APPEALED: VivaResult = { ...DECIDED, appeal: SENT };
const ANSWERED: VivaResult = {
  ...DECIDED,
  appeal: { ...SENT, reply: "Thank you.\nSee me on Friday.", replied_at: "2026-11-17T02:00:00Z" },
};

const APPEAL = "POST /vivas/v1/appeal";
const conflict = (message: string) => jsonResponse({ error: { code: "conflict", message } }, { status: 409 });

/** The student's home with one viva; `result` and `appeal` answer the two S19 routes. */
function load({
  viva = VIVA,
  result = () => jsonResponse(DECIDED),
  appeal,
}: {
  viva?: MyViva;
  result?: () => Response;
  appeal?: () => Response | Promise<Response>;
} = {}) {
  const routes: Record<string, (() => Response | Promise<Response>) | undefined> = {
    "GET /me/vivas": () => jsonResponse([viva]),
    "GET /vivas/v1/result": result,
    [APPEAL]: appeal,
  };
  fetchMock.mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input).replace("/api/v1", "")}`;
    const route = routes[key];
    if (!route) throw new Error(`No fake for ${key}`);
    return route();
  });
  renderWithProviders(
    <Providers>
      <StudentHome user={ME} />
    </Providers>,
  );
}
const sent = (key: string) =>
  fetchMock.mock.calls.filter(([input, init]) => `${init?.method ?? "GET"} ${String(input).replace("/api/v1", "")}` === key);
const card = () => screen.findByRole("region", { name: "Assignment 2 viva" });

async function openForm(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Appeal the decision on Assignment 2" }));
  return screen.getByRole("textbox", { name: "Your appeal note" });
}

describe("The result on Student home (S19)", () => {
  it.each([
    ["accept", "Accepted", "Your lecturer has accepted your viva."],
    ["needs_follow_up", "Needs follow-up", "Your lecturer wants to follow up on your viva."],
    [
      "concern",
      "Concern",
      "Your lecturer noted a concern after reviewing your viva. You can send one note if you want to explain or disagree.",
    ],
  ] as const)("shows the decision %s", async (decision, label, explain) => {
    load({ result: () => jsonResponse({ ...DECIDED, decision }) });
    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(await card()).toHaveTextContent(`${label} Decided 15 Nov 2026, 09:00${explain}`);
    expect(screen.getByRole("button", { name: "Appeal the decision on Assignment 2" })).toBeInTheDocument();
    // Never scores or flags.
    expect(document.body).not.toHaveTextContent(/score|flag/i);
  });

  it("asks for no result before there is a decision", async () => {
    load({ viva: { ...VIVA, status: "submitted" } });
    expect(await card()).toHaveTextContent("Your lecturer will review your viva.");
    expect(sent("GET /vivas/v1/result")).toHaveLength(0);
  });

  it("sends one appeal with the keyboard, then shows it in place of the form", async () => {
    const user = userEvent.setup();
    load({ appeal: () => jsonResponse(APPEALED) });
    const button = await screen.findByRole("button", { name: "Appeal the decision on Assignment 2" });
    button.focus();
    await user.keyboard("{Enter}");
    const note = screen.getByRole("textbox", { name: "Your appeal note" });
    expect(note).toHaveFocus();
    expect(note).toHaveAccessibleDescription(/You can send one note, and you can't change it after\./);

    await user.keyboard(`  ${TEXT} `);
    await user.tab();
    expect(screen.getByRole("button", { name: "Send appeal" })).toHaveFocus();
    await user.keyboard("{Enter}");

    expect(await screen.findByText("Sent 16 Nov 2026, 09:00. No reply yet. A reply will show here.")).toHaveFocus();
    expect(screen.getByText(TEXT)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Appeal/ })).not.toBeInTheDocument();
    expect(await card()).not.toHaveTextContent("You can send one note");
    expect(sent(APPEAL).map(([, init]) => JSON.parse(String(init?.body)))).toEqual([{ text: TEXT }]);
  });

  it("goes back to the Appeal button on Cancel", async () => {
    const user = userEvent.setup();
    load();
    await openForm(user);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Appeal the decision on Assignment 2" })).toHaveFocus();
  });

  it("checks the length before it sends", async () => {
    const user = userEvent.setup();
    load();
    const note = await openForm(user);
    const send = screen.getByRole("button", { name: "Send appeal" });

    await user.type(note, "   Too short   ".slice(0, 10));
    await user.click(send);
    expect(screen.getByText("Write at least 10 characters.")).toBeInTheDocument();
    expect(note).toHaveFocus();
    expect(note).toBeInvalid();

    await user.clear(note);
    await user.click(note);
    await user.paste("x".repeat(1001));
    await user.click(send);
    expect(screen.getByText("Use 1,000 characters or fewer. This is 1,001.")).toBeInTheDocument();
    expect(sent(APPEAL)).toHaveLength(0);
  });

  it("keeps the note when sending fails, and sends it again", async () => {
    const user = userEvent.setup();
    const answers = [
      () => Promise.reject(new TypeError("offline")),
      async () => jsonResponse({ error: { code: "unauthenticated", message: "Authentication required." } }, { status: 401 }),
      async () =>
        jsonResponse({ error: { code: "validation_error", message: "Invalid request.", fields: { text: "Not allowed." } } }, { status: 422 }),
      async () => jsonResponse(APPEALED),
    ];
    load({ appeal: () => answers.shift()!() });
    const note = await openForm(user);
    await user.type(note, TEXT);
    const send = screen.getByRole("button", { name: "Send appeal" });

    await user.click(send);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach VivaCode.");
    expect(note).toHaveValue(TEXT);

    await user.click(send);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("You have been signed out, so this was not sent."));
    expect(screen.getByRole("link", { name: "Sign in again" })).toBeInTheDocument();
    expect(note).toHaveValue(TEXT);

    await user.click(send);
    expect(await screen.findByText("Not allowed.")).toBeInTheDocument();
    expect(note).toHaveValue(TEXT);

    await user.click(send);
    expect(await screen.findByText(/No reply yet/)).toBeInTheDocument();
  });

  it("shows the appeal another tab sent first, and keeps the note that was refused", async () => {
    const user = userEvent.setup();
    const message = "You have already sent an appeal for this viva.";
    let other = false;
    load({
      result: () => jsonResponse(other ? APPEALED : DECIDED),
      appeal: () => {
        other = true;
        return conflict(message);
      },
    });
    const note = await openForm(user);
    await user.type(note, "Another note I wrote here.");
    await user.click(screen.getByRole("button", { name: "Send appeal" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(screen.getByText(TEXT)).toBeInTheDocument();
    expect(note).toHaveValue("Another note I wrote here.");
    expect(note).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: "Send appeal" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Discard this note" }));
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("shows the reply as plain text when the student comes back to the tab", async () => {
    let result = APPEALED;
    load({ result: () => jsonResponse(result) });
    expect(await screen.findByText(/No reply yet/)).toBeInTheDocument();

    result = ANSWERED;
    window.dispatchEvent(new Event("visibilitychange"));

    expect(await screen.findByText("Replied 17 Nov 2026, 09:00")).toBeInTheDocument();
    expect(screen.getByText(/See me on Friday\./).textContent).toBe("Thank you.\nSee me on Friday.");
    expect(screen.queryByText(/No reply yet/)).not.toBeInTheDocument();
  });

  it("offers Try again when the decision does not load", async () => {
    const user = userEvent.setup();
    let fails = true;
    load({ result: () => (fails ? conflict("There is no decision to show for this viva.") : jsonResponse(DECIDED)) });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The decision could not be loaded.");
    fails = false;
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Concern")).toBeInTheDocument();
  });
});
