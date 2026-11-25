import { describe, expect, it } from "vitest";

import {
  formatDateRangeEnds,
  formatDateTime,
  formatShortDate,
  utcToVietnamInput,
  vietnamInputToUtc,
  vietnamToday,
} from "@/lib/time";

describe("formatDateRangeEnds", () => {
  it("leaves the shared month off the start", () => {
    expect(formatDateRangeEnds("2026-11-12T01:00:00Z", "2026-11-21T16:00:00Z")).toEqual({ start: "12", end: "21 Nov" });
  });

  it("names both months when they differ", () => {
    expect(formatDateRangeEnds("2026-10-28T01:00:00Z", "2026-11-04T01:00:00Z")).toEqual({
      start: "28 Oct",
      end: "4 Nov",
    });
  });

  it("names both years when the range crosses one", () => {
    expect(formatDateRangeEnds("2026-12-28T01:00:00Z", "2027-01-04T01:00:00Z")).toEqual({
      start: "28 Dec 2026",
      end: "4 Jan 2027",
    });
  });

  it("uses the day in Vietnam, not in UTC", () => {
    // 20 Nov 18:00 UTC is already 21 Nov 01:00 in Vietnam.
    expect(formatDateRangeEnds("2026-11-12T01:00:00Z", "2026-11-20T18:00:00Z").end).toBe("21 Nov");
  });
});

describe("vietnamInputToUtc", () => {
  it("reads the input as Vietnam time (UTC+7)", () => {
    expect(vietnamInputToUtc("2026-11-10T23:59")).toBe("2026-11-10T16:59:00.000Z");
    expect(vietnamInputToUtc("2026-11-12T03:00")).toBe("2026-11-11T20:00:00.000Z");
  });

  it("round-trips with the table's format", () => {
    expect(formatDateTime(vietnamInputToUtc("2026-11-10T23:59")!)).toBe("10 Nov, 23:59");
  });

  it("returns null for an empty or partial value", () => {
    expect(vietnamInputToUtc("")).toBeNull();
    expect(vietnamInputToUtc("2026-11-10")).toBeNull();
    expect(vietnamInputToUtc("2026-13-45T25:00")).toBeNull();
  });
});

describe("formatShortDate", () => {
  it("gives the day and month in Vietnam", () => {
    expect(formatShortDate("2026-11-03T02:00:00Z")).toBe("3 Nov");
    // 2 Nov 20:00 UTC is already 3 Nov in Vietnam.
    expect(formatShortDate("2026-11-02T20:00:00Z")).toBe("3 Nov");
  });
});

describe("vietnamToday", () => {
  it("gives the date in Vietnam as YYYY-MM-DD", () => {
    expect(vietnamToday(new Date("2026-11-21T03:00:00Z"))).toBe("2026-11-21");
    // 17:30 UTC is already the next day in Vietnam.
    expect(vietnamToday(new Date("2026-11-21T17:30:00Z"))).toBe("2026-11-22");
  });
});

describe("utcToVietnamInput", () => {
  it("gives a date and time input's value in Vietnam time", () => {
    expect(utcToVietnamInput("2026-11-10T16:59:00Z")).toBe("2026-11-10T23:59");
    // 17:30 UTC is already the next day in Vietnam, and midnight shows as 00, not 24.
    expect(utcToVietnamInput("2026-11-21T17:00:00Z")).toBe("2026-11-22T00:00");
  });

  it("round-trips with vietnamInputToUtc", () => {
    expect(vietnamInputToUtc(utcToVietnamInput("2026-11-12T01:00:00.000Z"))).toBe("2026-11-12T01:00:00.000Z");
  });
});
