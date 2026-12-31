import { expect, test, type Page } from "@playwright/test";

import { expectNoAxeViolations } from "./support/axe";
import { uniqueEmail } from "./support/demo";
import { deleteCoursesOf, newLecturer, type Lecturer } from "./support/lecturer";
import { signIn } from "./support/sign-in";

/*
 * Course setup from CSV: students on L3, teams on L5 (design section 5, M2 and
 * "CSV files"). Everything is done through the pages, from an empty Courses
 * page, the way a lecturer sets up a new course.
 */

const FIVE_MINUTES = 5 * 60 * 1000;

let lecturer: Lecturer;
test.beforeEach(async () => {
  lecturer = await newLecturer();
});
test.afterEach(() => deleteCoursesOf(lecturer));

/** The text of a CSV file: a header row, then one line per row. */
function csv(header: string, rows: string[][]): string {
  return [header, ...rows.map((row) => row.join(","))].join("\r\n");
}

/** Creates a course and one assignment from the Courses page, and returns their pages' paths. */
async function createCourseAndAssignment(page: Page): Promise<{ people: string; assignment: string }> {
  await page.getByRole("button", { name: "New course" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Software Engineering Project");
  await page.getByLabel("Code", { exact: true }).fill("E2E101");
  await page.getByLabel("Term", { exact: true }).fill("2027A");
  await page.getByRole("button", { name: "Create course" }).click();
  await page.getByRole("status").getByRole("link", { name: "Open it" }).click();
  await expect(page).toHaveURL(/\/courses\/[^/]+$/);
  const course = new URL(page.url()).pathname;

  await page.getByRole("button", { name: "New assignment" }).click();
  await page.getByLabel("Title").fill("Team project");
  await page.getByLabel("Code deadline").fill("2027-03-01T23:59");
  await page.getByLabel("Viva window opens").fill("2027-03-02T08:00");
  await page.getByLabel("Viva window closes").fill("2027-03-09T18:00");
  await page.getByRole("button", { name: "Create assignment" }).click();
  const link = page.getByRole("status").getByRole("link", { name: "Open it" });
  return { people: `${course}/people`, assignment: (await link.getAttribute("href"))! };
}

/** Chooses a file in the import panel that is open, and has the server check it. */
async function checkFile(page: Page, name: string, content: string): Promise<void> {
  await page.getByLabel("CSV file").setInputFiles({ name, mimeType: "text/csv", buffer: Buffer.from(content) });
  await page.getByRole("button", { name: "Check file" }).click();
}

test("a lecturer sets up a course with 3 teams of 4 from CSV files in under 5 minutes", async ({ page }) => {
  // Longer than the limit, so a slow run fails on the measured time and not on the timeout.
  test.setTimeout(FIVE_MINUTES + 60_000);
  const names = [
    "Nguyễn Văn An", "Trần Thị Bình", "Lê Minh Châu", "Phạm Quốc Dũng",
    "Hoàng Thu Giang", "Vũ Đức Hải", "Đặng Ngọc Hoa", "Bùi Gia Huy",
    "Đỗ Khánh Linh", "Ngô Tuấn Minh", "Dương Thảo Nhi", "Lý Anh Quân",
  ];
  const students = names.map((name, i) => ({
    name,
    id: `s39${String(i + 1).padStart(5, "0")}`,
    email: uniqueEmail(`csv${i + 1}`),
    team: `Team ${Math.floor(i / 4) + 1}`,
  }));

  const startedAt = Date.now();
  await signIn(page, lecturer.email, lecturer.password);
  await expect(page).toHaveURL("/courses");
  const paths = await createCourseAndAssignment(page);

  await test.step("import the 12 students on L3", async () => {
    await page.goto(paths.people);
    await page.getByRole("button", { name: "Import from CSV" }).click();
    // Excel's "CSV UTF-8" starts the file with a byte order mark.
    const file = csv("name,student_id,email", students.map((s) => [s.name, s.id, s.email]));
    await checkFile(page, "students.csv", `\uFEFF${file}`);
    await expect(page.getByText("12 rows are ready: 12 new, 0 already in the course.")).toBeVisible();
    await expect(page.getByRole("table", { name: "Rows in the file" }).getByRole("row")).toHaveCount(13);
    await expectNoAxeViolations(page, "L3 Import students, preview");
    await page.getByRole("button", { name: "Import 12 students" }).click();

    await expect(page.getByText("Import done: 12 added, 0 updated, 0 skipped. Invites are not sent yet.")).toBeVisible();
    const table = page.getByRole("table", { name: "Students" });
    for (const { name, id, email } of students) {
      const row = table.getByRole("row").filter({ hasText: email });
      await expect(row).toContainText(name);
      await expect(row).toContainText(id);
      await expect(row).toContainText("Not sent");
    }
  });

  await test.step("import the 3 teams on L5", async () => {
    await page.goto(paths.assignment);
    await page.getByRole("button", { name: "Import teams from CSV" }).click();
    await checkFile(page, "teams.csv", csv("team,email", students.map((s) => [s.team, s.email])));
    await expect(page.getByText("12 rows are ready, with 3 new teams.")).toBeVisible();
    await expect(page.getByRole("table", { name: "Rows in the file" }).getByRole("row")).toHaveCount(13);
    await expectNoAxeViolations(page, "L5 Import teams, preview");
    await page.getByRole("button", { name: "Place 12 students" }).click();

    await expect(page.getByText("Import done: 3 teams created, 12 students placed, 0 skipped.")).toBeVisible();
    const table = page.getByRole("table", { name: "Teams" });
    await expect(table.getByRole("link", { name: /^Team \d$/ })).toHaveText(["Team 1", "Team 2", "Team 3"]);
    for (const team of ["Team 1", "Team 2", "Team 3"]) {
      const row = table.getByRole("row").filter({ has: page.getByRole("link", { name: team, exact: true }) });
      const cell = row.getByRole("cell").nth(1);
      const members = ((await cell.textContent()) ?? "").split(", ").sort();
      expect(members, team).toEqual(students.filter((s) => s.team === team).map((s) => s.name).sort());
    }
  });

  const elapsed = Date.now() - startedAt;
  test.info().annotations.push({ type: "course setup from CSV", description: `${(elapsed / 1000).toFixed(1)} s` });
  expect(elapsed, "milliseconds from sign-in to 3 teams of 4").toBeLessThan(FIVE_MINUTES);
});

test("bad rows and duplicate emails are shown, and nothing is saved until they are fixed or skipped", async ({
  page,
}) => {
  test.setTimeout(120_000);
  const an = uniqueEmail("an");
  const binh = uniqueEmail("binh");
  const chi = uniqueEmail("chi");
  const dung = uniqueEmail("dung");
  const preview = page.getByRole("table", { name: "Rows in the file" });
  /** The preview's row for one line of the file, whose first cell is the line number. */
  const line = (number: number) =>
    preview.getByRole("row").filter({ has: page.getByRole("cell", { name: String(number), exact: true }) });
  const skip = (count: number) => page.getByRole("checkbox", { name: `Skip the ${count} rows with problems` });

  await signIn(page, lecturer.email, lecturer.password);
  await expect(page).toHaveURL("/courses");
  const paths = await createCourseAndAssignment(page);

  const badStudents = csv("name,student_id,email", [
    ["An Nguyen", "s3900001", an],
    ["Binh Tran", "", binh],
    ["Chi Le", "s3900003", "chi.le at example"],
    ["An Again", "s3900004", an.toUpperCase()],
    ["Dung Pham", "s3900005", dung],
  ]);
  const students = page.getByRole("table", { name: "Students" });

  await test.step("a file without the right columns is refused", async () => {
    await page.goto(paths.people);
    await page.getByRole("button", { name: "Import from CSV" }).click();
    await checkFile(page, "students.csv", csv("name,email", [["An Nguyen", an]]));
    await expect(
      page.getByText("The first row must name the columns name, student_id and email. Missing: student_id."),
    ).toBeVisible();
    await expectNoAxeViolations(page, "L3 Import students, file refused");
  });

  await test.step("each bad student row says what is wrong, and nothing is saved", async () => {
    await checkFile(page, "students.csv", badStudents);
    await expect(page.getByText("2 rows are ready: 2 new, 0 already in the course. 3 rows have problems.")).toBeVisible();
    await expect(line(2)).toContainText("New");
    await expect(line(3)).toContainText("Student ID: Missing.");
    await expect(line(4)).toContainText("Email: Enter a valid email address.");
    await expect(line(5)).toContainText("Email: This email is already on line 2.");
    await expect(line(6)).toContainText("New");
    await expect(skip(3)).not.toBeChecked();
    await expect(page.getByRole("button", { name: "Import 2 students" })).toBeDisabled();
    await expectNoAxeViolations(page, "L3 Import students, rows with problems");

    await page.reload();
    await expect(page.getByRole("heading", { name: "Add your students" })).toBeVisible();
  });

  await test.step("skipping the bad rows saves only the good ones", async () => {
    await page.getByRole("button", { name: "Import from CSV" }).click();
    await checkFile(page, "students.csv", badStudents);
    await skip(3).check();
    await page.getByRole("button", { name: "Import 2 students" }).click();
    await expect(page.getByText("Import done: 2 added, 0 updated, 3 skipped.")).toBeVisible();
    await expect(students.getByRole("row")).toHaveCount(3);
    // The first row with an email keeps it.
    await expect(students.getByRole("row").filter({ hasText: an })).toContainText("An Nguyen");
    await expect(students.getByRole("row").filter({ hasText: dung })).toContainText("Dung Pham");
  });

  await test.step("the fixed file adds the rest and updates who is there", async () => {
    await page.getByRole("button", { name: "Import from CSV" }).click();
    await checkFile(
      page,
      "students.csv",
      csv("name,student_id,email", [
        ["An Nguyen", "s3911111", an],
        ["Binh Tran", "s3900002", binh],
        ["Chi Le", "s3900003", chi],
        ["Dung Pham", "s3900005", dung],
      ]),
    );
    await expect(page.getByText("4 rows are ready: 2 new, 2 already in the course.")).toBeVisible();
    await page.getByRole("button", { name: "Import 4 students" }).click();
    await expect(page.getByText("Import done: 2 added, 2 updated, 0 skipped.")).toBeVisible();
    await expect(students.getByRole("row")).toHaveCount(5);
    await expect(students.getByRole("row").filter({ hasText: an })).toContainText("s3911111");
  });

  const badTeams = csv("team,email", [
    ["Team 1", an],
    ["team 1", binh],
    ["Team 2", an],
    ["Team 3", uniqueEmail("stranger")],
  ]);

  await test.step("each bad team row says what is wrong, and nothing is saved", async () => {
    await page.goto(paths.assignment);
    await page.getByRole("button", { name: "Import teams from CSV" }).click();
    await checkFile(page, "teams.csv", badTeams);
    await expect(page.getByText("2 rows are ready, with 1 new team. 2 rows have problems.")).toBeVisible();
    await expect(line(2)).toContainText("Creates Team 1");
    await expect(line(4)).toContainText("Email: This email is already on line 2.");
    await expect(line(5)).toContainText("Email: No student in this course has this email.");
    await expect(page.getByRole("button", { name: "Place 2 students" })).toBeDisabled();
    await expectNoAxeViolations(page, "L5 Import teams, rows with problems");

    await page.reload();
    await expect(page.getByRole("heading", { name: "Add the teams" })).toBeVisible();
  });

  await test.step("skipping the bad rows creates no team for them", async () => {
    await page.getByRole("button", { name: "Import teams from CSV" }).click();
    await checkFile(page, "teams.csv", badTeams);
    await skip(2).check();
    await page.getByRole("button", { name: "Place 2 students" }).click();
    await expect(page.getByText("Import done: 1 team created, 2 students placed, 2 skipped.")).toBeVisible();
    const teams = page.getByRole("table", { name: "Teams" });
    await expect(teams.getByRole("row")).toHaveCount(2);
    await expect(teams.getByRole("cell", { name: "An Nguyen, Binh Tran" })).toBeVisible();
  });
});
