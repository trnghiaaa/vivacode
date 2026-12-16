import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ExistingAccountForm, NewAccountForm } from "@/features/auth/accept-invite-forms";
import { jsonResponse, renderWithProviders } from "@/test/render";

const router = { replace: vi.fn(), refresh: vi.fn(), push: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  document.cookie = "csrf_token=test-csrf";
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
  router.replace.mockReset();
  router.refresh.mockReset();
});

const EMAIL = "s3900006@student.example.edu";
const student = { id: "u2", email: EMAIL, display_name: "Minh", role: "student" };
const tutor = { id: "u3", email: "tutor@example.edu", display_name: "Hoa", role: "tutor" };

describe("NewAccountForm", () => {
  async function fill(name: string, password: string, confirm: string) {
    const user = userEvent.setup();
    if (name) await user.type(screen.getByLabelText("Your name"), name);
    if (password) await user.type(screen.getByLabelText("Password"), password);
    if (confirm) await user.type(screen.getByLabelText("Confirm password"), confirm);
    await user.click(screen.getByRole("button", { name: "Create account and join" }));
  }

  it("shows the invited email read-only with its help text", () => {
    renderWithProviders(<NewAccountForm token="tok" email={EMAIL} role="student" />);
    const email = screen.getByLabelText("Email");
    expect(email).toHaveValue(EMAIL);
    expect(email).toHaveAttribute("readonly");
    expect(email).toHaveAccessibleDescription("This is the address you were invited with.");
  });

  it("shows the privacy note to students only", () => {
    const { unmount } = renderWithProviders(<NewAccountForm token="tok" email={EMAIL} role="student" />);
    expect(screen.getByRole("link", { name: "Read the privacy notice" })).toHaveAttribute("href", "/privacy");
    unmount();

    renderWithProviders(<NewAccountForm token="tok" email="tutor@example.edu" role="tutor" />);
    expect(screen.queryByRole("link", { name: "Read the privacy notice" })).not.toBeInTheDocument();
  });

  it("checks name, password length and the matching password before sending", async () => {
    renderWithProviders(<NewAccountForm token="tok" email={EMAIL} role="student" />);
    await fill("", "short", "other");

    expect(await screen.findByText("Enter your name.")).toBeInTheDocument();
    expect(screen.getByText("Use at least 10 characters.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("creates the account, joins and goes to Student home", async () => {
    fetchMock.mockResolvedValue(jsonResponse(student));
    renderWithProviders(<NewAccountForm token="tok/1" email={EMAIL} role="student" />);
    await fill("  Minh  ", "long enough pass", "long enough pass");

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/home"));
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/invites/tok%2F1/accept");
    expect(init?.headers).toMatchObject({ "X-CSRF-Token": "test-csrf" });
    expect(JSON.parse(init?.body as string)).toEqual({ display_name: "Minh", password: "long enough pass" });
  });

  it("sends staff to Courses", async () => {
    fetchMock.mockResolvedValue(jsonResponse(tutor));
    renderWithProviders(<NewAccountForm token="tok" email="tutor@example.edu" role="tutor" />);
    await fill("Hoa", "long enough pass", "long enough pass");

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/courses"));
  });

  it("puts the server's reason under the field it names", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: "validation_error", message: "Check the form.", fields: { password: "Too common." } } },
        { status: 422 },
      ),
    );
    renderWithProviders(<NewAccountForm token="tok" email={EMAIL} role="student" />);
    await fill("Minh", "password123", "password123");

    expect(await screen.findByText("Too common.")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says when the invite stopped working while the form was open", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ error: { code: "not_found", message: "Not found." } }, { status: 404 }));
    renderWithProviders(<NewAccountForm token="tok" email={EMAIL} role="student" />);
    await fill("Minh", "long enough pass", "long enough pass");

    expect(await screen.findByRole("alert")).toHaveTextContent("This invite link stopped working.");
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("shows the server's reason for a conflict, such as an account made in another tab", async () => {
    const message = "An account with this email already exists. Reload this page to sign in.";
    fetchMock.mockResolvedValue(jsonResponse({ error: { code: "conflict", message } }, { status: 409 }));
    renderWithProviders(<NewAccountForm token="tok" email={EMAIL} role="student" />);
    await fill("Minh", "long enough pass", "long enough pass");

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(router.replace).not.toHaveBeenCalled();
  });
});

describe("ExistingAccountForm", () => {
  async function submit(password: string) {
    const user = userEvent.setup();
    if (password) await user.type(screen.getByLabelText("Password"), password);
    await user.click(screen.getByRole("button", { name: "Sign in and join" }));
  }

  it("asks for the password before sending", async () => {
    renderWithProviders(<ExistingAccountForm token="tok" email={EMAIL} />);
    await submit("");

    expect(await screen.findByText("Enter your password.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("sends only the password and goes home", async () => {
    fetchMock.mockResolvedValue(jsonResponse(student));
    renderWithProviders(<ExistingAccountForm token="tok" email={EMAIL} />);
    await submit("my password");

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/home"));
    expect(JSON.parse(fetchMock.mock.calls[0]![1]?.body as string)).toEqual({ password: "my password" });
  });

  it("clears the password after a wrong one", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ error: { code: "unauthenticated", message: "" } }, { status: 401 }));
    renderWithProviders(<ExistingAccountForm token="tok" email={EMAIL} />);
    await submit("wrong password");

    expect(await screen.findByRole("alert")).toHaveTextContent("That password does not match this account.");
    expect(screen.getByLabelText("Password")).toHaveValue("");
    expect(screen.getByRole("link", { name: "Forgot password?" })).toHaveAttribute("href", "/reset-password");
  });

  it("says how long to wait after too many wrong passwords", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: "rate_limited", message: "Too many tries. Please wait 60 seconds before trying again." } },
        { status: 429, headers: { "Retry-After": "60" } },
      ),
    );
    renderWithProviders(<ExistingAccountForm token="tok" email={EMAIL} />);
    await submit("wrong password");

    expect(await screen.findByRole("alert")).toHaveTextContent("Too many tries. You can try again in 60 seconds.");
  });

  it("shows why a staff invite cannot join a student account", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ error: { code: "conflict", message: "This invite is for a staff account." } }, { status: 409 }),
    );
    renderWithProviders(<ExistingAccountForm token="tok" email={EMAIL} />);
    await submit("my password");

    expect(await screen.findByRole("alert")).toHaveTextContent("This invite is for a staff account.");
  });
});
