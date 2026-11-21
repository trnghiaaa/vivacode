import { describe, expect, it } from "vitest";

import { cn } from "@/lib/utils";

describe("cn", () => {
  it("lets a later size replace one of our named control heights", () => {
    expect(cn("h-control px-4.5", "h-auto px-0")).toBe("h-auto px-0");
    expect(cn("w-sidebar", "w-full")).toBe("w-full");
  });

  it("keeps our type scale apart from text colours", () => {
    expect(cn("text-13", "text-ink")).toBe("text-13 text-ink");
    expect(cn("text-13", "text-15")).toBe("text-15");
  });
});
