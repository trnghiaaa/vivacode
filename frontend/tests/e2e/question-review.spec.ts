import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";
import { courseWithImportedRepo } from "./support/course";
import { deleteCoursesOf } from "./support/lecturer";
import { Inbox } from "./support/mailpit";
import { signIn } from "./support/sign-in";

/*
 * L9 · Question review, then Open vivas on L5 (design section 13; M6 to M8).
 * The pool comes from a fixture repo that went through the real import job, and
 * the fake AI provider writes 12 questions: 3 explain, 4 why, 3 what if, 2 trace.
 * They all share one text, so the test picks them by position until one is edited.
 */
test("a lecturer reviews a student's questions, approves 8 and opens the viva", async ({ page }) => {
  // Making the course, importing the repo and generating the pool come first.
  test.setTimeout(150_000);
  const { assignmentId, lecturer, student } = await courseWithImportedRepo();
  const inbox = await Inbox.open(student.email);

  try {
    await signIn(page, lecturer.email, lecturer.password);
    await expect(page).toHaveURL("/courses");

    await test.step("generate the questions on L5", async () => {
      await page.goto(`/assignments/${assignmentId}`);
      await expect(page.getByText("1 team is ready to generate")).toBeVisible();
      await page.getByRole("button", { name: "Generate questions" }).click();
      await expect(page.getByText("Questions are generated for the teams that were ready.")).toBeVisible({
        timeout: 45_000,
      });
    });

    await page.goto(`/assignments/${assignmentId}/questions`);
    await expect(page.getByRole("heading", { level: 2, name: student.name })).toBeVisible();
    const pool = page.getByRole("region", { name: "Question pool" });
    const boxes = pool.getByRole("checkbox");
    const mix = page.getByRole("status", { name: "Selected per type, against the mix" });
    const approve = page.getByRole("button", { name: "Approve 8 questions" });
    await expect(boxes).toHaveCount(12);
    await expect(approve).toBeDisabled();
    await expectNoAxeViolations(page, "L9 Question review, new pool");

    await test.step("select one question", async () => {
      await boxes.first().click();
      await expect(boxes.first()).toBeChecked();
      await expect(mix.getByText("1 selected. Fit the mix to approve.")).toBeVisible();
      await expect(approve).toBeDisabled();
    });

    await test.step("an edit is checked against the code again", async () => {
      const save = async (text: string) => {
        await pool.getByRole("button", { name: "Edit", exact: true }).click();
        await pool.getByLabel("Question", { exact: true }).fill(text);
        await pool.getByRole("button", { name: "Save", exact: true }).click();
        await expect(page.getByText("Question saved and checked again.")).toBeVisible();
      };

      // The selected question is the open one. Code that isn't in the repo fails the validator.
      const invented = "What does calculateInvoiceTotal() return here?";
      await save(invented);
      await expect(pool.getByText("Question contains identifiers absent from the cited snippet")).toBeVisible();
      const failed = pool.getByRole("checkbox", { name: `Select: ${invented}` });
      await expect(failed).not.toBeChecked();
      await expect(failed).toBeDisabled();
      await expectNoAxeViolations(page, "L9 Question review, failed question");

      const reworded = "What does this code do when the values change?";
      await save(reworded);
      await expect(pool.getByText("Validator passed: the quoted lines match the repository")).toBeVisible();
      await expect(pool.getByRole("checkbox", { name: `Select: ${reworded}` })).toBeEnabled();
    });

    await test.step("replace one question, then drop it", async () => {
      await pool.getByRole("button", { name: "Regenerate", exact: true }).click();
      await expect(page.getByText("Question replaced with a new one.")).toBeVisible();
      const replacement = pool.getByRole("checkbox", {
        name: "Select: Why is this operation needed in this code path?",
      });
      await expect(replacement).toHaveCount(1);
      await expect(boxes).toHaveCount(12);

      await pool.getByRole("button", { name: "Drop", exact: true }).click();
      await page.getByRole("alertdialog").getByRole("button", { name: "Drop question" }).click();
      await expect(page.getByText("Question dropped.")).toBeVisible();
      await expect(replacement).toHaveCount(0);
      await expect(boxes).toHaveCount(11);
    });

    await test.step("auto-select 8 and approve them", async () => {
      await page.getByRole("button", { name: "Auto-select 8" }).click();
      await expect(mix.getByText("8 selected, the mix fits.")).toBeVisible();
      await expect(pool.getByRole("checkbox", { checked: true })).toHaveCount(8);
      await approve.click();
      await expect(page.getByText(`${student.name}'s 8 questions are approved.`)).toBeVisible();
      await expect(mix.getByText(/^Approved /)).toBeVisible();
      await expectNoAxeViolations(page, "L9 Question review, approved");
    });

    await test.step("open the viva on L5", async () => {
      await page.goto(`/assignments/${assignmentId}`);
      await page.getByRole("button", { name: "Open vivas" }).click();
      await expect(page.getByRole("checkbox", { name: `${student.name} · Team 1` })).toBeChecked();
      await expectNoAxeViolations(page, "L5 Open vivas");
      await page.getByRole("button", { name: "Open the viva for 1 student" }).click();
      await expect(page.getByText("The viva is open for 1 student, who has been emailed.")).toBeVisible();
      await inbox.nextLink("/home");
    });

    await test.step("the selection is fixed once the viva is open", async () => {
      await page.goto(`/assignments/${assignmentId}/questions`);
      await expect(page.getByText(`${student.name}'s viva is open, so the selected questions are fixed.`)).toBeVisible();
      await expect(boxes).toHaveCount(11);
      await expect(pool.getByRole("checkbox", { disabled: true })).toHaveCount(11);
      await expect(page.getByRole("button", { name: "Auto-select 8" })).toBeDisabled();
    });
  } finally {
    await inbox.dispose();
    await deleteCoursesOf(lecturer);
  }
});
