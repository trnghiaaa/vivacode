import { expect, test, type Page } from "@playwright/test";

import { AppApi, type VivaSettings } from "./api";
import { expectNoAxeViolations } from "./axe";
import { courseWithImportedRepo, type VivaCourse } from "./course";
import { signIn } from "./sign-in";
import { sayInNextAnswer, silenceSpeech } from "./speech";

/*
 * Taking a viva in the browser (ST1 to ST4), shared by the tests that need one
 * under way. The questions are approved through the API: choosing them by hand
 * has its own test (question-review.spec.ts).
 */
export const QUESTIONS = 8;
/** What the fake AI provider hears in every answer, unless sayInNextAnswer changes it. */
export const FAKE_ANSWER = "Fake transcript.";

/** A new course whose students (one, unless more are named) each have 8 approved questions and an open viva. */
export async function courseWithOpenViva(settings?: VivaSettings, studentNames?: string[]): Promise<VivaCourse> {
  const course = await courseWithImportedRepo(settings, studentNames);
  const api = await AppApi.signIn(course.lecturer.email, course.lecturer.password);
  try {
    await api.generateQuestions(course.assignmentId);
    for (const { id } of course.students) await api.approveAndOpenViva(course.assignmentId, id);
  } finally {
    await api.dispose();
  }
  return course;
}

/** The student signs in, consents and checks the microphone, up to "Ready when you are". */
export async function prepareViva(page: Page, { student }: Pick<VivaCourse, "student">): Promise<void> {
  await silenceSpeech(page);
  await signIn(page, student.email, student.password);
  await expect(page).toHaveURL("/home");
  await page.getByRole("link", { name: "Start viva" }).or(page.getByRole("button", { name: "Start viva" })).click();

  await test.step("consent (ST2)", async () => {
    await expect(page.getByRole("heading", { level: 1, name: "What happens to your answers" })).toBeVisible();
    await expectNoAxeViolations(page, "ST2 Consent");
    await page.getByLabel("I understand what is recorded and I consent.").check();
    await page.getByRole("button", { name: "Continue" }).click();
  });

  await test.step("microphone check (ST3)", async () => {
    await expect(page.getByRole("heading", { level: 1, name: "Check your microphone" })).toBeVisible();
    await page.getByRole("button", { name: "Start recording" }).click();
    await page.waitForTimeout(2_500); // Speak for a moment: the fake microphone plays answer.wav.
    await page.getByRole("button", { name: "Stop", exact: true }).click();
    await page.getByRole("button", { name: "Looks right" }).click();
    await expect(page.getByText("Confirmed")).toBeVisible();
    await expectNoAxeViolations(page, "ST3 Microphone check");
    await page.getByRole("button", { name: "Continue to the viva" }).click();
  });
  await expect(page.getByRole("heading", { level: 1, name: "Ready when you are" })).toBeVisible();
}

/** The page is back after a reload or in a new tab, with its Continue viva button. */
export async function expectContinue(page: Page): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name: "Continue your viva" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Continue viva" })).toBeEnabled();
}

/** A question's clock, as the server sends it. */
export type Clock = {
  read_aloud_seconds: number;
  thinking_seconds: number;
  answer_seconds: number;
  answer_deadline: string;
  seconds_left: number;
};

/** The clock of the next question the page asks for. Call it before the step that asks. */
export async function nextClock(page: Page): Promise<Clock> {
  const next = await page.waitForResponse((response) => /\/vivas\/[^/]+\/next$/.test(new URL(response.url()).pathname));
  return ((await next.json()) as { timing: Clock }).timing;
}

/** Question `index` is on screen (ST4). */
export async function expectQuestion(page: Page, index: number): Promise<void> {
  await expect(page.getByText(`Question ${index} of ${QUESTIONS}`, { exact: true }).first()).toBeVisible();
}

/** Answers one question aloud. `says` replaces what the fake AI hears. */
export async function answerQuestion(page: Page, index: number, says?: string): Promise<void> {
  await expectQuestion(page, index);
  await page.getByRole("button", { name: "Start answering now" }).click({ timeout: 30_000 });
  if (index === 1) await expectNoAxeViolations(page, "ST4 Recording an answer");
  if (says) await sayInNextAnswer(page, says);
  await finishAnswer(page, says);
}

/** Speaks for a moment and presses Done, on a page that is recording (or about to, after a reload). */
export async function finishAnswer(page: Page, says = FAKE_ANSWER): Promise<void> {
  const done = page.getByRole("button", { name: "Done", exact: true });
  await expect(done).toBeVisible({ timeout: 15_000 });
  await page.waitForTimeout(1_500);
  await done.click();
  await expect(page.getByText("What we heard")).toBeVisible();
  await expect(page.getByText(says)).toBeVisible();
}
