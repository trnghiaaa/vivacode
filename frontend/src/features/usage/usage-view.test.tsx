import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { UsageView } from "@/features/usage/usage-view";
import type { AiUsage } from "@/lib/api/types";
import { aiUsage, modelUsage, providerUsage, whisper } from "@/test/ai-usage";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

async function open(usage: AiUsage) {
  fetchMock.mockImplementation(async () => jsonResponse(usage));
  const view = renderWithProviders(<UsageView />);
  await screen.findByText(/^Updated/);
  return view;
}

/** The text of each cell in a table's body, row by row. */
const cells = (table: HTMLElement) =>
  within(table)
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent));

const total = (label: string) => screen.getByText(label, { selector: "dt" }).parentElement;

describe("AI usage (L12)", () => {
  it("shows today's totals, each model against its limits, and when the limits reset", async () => {
    await open(
      aiUsage({
        totals: { requests: 704, tokens: 192_000, audio_seconds: 22_320, errors: 1 },
        models: [
          modelUsage({ requests: [412, 1000], tokens: [186_000, 500_000] }),
          whisper({ requests: [278, 2000], audio: [22_320, 25_920] }),
          modelUsage({ model: "openai/gpt-oss-20b", name: "gpt-oss-20b", tasks: [], fallback_only: true }),
        ],
        providers: [providerUsage([690, 704]), providerUsage([], "gemini")],
      }),
    );

    expect(
      screen.getByText("Updated 27 Dec, 10:30 · Groq resets 28 Dec, 07:00 · Gemini resets 27 Dec, 15:00"),
    ).toBeInTheDocument();
    expect(total("Requests today")).toHaveTextContent("704");
    expect(total("Tokens today")).toHaveTextContent("192k");
    expect(total("Audio today")).toHaveTextContent("6.2hours");
    expect(total("Errors today")).toHaveTextContent("1");

    expect(cells(screen.getByRole("table", { name: "Usage today per model" }))).toEqual([
      ["Groq · gpt-oss-120bQuestions, follow-ups and scoring", "412 of 1,000", "186k of 500k tokens"],
      ["Groq · whisper-large-v3-turboSpeech to text", "278 of 2,000", "6.2 of 7.2 hours audio, 86%"],
      ["Groq · gpt-oss-20bFallback", "Not used today", ""],
    ]);
    expect(screen.queryByText(/No daily limits are set/)).not.toBeInTheDocument();
  });

  it.each([
    [790, "790 of 1,000", false],
    [800, "800 of 1,000, 80%", true],
    [1300, "1,300 of 1,000, 130%", true],
  ])("with %i of 1,000 requests shows %s", async (used, text, bold) => {
    await open(aiUsage({ models: [modelUsage({ requests: [used, 1000], tokens: [5000] })] }));

    const amount = screen.getByText(text);
    expect(amount.tagName === "STRONG").toBe(bold);
    const bar = amount.closest("td")!.querySelector<HTMLElement>("[data-slot=progress] > div")!;
    expect(bar.style.width).toBe(`${Math.min(100, used / 10)}%`);
  });

  it("shows use without bars when no limits are set, and says it never warns", async () => {
    await open(aiUsage({ models: [modelUsage({ requests: [12], tokens: [6200] }), whisper({ requests: [3], audio: [90] })] }));

    expect(screen.getByText("No daily limits are set, so this page shows use only and never warns.")).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Usage today per model" });
    expect(cells(table).map((row) => row.slice(1))).toEqual([
      ["12", "6.2k tokens"],
      ["3", "1.5 minutes audio"],
    ]);
    expect(table.querySelector("[data-slot=progress]")).toBeNull();
  });

  it("shows only tokens for a fallback that was used, which has no task of its own", async () => {
    const fallback = { name: "gpt-oss-20b", tasks: [], fallback_only: true, requests: [14, 1000] as [number, number] };
    await open(aiUsage({ models: [modelUsage({ ...fallback, tokens: [6000, 100_000] })] }));
    expect(cells(screen.getByRole("table", { name: "Usage today per model" }))).toEqual([
      ["Groq · gpt-oss-20bFallback", "14 of 1,000", "6k of 100k tokens"],
    ]);
  });

  it("says so when a limit is for a model the app does not use", async () => {
    await open(aiUsage({ models: [modelUsage({ name: "typo", tasks: [], requests: [0, 10] })] }));
    expect(screen.getByText("Not used by the app")).toBeInTheDocument();
  });

  it("with no use keeps the zeros and the models, and says there is nothing yet", async () => {
    await open(aiUsage());

    expect(total("Requests today")).toHaveTextContent("0");
    expect(total("Audio today")).toHaveTextContent("0minutes");
    expect(screen.getAllByText("Not used today")).toHaveLength(2);
    expect(screen.getByText("No AI requests in the last 14 days.")).toBeInTheDocument();
    expect(screen.getByText("No errors in the last 14 days.")).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("draws a bar per day, with the same numbers in a table", async () => {
    const { container } = await open(aiUsage({ providers: [providerUsage([210, 860, 704]), providerUsage([], "gemini")] }));

    expect(screen.getByText("Groq, all models")).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: "Groq requests per day, 14 to 27 Dec. Highest 860 on 26 Dec." }),
    ).toBeInTheDocument();
    const bars = [...container.querySelectorAll<HTMLElement>("[data-slot=bar]")];
    expect(bars.map((bar) => Math.round(parseFloat(bar.style.height)))).toEqual([...Array(11).fill(0), 21, 86, 70]);
    expect(screen.getByText("Each day starts at 07:00, when the limits of Groq reset.")).toBeInTheDocument();

    await userEvent.click(screen.getByText("Show as a table"));
    const rows = cells(screen.getByRole("table", { name: "Groq requests per day" }));
    expect(rows).toHaveLength(14);
    expect(rows[0]).toEqual(["14 Dec", "0"]);
    expect(rows.slice(-2)).toEqual([
      ["26 Dec", "860"],
      ["27 Dec, so far", "704"],
    ]);
  });

  it("draws one chart per provider used", async () => {
    await open(aiUsage({ providers: [providerUsage([5]), providerUsage([7], "gemini")] }));
    expect(screen.getByRole("heading", { name: "Groq, all models" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Gemini, all models" })).toBeInTheDocument();
    expect(screen.getAllByRole("img")).toHaveLength(2);
  });

  it("lists the latest errors by kind and task", async () => {
    const error = { provider: "groq", model: "openai/gpt-oss-120b", name: "gpt-oss-120b" } as const;
    await open(
      aiUsage({
        recent_errors: [
          { ...error, at: "2026-12-27T03:08:00Z", task: "follow_up_decision", kind: "rate_limit" },
          { ...error, at: "2026-12-26T08:31:00Z", task: "transcription", kind: "timeout" },
          { ...error, at: "2026-12-26T08:30:00Z", task: "scoring", kind: "provider_error" },
          { ...error, at: "2026-12-26T08:29:00Z", task: "question_generation", kind: "request_refused" },
          { ...error, at: "2026-12-26T08:28:00Z", task: "scoring", kind: "invalid_answer" },
          { ...error, at: "2026-12-26T08:27:00Z", task: "scoring", kind: "other" },
        ],
      }),
    );

    const rows = cells(screen.getByRole("table", { name: "Recent errors" }));
    expect(rows[0]).toEqual(["27 Dec, 10:08", "Groq · gpt-oss-120b", "Rate limit · Follow-up decision"]);
    expect(rows.slice(1).map((row) => row[2])).toEqual([
      "Timeout · Speech to text",
      "Provider error · Scoring",
      "Request refused · Question generation",
      "Invalid answer · Scoring",
      "Other error · Scoring",
    ]);
    // Every call was refused: a chart of zeros, not "No AI requests".
    expect(screen.getByRole("img", { name: "Groq requests per day, 14 to 27 Dec. None counted." })).toBeInTheDocument();
  });

  it("shows a loading state, then an error that Try again can clear", async () => {
    let answer: (response: Response) => void = () => {};
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    renderWithProviders(<UsageView />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading AI usage…");

    answer(jsonResponse({ error: { code: "internal_error", message: "x", fields: {} } }, { status: 500 }));
    expect(await screen.findByRole("heading", { name: /AI usage could not be loaded/ })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Something went wrong on our side.");

    fetchMock.mockImplementation(async () => jsonResponse(aiUsage()));
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/^Updated/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });
});
