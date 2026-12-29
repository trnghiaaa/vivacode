import { expect, test, type Page } from "@playwright/test";

import { signIn } from "./support/sign-in";
import { spokenTexts } from "./support/speech";
import { answerQuestion, courseWithOpenViva, expectQuestion, finishAnswer, prepareViva } from "./support/viva";

/*
 * A viva that is interrupted keeps its clock (PBI-31, design section 10): a
 * reload gives the same question back with only the time that is left, a
 * question whose time is up closes as "no answer", and an answer recorded before
 * the connection dropped is sent first. The shortest timings the app allows keep
 * the waits short: about 55 seconds from a question to its deadline.
 */
const TIMINGS = { thinking_seconds: 5, answer_seconds: 45 };

type Clock = { answer_deadline: string; seconds_left: number };

/** Presses a button that asks for the next question, and returns that question's clock from the server. */
async function clockAfter(page: Page, button: string): Promise<Clock> {
  const next = page.waitForResponse((response) => /\/vivas\/[^/]+\/next$/.test(new URL(response.url()).pathname));
  await page.getByRole("button", { name: button }).click();
  return ((await (await next).json()) as { timing: Clock }).timing;
}

/** Comes back to the viva after a reload, up to its Continue viva button. */
async function expectContinue(page: Page): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name: "Continue your viva" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Continue viva" })).toBeEnabled();
}

/** The seconds left on the answer clock on the page, once it is recording. */
async function secondsShown(page: Page): Promise<number> {
  const clock = page.getByRole("timer", { name: /^Time left to answer/ });
  await expect(clock).toBeVisible({ timeout: 15_000 });
  const [minutes, seconds] = (await clock.innerText()).split(":").map(Number);
  return minutes! * 60 + seconds!;
}

test("a reload gives the same question back with only the time that is left", async ({ page }) => {
  test.setTimeout(180_000);
  await prepareViva(page, await courseWithOpenViva(TIMINGS));
  const first = await clockAfter(page, "Start viva");
  await expectQuestion(page, 1);
  const question = await page.getByRole("heading", { level: 1 }).innerText();
  await page.getByRole("button", { name: "Start answering now" }).click();
  await page.waitForTimeout(10_000);

  await page.reload();
  await expectContinue(page);
  // The clock runs on while the student has not pressed Continue yet.
  await page.waitForTimeout(8_000);
  const second = await clockAfter(page, "Continue viva");

  await expectQuestion(page, 1);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(question);
  expect(second.answer_deadline, "the deadline does not move").toBe(first.answer_deadline);
  expect(second.seconds_left, "the 18 seconds and more since then are gone").toBeLessThanOrEqual(first.seconds_left - 18);
  expect(await secondsShown(page), "the page counts down what is left, not the full time").toBeLessThanOrEqual(
    Math.ceil(second.seconds_left),
  );
  expect(second.seconds_left, "which is less than a full answer").toBeLessThan(TIMINGS.answer_seconds);
  expect(await spokenTexts(page), "a question that was read aloud before is not read again").toEqual([]);

  await test.step("the viva goes on from there", async () => {
    await finishAnswer(page);
    await answerQuestion(page, 2);
  });
});

test("a question whose time ran out while the student was away closes as no answer", async ({ page, browser }) => {
  test.setTimeout(240_000);
  const course = await courseWithOpenViva(TIMINGS);
  await prepareViva(page, course);
  await page.getByRole("button", { name: "Start viva" }).click();
  await expectQuestion(page, 1);
  const viva = page.url();

  await test.step("the student leaves until the time is up, then comes back to question 2", async () => {
    await page.goto("about:blank");
    await page.waitForTimeout(65_000); // Past the deadline and the 5 seconds a late upload gets.
    await page.goto(viva);
    await expectContinue(page);
    await page.getByRole("button", { name: "Continue viva" }).click();
    await expectQuestion(page, 2);
  });

  await test.step("the lecturer sees that question 1 has no answer (L11)", async () => {
    const staff = await (await browser.newContext()).newPage();
    await signIn(staff, course.lecturer.email, course.lecturer.password);
    await expect(staff).toHaveURL("/courses");
    await staff.goto(`/vivas/${viva.split("/").at(-1)}/review`);
    await expect(staff.getByText("Question 1 ·")).toBeVisible();
    const transcript = staff.getByRole("region", { name: "Transcript" });
    // A silent answer has the same text, but also its recording to play.
    await expect(transcript).toContainText("No transcript for this answer");
    await expect(transcript.getByRole("button", { name: /^Play answer audio/ })).toHaveCount(0);
    await staff.context().close();
  });
});

test("an answer cut off by a lost connection is sent first after a reload", async ({ page, context }) => {
  test.setTimeout(180_000);
  await prepareViva(page, await courseWithOpenViva(TIMINGS));
  await page.getByRole("button", { name: "Start viva" }).click();
  await page.getByRole("button", { name: "Start answering now" }).click();
  await page.waitForTimeout(2_000);

  await test.step("the connection drops as the answer is sent, and the page keeps the recording", async () => {
    await context.setOffline(true);
    await page.getByRole("button", { name: "Done", exact: true }).click();
    await expect(page.getByText("Retrying…")).toBeVisible();
    await expect(page.getByText("Try 2 of 3")).toBeVisible();
  });

  const calls: string[] = [];
  await test.step("back online, the recording goes up before the next question is asked for", async () => {
    // Reload at once, before the page's own retry (every 10 seconds) sends it.
    await context.setOffline(false);
    await page.reload();
    page.on("response", (response) => {
      const call = /\/vivas\/[^/]+\/(answers|next)$/.exec(new URL(response.url()).pathname)?.[1];
      if (call) calls.push(`${call} ${response.status()}`);
    });
    await expectContinue(page);
    await page.getByRole("button", { name: "Continue viva" }).click();
    await expectQuestion(page, 2);
  });
  expect(calls.slice(0, 2)).toEqual(["answers 200", "next 200"]);
});
