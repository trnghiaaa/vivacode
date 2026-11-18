import { describe, expect, it } from "vitest";

import { homeFor, safeNextPath } from "@/lib/api/auth";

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

describe("homeFor", () => {
  it("sends staff to Courses and students to Student home", () => {
    expect(homeFor("lecturer")).toBe("/courses");
    expect(homeFor("tutor")).toBe("/courses");
    expect(homeFor("student")).toBe("/home");
  });
});
