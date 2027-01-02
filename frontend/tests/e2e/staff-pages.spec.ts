import { expect, test, type Page } from "@playwright/test";

import { AppApi } from "./support/api";
import { expectNoAxeViolations } from "./support/axe";
import { DEMO_LECTURER, DEMO_STUDENT, DEMO_TUTOR } from "./support/demo";
import { signIn } from "./support/sign-in";

/*
 * axe on the pages that no other end-to-end test checks (PBI-71, design section
 * 14): the staff pages L1 to L8, L12 and L13, and the two pages that say there
 * is nothing to see. It only reads the demo course.
 */

/** Opens a page and waits for the part of it that loads last. */
type Check = { name: string; open: (page: Page) => Promise<void> };

function courseTab(course: string, tab: string, table: string): (page: Page) => Promise<void> {
  return async (page) => {
    await page.goto(`/courses/${course}${tab}`);
    await expect(page.getByRole("table", { name: table })).toBeVisible();
  };
}

/** Opens L5 from L2. Both have a Settings tab, so the wait for L5's own table matters. */
async function openAssignment(page: Page, course: string): Promise<void> {
  await page.goto(`/courses/${course}`);
  await page.getByRole("table", { name: "Assignments" }).getByRole("link", { name: "Team project" }).click();
  await expect(page.getByRole("table", { name: "Teams" })).toBeVisible();
}

/** The pages of the demo assignment and its first team, opened the way a person gets there. */
function assignmentChecks(course: string): Check[] {
  return [
    { name: "L5 Assignment overview", open: (page) => openAssignment(page, course) },
    {
      name: "L7 Team setup",
      open: async (page) => {
        await page.getByRole("table", { name: "Teams" }).getByRole("link", { name: "Team 1", exact: true }).click();
        await expect(page.getByRole("table", { name: "Git authors" })).toBeVisible();
      },
    },
    {
      name: "L8 Authorship map",
      open: async (page) => {
        await page.goto(`${page.url()}/authorship`);
        await expect(page.getByRole("heading", { level: 1, name: "Team 1 authorship" })).toBeVisible();
        await expect(page.getByRole("heading", { level: 2, name: "Students" })).toBeVisible();
      },
    },
    {
      // L8 opens on README.md, which has no code colours.
      name: "L8 Authorship map, a Java file",
      open: async (page) => {
        await page.getByRole("navigation", { name: "Files" }).getByRole("link", { name: /^LoanService\.java/ }).click();
        const code = page.getByRole("group", { name: /^Code of LoanService\.java/ });
        await expect(code.locator('[style*="--color-syntax"]').first()).toBeVisible();
      },
    },
  ];
}

async function demoCourseId(): Promise<string> {
  const api = await AppApi.signIn();
  try {
    return await api.demoCourseId();
  } finally {
    await api.dispose();
  }
}

async function run(page: Page, role: string, checks: Check[]): Promise<void> {
  for (const { name, open } of checks) {
    await test.step(name, async () => {
      await open(page);
      await expectNoAxeViolations(page, `${name}, ${role}`);
    });
  }
}

test("the lecturer's course, assignment and team pages pass axe", async ({ page }) => {
  test.setTimeout(180_000);
  const course = await demoCourseId();
  await signIn(page, DEMO_LECTURER);
  await expect(page).toHaveURL("/courses");
  await run(page, "lecturer", [
    {
      name: "L1 Courses",
      open: (page) => expect(page.getByRole("heading", { level: 2, name: /DEMO101/ })).toBeVisible(),
    },
    { name: "L2 Course overview", open: courseTab(course, "", "Assignments") },
    { name: "L3 People", open: courseTab(course, "/people", "Students") },
    {
      name: "L4 Course settings",
      open: async (page) => {
        await courseTab(course, "/settings", "Audit log")(page);
        // Only shows while the course has no co-owner: a link inside a sentence, which axe must see.
        await expect(page.getByText("To hand the course over").getByRole("link", { name: "People" })).toBeVisible();
      },
    },
    ...assignmentChecks(course),
    {
      name: "L6 Assignment settings",
      open: async (page) => {
        await openAssignment(page, course);
        await page.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "Settings" }).click();
        await expect(page.getByRole("heading", { level: 2, name: "Rubric" })).toBeVisible();
      },
    },
    {
      name: "L12 AI usage",
      open: async (page) => {
        await page.goto("/usage");
        await expect(page.getByRole("table", { name: "Usage today per model" })).toBeVisible();
      },
    },
    {
      name: "L13 Account",
      open: async (page) => {
        await page.goto("/account");
        await expect(page.getByRole("heading", { level: 2, name: "Email me when" })).toBeVisible();
      },
    },
  ]);
});

test("the tutor's course, assignment and team pages pass axe", async ({ page }) => {
  test.setTimeout(120_000);
  const course = await demoCourseId();
  await signIn(page, DEMO_TUTOR);
  await expect(page).toHaveURL("/courses");
  await run(page, "tutor", [
    { name: "L2 Course overview", open: courseTab(course, "", "Assignments") },
    { name: "L3 People", open: courseTab(course, "/people", "Students") },
    ...assignmentChecks(course),
  ]);
});

/** A table wider than the window scrolls inside its own box, which then takes the keyboard focus. */
function narrowTable(table: string, open: (page: Page) => Promise<void>): (page: Page) => Promise<void> {
  return async (page) => {
    await open(page);
    const box = page.getByRole("region", { name: table, exact: true });
    await box.focus();
    await page.keyboard.press("ArrowRight");
    await expect.poll(() => box.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
  };
}

test("wide tables pass axe and scroll with the keyboard at 390 px", async ({ page }) => {
  const course = await demoCourseId();
  await page.setViewportSize({ width: 390, height: 844 });
  await signIn(page, DEMO_LECTURER);
  await expect(page).toHaveURL("/courses");
  await run(page, "lecturer, 390 px", [
    { name: "L3 People", open: narrowTable("Students", courseTab(course, "/people", "Students")) },
    {
      name: "L12 AI usage",
      open: narrowTable("Usage today per model", async (page) => {
        await page.goto("/usage");
        await expect(page.getByRole("table", { name: "Usage today per model" })).toBeVisible();
      }),
    },
  ]);
});

test("the no access and not found pages pass axe", async ({ page }) => {
  await signIn(page, DEMO_STUDENT);
  await expect(page).toHaveURL("/home");
  await page.goto("/courses");
  await expect(page.getByRole("heading", { level: 1, name: "This page is for lecturers and tutors" })).toBeVisible();
  await expectNoAxeViolations(page, "No access");
  await page.goto("/no-such-page");
  await expect(page.getByRole("heading", { level: 1, name: "This page does not exist" })).toBeVisible();
  await expectNoAxeViolations(page, "Not found");
});
