import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { StaffShell } from "@/components/staff-shell";
import { aiUsageQueryKey } from "@/lib/api/ai-usage";
import type { AiUsage, Me } from "@/lib/api/types";
import { aiUsage, audioWarning, tokenWarning } from "@/test/ai-usage";
import { jsonResponse, renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }) }));

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const USAGE_URL = "/api/v1/admin/llm-usage";

const person = (role: Me["role"]) => ({ id: "u1", role, display_name: "Lan", email: "lan@example.edu" }) as Me;

function open(role: Me["role"], usage: () => Response) {
  fetchMock.mockImplementation(async (input) =>
    String(input) === USAGE_URL ? usage() : jsonResponse({ items: [], total: 0, page: 1, page_size: 100 }),
  );
  return renderWithProviders(
    <StaffShell user={person(role)} active={{ area: "courses" }}>
      <h1>The page</h1>
    </StaffShell>,
  );
}

const asked = (url: string) => fetchMock.mock.calls.some(([input]) => String(input).startsWith(url));
const answer = (over: Partial<AiUsage>) => () => jsonResponse(aiUsage(over));

describe("AI usage in the staff shell", () => {
  it("warns a lecturer about one model, with its reset time and a link", async () => {
    open("lecturer", answer({ warnings: [audioWarning] }));

    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent(
      "whisper-large-v3-turbo (Groq) has used 86% of today's audio limit.Resets 28 Dec, 07:00.",
    );
    expect(within(banner).getByRole("link", { name: "AI usage" })).toHaveAttribute("href", "/usage");
    expect(within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "AI usage" })).toBeInTheDocument();
  });

  it("lists the models when two or more are close to a limit", async () => {
    open("lecturer", answer({ warnings: [tokenWarning, audioWarning] }));

    expect(await screen.findByRole("status")).toHaveTextContent(
      "2 AI models have used 80% or more of a daily limit:gpt-oss-120b (Groq) 91% of tokens, whisper-large-v3-turbo (Groq) 86% of audio.",
    );
  });

  it("shows no strip without a warning", async () => {
    const { queryClient } = open("lecturer", answer({}));
    await waitFor(() => expect(queryClient.getQueryState(aiUsageQueryKey)?.status).toBe("success"));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("keeps the page when the usage request fails", async () => {
    const { queryClient } = open("lecturer", () =>
      jsonResponse({ error: { code: "internal_error", message: "x", fields: {} } }, { status: 500 }),
    );
    await waitFor(() => expect(queryClient.getQueryState(aiUsageQueryKey)?.status).toBe("error"));
    expect(screen.getByRole("heading", { name: "The page" })).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("asks nothing and shows nothing for a tutor, even with a lecturer's numbers in the cache", async () => {
    const { queryClient } = open("tutor", answer({ warnings: [audioWarning] }));
    queryClient.setQueryData(aiUsageQueryKey, aiUsage({ warnings: [audioWarning] }));

    await waitFor(() => expect(asked("/api/v1/courses")).toBe(true));
    expect(asked(USAGE_URL)).toBe(false);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "AI usage" })).not.toBeInTheDocument();
  });
});
