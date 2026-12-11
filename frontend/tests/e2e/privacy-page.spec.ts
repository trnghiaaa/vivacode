import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";

/* P4 · Privacy notice: public, so it opens without signing in. */
test("the privacy notice opens without signing in and passes axe", async ({ page }) => {
  await page.goto("/privacy");

  await expect(page.getByRole("heading", { level: 1, name: "Privacy notice" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "What VivaCode collects" })).toBeVisible();
  await expectNoAxeViolations(page, "P4 Privacy notice");
});
