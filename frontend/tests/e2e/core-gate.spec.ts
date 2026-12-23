import { expect, test } from "@playwright/test";

import { AppApi } from "./support/api";
import { expectNoAxeViolations } from "./support/axe";
import { courseWithImportedRepo } from "./support/course";
import { signIn } from "./support/sign-in";
import { silenceSpeech, spokenTexts } from "./support/speech";

const QUESTIONS = 8;

/*
 * The core gate (PBI-26, design section 16): a fixture repo is imported and its
 * questions approved, the student takes the whole viva with the fake microphone
 * and submits it, then the lecturer reviews it and decides. Choosing questions
 * by hand has its own test (question-review.spec.ts), so here they are approved
 * through the API.
 */
test("import, approve, voice viva, review and decision", async ({ page, browser }) => {
  test.setTimeout(300_000);
  const { assignmentId, lecturer, student } = await courseWithImportedRepo();
  const api = await AppApi.signIn(lecturer.email, lecturer.password);
  try {
    await api.generateQuestions(assignmentId);
    await api.approveAndOpenViva(assignmentId, student.id);
  } finally {
    await api.dispose();
  }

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

  await test.step("answer every question aloud (ST4)", async () => {
    await expect(page.getByRole("heading", { level: 1, name: "Ready when you are" })).toBeVisible();
    await expectNoAxeViolations(page, "ST4 Start");
    await page.getByRole("button", { name: "Start viva" }).click();
    for (let index = 1; index <= QUESTIONS; index++) {
      await expect(page.getByText(`Question ${index} of ${QUESTIONS}`, { exact: true }).first()).toBeVisible();
      await page.getByRole("button", { name: "Start answering now" }).click({ timeout: 30_000 });
      if (index === 1) await expectNoAxeViolations(page, "ST4 Recording an answer");
      await page.waitForTimeout(1_500);
      await page.getByRole("button", { name: "Done", exact: true }).click();
      await expect(page.getByText("What we heard")).toBeVisible();
      if (index === 1) {
        const question = await page.getByRole("heading", { level: 1 }).innerText();
        expect(await spokenTexts(page), "the question is read aloud").toContain(question);
      }
    }
  });

  await test.step("submitted (ST5)", async () => {
    await expect(page.getByRole("heading", { level: 1, name: "Viva submitted" })).toBeVisible({ timeout: 20_000 });
    await expectNoAxeViolations(page, "ST5 Viva submitted");
  });

  await test.step("the lecturer listens, reads and decides (L10, L11)", async () => {
    const context = await browser.newContext();
    const staff = await context.newPage();
    try {
      await signIn(staff, lecturer.email, lecturer.password);
      await expect(staff).toHaveURL("/courses");
      await staff.goto(`/assignments/${assignmentId}/vivas`);
      await expectNoAxeViolations(staff, "L10 Vivas");
      await staff.getByRole("link", { name: "Review" }).first().click();
      await expect(staff.getByRole("heading", { name: student.name })).toBeVisible();
      await expect(staff.getByText("Fake transcript.").first()).toBeVisible();
      await expectNoAxeViolations(staff, "L11 Viva review");

      const audio = staff.waitForResponse((response) => /\/turns\/[^/]+\/audio/.test(response.url()));
      await staff.getByRole("button", { name: /^Play answer audio/ }).first().click();
      expect((await audio).status()).toBeLessThan(400);

      await staff.getByRole("radio", { name: "Accept" }).check();
      // The server takes a decision only once the scoring job has finished.
      await expect(async () => {
        await staff.getByRole("button", { name: "Save decision" }).click({ timeout: 2_000 });
        await expect(staff.getByText(/^Saved by Course Tester/)).toBeVisible({ timeout: 3_000 });
      }).toPass({ timeout: 30_000 });
    } finally {
      await context.close();
    }
  });
});
