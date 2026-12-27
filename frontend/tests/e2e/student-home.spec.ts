import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";
import { DEMO_STUDENT } from "./support/demo";
import { signIn } from "./support/sign-in";

/*
 * ST1 · Student home. The seed gives this student a finished viva that waits for
 * a decision (docs/demo-data.md).
 */
test("a student's home page shows their vivas and passes axe", async ({ page }) => {
  await signIn(page, DEMO_STUDENT);

  await expect(page).toHaveURL("/home");
  await expect(page.getByRole("heading", { level: 1, name: "Your vivas" })).toBeVisible();
  await expect(page.getByText("Loading your vivas…")).toHaveCount(0);
  await expect(page.getByText("Team project")).toBeVisible();
  await expectNoAxeViolations(page, "ST1 Student home");
});
