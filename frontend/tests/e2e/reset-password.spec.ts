import { expect, test } from "@playwright/test";

import { AppApi } from "./support/api";
import { expectNoAxeViolations } from "./support/axe";
import { freshPassword, uniqueEmail } from "./support/demo";
import { Inbox } from "./support/mailpit";
import { fillSignIn, signIn } from "./support/sign-in";

/*
 * P3 · Reset password: Forgot password? on Sign in, the link in the email in
 * Mailpit, a new password, and signing in with it. It uses an account made for
 * the test, never a demo account, so the other tests keep the shared password.
 */

const OLD_PASSWORD = freshPassword();
const NEW_PASSWORD = freshPassword();

test("a student resets a forgotten password from the email link and signs in with it", async ({ page }) => {
  const lecturer = await AppApi.signIn();
  const visitor = await AppApi.open();
  const courseId = await lecturer.demoCourseId();
  const email = uniqueEmail("reset");
  const inbox = await Inbox.open(email);
  let studentId: string | undefined;

  try {
    // A student with an account: added, invited and joined.
    studentId = (await lecturer.addStudent(courseId, email, "Reset Tester")).id;
    await lecturer.sendInvite(courseId, studentId);
    const inviteToken = (await inbox.nextLink("/invite/")).split("/invite/")[1]!;
    await visitor.acceptInvite(inviteToken, "Reset Tester", OLD_PASSWORD);

    await test.step("ask for a reset link", async () => {
      await page.goto("/login");
      await page.getByRole("link", { name: "Forgot password?" }).click();
      await expect(page).toHaveURL("/reset-password");
      await expectNoAxeViolations(page, "P3 Reset password, step 1");
      await page.getByLabel("Email").fill(email);
      await page.getByRole("button", { name: "Send reset link" }).click();
      await expect(page.getByText(/If an account exists for that email, we sent a link/)).toBeVisible();
      await expectNoAxeViolations(page, "P3 Reset password, link sent");
    });

    await test.step("choose a new password from the email link", async () => {
      await page.goto(await inbox.nextLink("/reset-password"));
      await expect(page.getByRole("heading", { name: "Choose a new password" })).toBeVisible();
      await expectNoAxeViolations(page, "P3 Reset password, step 2");
      await page.getByLabel("New password", { exact: true }).fill(NEW_PASSWORD);
      await page.getByLabel("Confirm new password").fill(NEW_PASSWORD);
      await page.getByRole("button", { name: "Save new password" }).click();

      await expect(page).toHaveURL("/login?reset=done");
      await expect(page.getByText("Your password is changed. Sign in with the new one.")).toBeVisible();
    });

    await test.step("the old password stops working and the new one signs in", async () => {
      await fillSignIn(page, email, OLD_PASSWORD);
      await expect(page.getByText("That email and password do not match.")).toBeVisible();

      await signIn(page, email, NEW_PASSWORD);
      await expect(page).toHaveURL("/home");
    });
  } finally {
    if (studentId) await lecturer.removeMember(courseId, studentId);
    await inbox.dispose();
    await visitor.dispose();
    await lecturer.dispose();
  }
});
