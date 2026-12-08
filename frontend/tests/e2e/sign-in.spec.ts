import { expect, test } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";
import { DEMO_LECTURER, DEMO_STUDENT, DEMO_TUTOR } from "./support/demo";
import { fillSignIn, signIn } from "./support/sign-in";

/*
 * P1 · Sign in with the demo accounts, and where each role lands
 * (design section 13, routing rules: staff go to Courses, students to Student home).
 */

for (const { role, email, path, heading } of [
  { role: "lecturer", email: DEMO_LECTURER, path: "/courses", heading: "Courses" },
  { role: "tutor", email: DEMO_TUTOR, path: "/courses", heading: "Courses" },
  { role: "student", email: DEMO_STUDENT, path: "/home", heading: "Your vivas" },
]) {
  test(`a ${role} signs in and lands on ${path}`, async ({ page }) => {
    await signIn(page, email);

    await expect(page).toHaveURL(path);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
  });
}

test("a wrong password keeps the person on Sign in with an error", async ({ page }) => {
  await signIn(page, DEMO_LECTURER, "not-the-password");

  await expect(page.getByText("That email and password do not match.")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
  await expectNoAxeViolations(page, "P1 Sign in, wrong password");
});

test("a signed-out visit to a staff page signs in first, then returns to it", async ({ page }) => {
  await page.goto("/courses");
  await expect(page).toHaveURL(/\/login\?next=%2Fcourses$/);

  await fillSignIn(page, DEMO_LECTURER);

  await expect(page).toHaveURL("/courses");
});

test("a student who opens a staff page sees No access", async ({ page }) => {
  await signIn(page, DEMO_STUDENT);
  await expect(page).toHaveURL("/home");

  await page.goto("/courses");

  await expect(
    page.getByRole("heading", { level: 1, name: "This page is for lecturers and tutors" }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Go to Student home" })).toBeVisible();
});
