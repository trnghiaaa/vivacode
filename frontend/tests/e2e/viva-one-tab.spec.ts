import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";
import { signIn } from "./support/sign-in";
import { silenceSpeech } from "./support/speech";
import {
  answerQuestion,
  courseWithOpenViva,
  expectContinue,
  expectQuestion,
  finishAnswer,
  nextClock,
  prepareViva,
} from "./support/viva";

/*
 * What keeps a viva in one place (PBI-33, design sections 6 and 10): leaving
 * fullscreen is logged and the page asks the student back, the newest tab takes
 * the viva over from an older one, and a 4th interruption pauses the viva until
 * the lecturer continues it.
 */

/** Two attaches less than 5 seconds apart count as one: a retry, not a second reload. */
const BETWEEN_RELOADS = 5_500;

test("leaving fullscreen is logged and the page asks the student to go back", async ({ page }) => {
  test.setTimeout(120_000);
  await prepareViva(page, await courseWithOpenViva());
  await page.getByRole("button", { name: "Start viva" }).click();
  await expectQuestion(page, 1);
  const inFullscreen = () => page.evaluate(() => document.fullscreenElement !== null);
  await expect.poll(inFullscreen, { message: "Start viva turns on fullscreen" }).toBe(true);
  const banner = page.getByText("You left fullscreen.");
  await expect(banner).toBeHidden();

  // Sent with the next batch, within 5 seconds.
  const logged = page.waitForResponse(
    (response) =>
      response.url().endsWith("/events") && (response.request().postData() ?? "").includes('"fullscreen_exit"'),
  );
  await page.evaluate(() => document.exitFullscreen());
  await expect(banner).toBeVisible();
  await expectNoAxeViolations(page, "ST4 Left fullscreen");
  expect((await logged).ok(), "the server saved it").toBe(true);

  await page.getByRole("button", { name: "Go back to fullscreen" }).click();
  await expect.poll(inFullscreen).toBe(true);
  await expect(banner).toBeHidden();
  await answerQuestion(page, 1);
});

test("opening the viva in a second tab stops the older one", async ({ page, context }) => {
  test.setTimeout(120_000);
  await prepareViva(page, await courseWithOpenViva());
  await page.getByRole("button", { name: "Start viva" }).click();
  await expectQuestion(page, 1);

  const newer = await context.newPage();
  await silenceSpeech(newer);
  await newer.goto(page.url());
  await expectContinue(newer);

  await expect(page.getByRole("heading", { level: 1, name: "This viva is open elsewhere" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Done", exact: true })).toBeHidden();
  await expectNoAxeViolations(page, "ST4 Open elsewhere");

  await newer.getByRole("button", { name: "Continue viva" }).click();
  await answerQuestion(newer, 1);
  await expectQuestion(newer, 2);
  await expect(page.getByRole("heading", { level: 1, name: "This viva is open elsewhere" })).toBeVisible();
});

test("a 4th interruption pauses the viva until the lecturer continues it", async ({ page, browser }) => {
  test.setTimeout(240_000);
  const course = await courseWithOpenViva();
  await prepareViva(page, course);
  await page.getByRole("button", { name: "Start viva" }).click();
  await expectQuestion(page, 1);
  const asked = nextClock(page);
  await answerQuestion(page, 1);
  await expectQuestion(page, 2);
  const before = await asked;

  await test.step("three reloads are allowed", async () => {
    for (let reload = 1; reload <= 3; reload++) {
      await page.waitForTimeout(BETWEEN_RELOADS);
      await page.reload();
      await expectContinue(page);
    }
  });

  // The pause as the test sees it, until the student's page is back: the server's own is
  // between the shortest and the longest.
  const pause = { reloadedAt: 0, shownAt: 0, shortest: 0, longest: 0 };
  await test.step("the fourth pauses the viva", async () => {
    await page.waitForTimeout(BETWEEN_RELOADS);
    pause.reloadedAt = Date.now();
    await page.reload();
    await expect(page.getByRole("heading", { name: "Your viva is paused" })).toBeVisible();
    pause.shownAt = Date.now();
    await expectNoAxeViolations(page, "ST4 Paused");
  });

  await test.step("the lecturer continues it from the Vivas list (L10)", async () => {
    const staff = await (await browser.newContext()).newPage();
    await signIn(staff, course.lecturer.email, course.lecturer.password);
    await expect(staff).toHaveURL("/courses");
    await staff.goto(`/assignments/${course.assignmentId}/vivas`);
    await expect(staff.getByText("Paused after 3 interruptions at Q2")).toBeVisible();
    pause.shortest = Date.now() - pause.shownAt;
    await staff.getByRole("button", { name: "Continue", exact: true }).click();
    await expect(staff.getByText(`${course.student.name}'s viva can go on`)).toBeVisible();
    await staff.context().close();
  });

  await test.step("the student's page notices, and the same question goes on with the time it had left", async () => {
    await expect(page.getByRole("button", { name: "Continue viva" })).toBeVisible({ timeout: 30_000 });
    pause.longest = Date.now() - pause.reloadedAt;
    const resumed = nextClock(page);
    await page.getByRole("button", { name: "Continue viva" }).click();
    await expectQuestion(page, 2);
    const moved = Date.parse((await resumed).answer_deadline) - Date.parse(before.answer_deadline);
    expect(moved, "the pause took none of the student's time").toBeGreaterThanOrEqual(pause.shortest);
    expect(moved, "and gave no extra time").toBeLessThanOrEqual(pause.longest);
    await finishAnswer(page);
    await expectQuestion(page, 3);
  });
});
