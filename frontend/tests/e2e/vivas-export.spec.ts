import { readFile } from "node:fs/promises";

import { expect, test, type Page } from "@playwright/test";

import { AppApi } from "./support/api";
import { expectNoAxeViolations } from "./support/axe";
import { DEMO_LECTURER, DEMO_STUDENT, DEMO_TUTOR } from "./support/demo";
import { signIn } from "./support/sign-in";

/* L10 · Vivas list: Download CSV (S7). It only reads the demo course. */

const HEADER =
  "student_id,name,email,team,attempt,reset_type,status,started_at,duration_minutes,understanding,reasoning,ownership,review_flags,info_flags,decision,decided_by,decided_at,appeal";

/** Opens the demo assignment's Vivas list and returns its address. */
async function openVivas(page: Page): Promise<string> {
  const api = await AppApi.signIn();
  const course = await api.demoCourseId();
  await api.dispose();
  await page.goto(`/courses/${course}`);
  await page.getByRole("link", { name: "Team project" }).first().click();
  await page.getByRole("link", { name: "Vivas", exact: true }).click();
  await expect(page.getByRole("button", { name: "Download CSV" })).toBeVisible();
  return page.url();
}

for (const [role, email] of [
  ["lecturer", DEMO_LECTURER],
  ["tutor", DEMO_TUTOR],
] as const) {
  test(`a ${role} downloads the class's vivas by keyboard, and L10 passes axe`, async ({ page }) => {
    await signIn(page, email);
    await expect(page).not.toHaveURL(/login/);
    await openVivas(page);
    await expectNoAxeViolations(page, `L10 Vivas list, ${role}`);

    const button = page.getByRole("button", { name: "Download CSV" });
    await button.focus();
    const [download] = await Promise.all([page.waitForEvent("download"), page.keyboard.press("Enter")]);

    expect(download.suggestedFilename()).toMatch(/^team-project-vivas-\d{4}-\d\d-\d\d\.csv$/);
    const text = await readFile(await download.path(), "utf-8");
    expect(text.startsWith(`\ufeff${HEADER}\r\n`)).toBe(true);
    expect(text).toContain(DEMO_STUDENT);
    await expect(page.getByText(`${download.suggestedFilename()} is ready.`)).toBeVisible();
    await expectNoAxeViolations(page, `L10 after the download, ${role}`);
  });
}

test("a signed-out lecturer is told so on the page, and gets no file", async ({ page }) => {
  await signIn(page, DEMO_LECTURER);
  await expect(page).not.toHaveURL(/login/);
  await openVivas(page);
  let downloads = 0;
  page.on("download", () => downloads++);
  await page.context().clearCookies({ name: "vivacode_session" });
  await page.getByRole("button", { name: "Download CSV" }).click();

  await expect(page.getByText("You have been signed out, so nothing was downloaded.")).toBeVisible();
  await expectNoAxeViolations(page, "L10 signed out");
  expect(downloads).toBe(0);
  await page.getByRole("link", { name: "Sign in again" }).click();
  await expect(page).toHaveURL(/\/login\?next=%2Fassignments%2F.+%2Fvivas/);
});

test("a student gets neither the page nor the file", async ({ page }) => {
  await signIn(page, DEMO_LECTURER);
  await expect(page).not.toHaveURL(/login/);
  const vivas = await openVivas(page);
  await page.context().clearCookies();
  await signIn(page, DEMO_STUDENT);
  await expect(page).not.toHaveURL(/login/);

  expect((await page.goto(vivas))!.status()).toBe(403);
  await expect(page.getByRole("button", { name: "Download CSV" })).toHaveCount(0);
  const file = await page.request.get(vivas.replace("/assignments/", "/api/v1/assignments/").replace(/vivas$/, "export.csv"));
  expect(file.status()).toBe(404);
  expect(await file.text()).not.toContain("student_id");
});
