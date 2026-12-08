import { expect, test } from "@playwright/test";

import { AppApi } from "./support/api";
import { expectNoAxeViolations } from "./support/axe";
import { freshPassword, uniqueEmail } from "./support/demo";
import { Inbox } from "./support/mailpit";

/*
 * P2 · Accept invite, from the link in the email in Mailpit (design section 13).
 * The lecturer sends the invites through the API (see support/api.ts), and
 * everyone a test adds is taken out of the demo course again at the end.
 */

const PASSWORD = freshPassword();

test("a new student creates an account from the invite and the link then stops working", async ({ page }) => {
  const lecturer = await AppApi.signIn();
  const courseId = await lecturer.demoCourseId();
  const email = uniqueEmail("student");
  const inbox = await Inbox.open(email);
  let studentId: string | undefined;

  try {
    studentId = (await lecturer.addStudent(courseId, email, "Invite Tester")).id;
    await lecturer.sendInvite(courseId, studentId);
    const link = await inbox.nextLink("/invite/");

    await page.goto(link);
    await expect(page.getByRole("heading", { level: 1, name: /^Join / })).toBeVisible();
    await expect(page.getByLabel("Email")).toHaveValue(email);
    // Students are told what is recorded before they make the account.
    await expect(page.getByRole("link", { name: "Read the privacy notice" })).toBeVisible();
    await expectNoAxeViolations(page, "P2 Accept invite, new account");
    await page.getByLabel("Your name").fill("Invite Tester");
    await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
    await page.getByLabel("Confirm password").fill(PASSWORD);
    await page.getByRole("button", { name: "Create account and join" }).click();

    await expect(page).toHaveURL("/home");
    await expect(page.getByRole("heading", { level: 1, name: "Your vivas" })).toBeVisible();

    await page.goto(link);
    await expect(page.getByRole("heading", { name: "This invite link no longer works" })).toBeVisible();
    await expectNoAxeViolations(page, "P2 Accept invite, used link");
  } finally {
    if (studentId) await lecturer.removeMember(courseId, studentId);
    await inbox.dispose();
    await lecturer.dispose();
  }
});

/*
 * Students who already have an account are added to a course straight away,
 * with no invite, so the one-step join is for staff: here a tutor who already
 * has an account (from an earlier course) is invited to the demo course.
 */
test("a tutor who already has an account joins with only their password", async ({ page }) => {
  const lecturer = await AppApi.signIn();
  const visitor = await AppApi.open();
  const courseId = await lecturer.demoCourseId();
  const email = uniqueEmail("tutor");
  const inbox = await Inbox.open(email);
  const removeTutor = async () => {
    const tutorId = await lecturer.staffId(courseId, email);
    if (tutorId) await lecturer.removeMember(courseId, tutorId);
  };

  try {
    // The account: invited once, joined, then taken out of the course.
    await lecturer.inviteStaff(courseId, email, "tutor");
    const firstToken = (await inbox.nextLink("/invite/")).split("/invite/")[1]!;
    await visitor.acceptInvite(firstToken, "Tutor Tester", PASSWORD);
    await removeTutor();

    await lecturer.inviteStaff(courseId, email, "tutor");
    await page.goto(await inbox.nextLink("/invite/"));

    await expect(page.getByRole("heading", { level: 1, name: /^Sign in to join / })).toBeVisible();
    await expect(page.getByLabel("Your name")).toHaveCount(0);
    await expectNoAxeViolations(page, "P2 Accept invite, existing account");
    await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
    await page.getByRole("button", { name: "Sign in and join" }).click();

    await expect(page).toHaveURL("/courses");
  } finally {
    await removeTutor();
    await inbox.dispose();
    await visitor.dispose();
    await lecturer.dispose();
  }
});
