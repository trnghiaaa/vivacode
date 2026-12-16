import { describe, expect, it } from "vitest";

import { readdirSync } from "node:fs";
import { join, relative, sep } from "node:path";

import { accessFor, canOpen, homeFor, safeNextPath, signInPathFor } from "@/lib/auth/routes";

describe("safeNextPath", () => {
  it.each([
    ["/courses", "/courses"],
    ["/assignments/a1/vivas?sort=-flags", "/assignments/a1/vivas?sort=-flags"],
    ["/viva/v1/consent", "/viva/v1/consent"],
  ])("keeps a path on this site: %s", (input, expected) => {
    expect(safeNextPath(input)).toBe(expected);
  });

  it.each([
    [null],
    [undefined],
    [""],
    ["courses"],
    ["https://evil.example.com"],
    ["//evil.example.com"],
    ["/\\evil.example.com"],
    ["/login"],
    ["/login?next=/courses"],
    ["/api/v1/me"],
  ])("drops %s", (input) => {
    expect(safeNextPath(input)).toBeNull();
  });
});

describe("signInPathFor", () => {
  it("returns to the page, query included, after signing in", () => {
    expect(signInPathFor("/courses")).toBe("/login?next=%2Fcourses");
    expect(signInPathFor("/assignments/a1/vivas?flag=review")).toBe("/login?next=%2Fassignments%2Fa1%2Fvivas%3Fflag%3Dreview");
  });

  it("drops a next page that is not safe", () => {
    expect(signInPathFor("//evil.example")).toBe("/login");
    expect(signInPathFor("/login?next=%2Fcourses")).toBe("/login");
  });
});

describe("homeFor", () => {
  it("sends staff to Courses and students to Student home", () => {
    expect(homeFor("lecturer")).toBe("/courses");
    expect(homeFor("tutor")).toBe("/courses");
    expect(homeFor("student")).toBe("/home");
  });
});

describe("accessFor", () => {
  it.each(["/login", "/reset-password", "/privacy", "/invite/abc123"])("lets everyone open %s", (path) => {
    expect(accessFor(path).kind).toBe("public");
  });

  it.each([
    ["/courses", "staff"],
    ["/courses/c1", "staff"],
    ["/courses/c1/people", "staff"],
    ["/assignments/a1/vivas", "staff"],
    ["/teams/t1/authorship", "staff"],
    ["/vivas/v1/review", "staff"],
    ["/account", "staff"],
    ["/courses/c1/settings", "lecturers"],
    ["/assignments/a1/settings", "lecturers"],
    ["/usage", "lecturers"],
    ["/home", "students"],
    ["/viva/v1", "students"],
    ["/viva/v1/consent", "students"],
    ["/courses/", "staff"],
  ])("%s is for %s", (path, audience) => {
    expect(accessFor(path)).toMatchObject({ kind: "signedIn", audience });
  });

  it("lets tutors open staff pages but not the lecturer-only settings", () => {
    expect(accessFor("/courses/c1")).toMatchObject({ roles: ["lecturer", "tutor"] });
    expect(accessFor("/courses/c1/settings")).toMatchObject({ roles: ["lecturer"] });
  });

  it.each(["/nope", "/viva", "/invite", "/coursesx"])("leaves %s to the not-found page", (path) => {
    expect(accessFor(path).kind).toBe("unknown");
  });
});

describe("canOpen", () => {
  it("checks the page's role, ignoring the query", () => {
    expect(canOpen("/courses/c1?tab=people", "tutor")).toBe(true);
    expect(canOpen("/courses/c1?tab=people", "student")).toBe(false);
    expect(canOpen("/courses/c1/settings", "tutor")).toBe(false);
    expect(canOpen("/viva/v1/consent", "student")).toBe(true);
    expect(canOpen("/privacy", "student")).toBe(true);
  });
});

/** Every page.tsx under src/app as a sample URL: route groups dropped, [param] filled in. */
function pageUrls(dir = join(process.cwd(), "src/app")): string[] {
  const appDir = join(process.cwd(), "src/app");
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return pageUrls(path);
    if (entry.name !== "page.tsx") return [];
    const segments = relative(appDir, dir)
      .split(sep)
      .filter((segment) => segment && !segment.startsWith("("))
      .map((segment) => (segment.startsWith("[") ? "x1" : segment));
    return [`/${segments.join("/")}`];
  });
}

describe("every page has a routing rule", () => {
  // "/" and /no-access are handled by the guard itself.
  const pages = pageUrls().filter((url) => url !== "/" && url !== "/no-access");

  it("finds the pages", () => {
    expect(pages).toEqual(expect.arrayContaining(["/login", "/privacy", "/invite/x1"]));
  });

  it.each(pages)("%s is public or names its roles in RULES", (url) => {
    expect(accessFor(url).kind).not.toBe("unknown");
  });
});
