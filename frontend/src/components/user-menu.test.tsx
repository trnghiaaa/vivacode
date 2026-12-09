import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { UserMenu } from "@/components/user-menu";
import { renderWithProviders } from "@/test/render";

describe("UserMenu", () => {
  it("signs out when Sign out is chosen", async () => {
    const signOut = vi.fn();
    renderWithProviders(<UserMenu name="Demo Lecturer" accountHref="/account" signOutAction={signOut} />);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Menu for Demo Lecturer" }));
    const item = screen.getByRole("menuitem", { name: "Sign out" });
    // Not a form: the menu closes on select and unmounts it, and a browser then
    // cancels the submit ("form is not connected"). jsdom submits it anyway.
    expect(item.closest("form")).toBeNull();
    await user.click(item);

    expect(signOut).toHaveBeenCalledTimes(1);
  });
});
