import { describe, expect, it } from "vitest";

import { readSessionRole } from "@/lib/auth/session-cookie";
import { fakeSession } from "@/test/session";

const NOW = Date.parse("2026-11-21T08:00:00Z");
const inAnHour = NOW / 1000 + 3600;

describe("readSessionRole", () => {
  it.each(["lecturer", "tutor", "student"])("reads the %s role", (role) => {
    expect(readSessionRole(fakeSession({ role, exp: inAnHour }), NOW)).toBe(role);
  });

  it("treats an expired session as signed out", () => {
    expect(readSessionRole(fakeSession({ role: "student", exp: NOW / 1000 - 1 }), NOW)).toBeNull();
  });

  it.each([
    ["no cookie", undefined],
    ["an empty cookie", ""],
    ["not a JWT", "abc"],
    ["a broken payload", "a.%%%.c"],
    ["an unknown role", fakeSession({ role: "admin", exp: inAnHour })],
    ["no role", fakeSession({ sub: "u1", exp: inAnHour })],
  ])("returns null for %s", (_label, cookie) => {
    expect(readSessionRole(cookie, NOW)).toBeNull();
  });
});
