import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";
import {
  answerQuestion,
  courseWithOpenViva,
  expectQuestion,
  nextClock,
  prepareViva,
  QUESTIONS,
} from "./support/viva";

/*
 * The waiting room (M19, PBI-34): with room for one viva at a time, a second
 * student waits, and their viva starts by itself when the first one ends, with
 * the full time for question 1.
 */
test("with a cap of 1, the second student waits and then starts by themselves", async ({ page: first, browser }) => {
  test.setTimeout(300_000);
  const course = await courseWithOpenViva({ concurrency_cap: 1 }, ["First Tester", "Second Tester"]);
  const second = await (await browser.newContext()).newPage();
  await prepareViva(first, { student: course.students[0]! });
  await prepareViva(second, { student: course.students[1]! });

  await first.getByRole("button", { name: "Start viva" }).click();
  await expectQuestion(first, 1);

  await test.step("the second student is next in the queue", async () => {
    await second.getByRole("button", { name: "Start viva" }).click();
    await expect(second.getByRole("heading", { level: 1, name: "Waiting for a place" })).toBeVisible();
    await expect(second.getByRole("status").filter({ hasText: "You are next in the queue." })).toBeAttached();
    await expectNoAxeViolations(second, "ST4 Waiting room");
  });

  // The page asks for question 1 only once a place opens.
  const opened = nextClock(second);
  await test.step("they keep waiting while the first viva runs", async () => {
    for (let index = 1; index <= QUESTIONS; index++) {
      await expect(second.getByRole("heading", { level: 1, name: "Waiting for a place" })).toBeVisible();
      await answerQuestion(first, index);
    }
    await expect(first.getByRole("heading", { level: 1, name: "Viva submitted" })).toBeVisible({ timeout: 20_000 });
  });

  await test.step("their viva starts without a click when the place opens", async () => {
    await expectQuestion(second, 1);
    await expect(second.getByRole("status").filter({ hasText: "A place opened. Your viva has started" })).toBeAttached();
    const clock = await opened;
    expect(clock.seconds_left, "the wait took none of the time for question 1").toBe(
      clock.read_aloud_seconds + clock.thinking_seconds + clock.answer_seconds,
    );
    await answerQuestion(second, 1);
    await expectQuestion(second, 2);
  });
  await second.context().close();
});
