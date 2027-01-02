import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";
import { Inbox } from "./support/mailpit";
import { signIn } from "./support/sign-in";
import { answerQuestion, courseWithOpenViva, expectContinue, expectQuestion, finishAnswer, nextClock, prepareViva } from "./support/viva";

/*
 * Report a technical problem (S18, PBI-54; design section 10): a student whose
 * microphone or browser breaks pauses the viva, the lecturer is emailed and
 * continues it, and the student goes on with the time they had left, even when
 * they closed the page meanwhile.
 */

test("a reported technical problem pauses the viva, and Continue gives back the time that was left", async ({ page, browser }) => {
  test.setTimeout(240_000);
  const course = await courseWithOpenViva();
  await prepareViva(page, course);
  await expect(page.getByRole("button", { name: "Report a technical problem" })).toBeHidden();
  await page.getByRole("button", { name: "Start viva" }).click();
  await answerQuestion(page, 1);
  await expectQuestion(page, 2);
  await page.getByRole("button", { name: "Start answering now" }).click({ timeout: 30_000 });
  const inbox = await Inbox.open(course.lecturer.email);

  const vivaUrl = page.url();
  await test.step("the student reports it while answering question 2 (ST4)", async () => {
    await page.getByRole("button", { name: "Report a technical problem" }).click();
    const dialog = page.getByRole("alertdialog", { name: "Pause your viva?" });
    await expect(dialog).toBeVisible();
    await expectNoAxeViolations(page, "ST4 Report a technical problem");
    // Changing their mind costs nothing: the answer is still being recorded.
    await dialog.getByRole("button", { name: "Go on with my viva" }).click();
    await expect(page.getByRole("button", { name: "Done", exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Report a technical problem" }).click();
    await dialog.getByRole("button", { name: "Report and pause" }).click();
    await expect(page.getByRole("heading", { name: "Your viva is paused" })).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.fullscreenElement === null)).toBe(true);
    await expectNoAxeViolations(page, "ST4 Paused by a report");
    // They close the page to fix their computer.
    await page.goto("/home");
  });

  // The time that was left, as the review shows it.
  let left = 0;
  const staff = await (await browser.newContext()).newPage();
  await test.step("the lecturer opens the review from the email and continues the viva (L10, L11)", async () => {
    await signIn(staff, course.lecturer.email, course.lecturer.password);
    await expect(staff).toHaveURL("/courses");
    await staff.goto(`/assignments/${course.assignmentId}/vivas`);
    await expect(staff.getByText("Technical problem reported at Q2")).toBeVisible();

    await staff.goto(await inbox.nextLink("/vivas/"));
    await expect(staff.getByText("Technical problem reported at Q2")).toBeVisible();
    const reports = staff.getByRole("region", { name: "Technical problem reported" });
    await expect(reports).toContainText("Question 2");
    left = Number(/(\d+) s left to answer/.exec(await reports.innerText())?.[1]);
    expect(left).toBeGreaterThan(0);
    await expectNoAxeViolations(staff, "L11 Technical problem reported");
    await staff.getByRole("button", { name: "Continue", exact: true }).click();
    await expect(staff.getByText(`${course.student.name}'s viva can go on`)).toBeVisible();
  });
  await inbox.dispose();

  await test.step("the student comes back later to the same question, with the time that was left", async () => {
    await page.waitForTimeout(20_000);
    await page.goto(vivaUrl);
    await expectContinue(page);
    const resumed = nextClock(page);
    await page.getByRole("button", { name: "Continue viva" }).click();
    await expectQuestion(page, 2);
    const { seconds_left: now } = await resumed;
    expect(now, "no extra time").toBeLessThanOrEqual(left);
    // Only the moment between opening the page and pressing Continue viva counts, not the 20 seconds away.
    expect(now, "and the time away cost nothing").toBeGreaterThan(left - 15);
    await finishAnswer(page);
    await expectQuestion(page, 3);
  });

  await test.step("the review still shows the report, with how long the pause lasted", async () => {
    await staff.reload();
    const reports = staff.getByRole("region", { name: "Technical problem reported" });
    await expect(reports).toContainText("paused for");
    await expect(staff.getByText("Technical problem reported at Q2")).toBeHidden();
  });
  await staff.context().close();
});
