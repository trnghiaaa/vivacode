import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";

test("the sign-in page opens with its form and passes axe", async ({ page }) => {
  await page.goto("/login");

  await expect(page).toHaveTitle(/Sign in/);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expect(page.getByLabel("Email")).toBeVisible();
  await expect(page.getByLabel("Password", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeEnabled();
  await expectNoAxeViolations(page, "P1 Sign in");
});
