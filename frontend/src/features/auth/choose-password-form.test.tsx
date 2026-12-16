import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChoosePasswordForm } from "@/features/auth/choose-password-form";
import { jsonResponse, renderWithProviders } from "@/test/render";

const router = { replace: vi.fn(), refresh: vi.fn(), push: vi.fn() };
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

async function submit(newPassword: string, confirmPassword: string) {
  const user = userEvent.setup();
  if (newPassword) await user.type(screen.getByLabelText("New password"), newPassword);
  if (confirmPassword) await user.type(screen.getByLabelText("Confirm new password"), confirmPassword);
  await user.click(screen.getByRole("button", { name: "Save new password" }));
}

describe("ChoosePasswordForm", () => {
  it("shows the length rule under the field", () => {
    renderWithProviders(<ChoosePasswordForm token="tok" />);
    expect(screen.getByLabelText("New password")).toHaveAccessibleDescription("At least 10 characters.");
  });

  it("needs at least 10 characters and two matching passwords", async () => {
    renderWithProviders(<ChoosePasswordForm token="tok" />);
    await submit("short", "different");

    expect(await screen.findByText("Use at least 10 characters.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    const user = userEvent.setup();
    await user.clear(screen.getByLabelText("New password"));
    await user.type(screen.getByLabelText("New password"), "long enough pass");
    await user.click(screen.getByRole("button", { name: "Save new password" }));
    expect(await screen.findByText("The two passwords do not match.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("sends the token and new password, then goes to Sign in", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    renderWithProviders(<ChoosePasswordForm token="tok-123" />);
    await submit("long enough pass", "long enough pass");

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/login?reset=done"));
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/auth/password-reset/confirm");
    expect(JSON.parse(init?.body as string)).toEqual({ token: "tok-123", new_password: "long enough pass" });
  });

  it("offers a new link when this one has expired", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ error: { code: "not_found", message: "x" } }, { status: 404 }));
    renderWithProviders(<ChoosePasswordForm token="old" />);
    await submit("long enough pass", "long enough pass");

    expect(await screen.findByRole("alert")).toHaveTextContent("This reset link has expired or was already used.");
    expect(screen.getByRole("link", { name: "Send a new link" })).toHaveAttribute("href", "/reset-password");
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("shows the server's reason under the field for a common password", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        {
          error: {
            code: "validation_error",
            message: "Check the form.",
            fields: { new_password: "This password is too common. Choose another." },
          },
        },
        { status: 422 },
      ),
    );
    renderWithProviders(<ChoosePasswordForm token="tok" />);
    await submit("password123", "password123");

    expect(await screen.findByText("This password is too common. Choose another.")).toBeInTheDocument();
    expect(screen.getByLabelText("New password")).toHaveAttribute("aria-invalid", "true");
  });
});
