import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AccountView } from "@/features/account/account-view";
import type { Me } from "@/lib/api/types";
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
  router.refresh.mockReset();
});

const LECTURER: Me = {
  id: "u1",
  email: "lecturer1@uni.example.edu",
  display_name: "Lecturer 1",
  role: "lecturer",
  notification_prefs: { invite_accepted: true, viva_submitted: false },
};

/** Answers every PATCH /me with `answer`, given the sent body. */
function backend(answer: (body: Record<string, unknown>) => Response) {
  fetchMock.mockImplementation(async (input, init) => {
    if (String(input) === "/api/v1/me" && init?.method === "PATCH") {
      return answer(JSON.parse(init.body as string) as Record<string, unknown>);
    }
    throw new Error(`Unexpected request ${init?.method ?? "GET"} ${String(input)}`);
  });
}

const sentBodies = () => fetchMock.mock.calls.map(([, init]) => JSON.parse(init!.body as string) as unknown);
const section = (name: string) => screen.getByRole("form", { name });

describe("AccountView", () => {
  it("shows the email under the title and the current values", () => {
    renderWithProviders(<AccountView me={LECTURER} />);

    expect(screen.getByRole("heading", { level: 1, name: "Account" })).toBeInTheDocument();
    expect(screen.getByText("lecturer1@uni.example.edu")).toBeInTheDocument();
    expect(screen.getByLabelText("Display name")).toHaveValue("Lecturer 1");
    expect(screen.getByLabelText("A student or tutor accepts an invite")).toBeChecked();
    expect(screen.getByLabelText("A student submits a viva")).not.toBeChecked();
  });

  it("counts missing email preferences as on, and hides the invite one from tutors", () => {
    renderWithProviders(<AccountView me={{ ...LECTURER, role: "tutor", notification_prefs: undefined }} />);

    expect(screen.queryByLabelText("A student or tutor accepts an invite")).not.toBeInTheDocument();
    expect(screen.getByLabelText("A student submits a viva")).toBeChecked();
  });
});

describe("Profile", () => {
  it("saves the display name and redraws the page for the top bar", async () => {
    backend((body) => jsonResponse({ ...LECTURER, ...body }));
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    const name = screen.getByLabelText("Display name");
    await user.clear(name);
    await user.type(name, "  Dr Lan Nguyen ");
    await user.click(within(section("Profile")).getByRole("button", { name: "Save" }));

    expect(await within(section("Profile")).findByText("Saved.")).toBeInTheDocument();
    expect(sentBodies()).toEqual([{ display_name: "Dr Lan Nguyen" }]);
    expect(router.refresh).toHaveBeenCalled();
  });

  it("asks for a name before calling the server", async () => {
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    await user.clear(screen.getByLabelText("Display name"));
    await user.click(within(section("Profile")).getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Enter your name.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("Password", () => {
  async function fill(user: ReturnType<typeof userEvent.setup>, current: string, next: string, confirm = next) {
    if (current) await user.type(screen.getByLabelText("Current password"), current);
    if (next) await user.type(screen.getByLabelText("New password"), next);
    if (confirm) await user.type(screen.getByLabelText("Confirm"), confirm);
    await user.click(screen.getByRole("button", { name: "Change password" }));
  }

  it("checks the three fields before calling the server", async () => {
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    await fill(user, "", "short", "shorter");
    expect(await screen.findByText("Enter your current password.")).toBeInTheDocument();
    expect(screen.getByText("Use at least 10 characters.")).toBeInTheDocument();
    expect(screen.getByText("The two passwords do not match.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refuses a new password equal to the current one", async () => {
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    await fill(user, "correct horse battery", "correct horse battery");
    expect(await screen.findByText("Choose a password different from the current one.")).toBeInTheDocument();
  });

  it("changes the password and clears the fields", async () => {
    backend(() => jsonResponse(LECTURER));
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    await fill(user, "old password 1", "new password 22");

    expect(await screen.findByText("Your password is changed. Use the new one next time you sign in.")).toBeInTheDocument();
    expect(sentBodies()).toEqual([{ current_password: "old password 1", new_password: "new password 22" }]);
    expect(screen.getByLabelText("Current password")).toHaveValue("");
    expect(screen.getByLabelText("New password")).toHaveValue("");
  });

  it("puts a wrong current password on its field", async () => {
    backend(() =>
      jsonResponse(
        { error: { code: "validation_error", message: "x", fields: { current_password: "That is not your current password." } } },
        { status: 422 },
      ),
    );
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    await fill(user, "wrong password", "new password 22");

    expect(await screen.findByText("That is not your current password.")).toBeInTheDocument();
    expect(screen.getByLabelText("Current password")).toHaveFocus();
    expect(screen.getByLabelText("Current password")).toHaveAttribute("aria-invalid", "true");
  });

  it("shows how long to wait after too many wrong current passwords", async () => {
    backend(() =>
      jsonResponse(
        { error: { code: "rate_limited", message: "Too many tries. Please wait 60 seconds before trying again." } },
        { status: 429, headers: { "Retry-After": "60" } },
      ),
    );
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    await fill(user, "wrong password", "new password 22");

    expect(await within(section("Password")).findByRole("alert")).toHaveTextContent(
      "Too many tries. Please wait 60 seconds before trying again.",
    );
  });
});

describe("Email me when", () => {
  it("saves both preferences", async () => {
    backend((body) => jsonResponse({ ...LECTURER, ...body }));
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    await user.click(screen.getByLabelText("A student submits a viva"));
    await user.click(screen.getByRole("button", { name: "Save preferences" }));

    expect(await screen.findByText("Preferences saved.")).toBeInTheDocument();
    expect(sentBodies()).toEqual([{ notification_prefs: { invite_accepted: true, viva_submitted: true } }]);
  });

  it("shows an error when the preferences cannot be saved", async () => {
    backend(() => new Response("Bad gateway", { status: 502 }));
    renderWithProviders(<AccountView me={LECTURER} />);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Save preferences" }));
    expect(await within(section("Email me when")).findByRole("alert")).toHaveTextContent("Could not reach VivaCode.");
  });
});
