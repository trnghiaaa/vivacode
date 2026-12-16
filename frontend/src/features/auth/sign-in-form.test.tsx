import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SignInForm } from "@/features/auth/sign-in-form";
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

async function fillAndSubmit(email = "lecturer@example.edu", password = "correct horse") {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email"), email);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  return user;
}

const lecturer = { id: "u1", email: "lecturer@example.edu", display_name: "Dr Lan", role: "lecturer" };
const student = { id: "u2", email: "s3900006@student.example.edu", display_name: "Minh", role: "student" };

describe("SignInForm", () => {
  it("asks for both fields before calling the server", async () => {
    renderWithProviders(<SignInForm />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Enter your email.")).toBeInTheDocument();
    expect(screen.getByText("Enter your password.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects an email without an @", async () => {
    renderWithProviders(<SignInForm />);
    await fillAndSubmit("not-an-email");

    expect(await screen.findByText("Enter an email address like name@example.edu.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("posts the details with the CSRF token and sends staff to Courses", async () => {
    fetchMock.mockResolvedValue(jsonResponse(lecturer));
    renderWithProviders(<SignInForm />);
    await fillAndSubmit();

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/courses"));
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/auth/login");
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.headers).toMatchObject({ "X-CSRF-Token": "test-csrf" });
    expect(JSON.parse(init?.body as string)).toEqual({ email: "lecturer@example.edu", password: "correct horse" });
  });

  it("sends students to Student home", async () => {
    fetchMock.mockResolvedValue(jsonResponse(student));
    renderWithProviders(<SignInForm />);
    await fillAndSubmit(student.email);

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/home"));
  });

  it("returns to the page in `next`", async () => {
    fetchMock.mockResolvedValue(jsonResponse(lecturer));
    renderWithProviders(<SignInForm next="/assignments/a1/vivas?sort=-flags" />);
    await fillAndSubmit();

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/assignments/a1/vivas?sort=-flags"));
  });

  it("ignores a `next` that points to another site", async () => {
    fetchMock.mockResolvedValue(jsonResponse(student));
    renderWithProviders(<SignInForm next="//evil.example.com" />);
    await fillAndSubmit(student.email);

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/home"));
  });

  it("goes home instead of to a `next` page the role cannot open", async () => {
    fetchMock.mockResolvedValue(jsonResponse(student));
    renderWithProviders(<SignInForm next="/courses/c1" />);
    await fillAndSubmit(student.email);

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/home"));
  });

  it("shows the server's message for a wrong password and clears the password", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        {
          error: {
            code: "unauthenticated",
            message: "That email and password do not match. 2 tries left before a 60-second wait.",
          },
        },
        { status: 401 },
      ),
    );
    renderWithProviders(<SignInForm />);
    await fillAndSubmit();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "That email and password do not match. 2 tries left before a 60-second wait.",
    );
    expect(screen.getByLabelText("Password")).toHaveValue("");
    expect(screen.getByLabelText("Email")).toHaveValue("lecturer@example.edu");
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("waits out the pause after too many tries", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: "rate_limited", message: "Too many tries." } },
        { status: 429, headers: { "Retry-After": "60" } },
      ),
    );
    renderWithProviders(<SignInForm />);
    await fillAndSubmit();

    expect(await screen.findByRole("alert")).toHaveTextContent(/Too many tries\. You can try again in (60|59) seconds\./);
    expect(screen.getByRole("button", { name: "Sign in" })).toBeDisabled();
  });

  it("says when the server cannot be reached", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    renderWithProviders(<SignInForm />);
    await fillAndSubmit();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not reach VivaCode. Check your connection and try again.",
    );
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });
});
