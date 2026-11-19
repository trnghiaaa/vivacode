import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RequestResetForm } from "@/features/auth/request-reset-form";
import { jsonResponse, renderWithProviders } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const SENT = "If an account exists for that email, we sent a link to reset the password. It works for 1 hour.";

async function submit(email: string) {
  const user = userEvent.setup();
  if (email) await user.type(screen.getByLabelText("Email"), email);
  await user.click(screen.getByRole("button", { name: "Send reset link" }));
}

describe("RequestResetForm", () => {
  it("asks for an email before calling the server", async () => {
    renderWithProviders(<RequestResetForm />);
    await submit("");

    expect(await screen.findByText("Enter your email.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("posts the email and shows the same answer whether or not the account exists", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    renderWithProviders(<RequestResetForm />);
    await submit("nobody@example.edu");

    expect(await screen.findByRole("status")).toHaveTextContent(SENT);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/auth/password-reset");
    expect(JSON.parse(init?.body as string)).toEqual({ email: "nobody@example.edu" });
  });

  it("says when too many links were asked for", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ error: { code: "rate_limited", message: "x" } }, { status: 429 }));
    renderWithProviders(<RequestResetForm />);
    await submit("s3900006@student.example.edu");

    expect(await screen.findByRole("alert")).toHaveTextContent("Too many reset links asked for this email.");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("does not claim a link was sent when the server fails", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: "internal_error", message: "x" } },
        { status: 500, headers: { "X-Request-ID": "req-7" } },
      ),
    );
    renderWithProviders(<RequestResetForm />);
    await submit("s3900006@student.example.edu");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side.");
    expect(alert).toHaveTextContent("req-7");
    expect(screen.queryByText(SENT)).not.toBeInTheDocument();
  });
});
