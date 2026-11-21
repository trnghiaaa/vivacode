// @vitest-environment node
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import { proxy } from "@/proxy";
import { fakeSession } from "@/test/session";

const exp = Math.floor(Date.now() / 1000) + 3600;

function visit(path: string, role?: string) {
  const headers = role ? { cookie: `vivacode_session=${fakeSession({ role, exp })}` } : undefined;
  return proxy(new NextRequest(new URL(path, "http://localhost:3000"), { headers }));
}

const redirectedTo = (response: Response) => response.headers.get("location");
const rewrittenTo = (response: Response) => response.headers.get("x-middleware-rewrite");

describe("route guard", () => {
  it("sends a visitor without a session to Sign in, keeping the page", () => {
    const response = visit("/assignments/a1/vivas?sort=-flags");
    expect(response.status).toBe(307);
    expect(redirectedTo(response)).toBe(
      "http://localhost:3000/login?next=%2Fassignments%2Fa1%2Fvivas%3Fsort%3D-flags",
    );
  });

  it("lets public pages through without a session", () => {
    for (const path of ["/login", "/privacy", "/reset-password?token=t", "/invite/abc"]) {
      const response = visit(path);
      expect(redirectedTo(response)).toBeNull();
      expect(rewrittenTo(response)).toBeNull();
    }
  });

  it("sends / to the role's home page, or to Sign in", () => {
    expect(redirectedTo(visit("/"))).toBe("http://localhost:3000/login");
    expect(redirectedTo(visit("/", "student"))).toBe("http://localhost:3000/home");
    expect(redirectedTo(visit("/", "tutor"))).toBe("http://localhost:3000/courses");
  });

  it("lets each role open its own pages", () => {
    expect(rewrittenTo(visit("/courses/c1/settings", "lecturer"))).toBeNull();
    expect(rewrittenTo(visit("/courses/c1", "tutor"))).toBeNull();
    expect(rewrittenTo(visit("/viva/v1/consent", "student"))).toBeNull();
  });

  it("shows no access, with 403, to the wrong role", () => {
    const student = visit("/courses", "student");
    expect(student.status).toBe(403);
    expect(rewrittenTo(student)).toBe("http://localhost:3000/no-access?for=staff&as=student");

    expect(rewrittenTo(visit("/home", "lecturer"))).toBe("http://localhost:3000/no-access?for=students&as=lecturer");
    expect(rewrittenTo(visit("/courses/c1/settings", "tutor"))).toBe(
      "http://localhost:3000/no-access?for=lecturers&as=tutor",
    );
  });

  it("never shows the no-access page on its own address", () => {
    expect(redirectedTo(visit("/no-access?for=staff&as=student", "student"))).toBe("http://localhost:3000/");
  });

  it("treats an expired session as signed out", () => {
    const expired = `vivacode_session=${fakeSession({ role: "lecturer", exp: 1 })}`;
    const response = proxy(new NextRequest("http://localhost:3000/courses", { headers: { cookie: expired } }));
    expect(redirectedTo(response)).toBe("http://localhost:3000/login?next=%2Fcourses");
  });
});
